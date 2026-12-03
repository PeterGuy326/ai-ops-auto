"""Owner-only temporary files and existing credential files on POSIX and Windows."""

import os
from pathlib import Path
import secrets
import tempfile


def _owner_descriptor(*, directory=False):
    from contextlib import closing
    import win32api
    import win32con
    import win32security as security

    with closing(
        security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    ) as token:
        owner = security.GetTokenInformation(token, security.TokenUser)[0]
    sid = security.ConvertSidToStringSid(owner)
    inheritance = "OICI" if directory else ""
    descriptor = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{sid}D:P(A;{inheritance};FA;;;{sid})", 1
    )
    return owner, descriptor


def private_tempfile(*, dir, prefix, suffix=""):
    if os.name != "nt":
        return tempfile.mkstemp(dir=dir, prefix=prefix, suffix=suffix)
    import msvcrt
    import pywintypes
    import win32con as flags
    import win32file

    path = Path(dir) / (prefix + secrets.token_hex(16) + suffix)
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.SECURITY_DESCRIPTOR = _owner_descriptor()[1]
    try:
        handle = win32file.CreateFile(
            str(path),
            flags.GENERIC_READ | flags.GENERIC_WRITE,
            flags.FILE_SHARE_READ,
            attributes,
            flags.CREATE_NEW,
            flags.FILE_ATTRIBUTE_NORMAL,
            None,
        )
        return msvcrt.open_osfhandle(handle.Detach(), os.O_BINARY | os.O_RDWR), str(path)
    except pywintypes.error as exc:
        raise OSError("could not create a private temporary file") from exc


def protect_private_path(path, *, directory=False):
    if os.name != "nt":
        path.chmod(0o700 if directory else 0o600)
        info = path.stat()
        if info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise PermissionError("credential must be owned by the current user and private")
        return

    from contextlib import closing
    import pywintypes
    import win32con as flags
    import win32file
    import win32security as security

    try:
        owner, descriptor = _owner_descriptor(directory=directory)
        options = win32file.FILE_FLAG_OPEN_REPARSE_POINT
        if directory:
            options |= win32file.FILE_FLAG_BACKUP_SEMANTICS
        with closing(
            win32file.CreateFile(
                str(path),
                flags.READ_CONTROL | flags.WRITE_DAC | flags.GENERIC_READ,
                flags.FILE_SHARE_READ,
                None,
                flags.OPEN_EXISTING,
                options,
                None,
            )
        ) as handle:
            info = win32file.GetFileInformationByHandle(handle)
            if (
                info[0] & flags.FILE_ATTRIBUTE_REPARSE_POINT
                or bool(info[0] & flags.FILE_ATTRIBUTE_DIRECTORY) != directory
            ):
                raise PermissionError("credential must be a regular file")
            sd = security.GetSecurityInfo(
                handle, security.SE_FILE_OBJECT, security.OWNER_SECURITY_INFORMATION
            )
            if sd.GetSecurityDescriptorOwner() != owner:
                raise PermissionError("credential owner mismatch")
            security.SetSecurityInfo(
                handle,
                security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                descriptor.GetSecurityDescriptorDacl(),
                None,
            )
    except pywintypes.error as exc:
        raise OSError("could not secure credential") from exc
