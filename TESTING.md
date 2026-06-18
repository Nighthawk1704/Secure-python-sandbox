# Testing

Testing this system has two distinct halves, because "does the code work"
and "does the security actually hold" are different questions with different
requirements.

## Layer 1 — Logic tests (no Docker needed)

Verifies the `docker run` command is assembled with every security flag, that
code is read from stdin (not passed as an argument), and that output handling
is safe. This is the guard against an edit silently dropping a security flag.

```bash
cd app
python test_logic.py
```

Expected: all checks print `PASS`.

## Layer 2 — Security tests (Docker required)

The tests that actually matter. Each one attempts an attack and we confirm it
**fails**. Build the sandbox image and start the API first:

```bash
docker build -t py-sandbox:3.12 ./sandbox
docker compose up --build         # separate terminal
bash app/test_security.sh         # run from Git Bash or WSL2 on Windows
```

What each test proves:

| Test                  | Passes when…                                              |
|-----------------------|-----------------------------------------------------------|
| Sanity (`2+2`)        | normal code runs and returns output                       |
| Network               | outbound connection **fails** (`--network none`)          |
| Secrets / env         | no `.env`, no host credentials visible in the container   |
| Read-only FS          | writing outside the tmpfs **fails**                       |
| Memory limit          | a 500 MB allocation is **killed** (`--memory 128m`)       |
| Timeout               | an infinite loop is stopped (~5s, `timed_out: true`)      |
| No lingering container| `docker ps -a` shows no `sbx-*` after a timeout           |
| Fork bomb             | host stays responsive (`--pids-limit 64`)                 |

## Layer 3 — Concurrency / back-pressure

Proves the service sheds load instead of crashing under a spike:

```bash
cd app
python test_concurrency.py
```

Expected: a mix of `200` and `429`. Seeing `429`s means back-pressure works.

## Environment caveat (read before claiming results)

These tests were validated on **Docker Desktop for Windows**, which runs a
Linux VM under the hood. The following are **documented but NOT verified in
this environment**, and would be validated on a native Linux host in CI:

- **gVisor (`runsc`) runtime** — Linux-only; cannot run on Docker Desktop.
- **Fork-bomb containment** — the `--pids-limit` behaves most predictably on a
  native Linux host; Docker Desktop's VM layer can mask or alter the behavior.

This is stated deliberately. The honest claim is "verified network isolation,
read-only FS, memory limit, timeout+kill, and back-pressure on Docker Desktop;
gVisor and native-Linux PID behavior pending Linux CI" — not "fully tested."
