"""NTFS storage for files supplied as streams by the authenticated workbench.

Directory handles deny reparse/rename during each operation. File ACLs are
protected at creation. Publisher execution uses separate copies held open with
read sharing alone for the duration of the external call.
"""

from contextlib import ExitStack, closing, contextmanager
import hashlib
import msvcrt
import os
from pathlib import Path
import secrets

import ntsecuritycon as rights
import pywintypes
import win32api
import win32con as flags
import win32file
import win32security as security

from .assets import (
    AssetIntegrityError,
    AssetSourceRejectedError,
    AssetTooLargeError,
    AssetVaultConfigurationError,
    AssetVaultStorageError,
    OpenedVaultedAsset,
    VaultedAsset,
    _COPY_CHUNK_BYTES,
    _digest_path,
    _SAFE_STORAGE_SUFFIX_RE,
    _validated_max_bytes,
    _validated_record,
    _source_relative_path,
)


def _sid():
    with closing(
        security.OpenProcessToken(win32api.GetCurrentProcess(), flags.TOKEN_QUERY)
    ) as token:
        return security.GetTokenInformation(token, security.TokenUser)[0]


def _attributes(owner, directory):
    sid = security.ConvertSidToStringSid(owner)
    sddl = f"O:{sid}D:P(A;OICI;FA;;;{sid})" if directory else f"O:{sid}D:P(A;;FR;;;{sid})"
    sa = pywintypes.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1)
    return sa


def _private(handle, owner, directory):
    sd = security.GetSecurityInfo(
        handle,
        security.SE_FILE_OBJECT,
        security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
    )
    acl = sd.GetSecurityDescriptorDacl()
    if (
        sd.GetSecurityDescriptorOwner() != owner
        or not sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
        or acl is None
        or acl.GetAceCount() != 1
    ):
        raise AssetVaultConfigurationError("Windows 素材库需要运行服务账户专用的 NTFS 目录")
    (kind, _), mask, trustee = acl.GetAce(0)
    if (
        kind != security.ACCESS_ALLOWED_ACE_TYPE
        or trustee != owner
        or mask != (rights.FILE_ALL_ACCESS if directory else rights.FILE_GENERIC_READ)
    ):
        raise AssetVaultConfigurationError("Windows 素材库权限与运行服务账户不匹配")


def _folder(stack, path, *, owner=None, create=False):
    def open_directory():
        access = rights.FILE_READ_ATTRIBUTES | (flags.READ_CONTROL if owner is not None else 0)
        return win32file.CreateFile(
            str(path),
            access,
            flags.FILE_SHARE_READ,
            None,
            flags.OPEN_EXISTING,
            win32file.FILE_FLAG_BACKUP_SEMANTICS | win32file.FILE_FLAG_OPEN_REPARSE_POINT,
            None,
        )

    try:
        handle = open_directory()
    except pywintypes.error as exc:
        if not create or exc.winerror not in (2, 3):  # ERROR_FILE/PATH_NOT_FOUND
            raise
        try:
            attributes = _attributes(owner, True) if owner is not None else None
            win32file.CreateDirectory(str(path), attributes)
        except pywintypes.error as mkdir_error:
            if mkdir_error.winerror != 183:  # ERROR_ALREADY_EXISTS
                raise
        handle = open_directory()
    stack.callback(handle.Close)
    attrs = win32file.GetFileInformationByHandle(handle)[0]
    if not attrs & flags.FILE_ATTRIBUTE_DIRECTORY or attrs & flags.FILE_ATTRIBUTE_REPARSE_POINT:
        raise AssetVaultConfigurationError("Windows 素材目录需为本地普通 NTFS 目录")
    if Path(win32file.GetFinalPathNameByHandle(handle, 0).removeprefix("\\\\?\\")) != path:
        raise AssetVaultConfigurationError("Windows 素材目录的实际路径不一致")
    if owner is not None:
        _private(handle, owner, True)


def _lock_root(stack, value, create):
    raw = Path(value).expanduser()
    if ".." in raw.parts:
        raise AssetVaultConfigurationError("Windows 素材库路径无效")
    root = raw.absolute()
    if (
        len(root.drive) != 2
        or not root.drive[0].isalpha()
        or root.drive[1] != ":"
        or not root.name
        or win32file.GetDriveType(root.anchor) != win32file.DRIVE_FIXED
        or win32api.GetVolumeInformation(root.anchor)[4].upper() != "NTFS"
    ):
        raise AssetVaultConfigurationError("Windows 素材库需要本地 NTFS 固定卷")
    owner = _sid()
    for path in reversed(root.parents):
        _folder(stack, path, create=create and path != Path(root.anchor))
    _folder(stack, root, owner=owner, create=create)
    return root, owner


