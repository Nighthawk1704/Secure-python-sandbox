"""
API layer.

Exposes POST /run. A browser sends the user's code here; we run it in the
sandbox and return the output.

The important production detail in this file is the CONCURRENCY CAP. Each
sandbox container uses real RAM (128 MB here). Without a cap, a traffic spike
of N requests spawns N containers and the host runs out of memory. The
semaphore bounds how many containers can exist at once, turning a potential
crash into a graceful "try again in a moment".
"""

from __future__ import annotations

import asyncio

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from sandbox_runner import ExecutionResult, run_in_sandbox

# --- Limits. Tune MAX_CONCURRENT to: host_RAM / per_container_RAM, with margin.
MAX_CODE_BYTES: int = 64 * 1024             # reject oversized payloads early
MAX_CONCURRENT_EXECUTIONS: int = 16         # max containers alive at once

app = FastAPI(title="Python Sandbox")

# The semaphore IS the load/RAM control for the whole service.
_slots = asyncio.Semaphore(MAX_CONCURRENT_EXECUTIONS)


class RunRequest(BaseModel):
    # Pydantic validates and bounds the input before it ever reaches our logic.
    code: str = Field(..., max_length=MAX_CODE_BYTES, description="Python source to run")


class RunResponse(BaseModel):
    stdout: str
    stderr: str
    exit_code: int | None
    timed_out: bool


@app.post("/run", response_model=RunResponse)
async def run_code(req: RunRequest) -> RunResponse:
    # If we're already at capacity, fail FAST with 429 instead of queueing
    # unbounded work into memory (which would eventually OOM the host).
    if _slots.locked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Server busy. Please retry in a moment.",
        )

    async with _slots:
        result: ExecutionResult = await run_in_sandbox(req.code)

    return RunResponse(
        stdout=result.stdout,
        stderr=result.stderr,
        exit_code=result.exit_code,
        timed_out=result.timed_out,
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
