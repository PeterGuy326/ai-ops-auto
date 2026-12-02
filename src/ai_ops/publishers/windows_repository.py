"""NTFS repository operations. Pin ancestors and validate each opened file handle."""

from contextlib import ExitStack, contextmanager
import ctypes
import hashlib
import io
import msvcrt
import os
from pathlib import Path
import secrets
import shutil
import stat

import ntsecuritycon as rights
import pywintypes
import win32api
import win32con as flags
import win32file

from .github_pages import _RepositoryFiles, _RepositoryLeaf


@contextmanager
def _native_errors():
    try:
        yield
    except pywintypes.error as exc:
        raise ctypes.WinError(exc.winerror) from None


def _pin(stack, path):
    with _native_errors():
        handle = win32file.CreateFile(
            str(path),
            rights.FILE_READ_ATTRIBUTES,
            flags.FILE_SHARE_READ,
            None,
            flags.OPEN_EXISTING,
            win32file.FILE_FLAG_BACKUP_SEMANTICS | win32file.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )
        stack.callback(handle.Close)
        attrs = win32file.GetFileInformationByHandle(handle)[0]
        if attrs & flags.FILE_ATTRIBUTE_REPARSE_POINT or not attrs & flags.FILE_ATTRIBUTE_DIRECTORY:
            raise OSError("仓库路径包含非普通目录")


class WindowsRepositoryFiles(_RepositoryFiles):
    def __init__(self, repo):
        self.root = repo.absolute()
        if not self.root.drive or self.root.drive.startswith("\\\\") or ".." in self.root.parts:
            raise OSError("仓库需要本地普通目录")
        if (
            win32file.GetDriveType(self.root.anchor) != win32file.DRIVE_FIXED
            or win32api.GetVolumeInformation(self.root.anchor)[4].upper() != "NTFS"
        ):
            raise OSError("仓库需要本地 NTFS 固定卷")
        with ExitStack() as stack:
            for directory in (*reversed(self.root.parents), self.root):
                _pin(stack, directory)
            self._stack = stack.pop_all()

    def close(self):
        self._stack.close()

    @contextmanager
    def _path(self, relative, *, create=False):
        parts, _ = self._validated_parts(relative)
        if Path(relative).anchor or any(
            ":" in p or Path(p).is_reserved() or p.endswith((" ", ".")) for p in parts
        ):
            raise ValueError("仓库内文件路径不安全")
        with ExitStack() as stack:
            parent = self.root
            for component in parts[:-1]:
                parent = parent / component
                if create:
                    parent.mkdir(exist_ok=True)
                _pin(stack, parent)
            yield parent / parts[-1]

    @contextmanager
    def _stream(self, path, *, create=False, delete=False):
        access = flags.GENERIC_READ
        if create:
            access |= flags.GENERIC_WRITE | flags.DELETE
        if delete:
            access |= flags.DELETE
        with _native_errors():
            handle = win32file.CreateFile(
                str(path),
                access,
                flags.FILE_SHARE_READ,
                None,
                flags.CREATE_NEW if create else flags.OPEN_EXISTING,
                win32file.FILE_FLAG_OPEN_REPARSE_POINT,
                None,
            )
            try:
                attrs = win32file.GetFileInformationByHandle(handle)[0]
                if (
                    attrs & (flags.FILE_ATTRIBUTE_REPARSE_POINT | flags.FILE_ATTRIBUTE_DIRECTORY)
                    or win32file.GetFileType(handle) != win32file.FILE_TYPE_DISK
                ):
                    raise OSError("仓库内目标不是普通文件")
                mode = os.O_RDWR if create else os.O_RDONLY
                fd = msvcrt.open_osfhandle(handle.Detach(), mode | os.O_BINARY)
                with os.fdopen(fd, "r+b" if create else "rb") as stream:
                    yield stream
            finally:
                handle.Close()

    def lstat(self, relative):
        try:
            with self._path(relative) as path:
                return path.lstat()
        except FileNotFoundError:
            return None

    def read_regular(self, relative):
        with self._path(relative) as path, self._stream(path) as source:
            return source.read(), os.fstat(source.fileno())

    @staticmethod
    def _leaf(relative, path, source):
        source.seek(0)
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        parent, item = path.parent.stat(), os.fstat(source.fileno())
        return _RepositoryLeaf(
            relative, parent.st_dev, parent.st_ino, item.st_dev, item.st_ino, digest, item.st_size
        )

    def fingerprint(self, relative, *, approved=None):
        with self._path(relative) as path, self._stream(path) as source:
            leaf = self._leaf(relative, path, source)
            if approved is not None and approved != leaf:
                raise OSError("仓库内文件或目录已被替换")
            mode = stat.S_IMODE(os.fstat(source.fileno()).st_mode)
            return leaf.digest, leaf.size, mode, leaf

    def _create(self, relative, source, digest, size):
        with self._path(relative, create=True) as path, self._stream(path, create=True) as target:
            try:
                shutil.copyfileobj(source, target)
                target.flush()
                leaf = self._leaf(relative, path, target)
                if (leaf.digest, leaf.size) != (digest, size):
                    raise OSError("仓库内文件写入校验失败")
                return leaf
            except BaseException:
                win32file.SetFileInformationByHandle(
                    msvcrt.get_osfhandle(target.fileno()), win32file.FileDispositionInfo, True
                )
                raise

    def create_bytes(self, relative, content):
        return self._create(
            relative, io.BytesIO(content), hashlib.sha256(content).hexdigest(), len(content)
        )

    def copy_from_fd(self, relative, source_fd, *, digest, size):
        with os.fdopen(source_fd, "rb", closefd=False) as source:
            return self._create(relative, source, digest, size)

    def unlink_approved(self, approved):
        with self._path(approved.relative) as path, self._stream(path, delete=True) as source:
            if self._leaf(approved.relative, path, source) != approved:
                raise OSError("仓库内文件在回滚前发生变化")
            win32file.SetFileInformationByHandle(
                msvcrt.get_osfhandle(source.fileno()), win32file.FileDispositionInfo, True
            )

    def atomic_restore(self, approved, content, mode):
        with self._path(approved.relative) as path:
            temporary = path.with_name(".ai-ops-rollback-" + secrets.token_hex(16))
            with self._stream(temporary, create=True) as target:
                handle = msvcrt.get_osfhandle(target.fileno())
                try:
                    target.write(content)
                    target.flush()
                    os.fsync(target.fileno())
                    os.chmod(temporary, mode)
                    with self._stream(path) as current:
                        if self._leaf(approved.relative, path, current) != approved:
                            raise OSError("仓库内文件在恢复前发生变化")
                    win32file.SetFileInformationByHandle(
                        handle,
                        win32file.FileRenameInfo,
                        {
                            "ReplaceIfExists": True,
                            "RootDirectory": None,
                            "FileName": str(path),
                        },
                    )
                except BaseException:
                    win32file.SetFileInformationByHandle(
                        handle, win32file.FileDispositionInfo, True
                    )
                    raise
