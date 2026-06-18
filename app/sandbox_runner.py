"""
Core sandbox runner.

This is the security-critical module. It takes a string of untrusted Python
code and runs it inside a single-use, locked-down Docker container, then
returns whatever the code printed.

Design rule that drives everything here:
    The security boundary is the KERNEL (via the container), never Python.
    We do not try to "filter" or "clean" the code. We assume it is hostile
    and we put a wall around it that the operating system enforces.

Code is delivered to the container via STDIN (not a bind-mounted file). This
sidesteps Docker-in-Docker path problems and removes a host-filesystem surface.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

# --- Hard limits. Named constants, never magic numbers inline. -------------
EXECUTION_TIMEOUT_SECONDS: float = 5.0      # max wall-clock time for user code
KILL_GRACE_SECONDS: float = 5.0             # how long we wait for a forced kill
MEMORY_LIMIT: str = "128m"                  # RAM cap per execution
MEMORY_SWAP_LIMIT: str = "128m"             # == memory  => swap disabled (no swap-DoS)
CPU_LIMIT: str = "0.5"                      # half a CPU core
PIDS_LIMIT: str = "64"                      # max processes => fork-bomb guard
MAX_OUTPUT_BYTES: int = 64 * 1024           # truncate runaway output (64 KB)
TMPFS_SIZE: str = "16m"                     # size of the one writable scratch dir

SANDBOX_IMAGE: str = "py-sandbox:3.12"
SANDBOX_USER: str = "1000:1000"             # non-root, matches the Dockerfile

# Optional stronger isolation runtime (gVisor). If empty, default Docker is used.
# Set to "runsc" in production on a fully hostile/public tier. See README.
# NOTE: gVisor is Linux-only; it cannot run on Docker Desktop for Windows/Mac.
SANDBOX_RUNTIME: str = ""


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    """What we return to the API layer. Immutable on purpose."""
    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool


class SandboxInfrastructureError(Exception):
    """
    Raised only when OUR infrastructure fails (e.g. Docker is wedged).
    A user's code crashing is NOT this error - that's a normal result
    captured in stderr.
    """


def _build_docker_command(container_name: str) -> list[str]:
    """
    Assemble the `docker run` command with every lockdown flag.
    Kept as its own function so each security flag is visible and testable.
    """
    cmd: list[str] = ["docker", "run", "--interactive", "--rm", "--name", container_name]

    # Stronger isolation runtime, only if configured.
    if SANDBOX_RUNTIME:
        cmd.append(f"--runtime={SANDBOX_RUNTIME}")

    cmd += [
        # --- Isolation: cut off the outside world ---
        "--network", "none",                 # no internet => can't exfiltrate data
        "--read-only",                        # root filesystem is immutable
        f"--tmpfs=/sandbox:rw,size={TMPFS_SIZE},noexec,nosuid,nodev",  # one scratch dir

        # --- Privileges: give the code as little power as possible ---
        "--user", SANDBOX_USER,               # run as non-root
        "--cap-drop", "ALL",                  # drop every Linux capability
        "--security-opt", "no-new-privileges",  # can't escalate via setuid binaries

        # --- Resource caps: stop one run from eating the whole machine ---
        f"--memory={MEMORY_LIMIT}",
        f"--memory-swap={MEMORY_SWAP_LIMIT}",
        f"--cpus={CPU_LIMIT}",
        f"--pids-limit={PIDS_LIMIT}",

        # --- Setup the environment ---
        "--workdir", "/sandbox",

        SANDBOX_IMAGE,

        # -I = isolated mode: ignore PYTHONPATH and env tricks an attacker might set.
        # -B = don't write .pyc files (rootfs is read-only anyway).
        # "-" = read the script from stdin (no file, no bind mount).
        "python", "-I", "-B", "-",
    ]
    return cmd


async def run_in_sandbox(code: str) -> ExecutionResult:
    """
    Execute untrusted Python safely and return its output.

    Code is piped to the container via stdin, so there is no host file to
    create, mount, or clean up. The only thing we must guarantee is that a
    runaway container is killed (see the timeout branch).
    """
    container_name = f"sbx-{uuid.uuid4().hex}"
    cmd = _build_docker_command(container_name)

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    timed_out = False
    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(input=code.encode("utf-8")),
            timeout=EXECUTION_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        # Killing our local docker client is NOT enough - the container keeps
        # running and holds a slot. We must kill the container itself.
        timed_out = True
        await _force_kill_container(container_name)
        stdout_b, stderr_b = b"", b"Execution timed out."

    return ExecutionResult(
        stdout=_truncate(stdout_b),
        stderr=_truncate(stderr_b),
        exit_code=proc.returncode,
        timed_out=timed_out,
    )


def _truncate(raw: bytes) -> str:
    """Cap output size and decode safely (user output may be invalid UTF-8)."""
    return raw[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")


async def _force_kill_container(name: str) -> None:
    """Force-stop a container that overran its timeout."""
    proc = await asyncio.create_subprocess_exec(
        "docker", "kill", name,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.wait(), timeout=KILL_GRACE_SECONDS)
    except asyncio.TimeoutError as exc:
        # If even `docker kill` hangs, the daemon may be sick. Surface it loudly
        # rather than pretending everything is fine.
        raise SandboxInfrastructureError(
            f"Failed to kill container {name}; Docker may be unhealthy."
        ) from exc
