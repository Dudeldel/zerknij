# SDD ledger — plan: daemon/docs/superpowers/plans/2026-10-19-windows-daemon.md

Spec: daemon/docs/superpowers/specs/2026-10-19-windows-daemon-design.md (read).
Branch feat/windows from main 4d8c272, pushed. Task worktrees: .worktrees/windows-<task> on feat/windows-<task>, created with `git -c core.autocrlf=false worktree add` (machine has autocrlf=true; main checkout is CRLF).
Machine: DESKTOP-CVPD676, Windows 11 (26200), only machine available. No Linux, no board, no node. uv 0.13.4 installed at C:\Users\HARDPC\.local\bin.

## Rulings (setup)
- Ruling: "pc30/Linux" tasks (W1–W5) run on this Windows machine; the Linux half of the full check is the `daemon` CI job, the Windows half is local plus `daemon-windows` CI — user said there is only Windows here — if wrong: Linux-only regressions are caught only by CI, not locally.
- Ruling: Latitude/Windows tasks (W6+) run on this machine with the user present for live checks; W8's board checks and anything needing the board are blocked until a board is attached — user: no Latitude, no board here — if wrong: live-check results describe a desktop PC, not the Latitude.
- Ruling: W5 deep-review probe "20 runs on Linux" becomes 20 runs locally on Windows plus the Linux CI job — no Linux machine — if wrong: Linux-specific races less exercised.
- Ruling: W1 `GUARDED_WINDOWS_PROGRAMS` includes `codex` (Codex module exists, D2 guard is in conftest) — plan says add it when the module exists — if wrong: one extra guarded name.
- Ruling: hook call sites are in `core/hook_files.py` (Codex D1 landed) — plan allows either — none.
- Ruling: preflight scan covers W1–W5 now; W6–W18 are scanned before W6 is dispatched (they need the user's live checks anyway) — keeps context lean — if wrong: a W6+ conflict surfaces later.

## Preflight scan (W1–W5)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W1↔W2 | W1: windows/__init__.py docstring, current_platform linux branch, WINDOWS_PENDING with W2 entries; W2: windows_platform, win32 branch, drops W2 entries | consistent |
| W1↔W3 | W1: `# windows-pending: W3` on 7 fchmod calls (counted: config_migration 2, core/hook_files 2, devtools 3), boundary WINDOWS_MODULES; W3: replaces them, adds chmod/S_IMODE rule | consistent |
| W1↔W4/W5 | W1: deps psutil/pyserial (win32 only), mypy overrides; W4/W5 pure modules import nothing Windows-only | consistent |
| W2↔W3 | both edit platform_marks.py WINDOWS_PENDING (line removals) | rebase conflict only |
| W3↔W4 | both edit ui_launch.py (W3 _write_private_atomic, W4 open_ui) | different functions |
| W2↔W5 | none shared | — |
| W1 self | files list vs tests: test_clock.py, test_platform_marks.py, test_windows_guards.py all in Create; conftest split into guards_linux/guards_windows | consistent; "tests red on Linux" → runs on Windows (ruling above) |
| W2 self | windows_only tests (processes, factory) runnable locally | consistent |
| W3 self | inventory table vs grep: all S_IMODE/chmod sites in table (secrets, api/auth, core/db, config_migration, doctor, hook_files, google ×4, devtools ×2); claude/checks.py also listed | consistent |
| W4 self | interfaces vs tests consistent | consistent |
| W5 self | bridge tested on both OS against fake port | consistent |

## Progress
Task W1: dispatched (BASE 4d8c272, worktree .worktrees/windows-w1, implementer sonnet)
Task W1: implementer DONE_WITH_CONCERNS (commits 24b93e6 10f632c 9307e69; CI daemon 39634273462 4697 passed, daemon-windows 39634273440 2056 passed)
Task W1: review 1 — Needs fixes (2 Important: config tests pending W16 wrongly; git/projects/mkfifo pending entries without an owning task). FIX_BASE 9307e69.
- Ruling: tzdata>=2025.2 (win32) accepted as an extra dependency — Windows has no tz database and core/clock.py builds ZoneInfo at import — if wrong: one extra locked package.
- Ruling: config tests (test_config*.py, modules/*/test_config.py, test_config_migration_files.py) are outcome (c): OS-aware fixtures; a test that loads config.example.yaml's POSIX paths gets an item-level linux_only; remaining fchmod failures in test_config_migration_files.py go to W3 — brief says hard-coded paths are (c) — if wrong: some tests stay Linux-only.
- Ruling: core/test_git.py, core/test_git_standup.py and atlassian git tests are outcome (a) linux_only: they rely on #!/bin/sh fakes and real git, which the plan's Windows guard forbids; core/git.py itself is portable and git on Windows is checked live in W16 — no task ports POSIX shell fakes — if wrong: git-backed code has no Windows CI coverage.
- Ruling: core/test_projects.py stays pending W14, and core/projects.py (PurePosixPath) is added to W14's scope (Claude project dir encoding is Claude-module behaviour) — carry into W14 dispatch — if wrong: W14 widens by one file.
- Ruling: google mkfifo tests get item-level linux_only; the rest of those files stays pending W3.
- Ruling: reviewer Minor "test_other_programs_run_for_real runs real cmd.exe" is folded into the fix (ground rule: only sys.executable children may run for real) — plan ground rule — none.
Task W1: fix round 1 implemented (commit d262795; WINDOWS_PENDING 52→36: W2 8, W3 17, W14 5, W15 6; CI daemon 39636456668 4697 passed on 3rd attempt, daemon-windows 39636456710 2499 passed 53 skipped) — re-review dispatched
Task W1: minor (deferred): tests/usblink/test_frames.py::test_two_megabyte_frame_is_fast[zeros-1.0] failed twice on Linux CI (1.04 s, 1.02 s vs 1.0 s limit); known flaky per daemon/CLAUDE.md — final review to decide whether to relax.
Task W1: minor (deferred): test_other_port_names_pass_the_guard makes a real serial.Serial("NOT-A-PORT") open attempt.
Task W1: minor (deferred): read_text(encoding=) churn in linux_only/pending files.
Task W1: minor (deferred): pending files vanish silently from collection (no count in output).
Task W1: minor (deferred): test_pending_names_a_task hard-codes 2<=n<=17.
Task W1: fix round 1/5 (3 addressed, 0 open; commits 9307e69..d262795)
Task W1: minor (deferred): test_config_m7.py test_bad_cwd control-char cwd literals not routed through R; on Windows they fail as non-absolute instead of exercising the control-char rule.
Task W1: complete (commits 4d8c272..d262795, review clean)
Task W2: dispatched (BASE d262795, worktree .worktrees/windows-w2, implementer sonnet). feat/windows fast-forwarded to d262795 and pushed.
Task W2: implementer DONE_WITH_CONCERNS (commit 87855e8; CI daemon 39639873920 4717 passed after flaky rerun, daemon-windows 39639873857 2547 passed; 4 W2 pending entries ported, 4 moved to W3)
Task W2: review — Spec ✅, Approved. ⚠️ resolved: test_cli.py/test_doctor.py are module-level linux_only since W1, so new CLI/doctor tests run on Linux CI only (green) — accepted.
Task W2: minor (deferred): cli.py:201-204 dead branch for configure_logging call shape.
Task W2: minor (deferred): cli.py:179/204 configure_logging twice with cache_logger_on_first_use — early loggers stay at INFO.
Task W2: minor (deferred): cli._run logs startup_failed only for five error types; other early exceptions vanish under pythonw.exe (Windows-relevant; final review should weigh).
Task W2: minor (deferred): windows/processes.py signal handler call_soon_threadsafe after loop close raises RuntimeError; no SIGBREAK test.
Task W2: minor (deferred): logging_setup.py MaskingFileHandler.handleError duplicates MaskingStreamHandler.handleError; stale module docstring.
Task W2: minor (deferred): weather/test_checks.py lost exact Linux lock-line assertion.
Task W2: minor (deferred): windows/factory.py _pick param `build` shadows module build; test_logging.py:1912 weak assertion.
Task W2: complete (commits d262795..87855e8, review clean)
- Ruling: in W3, tests whose only remaining Windows failure is symlink creation (WinError 1314, needs privilege) get item-level linux_only with a reason — W3 does not port symlinks — if wrong: symlink edge cases untested on Windows.
Task W3: dispatched (BASE 87855e8, worktree .worktrees/windows-w3, implementer opus — security-sensitive ACL work, deep review)
Task W3: implementer DONE_WITH_CONCERNS (commit 0b2180d; CI daemon 39646044538 4743 passed after flaky rerun, daemon-windows 39646044558 3015 passed; 21 W3 pending entries removed, 7 markers gone)
- Ruling: W3's item-level linux_only marks that name a later porting task (test_daemon_keeps_secrets, test_daemon_defaults_to_empty_secrets → W6; chrome test_record_writes_private_jsonl_and_survives_stdin_eof → W16) are accepted but carried into the W6 and W16 dispatches as "remove these marks" — item marks are not tracked by WINDOWS_PENDING — if wrong: tests stay hidden on Windows.
- Ruling: W3 deep-review probe "run affected Linux tests three times" becomes one Linux CI run plus reviewer judgment — no Linux machine — if wrong: Linux flakiness in mode tests less exercised.
Task W3: deep review — Spec ✅, Approved; probes: DACL D:PAI one owner ACE FA; is_private rejects 5 principals combined/solo and unprotected DACL; no secret byte before restrict; Linux messages byte-identical.
Task W3: minor (deferred): whole tests went linux_only where only one assertion is about modes (core/test_store.py:310, google test_login test_success_writes_token_file, google test_auth test_write_replaces_existing_file, core/test_hook_files test_install_adds_entries_with_extra_fields).
Task W3: minor (deferred): is_private ignores file owner SID (docstring note).
Task W3: minor (deferred): google/login.py missing-client-file message says "z trybem 600" (wrong on Windows).
Task W3: minor (deferred): doctor Windows detail has nested parentheses; boundary misses Path.lchmod.
Task W3: complete (commits 87855e8..0b2180d, review clean)
Task W4: dispatched (BASE 0b2180d, worktree .worktrees/windows-w4, implementer sonnet)
Task W4: implementer DONE_WITH_CONCERNS (commits ef41100 e2cc061; CI daemon 39650502884 4808 passed after flaky rerun, daemon-windows 39650502920 3078 passed)
Task W4: review — Spec ✅, Approved.
Task W4: minor (deferred): tests/api/test_media_art_local.py duplicates Rig/fixtures from test_media_art.py; repeated FakeLauncher classes.
Task W4: minor (deferred): config_v1_full.yaml lost explicit chrome_command (v1 migration of that key untested); fixture comment mentions Windows.
Task W4: minor (deferred): Daemon._platform_art lazy wrapper exists for a test fake with media=object().
Task W4: minor (deferred): stats_logic.disk passes used_bytes unclamped.
Carry to W10: MediaControl.art must wrap every failure (OSError, WinRT) in MediaError — media_art._platform_art catches only MediaError/TimeoutError.
Carry to W12: AppLauncher.browser_command() is sync and called per open — cache the App Paths lookup.
Carry to W9: confirm psutil cpu_times fields on Windows (does system include interrupt/dpc?); disk pct is half-up used/total vs Linux df ceiling.
Task W4: complete (commits 0b2180d..e2cc061, review clean)
Task W5: dispatched (BASE e2cc061, worktree .worktrees/windows-w5, implementer opus — concurrency, deep review)
Task W5: implementer DONE_WITH_CONCERNS (commit 79f9a27; CI daemon 39654293804 4835 passed, daemon-windows 39654293763 3105 passed; 20/20 loop locally)
Carry to W8: adapter must keep numeric winerror on errors, return a short count on write timeout instead of raising, keep read timeout well under 1 s; bridge never calls BlockingPort.flush().
Task W5: deep review — Spec ✅, Approved; probes: 5/5 local runs, only cross-thread loop access is call_soon_threadsafe (serial_bridge.py:371), 300 randomized adversarial seeds clean.
Task W5: minor (deferred): serial_bridge.py:431-438 dropped secondary thread error still logged at error level.
Task W5: minor (deferred): test_types_follow_the_protocols is never type-checked in CI (mypy src only).
Task W5: minor (deferred): test_serial_bridge.py module docstring overclaims debug-mode detection.
Task W5: minor (deferred): test_last_progress_updates may flake on Windows (15.6 ms GetTickCount64 steps vs 0.015 margin) — final review should weigh.
Task W5: minor (deferred): serial_bridge.py:324-329 cancel failure logged ~100x per close.
Task W5: minor (deferred): bytes already in inbox dropped when a thread error arrives.
Carry to W8: live-check whether completed usbser WriteFile means bytes reached the device (Linux aclose also waits TIOCOUTQ); adapter must keep numeric winerror and return partial counts on write timeout; read() should return early (pyserial ReadIntervalTimeout) — up to 100 ms latency otherwise; check pyserial close under a stuck thread; PortCandidate.device_key docstring is Linux-only.
Task W5: complete (commits e2cc061..79f9a27, review clean)
W0 notes (this machine): Windows 11 Home 25H2 build 26200.9711 (registry ProductName says "Windows 10 Home"), Microsoft account, S3 standby + hibernate + hybrid sleep + fast startup (no Modern Standby), Chrome and Thunderbird installed (App Paths), Edge, Spotify = Microsoft Store (SpotifyAB.SpotifyMusic_zpdnekdrzrea0), Windows Terminal 1.24.12741.0, git 2.44.0.windows.1, uv 0.13.4, Python 3.12.15; NO node/ccusage, NO codex, NO board; checkout in C:\Users\HARDPC\Desktop (not OneDrive). Sign-in-after-sleep setting: to ask the user.
Task W6: worktree .worktrees/windows-w6 (BASE 79f9a27); live check started. Probe scratchpad/w6_probe.py; listener log scratchpad/w6.log, poller scratchpad/w6_poll.log.
W6 LW5 first reading: unlocked session gives SessionFlags=0 (doc says 0 = WTS_SESSIONSTATE_LOCK) — mismatch, locked reading pending.
Task W6: W0 notes committed 8a4db47 on feat/windows-w6 (pushed). Session paused by the user 2026-10-21; probes stopped.
W6 live-check observations so far (not committed): poller saw SessionFlags=0 at every sample 20:54–21:09 (unlocked at least at the start); listener logged SESSION_UNLOCK at 21:29:35 with NO preceding SESSION_LOCK (lock happened while away, cause unknown: auto lock or the listener missing it) — redo LW1 with a deliberate Win+L. Next: resume LW1/LW5 (Win+L, ≥30 s, poller running), then LW2+LW7 (sleep ≥60 s), LW6 (LockWorkStation from pythonw), LW4 (needs a second account), LW8, LW3 last (sign-out ends the session). Pending user answers: sign-in-after-sleep setting; second account.
W6 probe and logs copied to .superpowers/sdd/2026-10-19-windows-daemon/w6-live/ (scratchpad is per session).
Task W6 live check 2026-10-22 (session 6): LW1 ✔, LW2 ✔ (LOCK before PBT_APMSUSPEND; sign-in after sleep required), LW5 ✔ (flags 1 unlocked / 0 locked; yesterday's 0 was a listener started while already locked), LW6 ✔. Committed 1de4405 (pushed).
- Ruling: LW7 accepted on a 16 s sleep (monotonic 16.15 s vs wall 16.06 s, GetTickCount64) — user declined a 60 s sleep ("lecimy dalej") — if wrong: boot_monotonic on Windows misses sleep time; checklist sleep can re-check.
- Ruling: LW4 not run (user did not confirm a second account, moved on); fallback WTS_CONSOLE_DISCONNECT → session_locked=True implemented — fail-closed — if wrong: a console disconnect without a later UNLOCK keeps the display redacted.
- Ruling: LW3 deferred to checklist item 3 (sign-out ends the agent's session); both WTS_SESSION_LOGOFF and WM_ENDSESSION(TRUE, ENDSESSION_LOGOFF→logged_out, else shutting_down; FALSE→None) are implemented — if wrong: one unused mapping.
- Ruling: LW8 (1 h idle) read from the still-running listener (pid 24160, scratchpad w6.log) at the checklist — none.
- Ruling: preflight for W7–W18 runs per task right before its dispatch (amends the setup ruling) — each Latitude task needs its own live check first — if wrong: a cross-task conflict surfaces one task later.

## Preflight scan (W6)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W6 self | files: session_logic.py, session_lock.py + two test files; fallback tests now = LW3 (WM_ENDSESSION ×2) and LW4 (CONSOLE_DISCONNECT) | consistent |
| W2↔W6 | W2 factory.py `session_lock` = lambda: None; W6 fills it | consistent |
| W3↔W6 | W3 item-level linux_only in tests/test_secrets.py (test_daemon_keeps_secrets, test_daemon_defaults_to_empty_secrets) waiting for W6 | carried: remove marks |
| W6↔W8 | #36 board checks belong to W8 | consistent |
Task W6: dispatched (BASE 1de4405, worktree .worktrees/windows-w6, implementer opus — deep review). Probes still running: listener pid 24160 + poller (scratchpad w6.log / w6_poll.log, session 605b236e).
Task W6: implementer DONE_WITH_CONCERNS (commit 7dc98ba; CI daemon 39812799753 4845 passed, daemon-windows 39812799986 3135 passed; test_secrets W6 marks lifted). Deep review dispatched (package review-1de4405..7dc98ba.diff).
Task W6: deep review — Spec ✅, Approved; probes: test_session_logic 5/5 (10 passed), real-window tests 5/5; report_detection/after_loss parity with Linux on start/loss/cancel; sink only via call_soon_threadsafe (:178, :257).
- Ruling: keep the failing guard fakes plus tests/helpers/platform.windows_session_unreadable() in three doctor tests (reviewer agreed) — stricter than an OSError fake — if wrong: future cross-OS doctor tests need the helper call.
Task W6: minor (deferred): WM_ENDSESSION posted async; logging_out may not be published before the process dies — checklist item 3 decides; fix would be a bounded Event wait in the wndproc.
Task W6: minor (deferred): sleeping=True survives a thread restart between suspend and resume (Linux re-reads PreparingForSleep); fail-closed.
Task W6: minor (deferred): stop() joins the thread on the loop thread (returns at once in practice).
Task W6: minor (deferred): thread.start() outside try — RuntimeError escapes as itself, not SourceFailure.
Task W6: minor (deferred): unknown initial flags still report wts=ok (reviewer accepts).
Task W6: minor (deferred): no test pins "not message-only" (GetParent==0, not visible).
Task W6: minor (deferred): ProcessIdToSessionId called for real in tests (not injectable).
Task W6: minor (deferred): string_at copies the whole WTSINFOEXW (user/domain) though docstring says nothing from the session is read; read only up to flags.
Task W6 checklist 2026-10-22 (user config %APPDATA%\zerknij\config.yaml: version 2 + display_usb off; daemon from worktree in user's terminal, auto mode denied background run):
- 1 ✔ Win+L → locked 19:17:19.181 (same ms as WTS event), unlock → active.
- 2 ✔ sleep: locked → suspending (+63 ms) → locked at resume → active after sign-in. LW7 confirmed: 73.748 s wall vs 73.750 s monotonic.
- 5 ✔ session.lock → lock 31 ms after request, locked follows. 7 ✔ doctor: "blokada: WTS: sesja 6, stan: odblokowana", "API daemona … wykrywanie blokady: wts=ok".
- 6 ✔ started while locked: unknown → locked from initial query, first snapshot locked, everything redacted; then active. Ctrl+C: logging_out → daemon_stopped.
- LW8 ✔: probe window alive since 16:36, events after sleep at 19:17–19:34.
- 4 not run (no second account; LW4 ruling).
- 3 pending: sign-out ends this Claude session. After it: read %LOCALAPPDATA%\zerknij\logs\zerknij.log for logging_out before the process ended, and scratchpad w6.log (this session's scratchpad 605b236e…) for WTS_SESSION_LOGOFF / WM_ENDSESSION. Then: update "Live check results" LW3/LW8 row, commit, merge feat/windows-w6 into feat/windows.
- Observation (not W6): doctor prints the ccusage_failed structlog warning line on the console before its output (node/ccusage missing; W14).
Task W6 checklist 3 (sign-out 19:35:52, Winlogon 7002 at 19:35:58): probe (pythonw) got only WM_QUERYENDSESSION lParam=ENDSESSION_LOGOFF; no WM_ENDSESSION, no WTS_SESSION_LOGOFF logged. Console daemon: last log line = start at 17:35:35Z, no logging_out. Results committed dc20e4b.
- Ruling: WM_QUERYENDSESSION → shutting_down=True (reversible), WM_ENDSESSION FALSE → shutting_down=False, TRUE mappings unchanged; the wndproc waits (bounded ~1 s) for the loop to apply QUERY/ENDSESSION changes before returning — the only message that reliably arrives is QUERYENDSESSION, and logged_out is irreversible while a sign-out can be cancelled — if wrong: a cancelled sign-out that sends no WM_ENDSESSION FALSE leaves the display redacted (logging_out) until the daemon restarts.
Task W6: checklist fix dispatched to the original implementer (FIX_BASE dc20e4b).
Task W6: checklist fix eda5846 (CI daemon 39824931222 4846 passed, daemon-windows 39824931364 3139 passed); scoped re-review dispatched (sonnet, package review-dc20e4b..eda5846.diff). Implementer concerns 1 and 3 already settled (ruling above; reviewer accepted 3).
Task W6: fix round 1/5 (1 addressed, 0 open — sign-out applied on WM_QUERYENDSESSION with bounded reply wait; commits dc20e4b..eda5846)
Task W6: minor (deferred): test_end_session_reply_wait_is_bounded asserts 0.15 < elapsed < 1.0 (timing-sensitive on loaded CI).
- Ruling: W6 sign-out re-test with a pythonw daemon (checklist 3 after eda5846) deferred to the final end-of-plan checklist — user: "Scalaj 6" — if wrong: logging_out on sign-out unverified end to end until then.
Task W6: complete (commits 79f9a27..eda5846, review clean, 1 fix round). feat/windows fast-forwarded to eda5846 and pushed.
## Unattended phase (user decision 2026-10-22)
User: do W7, W9–W13 now without the user; live checks that need the user and all end-of-task checklists collected into one final session. W8 (board), W14 (Node/ccusage), W15 (Codex CLI) wait. Visible probes allowed (test Task Scheduler task with a unique name removed right after, wt tabs, Chrome/Edge windows), cleaning up after.
- Ruling: each task's implementer runs the non-interactive live checks itself as step 1 and commits them; checks needing the user are marked "deferred to final checklist" and the plan's expected outcome is implemented; a fallback marked "ask" whose check cannot run unattended takes the plan's primary path and is listed for the final session — if wrong: rework after the final session.
- Ruling: tasks run sequentially (one implementer at a time) despite the plan's G3 parallel group — shared factory.py/guards_windows.py/platform_marks.py and the skill's no-parallel-implementers rule — if wrong: slower wall clock only.
## Preflight scan (W7)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W7 self | files: service_logic.py, service.py + 2 tests; guard for connect; acceptance names consistent with interfaces | consistent; LS4 battery cannot be exercised (desktop, no battery) → settings only |
| W2↔W7 | W2 factory `service` = None and doctor `logi` line; W7 fills service | consistent |
| W6↔W7 | both edit factory.py/guards_windows.py; W6 merged first | sequential, no conflict |
| W7↔W12 | LS5 result feeds W12's LL2 (apps surviving task end) | record LS5 |
| platform_marks | no WINDOWS_PENDING entries name W7, W9–W13 | — |
Task W7: dispatched (BASE eda5846, worktree .worktrees/windows-w7, implementer sonnet; runs LS1–LS5 itself with a ZerknijProbe task)
Task W7: implementer NEEDS_CONTEXT after live check (commit 0dc73ff docs, pushed). LS1 ✘: RestartInterval/RestartCount restart only on launch failure, never after the process exits non-zero, crashes or is End-tasked. LS2 ✔, LS3 ✔ (utf8_mode 1, no console, stdout None), LS4 settings ✔ (battery deferred), LS5: Stop+Run restarts, Stop does NOT kill the child tree (→ W12 LL2). ZerknijProbe removed.
Task W7: PARKED — LS1 fallback is "ask"; question posted to the user (Linux parity: Restart=on-failure RestartSec=3, unlimited, RestartPreventExitStatus=2). Continuing with W9 meanwhile.
## Preflight scan (W9)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W9 self | files stats.py + test_stats.py; stats_logic prefixes per LT2; acceptance names match interface | consistent; LT4 measurable unattended (own-process CPU) |
| W4↔W9 | W4 stats_logic pure (cpu/mem/disk/net/processes/describe); W9 adapter feeds it | carried: confirm psutil cpu_times fields (interrupt/dpc), disk pct half-up vs Linux df ceiling |
| W7↔W9 | both edit factory.py/guards_windows.py; W7 parked unmerged | rebase conflict only (line edits) |
Task W9: dispatched (BASE eda5846, worktree .worktrees/windows-w9, implementer sonnet)
Task W9: implementer DONE (commits 3735846 0327c84 145ce82; CI daemon 39979372269, daemon-windows 39979372266 green). LT1 no temp, LT2 ignore Loopback/Połączenie lokalne*/Local Area Connection*, LT3 C:, LT4 1.05%. W4 bug fixed: interrupt/dpc double-counted. Review dispatched.
Task W9: review — Spec ✅, Approved (W4 interrupt/dpc fix verified locally: user+system+idle = wall×CPUs).
Task W9: minor (deferred): plan's W4 text still says IGNORED_INTERFACE_PREFIXES = ("Loopback",).
Task W9: minor (deferred): "Połączenie lokalne*" prefix is UI-language dependent; a name-independent filter would be sturdier.
Task W9: minor (deferred): defensive except around process.info never triggers in real psutil.
Task W9: minor (deferred): per-process memory is rss (overstates grouped names); 0.26 s per read.
Task W9: checklist #39 deferred to the final session (Computer screen vs Task Manager, temperature card, doctor line).
Task W9: complete (commits eda5846..145ce82, review clean). feat/windows fast-forwarded to 145ce82 and pushed.
## Preflight scan (W10)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W10 self | media.py + test_media.py; media_logic per LM1; acceptance names match interface | consistent; LM1–LM3 need Spotify playing → implementer may launch Spotify and play a few seconds, then restore |
| W4↔W10 | W4 media_logic (pick_session, matches_player, COMMAND_METHODS, art ids); media_art._platform_art catches only MediaError/TimeoutError | carried: art() and watch must wrap every failure (OSError, WinRT) in MediaError |
| W10↔W11 | LM4 pywinrt + comtypes in one process | probe in W10 |
Task W10: dispatched (BASE 145ce82, worktree .worktrees/windows-w10, implementer opus — async WinRT threading)
## Session 2026-10-26
Task W10: previous implementer lost with the session (only the Foundation.Collections dep left uncommitted). Controller committed it 0e84e55 (pushed feat/windows-w10) and ran LM1–LM4 itself with the user present: all ✔, results committed a22ef03 (Store Spotify app id; events on pool threads; Next → media_properties_changed ×2 ~1 s; PNG thumbnails ~110–180 KB; commands True; pycaw+WinRT coexist; comtypes sys.coinit_flags note for W11).
Task W10: re-dispatched fresh implementer (BASE a22ef03, opus) for TDD implementation only (live check done).
Task W10: implementer dispatched in background (opus), guard ruling: tests/helpers/guards_windows.py gets a request_manager guard (kwdefaults, like session_lock_guard) — ground rule "no real buses in tests" and the factory now builds WindowsMediaControl — if wrong: one extra guard to remove.
Task W7: user decided LS1 (2026-10-26): repetition trigger every minute with IgnoreNew (plan's fallback). Ruling for the W7 dispatch: logon trigger gets Repetition Interval PT1M, no Duration (indefinite), StopAtDurationEnd false; keep RestartInterval/RestartCount for launch failures; MultipleInstances IgnoreNew; checklist 2 → back within ~1 min, checklist 3 → retries every minute (no "three attempts then stopped"), doctor still shows last result 0x00000002; implementer verifies the repetition on a logon trigger with a ZerknijProbe task first and records it under W7 LS1 — if wrong: the repetition variant does not fire on a logon trigger and needs a separate time trigger.
Task W10: implementer DONE_WITH_CONCERNS (adfee68; CI daemon 40383064953, daemon-windows 40383064767 green). Concerns: no-session command message 'SMTC: odtwarzacz nie działa' chosen; failed/oversize thumbnail → track without art; windows_session_unreadable now also fails SMTC (name).
Task W10: review dispatched (opus, package review-a22ef03..adfee68.diff).
Task W10: review — Spec ✅, Approved (opus). ⚠️ bytes(IBuffer) follows length (reviewer checked; LM2 read all bytes).
Task W10: minor (deferred): short-stream / zero-size / oversize-close paths in _read untested.
Task W10: minor (deferred): no test for event coalescing during an in-flight read.
Task W10: minor (deferred): thumbnail re-read + sha256 on every playback/sessions change (~110–180 KB).
Task W10: minor (deferred): add_*_changed raising on a closing session ends the watch (UNAVAILABLE + retry) instead of None.
Task W10: minor (deferred): test_is_a_media_control asserts nothing at runtime.
Task W10: minor (deferred): tests/helpers/platform.py windows_session_unreadable now also fails SMTC; name too narrow.
Task W10: minor (deferred): new text NOT_RUNNING "SMTC: odtwarzacz nie działa" not in the plan (race-only path).
Task W10: checklist #40 deferred to the final session.
Task W10: complete (commits a22ef03..adfee68, review clean). feat/windows fast-forwarded to adfee68 and pushed.
Task W7: force-push of the rebased task branch approved by the user (0dc73ff → 122c33b; 643eaf7 = rebased 0dc73ff, 122c33b orders the plan sections).
- Ruling: W7 triggers = logon trigger (current user) AND registration trigger (TASK_TRIGGER_REGISTRATION 7), both with Repetition Interval PT1M, no Duration, StopAtDurationEnd false; MultipleInstances IgnoreNew; RestartInterval PT1M/RestartCount 3 kept for launch failures — a logon trigger's repetition only starts at the next logon, so after `install-service` a crash would stay down until then; the registration trigger starts the repetition at install — if wrong: an extra trigger to drop; or the registration trigger's repetition does not survive reboot (logon trigger covers that).
Task W7: dispatched fresh implementer (BASE 122c33b, sonnet; previous implementer lost with the old session; report appended to task-W7-report.md).
Task W7: implementer DONE (be816a8 probe docs: registration start <1 s, back <30 s after kill, exit-1 restarted each minute, no 2nd instance; e17f949 impl; CI daemon 40389026801, daemon-windows 40389026473 green). Concerns: windows_session_unreadable also fails Task Scheduler connect; hresult via exc.args[0]; COM calls sync on calling thread.
Task W7: review dispatched (sonnet, package review-122c33b..e17f949.diff).
Task W7: review — Spec ❌, Needs fixes (sonnet): Important: _hresult reads args[0] = DISP_E_EXCEPTION 0x80020009 for late-bound dispatch errors; real scode in args[2][5] (reviewer reproduced with real GetTask) → missing task shows "niedostępny" instead of "brak zadania"; fake's com_error shape hides it.
Task W7: minor (deferred): self._user() outside try (pywintypes.error not wrapped).
Task W7: minor (deferred): registration trigger starts the task async; install's Stop(0) may kill the just-started instance before Run (harmless per probe).
Task W7: minor (deferred): diagnose() runs sync COM inside the doctor coroutine.
Task W7: minor (deferred): check_detail treats state 2 (w kolejce) as ✘ (brief-conformant).
Task W7: fix round 1 dispatched to the original implementer (FIX_BASE e17f949).
Task W7: fix 44baf46 (com_hresult decodes dispatch shape; real GetTask → 0x80070002 → 'brak zadania'; CI daemon 40390226015, daemon-windows 40390226044 green); scoped re-review dispatched.
Task W7: fix round 1/5 (1 addressed, 0 open — COM hresult decoded from dispatch excepinfo; commits e17f949..44baf46)
Task W7: checklist #37 deferred to the final session (items 2–3 per the repetition ruling).
Task W7: complete (commits 122c33b..44baf46, review clean after 1 fix round). feat/windows fast-forwarded to 44baf46 and pushed.
## Preflight scan (W11)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W11 self | microphone.py + test_microphone.py; factory; acceptance names match interface; Files list lacks guards_windows.py | ruling: add a guard on endpoint_factory (kwdefaults, like media_guard) — factory builds it by default |
| W10↔W11 | LM4/LMic2: comtypes MTA via sys.coinit_flags before first import; WinRT on loop thread | consistent; coinit set in microphone.py module before importing comtypes |
| Linux microphone ↔ W11 | Microphone Protocol: changes() async CM yielding once per burst; errors constant-only | implementer mirrors platform/linux/microphone.py contract |
Task W11: controller ran LMic1–LMic2 with the user (worktree .worktrees/windows-w11 from feat/windows 44baf46): SetMute from another process → on_notify on COM pool threads; mmsys.cpl mute and default-device change not observed (user said go on) → deferred to final checklist; no mic key; LMic2 ✔. Committed + pushed.
- Ruling: LMic1's Windows-UI mute and default-device notification unverified live; plan design implemented as written — user chose to move on — if wrong: the final checklist shows no board update on Windows mute/device change and the callback path needs rework.
Task W11: dispatched (BASE 225fcd5, opus, worktree .worktrees/windows-w11).
Task W11: implementer DONE_WITH_CONCERNS (a714033; CI daemon 40395023469, daemon-windows 40395023498 green). Deviation: pycaw/comtypes in new platform/windows/core_audio.py imported only on the COM thread (main thread already STA via pythoncom from W7). Concerns: core_audio.py untested (one real read-only run), Windows-UI mute/device change unverified, COM calls without timeout. Review dispatched (opus).
Task W11: review — Spec ✅ (core_audio deviation sound and complete), Needs fixes (opus): Important: default-device MMNotificationClient registered on the endpoint's enumerator and dropped with it → after device loss or any failed call during a watch nothing is registered; recovery only via the source's 30 s check read.
Task W11: minor (deferred): burst tests fire before anext waits; coalescing sleep untested except one test.
Task W11: minor (deferred): sys.coinit_flags = 0 is process-global and never restored (future lazy pythoncom import on another thread would go MTA).
Task W11: minor (deferred): comment microphone.py:168-169 describes COM init order backwards (one unbalanced init, harmless).
Task W11: minor (deferred): _reacquire churn up to 3× per default change (one notification per role); filter role eMultimedia.
Task W11: minor (deferred): root CLAUDE.md Windows guard list lacks microphone and Task Scheduler guards.
Task W11: fix round 1 dispatched to the original implementer (FIX_BASE a714033).
Task W11: fix 84b3fa7 (notifier on its own COM-thread enumerator via notifier_factory; failed call → immediate re-acquire; eCapture+eMultimedia filter; comment fixed; CI daemon 40397203053 green, daemon-windows 40397202919 green on rerun). Scoped re-review dispatched.
Task W6: flaky (deferred, carried to final review): daemon-windows failed once in test_session_lock.py::test_thread_error_ends_run — 'zerknij-session-lock' thread still alive (thread-error path does not join); passed on rerun.
Task W11: fix round 1/5 (2 addressed, 0 open — notifier owned by the COM thread for the watch period; eMultimedia filter + comment; commits a714033..84b3fa7)
Task W11: minor (deferred): failed call + queued request → one redundant unwatch/acquire/watch cycle.
Task W11: minor (deferred): BaseException from endpoint.watch (test guard only) keeps the add frame's notifier alive past CoUninitialize.
Task W11: checklist #41 deferred to the final session (incl. Windows-UI mute and default-device change from LMic1).
Task W11: complete (commits 225fcd5..84b3fa7, review clean after 1 fix round). feat/windows fast-forwarded to 84b3fa7 and pushed.
## Preflight scan (W12)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W12 self | launcher.py + test_launcher.py; factory; acceptance names match interface; Files list lacks guards_windows.py | ruling: guard defaults for popen/processes/read_registry (kwdefaults, like other guards) unless the existing Popen guard already covers popen |
| W4↔W12 | W4 launcher_logic (cmd_safe, same_process, merge_path, pick_browser) + AppLauncher.browser_command | consistent |
| W7↔W12 | LS5: Task Scheduler End does not end the child tree | LL2 expected to pass without CREATE_BREAKAWAY_FROM_JOB; verify with a probe task |
| W12↔W13 | W13 terminal builds on launcher's detached start | W13 after W12 |
Task W12: dispatched (BASE 84b3fa7, sonnet, worktree .worktrees/windows-w12; implementer runs LL1–LL3 itself with a unique probe task, cleans up).
Task W12: implementer DONE_WITH_CONCERNS (f29bcf8+2934d3e live docs: Chrome/Edge HKLM only; detached child survives End and crash, job allows silent breakaway; Spotify.exe, DESKTOP-CVPD676\HARDPC, 254/384 usernames None → not the user's; c305fc8 impl; CI daemon 40400401566, daemon-windows 40400401498 green). Concerns: .cmd under DETACHED_PROCESS may open console windows (CREATE_NO_WINDOW untested); % in .cmd path expanded; extra helpers merge_env/same_user/cmd_command + OSError text 'Nie udało się uruchomić programu <name>'; process_list_guard added. Review dispatched.
Task W12: review — Spec ✅, Approved (sonnet).
Task W12: minor (deferred): % in the resolved .cmd path is expanded by cmd (cmd_safe checks args only) — one-line fix + test.
Task W12: minor (deferred): cmd_command uses literal "cmd.exe" (CreateProcess search order); use COMSPEC / System32 path.
Task W12: minor (deferred): .cmd under DETACHED_PROCESS may flash console windows (CREATE_NO_WINDOW untested) — checklist.
Task W12: minor (deferred): dropped running Popen → ResourceWarning under -X dev; keep a ref or comment.
Task W12: minor (deferred): test cleanup `killing` kills os.getppid() — kills pytest itself with a non-shim interpreter.
Task W12: minor (deferred): empty USERNAME silently disables skip_if_running.
Task W12: minor (deferred): _expand uses os.path.expandvars ($VAR forms) instead of ExpandEnvironmentStrings.
Task W12: minor (deferred): obscure unpack in test_launch_finds_the_program_in_the_path_of_env.
Task W12: minor (deferred): = , ; split batch parameters (cmd_safe design from W4) — document.
Task W12: checklist #42 deferred to the final session.
Task W12: complete (commits 84b3fa7..c305fc8, review clean). feat/windows fast-forwarded to c305fc8 and pushed.
## Preflight scan (W13)
| Pair / task | Produces vs consumes | Found |
|---|---|---|
| W13 self | terminal_logic.py + terminal.py + 2 tests; factory "terminal through the launcher in use"; terminal.py docstring; acceptance names match interfaces | consistent; Files lack guards_windows.py → ruling: WindowsTerminal's processes default is covered by a kwdefaults guard (or reuse process_list_guard pattern) |
| W12↔W13 | WindowsLauncher.launch (which, detached, DEVNULL, early-exit check) used for wt.exe; App Execution Alias resolution via shutil.which | LWT3 checks wt.exe resolution from a task |
| W13 live check | plan says "a test macro in the user's config" | Ruling: probes call WindowsLauncher/wt directly (no user config edit), in a named window `-w zerknij-probe` instead of `-w 0` so the user's own window (possibly this session's) gets no tabs; LWT3 via a unique probe task like W12 — if wrong: `-w 0` behaviour itself unverified until the checklist |
Task W13: dispatched (BASE c305fc8, opus, worktree .worktrees/windows-w13; implementer runs LWT1–LWT3 itself).
Task W13: implementer DONE_WITH_CONCERNS (14dcdfd+820e666 live docs: `\;` per `;`, title kept without suppress, parent WindowsTerminal.exe, marker verbatim, wt.exe from a task OK; 90176de impl; 7ed8089 CLAUDE.md guard note; CI daemon 40403374801 green, daemon-windows 40403374775 green after 1 rerun). Concerns: zerknij-probe window left for the user; tab title changeable by programs; cwd name starting with '-' as --title untested; -w 0 untested; second flaky test.
Task W6: flaky (deferred, carried to final review): test_session_lock.py::test_thread_death_reports_unavailable_and_keeps_lock — session thread still alive (second flaky test in the file).
Task W13: review dispatched (sonnet).
Task W13: review — Spec ✅, Needs fixes (sonnet): Important: tab title / cwd starting with '-' passed as separate tokens (--title <name>, -d <cwd>) — unprobed, untested.
Task W13: minor (deferred): running_markers requests username for every process (polled every 0.1 s up to 5 s); fetch username only for powershell.
Task W13: minor (deferred): guards_windows.py:283 mis-wrapped 134-char docstring line.
Task W13: minor (deferred): os.environ.get("USERNAME", "") duplicated in launcher.py and terminal.py.
Task W13: minor (deferred): markers_in matches literal -Command only; add a comment.
Task W13: fix round 1 dispatched to the original implementer (FIX_BASE 7ed8089).
Task W13: fix 93885b9 (LWT4 probe: '-foo' and '-d' folders work as separate tokens; no code change, test + docstring + plan row; CI daemon 40405585358 green, daemon-windows 40405585258 red twice in W6 test_thread_death_reports_unavailable_and_keeps_lock (+ test_frames timing once)). Controller reran daemon-windows a third time; scoped re-review dispatched.
- Ruling: W6 flaky session-lock tests (run raises without joining the message thread; tests assert session_threads()==[] immediately) are NOT fixed inside W13 — out of scope and the user is wrapping up; fix as a separate W6 follow-up next session (join the thread in run, or wait_until in the tests) — if wrong: daemon-windows stays flaky, each task needs reruns until fixed.
Task W13: fix round 1/5 (1 addressed, 0 open — LWT4 probe: dash-leading title/folder fine as separate tokens; test added; commits 7ed8089..93885b9)
Task W13: flaky (deferred): usblink/test_frames.py::test_two_megabyte_frame_is_fast[zeros-1.0] 2.39 s vs 1 s on windows-latest.
Task W13: checklist #43 deferred to the final session (incl. -w 0 behaviour; user closes the zerknij-probe window).
Task W13: complete (commits c305fc8..93885b9, review clean after 1 fix round; daemon-windows green on attempt 3 of 40405585258). feat/windows fast-forwarded to 93885b9.
## Session end 2026-10-26
State: feat/windows = W0–W7, W9–W13 merged and pushed. Next: W6 flaky session-lock tests (join the thread in run / wait_until), then W8 (needs the board on USB), W14 (Node + ccusage), W15 (Codex CLI), W16, W17 (user), W18. All end-of-task checklists (W6 sign-out with pythonw, W7, W9–W13) wait for the final session with the user. Ledger copied into the repo as daemon/docs/superpowers/plans/2026-10-19-windows-daemon.progress.md (user works on several machines; push everything).
## Session 2026-10-31 (the Latitude, DESKTOP-GQ2VCJ5, board on COM5)
Setup: uv 0.13.6, Node 26.13.0 + ccusage, GitHub CLI (already logged in), global git identity Dudeldel; worktree .worktrees/windows on feat/windows (checked out with core.autocrlf=false). Full suite green locally (3266 passed) before changes. Latitude notes added under W0 in the plan (Modern Standby, DelayLockInterval 900, no Windows Terminal, no Thunderbird).
Task W6 follow-up: 94da45d — run joins the message thread after it reports its end; deterministic test (slow thread return) red before, green after; 0/25 local failures before the fix (CI runner only).
- Note: the three GitHub workflows are disabled_manually (no runs since 2026-10-26); not re-enabled without the user. Linux half of the full check therefore unverified for 94da45d..; asked the user.
Task W8: live check LP1–LP4 (cc9c61e, d96d55c). LP2 ✘ as planned: pyserial defaults reset the board at every close (usbser drops DTR before RTS) → open with DTR and RTS cleared before open(). LP3: codes as planned, but only in pyserial's messages → serial_logic.winerror_in. LP4: 0.56 MiB/s (board/USB FS bound), pong ≤ 3.89 s under 2 MiB art (timeout 5 s) — reported to the user.
Task W8: implemented 968d177 (WindowsSerialPorts, PyserialPort with own overlapped WriteFile, SetCommTimeouts MAXDWORD/MAXDWORD/100; comports_guard; factory). Deep review (opus subagent): Needs fixes — Important: write timeout made the stream depend on usbser's unmeasured partial count → fixed 470a969 (no write timeout; NULL byte count; close port when the bridge fails; pipe tests on a real Serial, pending-write failure, SetCommTimeouts failure). Full suite 3293 passed, mypy/ruff clean.
Task W8 checklist (separate daemon instance, scratchpad config, api 127.0.0.1:18765): 1 doctor ✔ "ekran USB: podłączony: COM5, firmware 4d8c272"; 3 ✔ busy while another process held COM5 (usb_display_port_error kind=busy), connected 2 s after release. Pending with the user: 1 (board shows data), 2 replug, 4 (#36 Win+L, Modern Standby sleep, sign-in-after-away value), sign-out/switch user and 5 (End task) at the final session. Re-run LP4 through 470a969 after the user's checks.
Task W8 checklist with the user: 1 ✔, 2 ✔ (replug 4 s), 4 Win+L ✔. 4 sleep ✘ at first: Modern Standby sends PBT_APMSUSPEND only to windows registered with RegisterSuspendResumeNotification (probe ms_power_probe.py) → fix eb1b54e (W6 follow-up, tests: registration, real registration, failure not fatal) → verified with two lid closes (suspending at lid close; locked until sign-in after a locked sleep). User does not know the "If you've been away" value; Windows required no sign-in after short sleeps.
Task W8: complete except checklist sign-out/switch user and item 5 (final session).
Found: W9 system stats burn 25–50% of a core on the Latitude: 146 of 297 processes deny the fast path and psutil falls back to a full NtQuerySystemInformation snapshot per process (~5 ms each; one read ~0.6 s idle). Proposed: one snapshot for all processes. Also slows the suite (test_two_megabyte_frame_is_fast failed while an instance with `system` ran).
Task W9 follow-up (user: Windows only; Linux reads /proc linearly and stays as it is): processes from one NtQuerySystemInformation(SystemProcessInformation) snapshot instead of psutil.process_iter — parse in stats_logic.parse_process_snapshot (pure, x64 offsets, bounds-checked), read_process_snapshot in stats.py (injected as read_processes, guard default `list`). Live: 289 processes in 12 ms (psutil 0.63 s); values equal to psutil except names psutil special-cases (Secure System, MemCompression → Memory Compression) and pid 0/4 create time (boot time instead of 0; pid 0 skipped). Daemon instance with `system`: 0.36 s CPU per 20 s (was ~2.7 s per 5 s). Full suite 3299 passed.
Note from the user: the board lags on one screen (probably the computer stats screen, render on the ESP32) — separate display issue, not looked at yet.
Setup 2026-10-31: Thunderbird 159.0 (en-US, winget, HKLM App Paths) installed for W16; no account configured yet.
Task W14: live check LC1–LC4 (9548336): Claude Code runs hooks in Git Bash; PowerShell form ✔ ~650 ms (sh+curl under Git Bash 312 ms, recorded as the alternative); credentials ✔; node + ccusage cli.js ✔; no GPO execution policy.
Task W14: implemented 308901c — platform/hook_script.py (+ linux/windows backends; Linux texts verified byte for byte against the pre-W14 code by exec on this machine; Windows script with a UTF-8 BOM for PowerShell 5.1), claude hooks/checks/config delegate, platform.paths.ccusage_command, core/projects PurePath; W14 entries removed from WINDOWS_PENDING; tests ported (tests/helpers/processes.py, Python ccusage fakes, check_mode on Linux only, mode/symlink/sh tests linux_only with Windows counterparts, real_powershell fixture for tests/platform/windows/test_hook_script.py). Full suite 3483+ passed on Windows, mypy (win32) clean, mypy --platform linux only the missing dbus_fast.
- Ruling: test_timeout_kills_descendant_that_outlives_exited_child is linux_only — Windows kill_group walks the tree and cannot reach a descendant orphaned before the kill (no process groups); a Job Object would — carry to W15 (codex app-server spawns children) — if wrong: an orphaned ccusage grandchild survives a timeout on Windows.
- Ruling: test_cancel_kills_and_reaps waits for the pid on Windows (the recorded pid is the venv launcher's child, TerminateProcess is asynchronous) — the leader itself is reaped on return.
Task W14: review dispatched (subagent). Checklist #44 pending: installs hooks into the user's real %USERPROFILE%\.claude\settings.json — ask the user first.
Task W14: review Approved; fixes b58c8cd (no redirects, no Expect: 100-continue, typographic single quotes doubled; tests with empty stderr, redirect and silent-peer cases).
Task W14: checklist #44 ✔ (user confirmed on the board: session working, "needs input", limits and ccusage on the Agents screen). doctor's limits 429 is doctor's own call right after the daemon's fetch on unlock, not a daemon problem. Hooks stay installed in the user's real settings.json (backup settings.json.bak-20261031-233641), pointing at the session scratchpad script — reinstall against the service at W18 (or uninstall). W14 done.
Setup 2026-11-01: Codex CLI 0.166.0 installed by the user (OpenAI installer, native codex.exe in %LOCALAPPDATA%\Programs\OpenAI\Codex\bin, on the user PATH), logged in. Thunderbird account configured by the user (for W16).
GitHub Project "Road to public": #36 #37 #41 #43 #44 moved Todo → In Progress (gh token got the `project` scope); nothing closed (closing at W18 after merge, "Done on main (sha)").
Task W15: live check LX1–LX4: Codex runs hook commands as `powershell.exe -NoProfile -Command <command>` (PowerShell syntax; `command` required, `command_windows` alone breaks the whole hooks.json); chosen command `& ([scriptblock]::Create([IO.File]::ReadAllText('<script>'))) Stop` (0.36 s vs 0.59 s nested -File); daemon socket is AF_UNIX at the same path, absent while the TUI runs, Python has no AF_UNIX on Windows → hooks only, doctor "pominięto"; bare `codex` works; app-server has no descendants on Windows, nothing left after kill_group.
Task W15: implemented 33a1551 — platform/hook_script.native_hook_command (Linux = sh command; Windows = `& ([scriptblock]::Create([IO.File]::ReadAllText('<script>'))) <event>`), codex hooks/checks delegate, paths.codex_hook_script via script_name, platform/sockets.unix_socket_clients (watcher and doctor's daemon probe only where true), W15 entries removed from WINDOWS_PENDING (now empty); watcher/daemon socket/sh tests linux_only with Windows counterparts (real PowerShell runs the installed entries as Codex does); fake codex uses hook_command and runs with -P (tests/helpers/platform.py shadowed stdlib platform). Full suite 3650 passed on Windows.
Task W15: review (subagent) — no correctness findings (probed paths with $ ` % ; & quotes ‘‛‚’' and non-ASCII through the real PowerShell; Linux bytes identical to 33a1551^). Gap TRUST_CWD "\\" settled live (doctor "zaufane (7)"); test brittleness for a quote in tmp_path fixed. Known limit: ConstrainedLanguage (AppLocker/WDAC) would block the scripts (Claude's too).
Task W15: fix 926400d — CLI output errors=backslashreplace (codex-hooks install piped failed on ✘ under cp1250).
Task W15: checklist ✔ (user: needs input and Codex limits on the board). Codex hooks stay in the user's real ~/.codex/hooks.json pointing at the scratchpad script — reinstall against the service at W18. W15 done.
Task W17: LD1 run by me (no user needed): unpackaged process gets UserNotificationListener access Allowed and can poll toasts (get_notifications_async), but NotificationChanged subscription fails (needs package identity) → Outcome B possible as a polling monitor. User first chose to build it now, then deferred it (no Discord message to verify the Windows toast format). Outcome A: test_no_notification_monitor_so_discord_is_disabled; docs line via the W16 docs agent; GitHub issue for the polling monitor.
User decisions 2026-11-01: finish fast; W16 docs written by a background agent; merge after enabling the daemon and daemon-windows workflows for ONE run on feat/windows (then disable again).
Task W18 (2026-11-02, pc30): feat/windows already on main (887da38, merged 2026-11-01). User decision: skip the final session; the pending checklist items stay unverified (docs/verification.md says so). Full check green on pc30 (ruff, mypy, node --test 182, pytest 4885 passed on 3.12.13 and on 3.12.3). pc30: `uv sync`, `zerknij install-service`; doctor unchanged (only live usage numbers). Not done on Windows: switching that checkout to main, `install-service` from it, reinstalling the Claude/Codex hooks against the service (they point at a session scratchpad script) and removing the windows-* worktrees. Closed #35–#47, then #34; Project items set to Done. #99 (Discord polling monitor) and #57/#58 (installer) stay open.
