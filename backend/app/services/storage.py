import asyncio
import os
import shutil
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from abc import ABC, abstractmethod
from pathlib import Path

import aiofiles

from app.config import settings

class StorageAdapter(ABC):
    """Workspace file operations for local disk or the mounted Azure Files share."""

    @abstractmethod
    async def write_file(self, relative_path: str, content: bytes) -> str:
        """Write file and return the full path."""
        pass

    async def write_stream(self, relative_path: str, source: BinaryIO) -> None:
        """Copy a seekable source to storage without buffering the whole file."""
        destination = self.get_full_path(relative_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, prefix=".upload-", delete=False) as staged:
            partial = Path(staged.name)
        copy = asyncio.create_task(asyncio.to_thread(_copy_to_blob, source, partial, destination))
        try:
            await asyncio.shield(copy)
        except asyncio.CancelledError:
            await asyncio.gather(copy, return_exceptions=True)
            raise
        finally:
            partial.unlink(missing_ok=True)

    @abstractmethod
    async def read_file(self, relative_path: str) -> bytes:
        """Read file content."""
        pass

    @abstractmethod
    async def copy_file(self, source: str, dest: str) -> None:
        """Copy file from source to dest (both relative paths)."""
        pass

    @abstractmethod
    async def delete_file(self, relative_path: str) -> None:
        """Delete a file."""
        pass

    @abstractmethod
    async def ensure_dir(self, relative_path: str) -> None:
        """Ensure directory exists."""
        pass

    @abstractmethod
    async def exists(self, relative_path: str) -> bool:
        """Check if path exists."""
        pass

    @abstractmethod
    async def delete_recursive(self, relative_path: str) -> None:
        """Delete a directory and all its contents recursively."""
        pass

    @abstractmethod
    def get_full_path(self, relative_path: str) -> Path:
        """Get full filesystem path from relative path."""
        pass

    @abstractmethod
    async def file_checksum(self, relative_path: str) -> str:
        """SHA-256 hex digest of file contents."""
        pass

class LocalFilesystemAdapter(StorageAdapter):
    """Local filesystem implementation of StorageAdapter."""
    
    def __init__(self, root_path: Path):
        self.root_path = Path(root_path)
        self.root_path.mkdir(parents=True, exist_ok=True)
    
    def get_full_path(self, relative_path: str) -> Path:
        """Get full filesystem path from relative path."""
        # Prevent directory traversal attacks
        full_path = (self.root_path / relative_path).resolve()
        if not str(full_path).startswith(str(self.root_path.resolve())):
            raise ValueError(f"Invalid path: {relative_path}")
        return full_path
    
    async def write_file(self, relative_path: str, content: bytes) -> str:
        full_path = self.get_full_path(relative_path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        async with aiofiles.open(full_path, 'wb') as f:
            await f.write(content)
        return str(full_path)
    
    async def read_file(self, relative_path: str) -> bytes:
        full_path = self.get_full_path(relative_path)
        async with aiofiles.open(full_path, 'rb') as f:
            return await f.read()
    
    async def copy_file(self, source: str, dest: str) -> None:
        with self.get_full_path(source).open("rb") as original:
            await self.write_stream(dest, original)

    async def delete_file(self, relative_path: str) -> None:
        full_path = self.get_full_path(relative_path)
        if full_path.exists():
            os.remove(full_path)
    
    async def ensure_dir(self, relative_path: str) -> None:
        full_path = self.get_full_path(relative_path)
        full_path.mkdir(parents=True, exist_ok=True)
    
    async def exists(self, relative_path: str) -> bool:
        full_path = self.get_full_path(relative_path)
        return full_path.exists()
    
    async def delete_recursive(self, relative_path: str) -> None:
        import shutil
        full_path = self.get_full_path(relative_path)
        if full_path.exists():
            shutil.rmtree(full_path, ignore_errors=True)

    def read_file_sync(self, relative_path: str) -> bytes:
        full_path = self.get_full_path(relative_path)
        return full_path.read_bytes()

    def write_file_sync(self, relative_path: str, content: bytes) -> str:
        full_path = self.get_full_path(relative_path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_bytes(content)
        return str(full_path)

    def ensure_dir_sync(self, relative_path: str) -> None:
        full_path = self.get_full_path(relative_path)
        full_path.mkdir(parents=True, exist_ok=True)

    async def file_checksum(self, relative_path: str) -> str:
        import hashlib
        content = await self.read_file(relative_path)
        return hashlib.sha256(content).hexdigest()

    def file_checksum_sync(self, relative_path: str) -> str:
        import hashlib
        content = self.read_file_sync(relative_path)
        return hashlib.sha256(content).hexdigest()


def _copy_to_blob(source: BinaryIO, partial: Path, destination: Path) -> None:
    source.seek(0)
    with partial.open("wb") as target:
        shutil.copyfileobj(source, target, length=1024 * 1024)
    os.replace(partial, destination)


storage: StorageAdapter = LocalFilesystemAdapter(settings.DATA_ROOT)
