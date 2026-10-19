# Codex module and Agents screen (M2) — design

Issues: #30 (epic), #31 (research: Codex data sources), #32 (Codex module in the daemon), #33 (Agents screen 2×2).

## Goal

Show Codex usage limits and open Codex sessions next to Claude's, with the same "finished" and "needs input" notifications. The pilot user works with Codex as much as with Claude, and uses the **Codex CLI in a terminal**.

## Research summary (#31)

Investigated on pc30 (codex-cli 0.159.3, managed app-server daemon 0.163.0) on 2026-10-19. Data lives in `CODEX_HOME` (default `~/.codex`).

- **App-server JSON-RPC** (documented; used by the VS Code extension and the desktop app). It runs as `codex app-server` over stdio (JSONL), or as the shared daemon that the TUI uses by default. The daemon's socket is `<codex_home>/app-server-control/app-server-control.sock`, carrying WebSocket over a Unix socket. The handshake is `initialize`, then `initialized`; without `capabilities.experimentalApi` only the stable surface is available.
  - `account/rateLimits/read` (stable) returns `rateLimits.{primary, secondary}`, each `{usedPercent, windowDurationMins, resetsAt}` or null. Codex handles auth itself.
  - `thread/status/changed` is broadcast to every connection on the daemon. A thread's status is `idle`, `notLoaded`, `systemError` or `active` with `activeFlags` (`waitingOnApproval`, `waitingOnUserInput`).
  - The daemon hosts TUI threads only. It does not see `--no-daemon`, `codex exec` or elevated Windows sessions.
  - Verified live: the socket answers `initialize` and `account/rateLimits/read` without a token.
- **Hooks** (documented, stable, on by default). They are configured in `<codex_home>/hooks.json` as `{"type":"command","command":…,"timeout":…}` grouped by event name.
  - Every event's stdin carries `session_id`, `cwd` and `hook_event_name`; turn events add `turn_id`.
  - Events used here: `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PostToolUse`, `Stop`, `Interrupt`, `SessionEnd`. Codex has no `Notification` event, and no hook fires for `request_user_input` questions (plan mode, MCP elicitation).
  - User hooks are skipped until the user trusts them in Codex's `/hooks` (trust is stored by hash in `config.toml`).
  - `Stop` expects JSON on stdout when the hook exits 0.
- **Rollout files and SQLite state** are internal and their formats drift between versions. They are not used.
- Plans differ: the pilot account has only a weekly window (it comes back as `primary`, with `secondary` null). Windows are therefore classified by length, not by position.

## Decisions (user, 2026-10-19)

1. Clients: the Codex CLI in a terminal.
2. Hook trust: `zerknij codex-hooks install` prints instructions to trust the hooks in `/hooks`, and `doctor` shows ✘ until they are trusted. zerknij never writes the trust itself.
3. Needs input: hooks plus a connection to the Codex daemon socket, so questions from Codex also show as "needs input" for daemon-hosted threads.
4. Limits: always a short-lived `codex app-server` over stdio, one path on every platform.
5. Limits topic: `five_hour` and `weekly` windows, each nullable, and no token or cost statistics.
6. Agents screen: the layout adapts. Both agents enabled gives a 2×2 grid; one agent enabled gives today's full-screen Claude layout for that agent.
7. Codex icon: the OpenAI logo from OpenAI's brand kit, added to the brand icon font, with its source and terms recorded in `assets-src/LICENSES.md`.
8. Session end (after the D0 live check): `/quit` sends no `SessionEnd`, and the Codex daemon keeps the thread loaded, so there is no end signal. An idle or done session with no event for 30 minutes is removed; working and waiting sessions keep the 12 h expiry.

## Daemon: the `codex` module (#32)

Package `src/zerknij/modules/codex/`, built from the module template (`daemon/docs/modules.md`). Section `codex`, not default-enabled, no secrets.

### Config

```yaml
codex:
  codex_command: codex        # program used for `codex app-server`
  codex_home: null            # null: $CODEX_HOME, else ~/.codex
  usage_interval_s: 300       # minimum 60
```

### Topics and events

| Name | Model | Lock policy |
|---|---|---|
| `codex_usage` | `CodexUsageData{five_hour: UsageWindow \| None, weekly: UsageWindow \| None}`; `UsageWindow{used_pct, resets_at}` has the same shape as in `claude_usage` | `hidden` |
| `codex_sessions` | the same shape as `claude_sessions` (a list of sessions with id, project, state and timestamps; `max_items`) | `counter`, the number of sessions |
| `codex.finished`, `codex.needs_input` (events) | project and session id, as for Claude's events | no locked fields (the project name is content) |

A window comes from `windowDurationMins`: 300 is `five_hour`, 10080 is `weekly`, and any other length is ignored.

### Sources

**`CodexUsageSource`** (`PollingSource`, every `usage_interval_s`):
- It starts `codex_command app-server` (stdio) and sends `initialize`, `initialized` and `account/rateLimits/read`, then closes stdin and kills the process.
- The whole exchange has a 10 s limit.
- It never reads `auth.json`.

