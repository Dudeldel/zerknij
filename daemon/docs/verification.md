# Manual verification

Checklist run at the end of every stage on the target machine (spec §15). In the "Result" column write the date and ✔ or a description of the problem. The recorded results come from two machines: a desktop (Ubuntu 22.04, GNOME 42) and a laptop (Ubuntu 24.04, GNOME 46). Texts the daemon prints or the display shows are quoted in Polish as they appear.

## M1: core + lock

Preparation: service installed (`uv run zerknij install-service`), `uv run zerknij watch session` running in a separate terminal.

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | every item with ✔ | 2026-10-01 ✔ (logind=ok, gnome=ok in the service) | 2026-10-01 ✔ (first `doctor` right after `install-service`: ✘ "API daemona" with logind=unavailable, gnome=unavailable in an `active` session, because `health` predates the first read; after a few s ✔ logind=ok, gnome=ok) |
| 2 | `uv run zerknij state` | `session.data.state = "active"`; `clock` with the current minute and the weekday in Polish; `weather` with a temperature; `health.session_detection = {"logind": "ok", "gnome": "ok"}` | 2026-10-01 ✔ (czwartek, 20.1 °C, `{logind: ok, gnome: ok}`) | 2026-10-01 ✔ (czwartek 18:15, 18.3 °C cloudy, `{logind: ok, gnome: ok}`) |
| 3 | Super+L | in `watch` a snapshot with `"state": "locked"` within ≤ 1 s of the key press | 2026-10-01 ✔ (`LockedHint` signal → `locked` snapshot: 1 ms) | 2026-10-01 ✔ (GNOME 46: `LockedHint` 18:16:23.858 → `locked` snapshot 23.859, about 1 ms; `ActiveChanged(true)` 0.77 s after `LockedHint`) |
| 4 | `sleep 15; uv run zerknij action source.refresh '{"topic": "weather"}' > /tmp/ds-locked.json`, Super+L within 15 s, unlock after 20 s, then `cat /tmp/ds-locked.json` | `"code": "locked"` | 2026-10-01 ✔ (`"code": "locked"`, exit code 1; action called after the lock was detected instead of `sleep 15`) | 2026-10-01 ✔ (`"code": "locked"`, exit code 1; action called after the lock was detected instead of `sleep 15`) |
| 5 | After unlocking in step 4 | in `watch` a snapshot with `"state": "active"`; in `journalctl --user -u zerknij` new reads right after unlocking | 2026-10-01 ✔ (`active`, weather refreshed 0.14 s after unlocking) | 2026-10-01 ✔ (`active` 3 ms after `LockedHint: false`, weather refreshed 0.20 s after unlocking) |
| 6 | `systemctl suspend`, wake up, unlock | `suspending`, `locked`, `active` in turn | 2026-10-01 ✔ (`suspending` → `locked` → `active`; weather refresh right after waking: `ConnectError`, the network was not up yet, rescued by the refresh on unlock) | not done on this machine (requires presence at the laptop; same logind path as on the desktop) |
| 7 | Log out and log in again | `watch` shows `logging_out`, then `# rozłączono, kod 4001`; after logging in `systemctl --user is-active zerknij` gives `active` | 2026-10-01 ✔ (logout 16:00:54: `logging_out` and stop in 13 ms; after login 16:01:03 `active` without a manual start. 4001 in `watch` confirmed on the restart in step 8, same SIGTERM path) | not done on this machine (logout ends the session; SIGTERM path confirmed in step 8: `logging_out` and code 4001) |
| 8 | `systemctl --user restart zerknij` and immediately `uv run zerknij state weather` | `stale` with the message "Dane z poprzedniego uruchomienia", `ok` shortly after | 2026-10-01 ✔ (`stale` "Dane z poprzedniego uruchomienia" after 0.15 s, `ok` after 0.31 s; on restart `watch` got `logging_out` and code 4001) | 2026-10-01 ✔ (`stale` "Dane z poprzedniego uruchomienia" after 0.42 s, `ok` after 0.62 s; `watch` got `logging_out` and code 4001) |

## M2: Atlassian

Preparation (user steps U1–U4 from the M2 plan, described in `docs/setup.md`, section "Atlassian (M2)"): Atlassian tokens, `~/.config/zerknij/secrets.yaml` (0600), the `atlassian` section (`jira`, `bitbucket`, `dev_repo`, `branch`) in `config.yaml`, then `systemctl --user restart zerknij` and `uv run zerknij watch jira bitbucket` in a separate terminal. First the dev machine (service from the M2 worktree), after merging to `main` the desktop.

| # | Step | Expected | Result (dev machine) | Result (desktop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | every item ✔, including `sekrety`, `Jira: statusy`, `Jira`, `dev_repo`, `Bitbucket` | | ✔ 2026-10-02: every item ✔ (Jira through api.atlassian.com, scoped token) |
| 2 | `uv run zerknij doctor --discover-repos` | item `Bitbucket: repo z review (30 dni)`; repos outside the config added to `atlassian.bitbucket.repos` or deliberately skipped (note which) | | ✔ 2026-10-02: reviews in one repo only, all in `bitbucket.repos` |
| 3 | `uv run zerknij state jira` and in Jira the search `assignee = currentUser() AND status IN ("Draft", "To Dev", "In Dev") ORDER BY updated DESC` | the same keys in the same order (first 20), the same statuses; `counts` matching the number of results in Jira | | ✔ 2026-10-02: 20 keys in the same order and with the same statuses as the Jira search; `counts` 29/3/0 = 32 results |
| 4 | `uv run zerknij state bitbucket` and in Bitbucket "Pull requests → Reviewing" | the same PRs for the repos from `atlassian.bitbucket.repos`; `my_state` matching whether you approved the PR or requested changes | | ✔ 2026-10-02: the same 2 PRs, `my_state: approved` matching |
| 5 | In `config.yaml` temporarily `atlassian.jira.statuses: ["Draft", "ToDev", "In Dev"]`, `systemctl --user restart zerknij`, `uv run zerknij state jira`, `uv run zerknij doctor`; then restore the name and restart | `error.kind = "config"`, message with `"ToDev" (najbliższe: "To Dev")`; in `doctor` ✘ `Jira: statusy` with the same message; `ok` after restoring | | ✔ 2026-10-02: `stale`, `error.kind = "config"`, `"ToDev" (najbliższe: "To Dev", "To Do")`; ✘ `Jira: statusy` in `doctor`; `ok` after restoring |
| 6 | `uv run zerknij action jira.open '{"key": "<key from step 3>"}'` | Chrome opens that ticket | | ✔ 2026-10-02 |
| 7 | `uv run zerknij action bitbucket.open '{"id": "<id from step 4>"}'` | Chrome opens that PR | | ✔ 2026-10-02 |
| 8 | In `atlassian.dev_repo` on a branch with a ticket key: `uv run zerknij action branch.open_ticket` and `uv run zerknij action branch.open_pr` | the ticket from the branch opens; the branch's PR or the "new PR" page with the branch selected | | ✔ 2026-10-02: `dev_repo` temporarily on a worktree with the ticket branch (branch taken by the worktree); ticket and the branch's existing PR opened |
| 9 | On a test ticket: `uv run zerknij action jira.transitions '{"key": "<key>"}'`, then `uv run zerknij action jira.transition '{"key": "<key>", "transition_id": "<id>"}'`; finally revert the transition in Jira | new status visible in Jira (M2 criterion); note after how many seconds `watch` showed the new status in the `jira` topic (up to 60 s is normal) | | ✔ 2026-10-02: new status in Jira, in the `jira` topic after 3.3 s |
| 10 | `sleep 15; uv run zerknij action jira.open '{"key": "<key>"}' > /tmp/ds-m2-locked.json`, Super+L within 15 s, unlock after 20 s, then `cat /tmp/ds-m2-locked.json` | in `watch` `jira` and `bitbucket` as `redacted` with `{"count": N}` (N = number of tickets and PRs); action with `"code": "locked"`; nothing opened | | ✔ 2026-10-02: action `locked`, nothing opened; `jira` `{"count": 32}` (all matching tickets, not the 20 in the topic), `bitbucket` `{"count": 2}`; no `summary`, `title`, `url` or ticket keys in the message |
| 11 | `read -rs T` (paste the first 12 characters of the Jira token, Enter), `journalctl --user -u zerknij --since today \| grep -cF "$T"`; the same for the Bitbucket token; `unset T` | `0` for both | | ✔ 2026-10-02: `0` for both |
| 12 | `chmod 644 ~/.config/zerknij/secrets.yaml && systemctl --user restart zerknij; sleep 2; systemctl --user status zerknij`, then `chmod 600 ~/.config/zerknij/secrets.yaml && systemctl --user restart zerknij` | with 644 the service is `failed`, the log has `ma uprawnienia 644; wymagane 600`; with 600 `active` | | not done (the user considered it working) |
| 13 | (if it happens during verification) a new ticket assigned to you or being added as a reviewer | in `watch` a `new_item` event with `topic: jira` or `bitbucket` within one interval (60 s / 120 s) | | ✔ 2026-10-02: ticket assigned meanwhile, `new_item` with `topic: jira` after about 35 s |

