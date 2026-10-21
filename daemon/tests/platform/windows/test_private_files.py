"""Owner-only files on Windows (`zerknij.platform.private_files`): real ACLs of files in
`tmp_path`, read back with pywin32 independently of the code under test.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import ntsecuritycon
import pytest
import win32api
import win32security

from zerknij.platform import private_files

pytestmark = pytest.mark.windows_only

OWNER_ONLY = "tylko dla właściciela (ACL)"
SHARED = "z dostępem dla innych (ACL)"

# Well-known SIDs that must never be on an owner-only file.
OTHERS = {
    "Everyone": "S-1-1-0",
    "Users": "S-1-5-32-545",
    "Authenticated Users": "S-1-5-11",
    "SYSTEM": "S-1-5-18",
    "Administrators": "S-1-5-32-544",
}


def current_sid() -> object:
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    return win32security.GetTokenInformation(token, win32security.TokenUser)[0]


def security(path: Path) -> object:
    return win32security.GetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION
    )


def is_protected(path: Path) -> bool:
    control, _revision = security(path).GetSecurityDescriptorControl()  # type: ignore[attr-defined]
    return bool(control & win32security.SE_DACL_PROTECTED)


def aces(path: Path) -> list[tuple[int, int, str]]:
    """(type, access mask, SID string) of every ACE of the file's DACL."""
    dacl = security(path).GetSecurityDescriptorDacl()  # type: ignore[attr-defined]
    found = []
    for index in range(dacl.GetAceCount()):
        (ace_type, _flags), mask, sid = dacl.GetAce(index)
        found.append((ace_type, mask, win32security.ConvertSidToStringSid(sid)))
    return found


def sddl(path: Path) -> str:
    return str(
        win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(
            security(path), win32security.SDDL_REVISION_1, win32security.DACL_SECURITY_INFORMATION
        )
    )


def make(tmp_path: Path, name: str = "file.txt") -> Path:
    path = tmp_path / name
    path.write_text("x", encoding="utf-8")
    return path


def set_dacl(path: Path, entries: list[tuple[str, str]], *, protected: bool = True) -> None:
    """Replace the DACL with `(kind, sid)` entries, kind `allow` or `deny`."""
    dacl = win32security.ACL()
    for kind, sid_text in entries:
        sid = win32security.ConvertStringSidToSid(sid_text)
        if kind == "allow":
            dacl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, sid)
        else:
            dacl.AddAccessDeniedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, sid)
    flags = win32security.DACL_SECURITY_INFORMATION | (
        win32security.PROTECTED_DACL_SECURITY_INFORMATION
        if protected
        else win32security.UNPROTECTED_DACL_SECURITY_INFORMATION
    )
    win32security.SetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, flags, None, None, dacl, None
    )


@pytest.fixture
def me() -> Iterator[str]:
    yield win32security.ConvertSidToStringSid(current_sid())


def test_new_file_is_not_private(tmp_path: Path) -> None:
    path = make(tmp_path)
    assert not is_protected(path)
    assert any(sid in OTHERS.values() for _type, _mask, sid in aces(path))
    assert private_files.is_private(path) is False
    assert private_files.describe(path) == SHARED


