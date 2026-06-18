# Secure Python Code Execution Sandbox

Run untrusted, user-uploaded Python code safely, at production scale, without
spinning up a VM per request.

---

## TL;DR (the one idea that drives everything)

**You cannot make untrusted Python safe by filtering the code itself.**
Tricks like blocking keywords or stripping `__builtins__` are defeated in a
single line (`().__class__.__bases__[0].__subclasses__()` walks right back to
`os.system`). CPython was never built to contain hostile code from the inside.

So the security boundary is the **operating system kernel**, enforced by a
locked-down **container**, not Python. We assume every submission is malicious
and wrap a wall around it that the OS enforces.

---

## How a request flows

```
Browser  ──POST /run──>  FastAPI (concurrency cap)  ──>  Sandbox container
  │                                                          (one per run)
  │                                                          - no network
  │                                                          - no secrets
  │                                                          - read-only FS
  │                                                          - non-root
  │                                                          - CPU/RAM/PID caps
  │                                                          - 5s timeout
  └──────────────── stdout / stderr ◄───────────────────────┘  (then destroyed)
```

1. Browser sends the code to `POST /run`.
2. The API checks we're under the concurrency limit (else returns `429`).
3. The code is **piped via stdin** into a **single-use container** that runs it.
4. The container is destroyed after the run; output is returned.

> **Code delivery: stdin, not a file mount.** The container reads the script
> from standard input (`python -I -B -`). We do not write a file and bind-mount
> it. This avoids Docker-in-Docker path problems and removes a host-filesystem
> surface — consistent with our rule of never building a command string from
> user input and never giving the container a path back to the host.

---

## Threat model: every attack and how it's stopped

| # | Attack the user code might attempt        | What stops it                                              |
|---|-------------------------------------------|------------------------------------------------------------|
| 1 | Read secrets / `.env`                     | Secrets **do not exist** on the sandbox host or image      |
| 1 | Steal data over the network               | `--network none` — the container has no network at all     |
| 2 | Break out of Python into the OS           | Kernel-enforced container isolation, **not** in-process filtering |
| 3 | Crash the server (memory bomb)            | `--memory=128m`, swap disabled                             |
| 3 | Fork bomb (`while True: os.fork()`)       | `--pids-limit=64`                                          |
| 3 | Burn all CPU                              | `--cpus=0.5` + 5-second hard timeout                       |
| 3 | Infinite loop                             | `asyncio.wait_for` timeout + forced `docker kill`          |
| 3 | Modify the system / persist               | `--read-only` rootfs; only a small `noexec` tmpfs is writable |
| 3 | Affect other users                        | One fresh, isolated container per run; destroyed after     |
| 1 | Escalate privileges (setuid)              | `--cap-drop ALL`, `--security-opt no-new-privileges`, non-root |
| 1 | Pre-seed malicious imports via env        | `python -I` isolated mode ignores `PYTHONPATH`/env tricks  |
| 3 | Flood output to exhaust server RAM        | Output truncated to 64 KB                                  |

This table maps directly to the assignment's constraints **1, 2, 3**.

---

## Production scaling: RAM and container load (constraints 4, 5, 6)

These are the constraints most submissions ignore. Addressed directly:

**Constraint 5 — no VM per execution.** We use **containers, not VMs**. A
container shares the host kernel and starts in tens of milliseconds with a few
MB of overhead; a VM boots a whole OS. For per-request code execution, a VM per
run is wasteful — a container is the right unit of isolation.

**Constraint 6 — RAM usage and container load (in detail).**
**Per-container RAM:** Each sandbox is hard-capped at 128 MB (`--memory=128m`).
That's the worst case used for sizing; a typical Python run (print, arithmetic,
small loops) uses only ~15–30 MB, plus a few MB of container overhead. We size
the host against the cap, and estimate cost against the typical.

**Sizing the concurrency cap:** The binding limit is how many containers run at
once, set by:

    max_concurrent ≈ (usable_host_RAM × safety_margin) / per_container_RAM_cap

Worked example, 8 GB host:
- Reserve ~2 GB for OS + Docker daemon + the API process → ~6 GB usable
- Apply ~80% safety margin → ~4.8 GB
- 4.8 GB ÷ 128 MB ≈ 37 containers of theoretical headroom
- So we set MAX_CONCURRENT_EXECUTIONS comfortably below that (e.g. 16–32)

The semaphore guarantees we never exceed the cap regardless of traffic; excess
requests get `429` rather than pushing the host into OOM.

**Container load shifts with traffic:** RAM is the limit at low load. At high
load the bottleneck moves to (a) container startup cost — a fresh `docker run`
is ~100–400 ms before user code starts — and (b) CPU contention, since each
container is capped at `--cpus=0.5`, so an N-core host comfortably serves ~2N
CPU-bound containers. This is exactly why the production path is a **warm pool**
of pre-started containers: it removes per-request startup cost so throughput is
bounded by RAM/CPU, not by container creation latency.