## M3: Google

On both machines, each after switching the service to M3: first on the dev machine, then on the desktop after merging M3 to `main`. All Google topics on the `work` account. Preparation: `uv run zerknij watch chat calendar tasks` in a separate terminal.

| # | Step | Expected | Result (dev machine) | Result (desktop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | ✔ for `google (work)`, `kalendarz`, `chat`, `tasks` | | ✔ 2026-10-02: `google (work)`, `kalendarz`, `chat` (173 spaces), `tasks` (1 list) ✔ |
| 2 | `uv run zerknij state chat` and Google Chat in the browser | `unread_total` and the numbers on conversations matching Chat; senders with names (or `Nieznany` where the recording from task 3 showed empty fields) | | ✔ 2026-10-02: `unread_total` 8, two rooms with 4 each, matching Chat; senders with names |
| 3 | Someone sends a DM | in `watch` within ≤ 60 s a `new_item` event with `topic: chat` and the conversation in `spaces`; after reading in Chat it disappears within ≤ 60 s | | ✔ 2026-10-02: messages in a room gave `new_item` with `topic: chat`; after reading, the room disappeared on the next read. A DM read before 60 s passed did not appear (consistent with the read interval) |
| 4 | `uv run zerknij state calendar` and Google Calendar | meetings with Meet from the next 24 h; declined and all-day ones absent; `ongoing` on a running one | | ✔ 2026-10-02: test meeting with Meet visible (`accepted`, `meet_url`), no other Meet meetings in 24 h |
| 5 | Test meeting with Meet in about 7 min, then `uv run zerknij action source.refresh '{"topic": "calendar"}'` | `meeting.soon` with `starts_in_s ≈ 300` at T−5 min and `≈ 60` at T−1 min, each once; with Super+L the event has only `starts_in_s` | | ✔ 2026-10-02: `starts_in_s` 300 at T−5 and 60 at T−1, each once. Super+L variant unchecked (locked a few s after T−1) |
| 6 | `uv run zerknij state tasks` and tasks.google.com | the same tasks, due dates ascending, undated at the end | | ✔ 2026-10-02: 4 tasks, due dates ascending, undated at the end |
| 7 | `uv run zerknij action tasks.complete '{"id": "<id from state>"}'` | `{}`; the task disappears from `state tasks` immediately; checked off in tasks.google.com | | ✔ 2026-10-02 |
| 8 | `uv run zerknij action tasks.uncomplete '{"id": "<same id>"}'` | `{}`; the task comes back in `state tasks` and in tasks.google.com | | ✔ 2026-10-02 |
| 9 | `uv run zerknij action chat.open '{"id": "<space id from state chat>"}'` | Chrome opens that conversation | | ✔ 2026-10-02 |
| 10 | Super+L | snapshot: `chat`, `calendar`, `tasks` are `redacted` with `{count: N}`; `tasks.complete` gives `locked` | | ✔ 2026-10-02: `chat` `{count: 0}`, `calendar` `{count: 1}`, `tasks` `{count: 4}`, no titles, names or content in the message; `tasks.complete` gives `locked` |
| 11 | https://myaccount.google.com/permissions (work account) → remove access for "Zerknij", then `source.refresh` for `tasks` | `tasks` `stale` with `error.kind: auth` and the message `… uruchom zerknij auth google --account work` (`calendar` and `chat` likewise on the next read); after `uv run zerknij auth google --account work` and `source.refresh` `ok` again, without a daemon restart | | not done (user's decision) |
| 12 | `systemctl suspend`, wake up, unlock | `calendar`, `chat`, `tasks` refreshed after unlocking (`ok`) | | ✔ 2026-10-02: after waking `ConnectError` (DNS not working yet), after unlocking all three `ok` in about 1 s |

Write a discrepancy in step 2 (e.g. Chat counting messages in threads differently) into "Result" and raise it as a question.

## M6: Claude

Preparation: the steps from `docs/setup.md` (section "M6: Claude": ccusage, `claude` section in the config, `claude-hooks install`), `systemctl --user restart zerknij`, `uv run zerknij watch claude_sessions claude_usage` in a separate terminal. `NODE` and `CCUSAGE` are this machine's `node` and `ccusage` paths.

