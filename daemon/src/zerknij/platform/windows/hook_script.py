"""Hook forwarder scripts on Windows: a PowerShell script and its command, pure text (tested on
every system).

W14's live check (LC1): Claude Code on Windows runs hook commands in Git Bash, and
`powershell -NoProfile -ExecutionPolicy Bypass -File "C:/…/x.ps1"` (forward slashes in double
quotes) runs there; the script delivered the body byte for byte in about 650 ms. The script
starts with a UTF-8 BOM, so that Windows PowerShell 5.1 reads it as UTF-8 (without one it reads
the file in the ANSI code page, and a token path with Polish letters would break).

`hook_command` is for Claude Code (Git Bash), `native_hook_command` for Codex (PowerShell, W15).
"""

import re
from pathlib import Path

TIMEOUT_MS = 1000
_BOM = "\ufeff"
_PLAIN_ARGUMENT = re.compile(r"[A-Za-z0-9_.-]+")
_SINGLE_QUOTES = re.compile("(['‘’‚‛])")


def script_name(stem: str) -> str:
    return f"{stem}.ps1"


def _literal(text: str) -> str:
    """A PowerShell single-quoted string: nothing inside expands, every quote PowerShell takes
    for a single quote (`'` and the typographic `‘ ’ ‚ ‛`) is doubled."""
    return "'" + _SINGLE_QUOTES.sub(r"\1\1", text) + "'"


def forwarder_script(
    token_file: Path,
    url: str,
    *,
    title: str,
    braces_for: str | None = None,
    braces_note: str | None = None,
) -> str:
    lines = [
        f"{_BOM}# {title}",
        "# Posts the hook's stdin unchanged to the daemon with the token from its file, without",
        f"# a proxy and with a {TIMEOUT_MS} ms timeout; every error is swallowed, exit code 0.",
        "$ErrorActionPreference = 'Stop'",
        "try {",
        "    $buffer = New-Object System.IO.MemoryStream",
        "    [Console]::OpenStandardInput().CopyTo($buffer)",
        "    $body = $buffer.ToArray()",
        f"    $token = [IO.File]::ReadAllText({_literal(str(token_file))}).Trim()",
        f"    $request = [Net.HttpWebRequest]::Create({_literal(url)})",
        "    $request.Method = 'POST'",
        "    $request.Proxy = $null",
        # Like curl without `-L`: a redirect would carry the body to another host.
        "    $request.AllowAutoRedirect = $false",
        # No `Expect: 100-continue` round trip before the body.
        "    $request.ServicePoint.Expect100Continue = $false",
        f"    $request.Timeout = {TIMEOUT_MS}",
        f"    $request.ReadWriteTimeout = {TIMEOUT_MS}",
        "    $request.ContentType = 'application/json'",
        "    $request.Headers.Add('Authorization', 'Bearer ' + $token)",
        "    $request.ContentLength = $body.Length",
        "    $stream = $request.GetRequestStream()",
        "    $stream.Write($body, 0, $body.Length)",
        "    $stream.Close()",
        "    $request.GetResponse().Close()",
        "} catch {}",
    ]
    if braces_for is not None:
        if braces_note:
            lines.append(f"# {braces_note}")
        lines.append(
            f"if ($args.Count -gt 0 -and $args[0] -eq {_literal(braces_for)})"
            ' { [Console]::Out.Write("{}`n") }'
        )
    lines.append("exit 0")
    return "\n".join(lines) + "\n"


def _double_quoted(text: str) -> str:
    """A double-quoted word for the shell that runs the hook (Git Bash for Claude Code, LC1):
    `\\`, `"`, `$` and the backtick are escaped."""
    escaped = re.sub(r'([\\"$`])', r"\\\1", text)
    return f'"{escaped}"'


def hook_command(script: Path, *args: str) -> str:
    path = str(script).replace("\\", "/")
    words = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    words.append(_double_quoted(path))
    words += [arg if _PLAIN_ARGUMENT.fullmatch(arg) else _double_quoted(arg) for arg in args]
    return " ".join(words)


def native_hook_command(script: Path, *args: str) -> str:
    """A Windows PowerShell command (W15's live check LX1: Codex runs a hook's command as
    `powershell.exe -NoProfile -Command <command>`, with the machine's execution policy, which
    may refuse a script file). The script's text becomes a script block, which the execution
    policy does not apply to, run with `args`: one PowerShell start (about 0.36 s, against 0.59 s
    for a nested `powershell -ExecutionPolicy Bypass -File`). The script reads the hook's input
    from the standard input this PowerShell inherited."""
    words = [f"& ([scriptblock]::Create([IO.File]::ReadAllText({_literal(str(script))})))"]
    words += [arg if _PLAIN_ARGUMENT.fullmatch(arg) else _literal(arg) for arg in args]
    return " ".join(words)


def required_programs() -> tuple[str, ...]:
    """`powershell.exe` is part of Windows."""
    return ()
