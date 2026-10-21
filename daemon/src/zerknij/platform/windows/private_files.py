"""Owner-only files on Windows: the file's DACL (pywin32 `win32security`).

Owner-only means a DACL protected from inheritance whose only access-allowed ACEs are for the
current user's SID (the process token's user). `restrict` leaves exactly one ACE: that SID with
full control. Group and other bits of a mode have no Windows counterpart, so a mode means
something only when it has none of them (then it is "owner-only"); any other mode leaves the
inherited ACL as it is.
"""

import sys

assert sys.platform == "win32"

import functools
import msvcrt
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32file
import win32security

if TYPE_CHECKING:
    from _win32typing import PyACL, PySECURITY_DESCRIPTOR, PySID

OWNER_ONLY = "tylko dla właściciela (ACL)"
SHARED = "z dostępem dla innych (ACL)"
REQUIRED = "tylko dla właściciela"
_GROUP_OTHER_BITS = 0o077
_SET_PROTECTED = (
    win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION
)
_SHARE_ALL = win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE
# The stub requires Owner, Group and Sacl, but pywin32 takes None for "leave unchanged" (as the
# stub of `SetNamedSecurityInfo` says).
_set_security_info: Callable[..., None] = win32security.SetSecurityInfo


@functools.cache
def _current_sid() -> "PySID":
    """The SID of the user the process runs as."""
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    try:
        sid: PySID = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        win32api.CloseHandle(token)
    return sid


def _os_error(exc: pywintypes.error, target: Path | int) -> OSError:
    """The Windows error as `OSError`; its subclass follows the error code (2 gives
    `FileNotFoundError`, 5 `PermissionError`).
    """
    filename = str(target) if isinstance(target, Path) else None
    return OSError(0, exc.strerror, filename, exc.winerror)


def _owner_only_dacl() -> "PyACL":
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, _current_sid()
    )
    return dacl


def _restrict_handle(fd: int) -> None:
    """`restrict` through an open descriptor.

    A C runtime handle has no `WRITE_DAC` access, so the file is reopened for just that:
    `ReOpenFile` checks the access against the file itself, and access without data rights
    conflicts with no sharing mode.
    """
    try:
        reopened = win32file.ReOpenFile(
            msvcrt.get_osfhandle(fd),
            ntsecuritycon.READ_CONTROL | ntsecuritycon.WRITE_DAC,
            _SHARE_ALL,
            0,
        )
        try:
            _set_security_info(
                reopened,
                win32security.SE_FILE_OBJECT,
                _SET_PROTECTED,
                None,
                None,
                _owner_only_dacl(),
                None,
            )
        finally:
            win32api.CloseHandle(reopened)
    except pywintypes.error as exc:
        raise _os_error(exc, fd) from None


def _security(target: Path | int) -> "PySECURITY_DESCRIPTOR":
    try:
        if isinstance(target, int):
            return win32security.GetSecurityInfo(
                msvcrt.get_osfhandle(target),
                win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION,
            )
        return win32security.GetNamedSecurityInfo(
            str(target), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION
        )
    except pywintypes.error as exc:
        raise _os_error(exc, target) from None


def _account_name() -> str:
    """`DOMAIN\\user` of the current user, for `icacls`; `*<SID>` if the name is unknown."""
    sid = _current_sid()
    try:
        name, domain, _kind = win32security.LookupAccountSid(None, sid)
    except pywintypes.error:
        return f"*{win32security.ConvertSidToStringSid(sid)}"
    return f"{domain}\\{name}" if domain else name


class WindowsPrivateFiles:
    def restrict(self, path: Path) -> None:
        try:
            win32security.SetNamedSecurityInfo(
                str(path),
                win32security.SE_FILE_OBJECT,
                _SET_PROTECTED,
                None,
                None,
                _owner_only_dacl(),
                None,
            )
        except pywintypes.error as exc:
            raise _os_error(exc, path) from None

    def is_private(self, target: Path | int) -> bool:
        descriptor = _security(target)
        control, _revision = descriptor.GetSecurityDescriptorControl()
        if not control & win32security.SE_DACL_PROTECTED:
            return False  # inherited ACEs come and go with the parent's
        dacl: PyACL | None = descriptor.GetSecurityDescriptorDacl()
        if dacl is None:
            return False  # a NULL DACL grants everyone full access
        me = _current_sid()
        for index in range(dacl.GetAceCount()):
            ace = dacl.GetAce(index)
            ace_type = ace[0][0]
            if ace_type == win32security.ACCESS_DENIED_ACE_TYPE:
                continue
            # Fail closed: an allow ACE for anyone else, or an ACE type not understood here.
            if ace_type != win32security.ACCESS_ALLOWED_ACE_TYPE or ace[2] != me:
                return False
        return True

    def apply_mode(self, target: Path | int, mode: int) -> None:
        if mode & _GROUP_OTHER_BITS:
            return
        if isinstance(target, int):
            _restrict_handle(target)
        else:
            self.restrict(target)

    def has_mode(self, target: Path | int, mode: int) -> bool:
        if mode & _GROUP_OTHER_BITS:
            return True
        return self.is_private(target)

    def describe(self, target: Path | int, *, padded: bool = False) -> str:
        return OWNER_ONLY if self.is_private(target) else SHARED

    def required(self) -> str:
        return REQUIRED

    def fix_hint(self, path: Path) -> str:
        return f'icacls "{path}" /inheritance:r /grant:r "{_account_name()}:F"'