**`CodexSessionsSource`** (`EventSource`) has two inputs and one state machine. Its sessions are kept in the module's own table in the state database (like Claude's). Idle and done sessions expire after 30 minutes without events (decision 8); working and waiting ones expire after `STALE_AFTER` (12 h, as for Claude).

1. **Hooks**, through `POST /hooks/codex` (token as for `/hooks/claude`):

   | Hook | State | Event |
   |---|---|---|
   | `SessionStart` | idle | — |
   | `UserPromptSubmit`, `PostToolUse` | working | — |
   | `PermissionRequest` | waiting for input | `codex.needs_input` |
   | `Stop` | done | `codex.finished` (only from working or waiting) |
   | `Interrupt` | idle | — |
   | `SessionEnd` | removed | — |
   | `Subagent*`, others | ignored | — |

2. **The Codex daemon** (`CodexDaemonWatcher`):
   - It keeps a connection to `<codex_home>/app-server-control/app-server-control.sock` and listens for `thread/status/changed`.
   - For a known session, a status that is `active` with `waitingOnUserInput` or `waitingOnApproval` moves it to "waiting for input". It emits `codex.needs_input` once; there is no second event when `PermissionRequest` already set that state.
   - When the flag clears and the thread is still `active`, the session goes back to working.
   - When the socket is missing or the connection drops, it retries every 5 s and then every 60 s, and clears the flags it set. The topic gets no error from this input, which is only an enrichment.

The session state logic is the module's own. Claude's and Codex's event vocabularies differ; only the topic's data shape is shared, so the display can parse both the same way.

### `zerknij codex-hooks`

- `install` adds our entries to `<codex_home>/hooks.json` and keeps the user's own entries. It installs `codex-hook.sh` in the config directory next to `claude-hook.sh`; for `Stop` the script prints `{}` to stdout. It then prints the trust instructions: open `codex`, type `/hooks`, accept.
- `uninstall` removes only our entries and the script.

### Doctor

Lines for:
- the `codex` program and its version;
- reading the limits;
- the hooks being installed;
- the hooks being trusted (trust state read through the app-server; how is settled in the plan's live check);
- the Codex daemon socket being reachable (a missing socket is information, not ✘).

## Display: the Agents screen (#33)

The Agents screen replaces the Claude screen at the same place on the bar.

- **Both modules enabled** (neither `codex_*` nor `claude_*` topic is `disabled`): a 2×2 grid inside the 800×396 tile.
  - The top row is Claude: limits on the left, sessions on the right. The bottom row is Codex.
  - Each quadrant has a header with the brand logo, then two compact arcs or a scrolling session list.
  - The bar icon is `smart_toy`.
- **One module enabled:** today's Claude layout (large arcs, full session list) with that agent's data, logo and bar icon.
- **Both disabled:** today's Claude layout with the unavailable cards.
- **A missing window** (`five_hour` or `weekly` is null): only the existing arc is drawn, centred. This applies to Claude too.
- **Toasts:** "Codex skończył" and "Codex czeka na odpowiedź", as for Claude (`ds_toast.c`).

Model:
- New topics `DS_T_CODEX_USAGE` and `DS_T_CODEX_SESSIONS`.
- The usage and sessions structs get agent-neutral names, because the shapes are shared. Their parsers serve both topics.
- New events `DS_EV_CODEX_FINISHED` and `DS_EV_CODEX_NEEDS_INPUT`.
- The OpenAI logo becomes a brand glyph (`DS_ICON_OPENAI`) through `tools/gen_brand_font.py`.

## Errors and privacy

- Error messages come only from constants, e.g. "Codex: nie znaleziono programu", "Codex: TimeoutError", "Codex: brak logowania". App-server error messages and response bodies never reach a topic or a log.
- A bad hook payload gets HTTP 400 and leaves session state unchanged.
- Never stored, published or logged: `last_assistant_message`, prompts, `transcript_path`, `model`. Only the session id, the project (the last component of `cwd`, as for Claude), the state and timestamps.

## Testing

Daemon (no real Codex; the `conftest` guards apply):
- A fake `codex` program on `PATH` replays recorded JSON-RPC exchanges: success, weekly-only plan, account error, hang.
- A fake Codex daemon: a WebSocket server on a temporary Unix socket that sends `thread/status/changed`.
- The state machine, tested table-driven like Claude's `sessions_logic`.
- `codex-hooks install` and `uninstall` with an existing user `hooks.json`.
- The pinned privacy policy, schema regeneration, protocol samples, and an app test through `make_daemon`.

Display:
- Parser and model tests for both topics and both events.
- Snapshots for the three layouts (2×2, Claude only, Codex only) and for a missing window, reviewed and accepted by the user.

Live check on pc30, with the user:
- whether the hook's `session_id` equals the Codex daemon's thread id (the two inputs are joined on it);
- trusting the hooks in `/hooks`, and how `doctor` reads that state;
- a permission prompt and a Codex question both showing as "czeka na odpowiedź" on the board.