| # | Step | Expected | Result (dev machine) | Result (desktop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | every item with ✔, including `claude: limity`, `claude: ccusage`, `claude: hooki` | | ✔ 2026-10-02: all ✔ (after the `ccusage claude daily` fix, b724ec9) |
| 2 | `uv run zerknij action source.refresh '{"topic": "claude_usage"}'`, then `uv run zerknij state claude_usage` and claude.ai/settings/usage in the same minute | `session_5h.used_pct` and `weekly.used_pct` ("All models") within ±1 pp; reset times matching | | ✔ 2026-10-02: 5 h 52 % (reset 13:00), week 38 % (reset Tue 13:00), matching claude.ai |
| 3 | `"$NODE" "$CCUSAGE" claude daily --since "$(date +%Y%m01)" --timezone Europe/Warsaw` | `stats.today` and `stats.month` matching today's row and the month's sum (up to the 10-minute refresh) | | ✔ 2026-10-02: matching `ccusage claude daily` up to the 10-minute refresh |
| 4 | New `claude` session in any repo, prompt "odpowiedz jednym słowem: ok" (answer with one word: ok) | in `watch`: session `idle` → `working` → `done`, `project` is the repo name, a `claude.finished` event with `session_id` and `project`; for about 90 s after the answer no `claude.needs_input` (the `idle_prompt` notification after about 60 s is ignored), the session stays `done` | | ✔ 2026-10-02: `idle` → `working` → `done`, `project` = repo name, `claude.finished` with `session_id` and `project`. Absence of `idle_prompt` not checked manually (user's decision) |
| 5 | Latency measurement: `uv run zerknij watch \| while IFS= read -r l; do printf '%s %s\n' "$(date +%T.%3N)" "$l"; done` compared with `jq -r 'select(.type == "assistant") \| .timestamp' ~/.claude/projects/<project directory>/<session_id>.jsonl \| tail -1` | `claude.finished` at most 1 s after the end of the answer | | ✔ 2026-10-02: `claude.finished` 23–33 ms after the last answer in the transcript (5 answers) |
| 6 | Ask for a command that needs permission (e.g. `touch /tmp/ds-test`) | `waiting_input` and `claude.needs_input`; after approval `working`, finally `done` | | not done: in accept edits mode Claude did not ask for permission |
| 7 | Super+L during an answer, unlock after it ends | while locked `claude_sessions` has `{"count": N}`, `claude_usage` `data: null`, and `claude.finished` arrives with `data: {}`; full data after unlocking | | ✔ 2026-10-02: while locked `claude_sessions` `{count: 7}`, `claude_usage` `redacted`, `claude.finished` with `data: {}`; full data after unlocking |
| 8 | Prompt with a unique marker (e.g. `DS-ZNACZNIK-7f3a`), then `grep -c DS-ZNACZNIK-7f3a ~/.local/state/zerknij/state.db*` and `journalctl --user -u zerknij --since -10min \| grep -c DS-ZNACZNIK-7f3a` | `0` in every database file and `0` in the journal | | ✔ 2026-10-02: `0` in `state.db`, `-wal`, `-shm` and in the journal (marker 3× in the transcript) |
| 9 | `/exit` in the session from step 4 | the session disappears from the topic | | ✔ 2026-10-02 |
| 10 | An open Claude session, `systemctl --user restart zerknij`, then `uv run zerknij state claude_sessions` | the session is still there (from SQLite); the next prompt changes its state | | ✔ 2026-10-02: session restored from SQLite after the restart |
| 11 | `systemctl --user stop zerknij`, in Claude a prompt that uses a tool, then `systemctl --user start zerknij` | Claude works without hook error messages and without noticeable delay | | ✔ 2026-10-02: with the daemon stopped the hook script: exit code 0, 6 ms, empty stdout and stderr; tool calls without delay |
| 12 | `uv run zerknij claude-hooks install` a second time; then `uninstall` and `diff <(jq -S . "$(ls -t ~/.claude/settings.json.bak-* \| head -1)") <(jq -S . ~/.claude/settings.json)`; finally `install` again | "już zainstalowane" (already installed), no new copy; after `uninstall` the difference is only the Zerknij entries; after `install` again `doctor` ✔ | | ✔ 2026-10-02: "już zainstalowane", `uninstall` removes 6 entries (another hook on `Stop` stays), difference only in the Zerknij entries, after `install` `doctor` ✔ |

## Extension foundation: post-merge check

The foundation has no user-visible part (no specific extension), so a short service check is enough. The user runs it on each machine after merging to `main` (the agent does not restart the service).

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `git pull`, `uv sync`, `systemctl --user restart zerknij`, after 10 s `uv run zerknij doctor` | the same items as before the merge, without `rozszerzenie …` items (no hub registered yet) | | |
| 2 | `systemctl --user restart zerknij`, then `journalctl --user -u zerknij --since "-1 min" \| grep -E "daemon_stopped\|shutdown_timeout\|extension_close_failed"` | `daemon_stopped` is there, `shutdown_timeout` and `extension_close_failed` are not | | |

## M4: Chrome

Preparation: K3 from the M4 plan (service from the `.worktrees/m4-chrome` worktree, reloaded extension with the token in its options), Messenger (`https://www.facebook.com/messages/`) and WhatsApp tabs open, `uv run zerknij watch messengers calendar health` in a separate terminal. The user performs the physical actions (Chrome, Super+L, suspend, messages from another person).

Chrome: desktop 154.0.8037.57 (2026-10-05, the extension connected to the daemon immediately, without the "Local network access" permission: decision 10 confirmed); laptop: to check at K4.

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | every item ✔, including `rozszerzenie chrome: połączone, wersja 0.1.0` | ✔ 2026-10-05 (first run: claude HTTP 429, transient, then ✔) | |
| 2 | One Messenger and one WhatsApp tab, once loaded `uv run zerknij state messengers` | `messenger.unread` and `whatsapp.unread` equal to the numbers in brackets in the tab titles (0 without a number), both `open: true` (M4 criterion: counters match the tab titles) | ✔ | |
| 3 | Messenger tab in the background, another person sends a message | in `watch` `new_item` with `{"topic": "messengers", "id": "messenger", "title": "Messenger"}` within a few seconds of the title change; `unread` as in the title | not done (user's decision) | |
| 4 | F5 on the Messenger tab, then close the tab and `uv run zerknij action messengers.open '{"app": "messenger"}'` | no `new_item` on reload and reopen (number unchanged); after closing `open: false` | ✔ no `new_item`, `open: false` after closing | |
| 5 | Read everything on Messenger, wait 1 min, another person sends a message | `unread` drops to 0, then `new_item` for `messenger` | not done (user's decision) | |
| 6 | Steps 3–5 for WhatsApp (if possible, decision 17: no recording, title format unchecked) | as above, with `id: whatsapp` and `title: WhatsApp` | not done (user's decision) | |
| 7 | `uv run zerknij action messengers.open '{"app": "whatsapp"}'` twice | first: switch to the WhatsApp tab (or a new tab when missing); second: the same tab, no new one (M4 criterion: opening again switches to the existing tab) | ✔ same tab | |
| 8 | `jira.open` (key from `state jira`), `bitbucket.open` (id from `state bitbucket`), `chat.open` (id from `state chat`), `branch.open_ticket`, `branch.open_pr`: each twice | the second call switches to the tab from the first; when it opens a new one, note the tab URL after loading (redirect) | ✔ Jira, Bitbucket, PR and new PR one tab each; Chat ✘ (`/room/{id}` → `/app/chat/{id}`), fixed in `ebc3131` (templates `/app/chat/{id}`); `branch.open_ticket`: `no_ticket_in_branch` for `test/DEMO-123` (pattern from the config `^…`, unchanged) | |
| 9 | During steps 7–8 the Chrome window hidden behind another window | tab switched; note whether the window came to the front or GNOME showed "Chrome is ready" (known limitation §9) | "Chrome is ready", the window did not come to the front (known limitation §9) | |
| 10 | Create or move a test event with Meet in the `work` calendar to "now, 30 min", `uv run zerknij action source.refresh '{"topic": "calendar"}'`, `uv run zerknij state calendar`, then `uv run zerknij action meet.join '{"event_id": "<id>"}'` | result `{"autojoin": true}`; a new Meet tab; microphone and camera according to `browser.meet` (both off by default); joining without clicking (M4 criterion: with one tap); the other person in the meeting is audible, and they see the microphone and camera as set in `browser.meet` | ✔ after fix `e0328f8` (toggles recognised later than "Dołącz" → `toggle_failed`; now waits up to 20 s); `meet_joined` about 1 s after opening, microphone and camera on (`browser.meet` true/true). Earlier an extension from before Z8 (not reloaded) → `no_result` after 60 s | |
| 11 | During the meeting a second `meet.join` with the same `event_id` | `{"autojoin": false}`, switch to the meeting tab without reloading and without leaving the call | ✔ `{autojoin: false}`, call uninterrupted | |
| 12 | Leave the meeting and close the tab; `meet.join` and close the new tab within 2 s | after about 60 s in `watch` `meet.autojoin_failed` with that `event_id` and `reason: "no_result"` | not doable manually: joining about 1 s after opening, faster than closing the tab; `no_result` seen live in step 10 (extension without the content script), covered by tests | |
| 13 | `sleep 15; uv run zerknij action messengers.open '{"app": "messenger"}' > /tmp/ds-m4-locked.json`, Super+L within 15 s, unlock after 20 s, then `cat /tmp/ds-m4-locked.json` | in `watch` while locked `messengers` `redacted` with `{"count": N}` (N = sum of the counters); action with `"code": "locked"`; nothing opened | ✔ `locked`, snapshot `redacted` `{count: 0}` | |
| 14 | `chrome://extensions` → disable the extension; `uv run zerknij state messengers`; `uv run zerknij state health`; `uv run zerknij action jira.open '{"key": "<key>"}'`; `uv run zerknij action meet.join '{"event_id": "<id>"}'`; then enable the extension | `messengers` `stale` with `error.kind: unavailable` and `Chrome niepołączony`; `health.extensions.chrome.connected: false`; `jira.open` opens the tab via `google-chrome` (may duplicate the tab); `meet.join` `{"autojoin": false}` and the meeting page without auto-join; after enabling, within a few seconds `connected: true` and `messengers` `ok` | ✔ `stale` `Chrome niepołączony`, `connected: false`, `jira.open` and `meet.join` (`autojoin: false`) via `google-chrome`, after enabling `connected: true` within a few s | |
| 15 | `systemctl --user restart zerknij`, after 10 s `uv run zerknij state messengers` | `ok`, numbers as in the titles; no `new_item` after the restart with unchanged numbers | ✔ no `new_item` from `messengers` for 45 s | |
| 16 | `systemctl suspend`, wake up, unlock | extension connected, `messengers` `ok` | not done (user's decision) | |
| 17 | `read -r T` (a word from the Messenger tab title, e.g. the sender's first name, Enter), `journalctl --user -u zerknij --since -2h \| grep -ciF "$T"`, `journalctl --user -u zerknij --since -2h \| grep -c "facebook.com/messages/"`; `unset T` | `0` in both | ✔ `0` and `0` | |

## M5: Thunderbird

On both machines: first on the machine with the stage worktree (after steps K3 from the M5 plan: `install-service` from the worktree, then steps 3–7 of the "Thunderbird (M5)" section in `docs/setup.md`), then on the other one after merging M5 to `main`. Before step 5 both Gmail accounts must be logged in to the Chrome profile the daemon uses. Results without mail content: only numbers, times, ✔/✘ and account labels from the config, no subjects, senders, addresses outside the config or Message-IDs. Preparation: `uv run zerknij watch mail health` in a separate terminal.

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | ✔ `rozszerzenie thunderbird: połączone, wersja 0.1.0`, other items unchanged from before M5 (note ✘ unrelated to M5) | ✔ 2026-10-05 (✘ claude: limity HTTP 429, transient, unrelated to M5) | |
| 2 | `uv run zerknij state mail` | `status: ok`; `accounts` has the four accounts from `mail.accounts` with labels from the config, in config order ("4 accounts visible" criterion); each `unread` equals that account's Inbox folder counter in Thunderbird, `unread_total` is their sum (decision 11) | ✔ four accounts; the fourth is a Microsoft 365 account on a custom domain instead of Outlook.com (user's decision) | |
| 3 | For each Gmail account the search `in:inbox is:unread` in the browser, for o2 and Outlook their mailbox | each `messages` item is an unread mail from its account's Inbox (same sender and subject), in date order; each account's newest unread mail is on the list as long as it fits in the 20 newest overall (`api.max_items`) | ✔ | |
| 4 | In Gmail on the web open an unread mail from the list, time from opening until it disappears from `messages` in `watch` (and `unread` drops); 3 attempts each for the work and private account | every time ≤ 60 s (M5 criterion); note the times; longer: report to the user as a question (decision 2) | ✔ 53 s (one attempt, private account); work account unchecked (user's decision) | |
| 5 | `uv run zerknij action mail.open '{"id": "<Gmail mail id from state mail>"}'` | `{}`; Chrome opens the right account's Gmail with a search result containing exactly this one mail, clicking opens that mail (M5 criterion, decision 1); when Gmail loses the search or opens another account despite being logged in, record it in `docs/verification.md` and raise it with the user as a question, without new logic | ✔ private account's Gmail, search with one mail | |
| 6 | `mail.open` for a mail from o2 and from Outlook | that account's webmail inbox opens (§17) | ✔ o2 (switch to the existing o2 tab, even on the settings page: match by `https://poczta.o2.pl/`); Microsoft 365 ✔ (`outlook.cloud.microsoft/mail/`) after switching the account in Thunderbird from the hosting provider's IMAP to `outlook.office365.com` (the domain's MX in Microsoft 365) | |
| 7 | From one account to another a mail with the subject `DS-ZNACZNIK-<4 random characters>` | in `watch`, within Thunderbird's check interval, a `new_item` event with `topic: mail` and `title` equal to that subject; the mail at the top of `messages` | ✔ `new_item` about 15 s after moving it from spam to the Inbox | |
| 8 | `journalctl --user -u zerknij --since -15min \| grep -c "DS-ZNACZNIK"` | `0` | ✔ `0` | |
| 9 | `sleep 15; uv run zerknij action mail.open '{"id": "<id from step 5>"}' > /tmp/ds-m5-locked.json`, Super+L within 15 s, unlock after 20 s, then `cat /tmp/ds-m5-locked.json` | in `watch` `mail` as `redacted` with `{"count": <unread_total>}`, no subjects or senders; action with `"code": "locked"`, nothing opened; full data after unlocking | not done (user's decision) | |
| 10 | Close Thunderbird, after 30 s `uv run zerknij state mail` and `uv run zerknij doctor`; then start Thunderbird | `mail` `stale` with `error.message` "Thunderbird niepołączony", `health.extensions.thunderbird.connected: false`, in `doctor` ✘ `rozszerzenie thunderbird: niepołączone od …`; after starting, `ok` within a minute, no `new_item` for mails visible before | ✔ `stale` "Thunderbird niepołączony", ✘ in `doctor`; after starting `ok` after about 40 s, no `new_item` | |
| 11 | `systemctl --user restart zerknij`, immediately `uv run zerknij state mail` | `stale` with the data from before the restart and the message "Thunderbird niepołączony" (or already `ok` if the extension managed to connect); after the extension reconnects (≤ 30 s) `ok`; in both cases no `new_item` for mails visible before | ✔ `stale` with 20 messages from before the restart, `ok` after about 25 s, no `new_item` | |
| 12 | Log out and log in again (or restart the computer) | Thunderbird starts by itself (autostart), `mail` returns to `ok` without manual steps | not done (user's decision); autostart set up | |
| 13 | `systemctl suspend`, wake up, unlock | `mail` returns to `ok` (the extension reconnects) | not done (user's decision) | |
| 14 | Reinstall the same XPI (step 3 in `docs/setup.md`) | the extension connects without entering the token again | not done (user's decision) | |

Write a discrepancy or a time over 60 s in step 4 into "Result" and raise it as a question (decision 2 in the M5 plan), likewise the result of step 5 when Gmail loses the search or opens another account (decision 1).

## M7: Desktop

On both machines: first on the machine with the stage worktree (after step K3 from the M7 plan: `install-service` from the worktree, the `macros` section with `items` and `standup` in `config.yaml`, service restart), then on the other one after merging M7 to `main` (K4). Preparation: `uv run zerknij watch media mic macros health` in a separate terminal. Results without content: no track titles, ticket or commit content; only ✔/✘, times, numbers and step names. Steps 3–6 only change the player and microphone state, and 7–11 open applications: the user performs them, or the agent at the user's request.

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | ✔ `media (spotify)`, ✔ `mic`, ✔ `makro startup`, ✔ `standup`; note ✘ unrelated to M7 | ✔ 2026-10-05: media, mic, makro startup, standup (after removing `origin/main` and `origin/develop` from `exclude_branches` in the desktop config: the work repo has neither); ✘ unrelated: claude HTTP 429 (transient), Thunderbird not connected (not running) | |
| 2 | In Spotify: play, pause, next track | in `watch` `media` with `status` and title matching the app within ≤ 1 s of each change | ✔ each change in about 1 s | |
| 3 | `uv run zerknij action media.play_pause`, then `media.next` and `media.previous` | `{}`; Spotify reacts to each | ✔ `play_pause` and `next`; `previous` goes back to the start of the current track (Spotify behaviour, metadata unchanged) | |
| 4 | Close Spotify | `media` with `available: false` within ≤ 1 s; `media.play_pause` gives `unavailable` | ✔ `available: false`, action `unavailable` | |
| 5 | Mute the microphone in GNOME (system menu or key) and unmute | `mic.muted` matching within ≤ 1 s | ✔ via `pactl set-source-mute` in a terminal (GNOME 42 shows the microphone slider only while recording); change in about 1 s | |
| 6 | `uv run zerknij action mic.toggle_mute`, then `mic.set_mute '{"muted": false}'` | `{muted: true}` and `{muted: false}`; the GNOME microphone icon matching | ✔ `{muted: true}`, `{muted: false}` | |
| 7 | Startup from scratch: close Chrome, Discord, Spotify, KeePass and the terminal windows from the previous Startup; `uv run zerknij action macro.run '{"id": "startup"}'`; then `echo $PATH` in the first tab of the new terminal window | `result.ok: true`, no step `skipped`; Chrome with the (blue) "komunikacja" group with tabs for the work Gmail account, Chat, Messenger (facebook.com/messages) and WhatsApp; Discord, Spotify and KeePass windows; a terminal window with two tabs in the work repo, `claude` running in the second (M7 criterion: from scratch it opens everything); the tab's `PATH` (inherited from the service environment, extended by `.bashrc`) contains the directories needed day to day, including the directory of `claude` (`command -v claude` in the tab prints something); note missing directories | ✔ 2.6 s, all steps without `skipped`; `claude` works in the tab (the tab PATH from the service is enough) | |
| 8 | `macro.run startup` a second time | `launch` and `terminal` steps with `skipped: true`, no new tab or group in Chrome, no new window (M7 criterion: duplicates nothing) | ✔ `launch` and `terminal` `skipped`; `tab_group` added 1 tab to the "komunikacja" group, because the user has their own "Komunikacja" group with that tab; in the desktop config `title: Komunikacja` | |
| 9 | Close the tab with `claude`, then `macro.run startup` | a new terminal window with only the `claude` tab; the rest unchanged | ✔ new window with only the `claude` tab (`missing: 1`) | |
| 10 | `systemctl --user restart zerknij`, check the applications after 10 s | Chrome, Discord, Spotify, KeePass and the terminal window keep running (M7 criterion: they survive a daemon restart) | ✔ all applications and both tab shells keep running; `last_run` stayed | |
| 11 | Two at once: `uv run zerknij action macro.run '{"id": "startup"}' & uv run zerknij action macro.run '{"id": "startup"}'; wait` | one ends with a result, the other with a `busy` error | ✔ three simultaneous calls (HTTP): one result, two `busy` | |
| 12 | `uv run zerknij action macro.run '{"id": "standup"}'` | `result.text` in Polish; "Zrobione" matching the Jira filter with the JQL from §10.3 (Jira → Filters, same date); "W toku" matching `assignee = currentUser() AND status = "In Dev"`; "Pushe" matching `git -C <repo> log --source --exclude=<pattern> … --remotes --no-merges --author='<ADDRESS>' --since=<result.since>`, where `--exclude=<pattern>` comes before `--remotes` for each pattern from `macros.standup.exclude_branches` (six by default), `ADDRESS` is `macros.standup.author_email`, and the angle brackets stay (`--author` is a regular expression on `Name <address>`, the bare address would also catch e.g. `akowalski@…` for `kowalski@…`), `<result.since>` is the value from the result (M7 criterion: matching Jira and `git log`); `warnings` empty or noted | ✔ since Fri 02.10; Zrobione 7, W toku 2, Pushe 8, no warnings; matching Jira and `git log` | |
| 13 | `uv run zerknij state macros` | `startup` and `standup` with `running: false` and `last_run` from steps 7–12; after the restart in step 10 `last_run` stayed | ✔ | |
| 14 | `sleep 15; uv run zerknij action macro.run '{"id": "startup"}' > /tmp/ds-m7-locked.json`, Super+L within 15 s, unlock after 20 s, `cat /tmp/ds-m7-locked.json` | in `watch` while locked `media`, `mic` and `macros` with `status: redacted` and `data: null`; action with `code: locked`; nothing opened | ✔ `locked`, `media`/`mic`/`macros` `redacted` with `data: null` | |
| 15 | `read -r T` (a word from the current track title, Enter), `journalctl --user -u zerknij --since -2h \| grep -ciF "$T"`; `unset T` | `0` | ✔ `0` | |
| 16 | `systemctl suspend`, wake up, unlock | `media` and `mic` return to `ok` (bus and `pactl subscribe` again) | not done (user's decision) | |

## Display (web)

Plan `docs/superpowers/plans/2026-10-06-display-web.md`. Preparation: K3 from the plan (web build, `ui.dir` in `config.yaml`, service from the `feat/ekran` branch via `install-service` from its worktree, restart). Display window open, `uv run zerknij watch` in a terminal. Results without content: no mail, ticket or track titles; only ✔/✘, times and numbers.

| # | Step | Expected | Result (desktop) | Result (laptop) |
|---|---|---|---|---|
| 1 | `uv run zerknij ui` | a Chrome window without toolbars with the 800×480 display, the bar with the time and counters, the Start screen | ✔ | |
| 2 | Wait 30 s, then click the display | after 15 s the Communication screen, after 30 s Work; after a click scrolling stops for about 60 s | ✔ | |
| 3 | Compare the bar and screen counters with `uv run zerknij state` | matching (mail, Chat, messengers, Jira, PRs) | ✔ | |
| 4 | Weather and meetings on the Start screen | matching the `weather` and `calendar` topics; weather icons fit the description | ✔ | |
| 5 | Click a mail, a Chat space, the Messenger tile, a ticket ("Otwórz"), a PR | each opens in Chrome on the computer | ✔ | |
| 6 | Start screen: tap a Meet meeting row on the "Dziś" (today) list (other than the next one and, if there is one, also an ongoing one) | Chrome opens exactly that meeting (`meet.join`, decision 12 in the display spec); a row without Meet does not react | ✔ | |
| 7 | Ticket: "Zmień status", pick a transition | status changed in Jira (check in the browser), the display matches shortly after | ✔ | |
| 8 | Check off a task, then "Cofnij" (undo) | task checked off and restored in tasks.google.com | ✔ | |
| 9 | Spotify playing | Music screen: cover art, title, artist; buttons control Spotify; the microphone toggles mute (bar and screen matching) | ✔ | |
| 10 | Macros: "Standup" | a modal with the standup text | ✔ | |
| 11 | Send yourself a mail to an account from the config | a "Poczta" notification with the subject within ≤ 1 min | ✔ | |
| 12 | Super+L | within ≤ 1 s a dimmed clock, no content; after unlocking the carousel comes back | ✔ | |
| 13 | `systemctl --user stop zerknij`, after 10 s `start` | "Brak połączenia z daemonem" immediately; after the start the display comes back by itself (≤ 10 s) | ✔ | |
| 14 | DevTools of the display window: Application → Local Storage | empty | ✔ | |
| 15 | `ps -ef \| grep -c "token="` while the display is running | `1` (only the `grep` itself) | ✔ (agent: no process with `token=` in argv) | |

Desktop results (2026-10-06): the user checked all steps, step 15 was also confirmed by the agent. Not verified on the laptop.

## USB display (ESP)

Plan `docs/superpowers/plans/2026-10-06-display-esp.md`. Preparation: udev rule and firmware flashed (section "USB display (ESP32-S3)" in `docs/setup.md`; flashing is E6 from the plan), service with the stage code (`install-service`), `uv run zerknij watch` in a terminal. Results without content: no mail, ticket or track titles; only ✔/✘, times and numbers.

| # | Step | Expected | Result (laptop) | Result (desktop) |
|---|---|---|---|---|
| 1 | `uv run zerknij doctor` | "ekran USB: podłączony: /dev/ttyACM…, firmware …"; "ekran USB: ModemManager" ✔ | ✔ "podłączony: /dev/ttyACM0, firmware f89d7f0", ModemManager ✔ (udev rule) | |
| 2 | Flashing per `docs/setup.md` (stop the service, `idf.py flash`, start) | ≤ 10 s after the board starts, the bar with the time from the daemon | ✔ from RST to connection 1.4 s (with `CONFIG_SPIRAM_MEMTEST`). First flash: the board had other firmware (`303a:4001`), so BOOT+RST, and after flashing a manual RST (it stays in the bootloader) | |
| 3 | Image | colors as in the web version (compared with the `shell_start_tile` snapshot), no shifting or drifting; banding in gradients to be accepted | ✔ colors as in web. A permanent image shift when scrolling a list (until power was disconnected) fixed in f89d7f0: without `CONFIG_LCD_RGB_RESTART_IN_VSYNC` | |
| 4 | Touch | swiping the carousel with a finger, tapping a counter scrolls the screen, the modal and "Zamknij" | ✔ | |
| 5 | Carousel | every 15 s by itself, animation to be accepted | ✔ | |
| 6 | Action | long press on a tile (refresh) or the microphone: result on the screen | ✔ | |
| 7 | Cover art (Spotify playing on the computer) | Music screen with cover art ≤ 3 s after a track change; buttons control Spotify | ✔ cover art and Spotify buttons, also on a track change during the carousel | |
| 8 | Notification (if there is an event source, e.g. Claude hooks) | a notification tile | ✔ (Claude hooks) | |
| 9 | Super+L | ≤ 1 s a dimmed clock, no content; after unlocking the carousel | ✔ | |
| 10 | `systemctl --user stop zerknij`, after 10 s `start` | "Brak połączenia z daemonem" immediately (`end`); after the start the connection comes back by itself ≤ 15 s | ✔ `end` 4001 immediately, connection 0.6 s after `start` | |
| 11 | `systemctl --user kill -s KILL zerknij` (the service comes back by itself) | ≤ 6 s "Brak połączenia", then the connection by itself ≤ 20 s | ✔ the service comes back after 3 s, connection 4.6 s after `kill` | |
| 12 | `systemctl --user restart zerknij` | the board does not reset (no boot screen), only "Brak połączenia" and back | ✔ no board reset, connection after 1.2 s | |
| 13 | RST button on the board | reconnects without a service restart | ✔ connection without a service restart. Known problem: after both RSTs 2–3 sessions ended with `no_pong` exactly 7.0 s after connecting (first ping), then stable; no USB disconnects or resets in the kernel log. The user attributes it to a moved cable (board taken out of its case for RST); to check with a better cable and logs from `UART` | |
| 14 | Unplug and replug the cable | the display goes dark; `health.display_usb.state = searching`; after plugging in the connection by itself | ✔ `gone`, connection 1.9 s after plugging in | |
| 15 | Web version open at the same time (`uv run zerknij ui`) | both displays show the same data | ✔ | |
| 16 | `journalctl --user -u zerknij \| grep usb_display` | only link events with constants, no content | ✔ only the fields `code`, `firmware`, `kind`, `port`, `reason` | |
| 17 | Computer suspend (may be skipped) | after 5 s without a heartbeat "Brak połączenia"; after waking the connection by itself | skipped (user's decision) | |

List from the E5 reviews (plan, task E6, point 5) on the laptop, 2026-10-06 (no cable in the `UART` port, so no board logs):

- link integrity and receive overload: on the daemon side 0 bad frames and 0 closes with 1011, also on a track change during the carousel; bad frame counter on the board side unchecked;
- image: RGB565 byte order ✔; permanent shift when scrolling fixed (step 3);
- CH422G: backlight and resets ✔; no USB disconnects in the kernel log apart from buttons and replugging (EXIO5 does not disconnect USB);
- touch ✔ (address 0x5D and no "touch unavailable" on `UART` unchecked);
- startup time 1.4 s from RST to connection (with the PSRAM test), with the daemon running;
- memory (free PSRAM, largest block, heap minimum) and LVGL warnings: unchecked (`UART`);
- smoothness: carousel and animation accepted by the user, not measured;
- flashing over native USB with the application running resets the board without BOOT ✔;
- `ds_board_init` error: stays without `esp_restart()` (user's decision 2026-10-06).

## Macro board

Spec `docs/superpowers/specs/2026-10-06-macro-board-design.md`, plan `docs/superpowers/plans/2026-10-06-macro-board.md`. Preparation: `macro_board`, macro icons and colors and a macro link in the config (template in `config.example.yaml`, section "Macro board" in `docs/setup.md`), service with the stage code (`install-service`), the board with the stage firmware and `zerknij ui` (web version). Results without content: no mail, ticket or track titles; only ✔/✘, times and numbers.

| # | Step | Expected | Result (laptop) | Result (desktop) |
|---|---|---|---|---|
| 1 | Before flashing: snapshots of the Macros screen and the popup | the user accepts the snapshots | ✔ accepted unchanged | |
| 2 | `uv run zerknij doctor` | ✔ "ulubione makra" | ✔ "ulubione makra: startup, lock, standup" | |
| 3 | Macros screen | Startup, Zablokuj, Podsumowanie wczoraj and "Wszystkie" with the number of macros | ✔ ("Wszystkie": 4, with the macro links 8 macros) | |
| 4 | "Wszystkie" | full-screen popup, all macros with the icons and colors from the config | ✔ | |
| 5 | A macro link from the popup | the popup closes, Chrome switches to the tab or opens it | ✔ 4 macro links (local app, beta, Jira board, Bitbucket branches) | |
| 6 | A macro in progress (e.g. Startup) | an indicator in the popup, the macro does not react to touch | ✔ | |
| 7 | Super+L with the popup open | the popup disappears, dimmed clock; after unlocking the Macros screen without the popup | ✔ | |
| 8 | Web version (`zerknij ui`) | shows the same as the board | ✔ | |
| 9 | Unknown icon in the config (on a copy of the config) | the service does not start, the message lists the allowed names; works after restoring the config | ✔ checked `load_config` on a copy of `config.example.yaml` with `icon: kłódka`: `macros.1.icon: nieznana ikona kłódka; dozwolone: …`; the user's config untouched | |

## Computer

Plan `docs/superpowers/plans/2026-10-07-staty-komputera.md` (topic `system`, the "Komputer" screen). Preparation: service with the stage code (`install-service`), the board with the stage firmware and `zerknij ui` (web version). Config unchanged. Results without content: no process names; only ✔/✘, times and numbers.

| # | Step | Expected | Result (laptop) | Result (desktop) |
|---|---|---|---|---|
| 1 | Snapshots from K1 | accepted by the user | ✔ 2026-10-07 | |
| 2 | `uv run zerknij doctor` | ✔ "statystyki komputera: temperatura CPU: coretemp: Package id 0; sieć: …; dysk /: …%" | ✔ (coretemp: Package id 0; sieć: 3 interfejsy; dysk /: 62%) | |
| 3 | The "Komputer" screen (between Claude and Music) right after a service restart | charts fill from the right, full after about 2 min; CPU and network `—` only during the first 2 s | ✔ (via the display) | |
| 4 | Values versus commands | RAM ≈ `free -h` (total − available), swap as in `free -h`; disk = `df -h /` (Used, Size, Use%); temperature ≈ `sensors coretemp-isa-0000` (Package id 0) | ✔ (via the display) | |
| 5 | Ordinary work, e.g. rebuilding `build-web` in display | a jump in the CPU chart, the compiler in the top CPU list, temperature rises | ✔ (via the display) | |
| 6 | A video in Chrome | movement in the network chart, the scale grows, and after the video comes back within 2 min | ✔ (via the display) | |
| 7 | Top RAM versus System Monitor | the same order of the largest (sum of processes with the same name) | ✔ (via the display) | |
| 8 | Super+L, then unlock | while locked a dimmed clock; after unlocking the charts continue without a gap for the lock period | ✔ (via the display) | |
| 9 | Service restart | charts start empty (no data from before the restart) | ✔ (via the display) | |
| 10 | Web version (`uv run zerknij ui`) | the same as the board | ✔ (via the display) | |
| 11 | The board on the "Komputer" screen for a few minutes | carousel scrolling and touch smooth, no stutter every 2 s, no link drops | ✔ (via the display) | |

Laptop 2026-10-07: firmware 444dee6, verified via the display (user's decision of 2026-10-06), result "Działa" (works). During verification the order was changed at the user's request: "Komputer" between Claude and Music.

## Discord

Plan `docs/superpowers/plans/2026-10-07-discord.md` (topic `discord`, the "Czaty" tile, muted Chat spaces). Preparation: service with the stage code (`install-service`), `discord` section in the config, the new Google scope (`auth google --account work`), the board with the stage firmware and `zerknij ui` (web version). Results without content: no conversation names, senders or texts from Discord or Chat; only ✔/✘, times and numbers. Steps 3–6, 10 and 12 wait for real messages.

| # | Step | Expected | Result (laptop) | Result (desktop) |
|---|---|---|---|---|
| 1 | Snapshots from K2 | accepted by the user | ✔ (2026-10-07, together with the brand logos and the Chat error card with Discord closed) | |
| 2 | `uv run zerknij auth google --account work`, service restart, `uv run zerknij doctor` | login without errors; ✔ for the Google account `work`; ✔ "Discord: Discord uruchomiony" | ✔ (2026-10-07): ✔ google (work), uprawnienia OK; ✔ "Discord: Discord uruchomiony"; firmware 8cb6a4f on the board | |
| 3 | A DM with the Discord window minimised | a row on the "Czaty" tile, a "Discord" toast with the conversation name | ✔ accepted by the user without running it (2026-10-07) | |
| 4 | A message in a group, then another one | a separate row with "sender: text", the pill grows | ✔ accepted by the user without running it (2026-10-07) | |
| 5 | A message in Google Chat after a message from Discord | the newer message higher, regardless of the source | ✔ accepted by the user without running it (2026-10-07) | |
| 6 | Reading a conversation in Discord (with two unread conversations, the older one first) | its row disappears, the number in the header decreases; if the newer conversation's row or none disappears, record it as a known limitation from Z3 ("Ustalenia z sondy" in the plan) | ✔ accepted by the user without running it (2026-10-07) | |
| 7 | The chat counter on the bar with rows from both sources | the sum of Chat and Discord, the same as in the "Czaty" tile header | ✔ accepted by the user without running it (2026-10-07) | |
| 8 | Tapping a Discord row | the Discord window on top (or the GNOME "ready" notification, known limitation) | ✔ accepted by the user without running it (2026-10-07) | |
| 9 | Super+L, then unlock | while locked a dimmed clock; after unlocking the rows come back | ✔ accepted by the user without running it (2026-10-07) | |
| 10 | Close Discord, then start it and send a message | the Discord rows disappear; after the message a row comes back | ✔ accepted by the user without running it (2026-10-07) | |
| 11 | Service restart | no Discord rows until the next message (known limitation) | ✔ accepted by the user without running it (2026-10-07) | |
| 12 | A new message in a muted Chat space (e.g. reported, muted and hidden) | no row, toast or number on the bar | ✔ accepted by the user without running it (2026-10-07) | |
| 13 | `journalctl --user -u zerknij` from the verification period | no names or texts from Discord | ✔ (2026-10-07, no Discord messages during verification): only `discord_monitor_started` (number of connections) and `discord_running` | |

## Windows 11

Plan `docs/superpowers/plans/2026-10-19-windows-daemon.md` (tasks W6–W17, "Checklist on the Latitude" of each task; probes and their outcomes in its "Live check results"). Setup: section "Windows 11" in `docs/setup.md`. Two machines:

- **desktop** (`DESKTOP-CVPD676`): Windows 11 Home 25H2, S3 sleep, no board; W6 and the live checks of W7, W9–W13 ran there;
- **Latitude** (Latitude 5420, `DESKTOP-GQ2VCJ5`): Windows 11 Enterprise 24H2, Modern Standby, the board on `COM5`; W8, W14, W15 and the final session run there.

Until the service is installed (W7), the checks ran against a separate daemon instance from the worktree (config and state in a scratch directory, `api.listen` 127.0.0.1:18765). Items marked **pending** were meant for a final session with the user on the Latitude with the service installed; on 2026-11-02 the user decided to skip that session, so they remain unverified. Results without content: no track titles, process names, mail or ticket content; only ✔/✘, times, codes and numbers.

### W6: screen lock (#36)

Preparation: `display_usb.enabled: false`; the daemon with `uv run zerknij run` in a terminal, `uv run zerknij watch session` in another.

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Win+L, then unlock | `locked` within 1 s; `active` after unlocking | ✔ 2026-10-22 desktop: `locked` in the same millisecond as the WTS event, `active` after unlocking. ✔ 2026-10-31 Latitude (W8 item 4) |
| 2 | Sleep and wake | `suspending` and/or `locked` before sleep; `locked` until sign-in; then `active` | ✔ 2026-10-22 desktop (S3): `locked` → `suspending` (+63 ms) → `locked` at resume → `active` after sign-in; `time.monotonic()` 73.750 s across a 73.748 s sleep. Latitude (Modern Standby): see W8 item 4 |
| 3 | Sign out | the log ends with `logging_out` | ✘ 2026-10-22 desktop with the daemon in a terminal: no `logging_out` (the terminal closes first; Windows sends only `WM_QUERYENDSESSION`). Fixed in eda5846 (`WM_QUERYENDSESSION` → `logging_out`). **Pending:** again with the service (`pythonw.exe`) |
| 4 | Switch user (Start → another user), then back and unlock | `locked` while away; `active` after unlocking | **pending** (no second account so far; a console disconnect counts as a lock) |
| 5 | `uv run zerknij action session.lock` | the screen locks; `locked` follows | ✔ 2026-10-22 desktop: locked 31 ms after the request, then `locked` |
| 6 | Daemon started while locked (a delayed start, then Win+L) | its first snapshot is `locked` | ✔ 2026-10-22 desktop: `unknown` → `locked` from the initial query, first snapshot `locked`, everything redacted; then `active` |
| 7 | `uv run zerknij doctor` | `blokada: WTS` ✔; `API daemona` "… wykrywanie blokady: wts=ok" | ✔ 2026-10-22 desktop: "blokada: WTS: sesja 6, stan: odblokowana", "wykrywanie blokady: wts=ok" |

### W7: autostart with Task Scheduler (#37)

The service's restart is a repetition every minute (the user's decision 2026-10-26, plan W7 LS1), so items 2 and 3 expect what it does, not the plan's original "three attempts, then stopped".

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | `uv run zerknij install-service` from the checkout | the report line "Zainstalowano zadanie Zerknij …"; no console window; `doctor` `usługa (Harmonogram zadań)` ✔ "zadanie Zerknij: działa" and `logi` ✔ | **pending** |
| 2 | Task Manager → "End task" on the daemon's `pythonw.exe` | the daemon is back within about a minute | **pending** (probe 2026-10-26 desktop: a killed instance started again 30 s later) |
| 3 | An invalid `api.listen` in the config, then a restart; after a few minutes fix it | a new attempt every minute, `doctor` ✘ "zadanie Zerknij: gotowe, ostatni wynik 0x00000002"; after the fix the next repetition starts the daemon | **pending** (probe 2026-10-26 desktop: an action exiting with 1 started every minute, 5 starts in 250 s) |
| 4 | Sign out and in; reboot | the daemon runs after each | **pending** |
| 5 | `Get-ScheduledTask Zerknij \| Get-ScheduledTaskInfo` | state and last result agree with `doctor` | **pending** |
| 6 | On battery (Latitude): unplug the charger with the daemon running; sign in on battery | the daemon keeps running; it starts on battery | **pending** (desktop has no battery; settings read back as set, plan W7 LS4) |

### W8: USB display over COM (#38), and #36 on the board

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | `display_usb.enabled: true`, daemon restarted | the board shows live data; `doctor` "ekran USB" ✔ with `COMn` and the firmware version (on `main`) | ✔ 2026-10-31 Latitude: live data on the board; "ekran USB: podłączony: COM5, firmware 4d8c272" (`4d8c272` is on `main`) |
| 2 | Replug the cable | reconnects within the scan interval | ✔ 2026-10-31: `usb_display_port_error kind=gone`, connected again 4 s later |
| 3 | Another program holds the port while the daemon starts; then it closes the port | `usb_display_port_error kind=busy` in the log, `doctor` "brak podłączonej płytki"; connects after the port is released | ✔ 2026-10-31: `kind=busy`, connected 2 s after the release |
| 4a | Win+L, then unlock | the board's content disappears immediately; comes back after unlocking | ✔ 2026-10-31: `locked`, content gone; `active` 5 s later after the unlock, content back |
| 4b | Sleep (lid closed) and wake | content gone before sleep; after the wake hidden until sign-in | ✘ at first: Modern Standby sends power messages only to registered windows, so the daemon missed the sleep. Fixed in eb1b54e. ✔ 2026-10-31 after the fix: `suspending` at the lid close; after a sleep with the session locked `locked` until sign-in. Windows asked for no sign-in after short sleeps (the "If you've been away" setting, `docs/setup.md`) |
| 4c | Sign out | the board loses content immediately | **pending** |
| 4d | Switch user, then back and unlock | content gone; back after unlocking | **pending** |
| 5 | `schtasks /End /TN Zerknij`, then `schtasks /Run /TN Zerknij` | the board shows "Brak połączenia z daemonem" within the link timeout; back after `Run` | **pending** (needs the service) |

### W9: computer stats (#39)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | The "Komputer" screen compared with Task Manager | CPU, memory, network and disk agree | **pending** (the board showed the stats on 2026-10-31, W8 item 1, not compared) |
| 2 | The temperature card | "Brak czujnika temperatury" | **pending** |
| 3 | Top processes | plausible, compared with Task Manager's "Details" | **pending** |
| 4 | `uv run zerknij doctor` | "statystyki komputera" ✔ "temperatura CPU: brak czujnika; sieć: …; dysk C:\: …%" | **pending** |
| 5 | The daemon's CPU use with the `system` topic, in Task Manager | small (one process snapshot per read) | **pending** (2026-10-31 Latitude, separate instance: 0.36 s CPU per 20 s after the snapshot rewrite) |

### W10: media and cover art (#40)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Spotify plays | the Music screen shows title, artist and cover | **pending** |
| 2 | Play/pause, next and previous from the board | Spotify reacts | **pending** |
| 3 | Track change in Spotify | shows within 1 s | **pending** |
| 4 | Close Spotify | "not running" (`available: false`) | **pending** |
| 5 | YouTube playing in Chrome | ignored | **pending** |
| 6 | Win+L | content hidden | **pending** |

### W11: microphone (#41)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Mic toggle on the board | the default recording device is muted (Settings → Sound shows it) | **pending** |
| 2 | Mute and unmute in Windows (Settings or the device's properties) | the board follows within 1 s | **pending** (not observed in the live check, plan W11 LMic1) |
| 3 | Plug in a headset that becomes the default device | the topic follows the new device | **pending** (not observed in the live check) |
| 4 | `uv run zerknij doctor` | the mic line ✔ | **pending** |

### W12: app launcher and URL opener (#42)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | A macro with a `launch` step (Spotify by full path, `skip_if_running: Spotify`), run twice; then `schtasks /End /TN Zerknij` | Spotify starts; the second run skips the step; Spotify survives the end of the task | **pending** (probe 2026-10-26 desktop: a detached child survived `schtasks /End` and a killed task process) |
| 2 | A Jira or Meet link from the board | opens in Chrome | **pending** |
| 3 | `uv run zerknij doctor` | the macro program checks pass | **pending** |

### W13: Windows Terminal tabs (#43, terminal step)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | A macro with two tabs (one runs `git status`, one `Write-Output 'zażółć'`) | both tabs open in Windows Terminal, in the most recently used window (or a new one), Polish characters intact | **pending** (probes 2026-10-26 desktop in a named window; `-w 0` itself not exercised) |
| 2 | Run it again | nothing new opens | **pending** |
| 3 | Close one tab, run it again | only that tab opens | **pending** |
| 4 | `uv run zerknij doctor` | the macro check finds `wt.exe` | **pending** |

### W14: Claude module (#44)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | `uv run zerknij claude-hooks install` | a backup of `%USERPROFILE%\.claude\settings.json` and the entries | ✔ 2026-10-31 Latitude: backup written, six entries running `powershell -NoProfile -ExecutionPolicy Bypass -File "…/claude-hook.ps1"` (the separate instance's script; to be reinstalled against the service) |
| 2 | A Claude Code session; a permission prompt | the session on the board; "needs input" during the prompt | ✔ 2026-10-31 (user) |
| 3 | The Agents screen | limits and ccusage stats | ✔ 2026-11-01 (user); `claude_usage` `ok` with both windows |
| 4 | `uv run zerknij doctor` | claude lines ✔ | ✔ ccusage, hooks (6); limits ✘ HTTP 429 only in `doctor`, called seconds after the daemon's own fetch (the daemon had no 429) |

### W15: Codex

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | `uv run zerknij codex-hooks install`; accept the hooks in Codex's `/hooks` | seven entries in `%USERPROFILE%\.codex\hooks.json`, trusted | ✔ 2026-11-01 Latitude: seven entries, `command` only; accepted in a new `codex` window (one opened before the Codex installation did not have `codex` on `PATH`) |
| 2 | A Codex session; a permission prompt | the session on the Agents screen; "needs input" during the prompt | ✔ 2026-11-01 (user); `done` after `Stop` |
| 3 | The Agents screen | Codex limits | ✔ 2026-11-01 (user; weekly window only) |
| 4 | `uv run zerknij doctor` | Codex lines ✔ | ✔ `codex: program` 0.166.0, `limity`, `hooki` (7), `zaufanie hooków` "zaufane (7)", `demon` "pominięto: na tym systemie tylko hooki" |

### W16: extensions and macros end to end (#45, #43)

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Chrome and Edge with the extension (one at a time) | messenger counters, Meet join and the "Dołącz" flow as on Linux | **pending** |
| 2 | Thunderbird with the XPI packed in PowerShell (`docs/setup.md`) | mail counters | **pending** |
| 3 | The Communication screen | works | **pending** |
| 4 | Macros on the board: `launch`, `terminal`, `browser.tabs`, `session.lock` (an `action` step), `standup` | each works; `standup` with `git` on Windows, Polish author names correct; the macro board | **pending** |
| 5 | `uv run zerknij doctor` | no ✘ except modules left without a section | **pending** |

### W17: Discord

Discord: unavailable on Windows (outcome A); probe LD1 in the plan.

## Settings panel

pc30 (Ubuntu 22.04), the real service after merging `feat/settings` into `main` (f49aad7); `uv run zerknij settings`. The user walked through the panel during S16–S23 (2026-10-26, 2026-10-27) and confirmed on 2026-11-02 that it works on the merged service. The Windows walkthrough of S24 was skipped (as was the Windows final session).

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Login with the code | the panel opens | ✔ 2026-11-02 |
| 2 | "Sprawdź teraz" on status cards | fresh lines from the module's checks | ✔ 2026-11-02 |
| 3 | A form save | "Uruchamianie ponowne…", then the panel is back on the restarted service | ✔ 2026-11-02 |
| 4 | A hand edit of `config.yaml` while the panel is open | `config_changed` shown | ✔ 2026-11-02 |
| 5 | Language switch to English and back; a macro edited and run from the board | texts switch; the macro runs | ✔ 2026-11-02 |
| 6 | `uv run zerknij doctor` before and after the merge | the same lines | ✔ 2026-11-02 (only live usage numbers and a transient HTTP 429 differ) |

## Windows: instalator

Plan `docs/superpowers/plans/2026-11-02-windows-installer.md` (task I6; probes in its "Live check results"). 2026-11-03 on the Latitude (`DESKTOP-GQ2VCJ5`, Windows 11 Enterprise 24H2, the board on `COM5`), with the user; installers `zerknij-setup-0.1.0+cf8ea9f.exe` (older) and `zerknij-setup-0.1.0+dd7f942.exe` (newer) from `test/windows-installer-i6`. Part A in Windows Sandbox (a clean Windows 11, the installers in a read-only mapped folder, checks through a script runner in a second mapped folder), part B on the Latitude itself after a backup of `%APPDATA%\zerknij` and `%LOCALAPPDATA%\zerknij`. Files from a mapped folder or from git carry no mark of the web, so SmartScreen was checked separately (I1 LW3).

### Part A: Windows Sandbox

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Older installer, defaults, "Otwórz ustawienia" ticked | no UAC, no console windows; the panel opens logged in; program in `%LOCALAPPDATA%\Programs\Zerknij`, minimal `config.yaml`, task `Zerknij` running | ✔ no prompts or windows (user); Edge opened the panel; `config.yaml` = `version`, `ui.dir` (`share\ui`), `display_usb.enabled: true`; task running `runtime\pythonw.exe -X utf8 -m zerknij run`, EnginePID = the daemon; both Start menu shortcuts; uninstall entry under HKCU only; `doctor` API ✔ |
| 2 | Weather wizard saved, restart, the module runs | the panel restarts the daemon; weather `ok` | ✘ saved (3×), but the panel asked for a manual restart: `runs_this_process()` got `CO_E_NOTINITIALIZED` on the `asyncio.to_thread` pool thread. Fixed in the commit "fix(platform): join COM on the Task Scheduler's calling thread"; with the fixed `service.py` copied into the installation: a save restarted the daemon by itself (`settings_restart by=self`, back in 8 s) ✔; weather `ok` |
| 3 | Start menu "Zerknij – ekran", "Zerknij – ustawienia" | display and panel open | ✔ (user) |
| 4 | Newer installer over it, panel open | no "close applications" page; config kept; new version runs | ✔ `service-stop: 0`, Restart Manager found no applications, `runtime\` reinstalled, `bundle-install: 0`; config with the weather section kept; `bundle.json` `0.1.0+dd7f942`; no messages (user) |
| 5 | Uninstall from Settings → Aplikacje | program directory, `%APPDATA%\zerknij`, `%LOCALAPPDATA%\zerknij`, task, shortcuts gone; message about extensions | ✔ all gone, no Python process left; message shown (user) |

### Part B: the Latitude with the board

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Older installer over the checkout's service | the bundle's task replaces the checkout's; `doctor` "usługa (Harmonogram zadań)" ✔; the existing config untouched | ✔ (by accident first, instead of part A step 1) task → bundle `pythonw.exe`; config untouched; board connected |
| 2 | Board wizard: versions, "Wgraj firmware", the board shows data | both versions; progress; "Firmware wgrany" | ✔ "na płytce: 9215974, w instalatorze: cf8ea9f"; progress shown (LI1); flash 7 s; the board reported `cf8ea9f` 2 s later and showed data (user) |
| 3 | Extensions from `share\extensions` | the add-on directories are complete | ✔ `chrome` (12 files) and `thunderbird` (9) equal to git at `cf8ea9f` byte for byte; loading in Chrome skipped (the user: the extension does not depend on the installer) |
| 4 | Newer installer with the panel open; firmware step offers the newer version | upgrade; flash | ✔ `service-stop: 0`, `bundle-install: 0`; a panel save right after restarted the daemon (`by=self`; 29 s from stop to start); flash `cf8ea9f` → `dd7f942` 7 s, reported 2 s later |
| 5 | Uninstall; restore | everything gone; the checkout's service back | ✔ all gone, Claude Code and Codex hooks removed; backup restored, `install-service` from `.worktrees\settings`, firmware `9215974` written back; the hooks are reinstalled by the user (`zerknij claude-hooks install`, `codex-hooks install`) |

### Extra checks (plan I6, from the I3–I5 reviews)

| # | Check | Result |
|---|---|---|
| E1 | esptool progress under the daemon (LI1) | ✔ percentages shown in the wizard; the I4 fixtures replaced by recordings from the board (I1) |
| E2 | Isolated runtime: `1 1 False <runtime>` | ✘ `1 0 True <runtime>`: the `._pth` file sets isolated mode but not `no_user_site`, so `%APPDATA%\Python\Python312\site-packages` (and its `.pth` files) would be loaded if it existed; `sys.path` otherwise only the runtime |
| E3 | After `service-stop`: task disabled and not running; next install enables it; `service-stop` with nothing running well within 10 s | ✔ 4.5 s, task `Disabled`, no Python, API gone; nothing running: exit 0 in 3.1 s; the next install enabled the task. The task's `Stop` ends the daemon without its shutdown (no `daemon_stopped` in the log) |
| E4 | A provoked `bundle-install` failure (`api.listen: nie-adres`) | ✔ message box "Daemon nie odpowiada po 20 s; szczegóły w <log>", no "Otwórz ustawienia" (it does not name the config error) |
| E5 | Uninstall while the daemon cannot be stopped (started by hand) | ✔ the task is deleted (`bundle-uninstall: 1`, uninstall goes on); ✘ the program directory (55 files in use) and `%LOCALAPPDATA%\zerknij` stay, while the uninstall entry is gone |
| E6 | Upgrade while the panel is open (LI2) | ✔ the panel was used right after both upgrades |

### Re-check after the I6 fixes (installer `0.1.0+6684972`)

2026-11-03, Latitude. The user reported the re-check as passed and asked to go on without the detailed results; no per-step output was recorded.

| # | Check | Result |
|---|---|---|
| R1 | Upgrade `dd7f942` → `6684972`: the task and the daemon run with `-s -X utf8 -m zerknij run` | ✔ (user, no details) |
| R2 | `no_user_site` 1, `ENABLE_USER_SITE` False; a user-site `.pth` probe is not run by the daemon or `bundle-install` | ✔ (user, no details) |
| R3 | Fresh install: `claude: enabled: false`, `doctor` without Claude ✘, the extension hint names `zerknij settings` | ✔ (user, no details) |
| R4 | Weather wizard save restarts the daemon by itself | ✔ (user, no details) |
| R5 | Optional: the board wizard flashes `6684972` | not reported |

## Windows: ikona w zasobniku

Plan `docs/superpowers/plans/2026-11-03-windows-tray.md` (task T7; details in its "Live check results"). 2026-11-05, Latitude: part A in Windows Sandbox with the installer `0.1.0+23e228a`, part B on the Latitude from the checkout.

| # | Check | Expected | Result |
|---|---|---|---|
| LT1 | Install, panel open | "Z" icon within 10 s; tooltip "Zerknij: ekran …" | ✔ icon at once (`tray_icon_added` 0.5 s after `daemon_started`), "Zerknij: ekran brak płytki" |
| LT2 | A failing source (weather unreachable) | red icon, "Pogoda: błąd", the tooltip counts it | ✔ (user; the Sandbox log read at 12:37Z did not show it yet) |
| LT3 | "Otwórz ekran", "Otwórz ustawienia" | display and panel open | ✔ (user) |
| LT4 | "Zakończ", 3 min | icon gone, `daemon_stopped`, `quit_marker_skip` each minute | ✔ (user; the Sandbox log read at 12:37Z did not show it yet) |
| LT5 | Start menu "Zerknij – ustawienia" after LT4 | daemon, panel and icon back | ✔ (user, no details) |
| LT6 | Explorer restarted | icon back within 5 s | ✔ (user, no details) |
| LT7 | "Zakończ", then the installer again | `bundle-install: 0`, icon back | ✔ (user, no details) |
| LT8 | Sign out and in | icon after login | ✔ (user, no details) |
| LT9 | "Zakończ", sign out and in | daemon and icon back | ✔ (user, no details) |
| LT10 | Scale 150 %, then 100 % | icon sharp at both | ✔ (user, no details) |
| LT11 | The board connected | "Ekran: podłączony (COMn)" | ✔ (user, no details) |

## Linux: ikona w zasobniku

Plan `docs/superpowers/plans/2026-11-04-linux-tray.md` (task L5, on pc30 from the `feat/linux-tray` worktree).

| # | Check | Expected | Result |
|---|---|---|---|
| LL1 | After `zerknij install-service` | the orange "Z" left of the input-source indicator; tooltip "Zerknij: ekran …" || ✔ (user, 2026-11-04) |
| LL2 | A failing source (one that already fails, or weather with a bad URL in the panel, undone afterwards) | red icon, its menu line, the tooltip counts it || ✔ (user, 2026-11-04, no details) |
| LL3 | "Otwórz ekran", "Otwórz ustawienia" | the display, the panel logged in || ✔ (user, 2026-11-04) |
| LL4 | "Zakończ", then `zerknij settings` | the icon goes and `systemctl --user is-active zerknij` says inactive; then the service starts, the panel opens, the icon is back || ✔ 2026-11-04: `quit_requested`, `daemon_stopped`, service inactive with the marker; `zerknij settings` printed "Uruchomiono zerknij.service", removed the marker, `tray_registered` |
| LL5 | "Zakończ", sign out and in | the service and the icon are back || ✔ (user, 2026-11-04, no details) |
| LL6 | `gnome-extensions disable ubuntu-appindicators@ubuntu.com`, then `zerknij doctor`, then `enable` | the icon goes; doctor ✔ "zasobnik: brak StatusNotifierWatcher …"; the icon is back after enable || ✔ 2026-11-04: `tray_no_watcher` on disable, doctor "✔ zasobnik: brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)", `tray_registered` again within 5 s of enable |
| LL7 | The board connected | menu line "Ekran: podłączony (/dev/ttyACM0)" || ✔ 2026-11-04: `health.display_usb` connected on `/dev/ttyACM0` (firmware 9215974); the line seen in the menu by the user |
