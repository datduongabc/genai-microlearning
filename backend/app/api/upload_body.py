import uuid
from collections.abc import Callable
from pathlib import Path

import anyio
from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app.storage import staging_dir


async def save_upload_body(
    request: Request, suffix: str, size_limit: int, size_error: str, save: Callable[[Path], None],
) -> int:
    # A video can be 1 GB, so stage it without buffering the whole body or holding a row lock.
    path = staging_dir() / f"pending-{uuid.uuid4()}{suffix}"
    try:
        size = 0
        async with await anyio.open_file(path, "wb") as file:
            async for block in request.stream():
                size += len(block)
                if size > size_limit:
                    raise HTTPException(status_code=413, detail=size_error)
                await file.write(block)
        if size == 0:
            raise HTTPException(status_code=422, detail="Tệp rỗng.")
        await run_in_threadpool(save, path)
        return size
    finally:
        path.unlink(missing_ok=True)