**Constraint 4 — scalable and cost-efficient.** The service is stateless, so it
scales horizontally: put N API hosts behind a load balancer, each with its own
concurrency cap sized to its RAM. You pay only for the containers actually
running, and idle cost is near zero.

---

## Deliberate scoping decisions (what I chose NOT to build, and why)

A production-ready answer is as much about what you leave out as what you build.

- **Standard Docker, not gVisor/Firecracker — by default.** Plain Docker shares
  the host kernel, so a kernel-level exploit is the residual risk. For most
  audiences the controls above are sufficient and *practical*. For a **fully
  hostile public tier**, the next hardening step is a stronger isolation runtime:
  - **gVisor (`runsc`)** — a user-space "decoy kernel" that intercepts syscalls,
    so a container escape doesn't reach the host kernel. Used by Google Cloud Run.
    *Switching to it here is a one-line change* (`SANDBOX_RUNTIME = "runsc"`).
    Note: gVisor is Linux-only.
  - **Firecracker microVMs** — a real separate kernel per sandbox, fast boot,
    used by AWS Lambda. Strongest boundary; more ops cost.

  I left these out of the default build because they add operational cost not
  justified at this scope — but the architecture drops them in without touching
  application logic. *(Boot/overhead figures for these projects are from their
  published benchmarks and worth re-verifying before quoting in a design review.)*

- **No queue / warm pool in the sample.** At higher throughput I'd add a warm
  pool of pre-started containers (kills cold-start latency) fed by a queue
  (Redis/SQS) so spikes become latency, not failure. Out of scope for a sample;
  noted as the scaling path.

- **No live `pip install`.** Allowing network or arbitrary packages explodes the
  attack surface (exfiltration, typosquatting). If libraries are needed, bake a
  vetted, pinned set into the image instead.

---

## What I'd do next at real scale

1. **Warm container pool + `fork()`-per-execution** so startup is paid once and
   each run still gets a clean process (no state bleed between users).
2. **Queue-based submit/execute** (return a job ID, push results via WebSocket)
   so load spikes turn into latency instead of OOM.
3. **Per-user rate limits and quotas**, so one user can't consume the whole pool.
4. **gVisor or Firecracker** if the audience is fully hostile and public.
5. **Observability**: alert on spikes in timeouts, OOM kills, and seccomp denials —
   these are the early-warning signal that someone is probing the boundary.

---

## Running it

```bash
# 1. Build the locked-down sandbox image
docker build -t py-sandbox:3.12 ./sandbox

# 2. Start the API
docker compose up --build

# 3. Try it
curl -X POST localhost:8000/run \
  -H 'Content-Type: application/json' \
  -d '{"code": "print(2 + 2)"}'
# -> {"stdout":"4\n","stderr":"","exit_code":0,"timed_out":false}
```

## Testing

See **`TESTING.md`** for the full plan. Quick version:

```bash
python app/test_logic.py           # Layer 1: logic checks (no Docker)
bash app/test_security.sh          # Layer 2: security attacks (Docker required)
python app/test_concurrency.py     # Layer 3: load/concurrency (Docker required)
```

---

## File guide

| File                      | What it is                                              |
|---------------------------|---------------------------------------------------------|
| `sandbox/Dockerfile`      | The minimal, non-root, secret-free box code runs in     |
| `app/sandbox_runner.py`   | Security-critical: launches & hard-limits the container |
| `app/main.py`             | API + the concurrency cap that bounds RAM/load          |
| `app/Dockerfile`          | Image for the API service itself                        |
| `app/test_logic.py`       | Layer 1 tests (no Docker)                               |
| `app/test_security.sh`    | Layer 2 attack tests (Docker required)                  |
| `app/test_concurrency.py` | Layer 3 concurrency & back-pressure tests               |
| `docker-compose.yml`      | Wires it together for local run                         |
| `TESTING.md`              | Full testing plan + environment caveats                 |

---

## Mapping to the assignment's 7 constraints

1. **Code can be malicious** → assumed hostile; kernel-enforced container, not code filtering.
2. **May access secrets like `.env`** → no secrets on host/image + no network.
3. **Must not compromise server/others** → caps, read-only, non-root, dropped caps, one container per run.
4. **Scalable & cost-efficient** → stateless, horizontally scalable, pay-per-use, idle cost ≈ 0.
5. **Avoid a VM per execution** → containers (shared kernel), not VMs.
6. **Docker RAM & container load** → per-container RAM cap + global concurrency cap with `429` back-pressure.
7. **Python-only** → runtime pinned to `python -I -B`; no other interpreter available.