def _file_reader(path, owner=None):
    h = win32file.CreateFile(
        str(path),
        flags.GENERIC_READ,
        flags.FILE_SHARE_READ,
        None,
        flags.OPEN_EXISTING,
        win32file.FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    try:
        info = win32file.GetFileInformationByHandle(h)
        if (
            win32file.GetFileType(h) != win32file.FILE_TYPE_DISK
            or info[0] & (flags.FILE_ATTRIBUTE_REPARSE_POINT | flags.FILE_ATTRIBUTE_DIRECTORY)
            or Path(win32file.GetFinalPathNameByHandle(h, 0).removeprefix("\\\\?\\")) != path
        ):
            raise AssetIntegrityError("素材文件身份无效")
        if owner is not None:
            _private(h, owner, False)
        fd = msvcrt.open_osfhandle(h.Detach(), os.O_RDONLY | os.O_BINARY)
        return os.fdopen(fd, "rb")
    finally:
        h.Close()


@contextmanager
def import_reader(source, import_root, limit):
    """Pin the entire local source path and deny writes while copying its bytes."""
    with ExitStack() as stack:
        root = Path(import_root).expanduser().absolute()
        if not root.drive or root.drive.startswith("\\\\") or ".." in root.parts:
            raise AssetVaultConfigurationError("asset import root is unavailable")
        try:
            for parent in (*reversed(root.parents), root):
                _folder(stack, parent)
        except (OSError, pywintypes.error, ValueError):
            raise AssetVaultConfigurationError("asset import root is unavailable") from None
        _, relative = _source_relative_path(source, root)
        try:
            path = root / relative
            for part in relative.parts:
                if ":" in part or Path(part).is_reserved() or part.endswith((" ", ".")):
                    raise ValueError
            for parent in reversed(relative.parents):
                if parent.parts:
                    _folder(stack, root / parent)
            reader = stack.enter_context(_file_reader(path))
            size = os.fstat(reader.fileno()).st_size
        except (AssetIntegrityError, AssetVaultConfigurationError, OSError, pywintypes.error, ValueError):
            raise AssetSourceRejectedError("asset source must be a non-symlink regular file") from None
        if size > limit:
            raise AssetTooLargeError("asset exceeds the configured size limit")
        yield reader, size, relative


def _check(reader, sha256, size, limit):
    digest = hashlib.sha256()
    total = 0
    while chunk := reader.read(_COPY_CHUNK_BYTES):
        total += len(chunk)
        if total > limit:
            raise AssetTooLargeError("素材超过大小限制")
        digest.update(chunk)
    if total != size or digest.hexdigest() != sha256:
        raise AssetIntegrityError("Windows 素材摘要与已记录内容不一致")
    reader.seek(0)


def _open_record(asset, root, max_bytes):
    limit = _validated_max_bytes(max_bytes)
    sha, size, path = _validated_record(asset, max_bytes=limit)
    suffix = path.name.removeprefix(sha)
    try:
        with ExitStack() as stack:
            root, owner = _lock_root(stack, root, False)
            if path != _digest_path(root, sha, suffix) or (
                suffix and not _SAFE_STORAGE_SUFFIX_RE.fullmatch(suffix)
            ):
                raise AssetIntegrityError("素材记录没有有效的内容地址")
            for parent in (root / "sha256", root / "sha256" / sha[:2], path.parent):
                _folder(stack, parent, owner=owner)
            return OpenedVaultedAsset(sha, size, path, _file_reader(path, owner))
    except (OSError, pywintypes.error, ValueError):
        raise AssetIntegrityError("无法读取已校验的 Windows 素材") from None


def open_verified(asset, root, max_bytes):
    opened = _open_record(asset, root, max_bytes)
    try:
        _check(opened.handle, opened.sha256, opened.size_bytes, max_bytes)
        return opened
    except BaseException as exc:
        opened.close()
        if isinstance(exc, (OSError, ValueError)):
            raise AssetIntegrityError("无法读取已校验的 Windows 素材") from None
        raise


def _write_file(src, path, suffix, owner, root, stack, limit, *, content_addressed):
    # Create the object with owner-only permissions and obtain the write/delete handle
    # before freezing its ACL. Commit the same handle, without replacing an existing file.
    h = win32file.CreateFile(
        str(path),
        flags.GENERIC_WRITE | flags.DELETE | flags.WRITE_DAC,
        0,
        _attributes(owner, True),
        flags.CREATE_NEW,
        flags.FILE_ATTRIBUTE_NORMAL,
        None,
    )
    try:
        sha = hashlib.sha256()
        count = 0
        while chunk := src.read(_COPY_CHUNK_BYTES):
            count += len(chunk)
            if count > limit:
                raise AssetTooLargeError("素材超过大小限制")
            sha.update(chunk)
            _, written = win32file.WriteFile(h, chunk)
            if written != len(chunk):
                raise AssetVaultStorageError("素材写入不完整")
        win32file.FlushFileBuffers(h)
        acl = _attributes(owner, False).SECURITY_DESCRIPTOR.GetSecurityDescriptorDacl()
        security.SetSecurityInfo(
            h,
            security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            acl,
            None,
        )
        digest = sha.hexdigest()
        target = path
        if content_addressed:
            target = _digest_path(root, digest, suffix)
            for parent in (root / "sha256", root / "sha256" / digest[:2], target.parent):
                _folder(stack, parent, owner=owner, create=True)
            try:
                win32file.SetFileInformationByHandle(
                    h,
                    win32file.FileRenameInfo,
                    {"ReplaceIfExists": False, "RootDirectory": None, "FileName": str(target)},
                )
            except pywintypes.error as exc:
                if exc.winerror not in {5, 80, 183} or not target.exists():
                    raise
                # The concurrent winner is independently verified by the caller.
                win32file.SetFileInformationByHandle(h, win32file.FileDispositionInfo, True)
        return VaultedAsset(digest, count, target)
    except BaseException:
        win32file.SetFileInformationByHandle(h, win32file.FileDispositionInfo, True)
        raise
    finally:
        h.Close()


def store_stream(source, suffix, *, vault_root, max_bytes):
    if suffix and not _SAFE_STORAGE_SUFFIX_RE.fullmatch(suffix):
        raise AssetVaultStorageError("素材文件类型无效")
    limit = _validated_max_bytes(max_bytes)
    try:
        with ExitStack() as stack:
            root, owner = _lock_root(stack, vault_root, True)
            temp = root / (".upload-" + secrets.token_hex(16))
            record = _write_file(
                source, temp, suffix, owner, root, stack, limit, content_addressed=True
            )
            with _file_reader(record.vault_path, owner) as reader:
                _check(reader, record.sha256, record.size_bytes, limit)
            return record
    except (OSError, pywintypes.error, ValueError):
        raise AssetVaultStorageError("无法在本地 NTFS 素材库中提交文件") from None


@contextmanager
def execution_copies(manifest, root, max_bytes):
    with ExitStack() as stack:
        try:
            root, owner = _lock_root(stack, root, False)
            directory = root / (".agent-execution-" + secrets.token_hex(16))
            win32file.CreateDirectory(str(directory), _attributes(owner, True))
            stack.callback(directory.rmdir)
            _folder(stack, directory, owner=owner)
            files = []
            for index, item in enumerate(manifest):
                dst = directory / f"{item.asset_type.value}-{index:03d}{item.storage_suffix}"
                record = VaultedAsset(item.sha256, item.size_bytes, Path(item.storage_path))
                with closing(_open_record(record, root, max_bytes)) as source:
                    copied = _write_file(
                        source.handle,
                        dst,
                        item.storage_suffix,
                        owner,
                        root,
                        stack,
                        max_bytes,
                        content_addressed=False,
                    )
                stack.callback(dst.unlink, missing_ok=True)
                locked = stack.enter_context(_file_reader(dst, owner))
                if copied.sha256 != record.sha256 or copied.size_bytes != record.size_bytes:
                    raise AssetIntegrityError("执行副本不符")
                _check(locked, record.sha256, record.size_bytes, max_bytes)
                files.append((item, str(dst)))
        except (OSError, pywintypes.error, ValueError):
            raise AssetIntegrityError("无法创建已校验的 Windows 执行副本") from None
        yield files