def test_restrict_leaves_one_owner_ace_and_protected_dacl(
    tmp_path: Path, me: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = make(tmp_path)
    private_files.restrict(path)
    assert is_protected(path)
    assert aces(path) == [
        (win32security.ACCESS_ALLOWED_ACE_TYPE, ntsecuritycon.FILE_ALL_ACCESS, me)
    ]
    assert private_files.is_private(path) is True
    assert private_files.describe(path) == OWNER_ONLY
    assert private_files.describe(path, padded=True) == OWNER_ONLY
    assert path.read_text(encoding="utf-8") == "x"  # the owner still reads it
    with capsys.disabled():  # the read-back stays visible in the CI log
        print(f"\nrestricted DACL read-back: {sddl(path)}")


def test_restrict_missing_file_is_os_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        private_files.restrict(tmp_path / "missing")
    with pytest.raises(FileNotFoundError):
        private_files.is_private(tmp_path / "missing")


def test_is_private_on_fd(tmp_path: Path) -> None:
    path = make(tmp_path)
    fd = os.open(path, os.O_RDONLY)
    try:
        assert private_files.is_private(fd) is False
        assert private_files.describe(fd) == SHARED
        private_files.restrict(path)
        assert private_files.is_private(fd) is True
        assert private_files.describe(fd) == OWNER_ONLY
    finally:
        os.close(fd)


@pytest.mark.parametrize("name", list(OTHERS))
def test_is_private_rejects_an_ace_for_others(tmp_path: Path, me: str, name: str) -> None:
    path = make(tmp_path)
    set_dacl(path, [("allow", me), ("allow", OTHERS[name])])
    assert is_protected(path)
    assert private_files.is_private(path) is False


def test_is_private_requires_a_protected_dacl(tmp_path: Path, me: str) -> None:
    directory = tmp_path / "dir"
    directory.mkdir()
    set_dacl(directory, [("allow", me)])  # nothing inheritable for the file below
    path = make(directory)
    set_dacl(path, [("allow", me)], protected=False)
    assert not is_protected(path)
    assert [sid for _type, _mask, sid in aces(path)] == [me]
    assert private_files.is_private(path) is False


def test_is_private_ignores_deny_aces(tmp_path: Path, me: str) -> None:
    path = make(tmp_path)
    set_dacl(path, [("deny", OTHERS["Everyone"]), ("allow", me)])
    assert private_files.is_private(path) is True


def test_null_dacl_is_not_private(tmp_path: Path) -> None:
    path = make(tmp_path)
    win32security.SetNamedSecurityInfo(
        str(path),
        win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None,
        None,
        None,  # NULL DACL: full access for everyone
        None,
    )
    assert private_files.is_private(path) is False


def test_apply_mode_private_and_public(tmp_path: Path, me: str) -> None:
    private = tmp_path / "private"
    fd = os.open(private, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        private_files.apply_mode(fd, 0o600)
        os.write(fd, b"secret")  # the handle opened before still writes
    finally:
        os.close(fd)
    assert is_protected(private)
    assert aces(private) == [
        (win32security.ACCESS_ALLOWED_ACE_TYPE, ntsecuritycon.FILE_ALL_ACCESS, me)
    ]
    assert private.read_bytes() == b"secret"

    public = tmp_path / "public"
    fd = os.open(public, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        before = aces(public)
        private_files.apply_mode(fd, 0o644)
    finally:
        os.close(fd)
    assert not is_protected(public)
    assert aces(public) == before

    script = make(tmp_path, "script")
    private_files.apply_mode(script, 0o700)
    assert private_files.is_private(script) is True
    assert private_files.has_mode(script, 0o700) is True
    assert private_files.has_mode(script, 0o600) is True  # Windows has no execute bit to compare


def test_apply_mode_on_a_directory(tmp_path: Path) -> None:
    directory = tmp_path / "dir"
    directory.mkdir()
    private_files.apply_mode(directory, 0o755)
    assert not is_protected(directory)
    private_files.apply_mode(directory, 0o700)
    assert private_files.is_private(directory) is True
    make(directory)  # the owner still creates files in it


def test_has_mode_without_private_bits_is_always_true(tmp_path: Path) -> None:
    path = make(tmp_path)
    assert private_files.has_mode(path, 0o644) is True
    assert private_files.has_mode(path, 0o600) is False
    private_files.restrict(path)
    assert private_files.has_mode(path, 0o600) is True
    assert private_files.has_mode(path, 0o755) is True


def test_restricted_temp_survives_os_replace(tmp_path: Path, me: str) -> None:
    target = make(tmp_path, "target.json")
    assert private_files.is_private(target) is False
    temp = tmp_path / ".target.json.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        private_files.restrict(temp)
        os.write(fd, b"{}")
    finally:
        os.close(fd)
    os.replace(temp, target)
    assert is_protected(target)
    assert aces(target) == [
        (win32security.ACCESS_ALLOWED_ACE_TYPE, ntsecuritycon.FILE_ALL_ACCESS, me)
    ]
    assert private_files.is_private(target) is True


def test_fix_hint_names_the_current_user(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    user = win32api.GetUserNameEx(win32api.NameSamCompatible)
    assert private_files.fix_hint(path) == (f'icacls "{path}" /inheritance:r /grant:r "{user}:F"')
    assert private_files.required() == "tylko dla właściciela"
