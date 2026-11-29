"""Bounded temporary file uploads on the application's single replica."""

import asyncio
import logging
import shutil
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from tempfile import TemporaryFile, gettempdir
from typing import BinaryIO
from uuid import uuid4

from fastapi import HTTPException

CHUNK_BYTES = 8 * 1024 * 1024
_IDLE_SECONDS = 1800
_RESULT_SECONDS = 600
_MAX_SESSIONS = 64
logger = logging.getLogger(__name__)


@dataclass
class Upload:
    id: str
    entity_id: str
    destination: str
    zip_archive: bool
    mime_type: str | None
    size: int
    file: BinaryIO
    offset: int = 0
    status: str = "receiving"
    result: dict | None = None
    error: str | None = None
    timeout: asyncio.TimerHandle | None = None
    task: asyncio.Task | None = None

    def view(self) -> dict:
        return {
            "id": self.id, "chunk_size": CHUNK_BYTES, "offset": self.offset,
            "status": self.status, "result": self.result, "error": self.error,
        }


_uploads: dict[str, Upload] = {}


def _forget(upload: Upload) -> None:
    _uploads.pop(upload.id, None)
    if upload.timeout is not None:
        upload.timeout.cancel()
    upload.file.close()


def _expire_after(upload: Upload, seconds: int) -> None:
    if upload.timeout is not None:
        upload.timeout.cancel()
    upload.timeout = asyncio.get_running_loop().call_later(seconds, _forget, upload)


def create_upload(
    entity_id: str, destination: str, zip_archive: bool, mime_type: str | None, size: int,
) -> Upload:
    unwritten = sum(upload.size - upload.offset for upload in _uploads.values())
    if len(_uploads) >= _MAX_SESSIONS or unwritten + size + CHUNK_BYTES > shutil.disk_usage(gettempdir()).free:
        raise HTTPException(503, "Workspace upload capacity is busy. Try again shortly.")
    try:
        file = TemporaryFile(mode="w+b")
    except OSError as exc:
        raise HTTPException(503, "Workspace upload storage is unavailable") from exc
    upload = Upload(uuid4().hex, entity_id, destination, zip_archive, mime_type, size, file)
    _uploads[upload.id] = upload
    _expire_after(upload, _IDLE_SECONDS)
    return upload


def get_upload(entity_id: str, upload_id: str) -> Upload:
    upload = _uploads.get(upload_id)
    if upload is None or upload.entity_id != entity_id:
        raise HTTPException(404, "Workspace upload expired or was not found")
    return upload


def append_chunk(upload: Upload, offset: int, chunk: bytes | bytearray) -> None:
    # The short writes have no await, so concurrent PUTs cannot interleave.
    if upload.status != "receiving":
        raise HTTPException(409, "Workspace upload has already been finalized")
    if not chunk or offset + len(chunk) > upload.size:
        raise HTTPException(400, "Chunk exceeds the declared file size or is empty")
    if offset > upload.offset:
        raise HTTPException(409, "Chunk does not start at the expected offset")
    upload.file.seek(offset)
    if offset < upload.offset:
        if offset + len(chunk) > upload.offset or upload.file.read(len(chunk)) != chunk:
            raise HTTPException(409, "Chunk conflicts with data already uploaded")
    else:
        try:
            upload.file.write(chunk)
            upload.file.flush()
        except OSError as exc:
            _forget(upload)
            raise HTTPException(503, "Could not store workspace upload data") from exc
        upload.offset += len(chunk)
    _expire_after(upload, _IDLE_SECONDS)


def finish_upload(upload: Upload, publish: Callable[[Upload], Awaitable[dict]]) -> None:
    if upload.status != "receiving":
        return
    if upload.offset != upload.size:
        raise HTTPException(409, "Workspace upload is incomplete")
    if upload.timeout is not None:
        upload.timeout.cancel()
    upload.status = "processing"
    upload.task = asyncio.create_task(_publish(upload, publish))


async def _publish(upload: Upload, publish: Callable[[Upload], Awaitable[dict]]) -> None:
    try:
        upload.file.seek(0)
        upload.result = await publish(upload)
        upload.status = "succeeded"
    except HTTPException as exc:
        upload.error = str(exc.detail)
        upload.status = "failed"
    except asyncio.CancelledError:
        upload.error = "Workspace upload was interrupted"
        upload.status = "failed"
        raise
    except Exception:
        logger.exception("Workspace upload failed")
        upload.error = "Could not finalize workspace upload"
        upload.status = "failed"
    finally:
        upload.file.close()
        _expire_after(upload, _RESULT_SECONDS)


def cancel_upload(upload: Upload) -> None:
    if upload.status == "processing":
        raise HTTPException(409, "Workspace upload is already being saved")
    _forget(upload)


@asynccontextmanager
async def upload_lifespan(_app):
    try:
        yield
    finally:
        tasks = [upload.task for upload in _uploads.values() if upload.task and not upload.task.done()]
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=10)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for upload in list(_uploads.values()):
            _forget(upload)
