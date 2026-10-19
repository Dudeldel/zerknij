"""`project_name`: the project of an agent session from its working directory."""

from pathlib import Path

import pytest

from zerknij.core.projects import project_name


def test_project_name_git_directory(tmp_path: Path) -> None:
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "repo" / "src" / "a").mkdir(parents=True)
    assert project_name(str(tmp_path / "repo" / "src" / "a")) == "repo"


def test_project_name_git_file_for_worktree(tmp_path: Path) -> None:
    (tmp_path / "wt" / "sub").mkdir(parents=True)
    (tmp_path / "wt" / ".git").write_text("gitdir: /gdzies\n")
    assert project_name(str(tmp_path / "wt" / "sub")) == "wt"


def test_project_name_nearest_repo_wins(tmp_path: Path) -> None:
    (tmp_path / "outer" / ".git").mkdir(parents=True)
    (tmp_path / "outer" / "inner" / ".git").mkdir(parents=True)
    (tmp_path / "outer" / "inner" / "src").mkdir()
    assert project_name(str(tmp_path / "outer" / "inner" / "src")) == "inner"


def test_project_name_without_git_is_last_component(tmp_path: Path) -> None:
    (tmp_path / "plain" / "x").mkdir(parents=True)
    assert project_name(str(tmp_path / "plain" / "x")) == "x"


@pytest.mark.parametrize(
    ("cwd", "expected"),
    [("/nie/ma/takiego", "takiego"), ("/a/b/", "b"), ("/", "/"), ("foo/bar", "bar")],
)
def test_project_name_fallbacks(cwd: str, expected: str) -> None:
    assert project_name(cwd) == expected


def test_project_name_unreadable_directory_does_not_raise(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    (locked / "inside").mkdir(parents=True)
    locked.chmod(0)
    try:
        assert project_name(str(locked / "inside")) == "inside"
    finally:
        locked.chmod(0o700)
