"""Platform marks of test files and the Windows porting backlog.

A module-level `pytestmark` with `linux_only` or `windows_only` keeps the file from being imported
on the other system (`tests/conftest.py`, `pytest_ignore_collect`); an item-level mark skips the
item.
"""

import ast
from pathlib import Path

# Test files (path relative to `daemon/tests`, POSIX form) that fail on Windows until the task
# that ports the code under test lands. Each task removes its entries.
WINDOWS_PENDING: dict[str, str] = {
    "core/test_git.py": "W2",
    "core/test_git_standup.py": "W2",
    "modules/atlassian/test_bitbucket_actions.py": "W2",
    "modules/atlassian/test_branch.py": "W2",
    "modules/atlassian/test_checks_bitbucket.py": "W2",
    "modules/atlassian/test_checks_dev_repo.py": "W2",
    "modules/atlassian/test_checks_jira.py": "W2",
    "modules/atlassian/test_discover_repos.py": "W2",
    "modules/atlassian/test_jira_actions.py": "W2",
    "modules/atlassian/test_open_match.py": "W2",
    "modules/weather/test_checks.py": "W2",
    "platform/test_paths.py": "W2",
    "platform/test_processes.py": "W2",
    "test_cli_secrets.py": "W2",
    "test_paths.py": "W2",
    "api/test_auth.py": "W3",
    "core/test_hook_files.py": "W3",
    "core/test_store.py": "W3",
    "devtools/test_chat_recording.py": "W3",
    "devtools/test_chrome_recording.py": "W3",
    "modules/google/test_account.py": "W3",
    "modules/google/test_auth.py": "W3",
    "modules/google/test_calendar_client.py": "W3",
    "modules/google/test_chat_client.py": "W3",
    "modules/google/test_chat_source.py": "W3",
    "modules/google/test_http.py": "W3",
    "modules/google/test_login.py": "W3",
    "modules/google/test_tasks_client.py": "W3",
    "test_doctor_secrets.py": "W3",
    "test_legacy.py": "W3",
    "test_secrets.py": "W3",
    "core/test_projects.py": "W14",
    "modules/claude/test_ccusage.py": "W14",
    "modules/claude/test_checks.py": "W14",
    "modules/claude/test_credentials.py": "W14",
    "modules/claude/test_hooks.py": "W14",
    "modules/codex/test_appserver.py": "W15",
    "modules/codex/test_checks.py": "W15",
    "modules/codex/test_hooks.py": "W15",
    "modules/codex/test_sessions.py": "W15",
    "modules/codex/test_usage.py": "W15",
    "modules/codex/test_watcher.py": "W15",
    "modules/browser/test_config.py": "W16",
    "modules/claude/test_config.py": "W16",
    "modules/discord/test_config.py": "W16",
    "modules/google/test_config.py": "W16",
    "modules/mail/test_config.py": "W16",
    "test_config.py": "W16",
    "test_config_m7.py": "W16",
    "test_config_migration_files.py": "W16",
    "test_config_ui.py": "W16",
    "test_config_v2.py": "W16",
}


def _mark_names(node: ast.expr) -> set[str]:
    """Names of the `pytest.mark.<name>` marks in an expression (single mark, list or tuple)."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return set().union(*(_mark_names(item) for item in node.elts)) if node.elts else set()
    if isinstance(node, ast.Call):
        return _mark_names(node.func)
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "mark"
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "pytest"
    ):
        return {node.attr}
    return set()


def module_marks(path: Path) -> frozenset[str]:
    """Marks of the module-level `pytestmark`, read from the file's AST without importing it."""
    marks: set[str] = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            marks |= _mark_names(node.value)
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "pytestmark"
            and node.value is not None
        ):
            marks |= _mark_names(node.value)
    return frozenset(marks)
