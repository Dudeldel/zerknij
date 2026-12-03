# Zerknij daemon: installation

This document grows with every stage. Current scope: **M1** (core, screen lock, clock, weather), **M2** (Jira, Bitbucket), **M3** (Google Calendar, Chat, Tasks), **M6** (Claude: limits, statistics, sessions from hooks).

The examples assume the repo is cloned to `~/zerknij`; adjust the paths to your checkout. Texts the daemon prints or the display shows are in Polish and are quoted as they appear, sometimes with an English gloss in parentheses.

Everything up to [Windows 11](#windows-11) is about Linux. The Windows 11 section at the end lists what differs on Windows and refers back to the Linux sections for the rest; [Windows: instalator](#windows-instalator) after it builds and uses the Windows installer.

## Requirements

- Ubuntu with GNOME (Wayland or X11 session) and `systemd --user`
- [uv](https://docs.astral.sh/uv/getting-started/installation/); `uv` downloads Python 3.12 itself
- `dbus-daemon` (package `dbus`, installed by default on Ubuntu), also needed by the tests

## Installation

1. Dependencies:
   ```bash
   cd ~/zerknij/daemon
   uv sync
   ```
2. Configuration directory and config:
   ```bash
   mkdir -p ~/.config/zerknij && chmod 700 ~/.config/zerknij
   cp -n config.example.yaml ~/.config/zerknij/config.yaml
   ```
   `cp -n` does not overwrite an existing file. If `~/.config/zerknij/` already holds files of another version (e.g. v1), move them elsewhere first.
   The example config has the weather for Warsaw; set your location after the installation with the weather wizard of the settings panel, or by hand (see [Weather](#weather)).
   The example config has `atlassian.jira` and `atlassian.bitbucket` enabled, so without `~/.config/zerknij/secrets.yaml` step 3 fails with "Brak pliku … secrets.yaml" (file missing). Before step 3 create `secrets.yaml` and fill it in following steps 1–3 of [Atlassian (M2)](#atlassian-m2) or, to start without Jira and Bitbucket, remove the `atlassian` section from `config.yaml`.
3. Trial run in the foreground (Ctrl+C stops it):
   ```bash
   uv run zerknij run
   ```
   The first start creates `~/.config/zerknij/api_token` (mode 0600).
4. In a second terminal:
   ```bash
   uv run zerknij state session   # "state": "active"
   ```
5. Stop the trial run from step 3 (Ctrl+C), because the service will not start on a busy port. Then the `systemd --user` service (writes `~/.config/systemd/user/zerknij.service`, enables and starts it):
   ```bash
   uv run zerknij install-service
   ```
6. Check:
   ```bash
   uv run zerknij doctor          # every item with ✔
   ```

## Config version 2

`config.yaml` and `secrets.yaml` start with `version: 2`. The core keys (`api`, `privacy`, `logging`, `ui`, `display_usb`, `carousel`, `layout`) stay at the top level; every other key is a section owned by one module (`weather`, `atlassian`, `google`, `claude`, `browser`, `mail`, `media`, `discord`, `macros`). Compared to version 1 (files without `version`):

- `jira`, `bitbucket`, `dev_repo` and `branch` moved under `atlassian`;
- `calendar`, `chat` and `tasks` moved under `google`, next to `accounts`;
- the macro list moved to `macros.items`, `macro_board` to `macros.board` and `standup` to `macros.standup`;
- in `secrets.yaml` the `jira` and `bitbucket` credentials moved under `atlassian`.

`uv run zerknij run` (so also the service) and `uv run zerknij doctor` rewrite version 1 files to version 2 by themselves and print what they did, e.g. "Konfiguracja przepisana do wersji 2: … (kopia: …; komentarze zostały tylko w kopii)" (config rewritten to version 2; copy: …; comments kept only in the copy). Both files are checked before anything is written, so an invalid file leaves both untouched. Details:

- **Backups:** before the rewrite the original goes to `config.yaml.bak-v1` and `secrets.yaml.bak-v1` next to it; when that name is taken, to `.bak-v1.2`, `.bak-v1.3` and so on (an existing backup is never overwritten). A backup keeps the original's mode; the secrets backup is 0600.
- **Comments:** the rewritten file is plain YAML without comments; your comments are kept only in the backup. Copy the ones you need back by hand.
- **Going back to older code** (e.g. checking out a commit from before version 2): older code rejects the version 2 layout, so first restore the backups, e.g. `cp ~/.config/zerknij/config.yaml.bak-v1 ~/.config/zerknij/config.yaml` (and the same for `secrets.yaml`, keeping mode 0600).
- **Symlinked files:** a version 1 `config.yaml` or `secrets.yaml` that is a symbolic link is not rewritten: `run` stops with "… jest dowiązaniem symbolicznym, więc nie zostanie przepisany do wersji 2" (is a symbolic link, so it will not be rewritten to version 2), and `doctor` prints the same message and carries on with its checks. Replace the link with a regular file (e.g. `cp --remove-destination "$(readlink -f config.yaml)" config.yaml` in `~/.config/zerknij`) and run again, or rewrite the target file by hand to version 2 following `config.example.yaml`.
- Other commands that read the config (e.g. `state`, `watch`, `auth google`) understand a version 1 file in memory and never write it.

## Migrating from deskstation

The project used to be called `deskstation` (package, command, service, directories). To update an existing installation:

1. Stop the old service: `systemctl --user stop deskstation.service`.
2. `git pull`, then in `daemon/`: `uv sync`.
3. `uv run zerknij install-service`. The command stops, disables and removes the old `deskstation.service`, moves `~/.config/deskstation` and `~/.local/state/deskstation` to `~/.config/zerknij` and `~/.local/state/zerknij` (only when the new directories do not exist yet; with `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR` set it skips moving), points the Claude Code hooks at the new script, installs and starts `zerknij.service`. It prints what it moved.
4. `uv run zerknij doctor`.
5. Chrome: reload the extension in `chrome://extensions` (the ID is fixed, the token stays).
6. Thunderbird: remove the old "Deskstation" extension, install `extensions/thunderbird` again (new ID, section "Thunderbird (M5)") and enter the token in its options.
7. `gnome-terminal` tabs opened before the migration carry the old marker (`DESKSTATION_TAB`) and macros do not recognise them until they are opened again.
8. Web display: if `ui.dir` points at `build-web`, build it again. The firmware does not need flashing because of the rename.

## Weather

The `weather` section needs the forecast location in degrees: `latitude` (-90 to 90) and `longitude` (-180 to 180); `interval_s` (default 900, at least 60) sets how often the forecast is fetched. Open-Meteo needs no API key.

The easiest way is the settings panel's wizard (`uv run zerknij settings`, the weather section, "Otwórz kreator"): type a place name (at least 2 characters), pick it from the Open-Meteo search results ("Warszawa, Mazowieckie, Polska (52.23, 21.01)"), and save. The search runs in the panel's language (`ui.language`): a name is matched against place names in that language, so with `en` search for "Warsaw", not "Warszawa". When the saved coordinates match a result to about 500 m, that result is already chosen.

By hand, in `config.yaml`:

```yaml
weather:
  latitude: 52.2297
  longitude: 21.0122
  interval_s: 900
```

## Atlassian (M2)

Topics `jira` (my tickets) and `bitbucket` (PRs awaiting my review) plus the actions `jira.*`, `bitbucket.open`, `branch.*`. Each machine has its own `config.yaml` and its own `secrets.yaml`.

The easiest way is the settings panel's wizard (`uv run zerknij settings`, the Atlassian section, "Otwórz kreator"). Create the tokens first at https://id.atlassian.com/manage-profile/security/api-tokens, "Create API token with scopes":

- Jira: the Jira app, scopes `read:jira-work`, `read:jira-user`, `write:jira-work`;
- Bitbucket: the Bitbucket app, scopes `read:user:bitbucket`, `read:repository:bitbucket`, `read:pullrequest:bitbucket`.

The wizard asks for the Jira site, e-mail and token, and checks the token: through the `api.atlassian.com` gateway first (a token with scopes works only there; the cloud ID comes from `https://<site>/_edge/tenant_info`), then, when the gateway refuses it, through the site (a classic token without scopes), and sets `atlassian.jira.api_base` to match. Then you check the statuses to show, enter the Bitbucket workspace, e-mail and token, check the repositories, and save; the tokens go to `secrets.yaml`, the rest to `config.yaml`. Leaving the e-mail or token empty keeps the saved one (for Jira only while the site address stays the saved one). Leaving the Jira site empty sets up Bitbucket only, and leaving the Bitbucket workspace empty sets up Jira only (one of them is needed). `dev_repo` and `branch` stay in the section's form.

By hand:

1. **Tokens** at https://id.atlassian.com/manage-profile/security/api-tokens (logged in as the account owner):
   - Jira: "Create API token" (classic) or "Create API token with scopes" → Jira app, scopes `read:jira-work`, `write:jira-work`, `read:jira-user`;
   - Bitbucket: "Create API token with scopes" → Bitbucket app, scopes `read:repository:bitbucket`, `read:pullrequest:bitbucket`, `read:user:bitbucket`.
2. **`secrets.yaml`** (mode 0600, otherwise the daemon does not start). The command does not overwrite an existing file:
   ```bash
   (umask 077 && touch ~/.config/zerknij/secrets.yaml) && chmod 600 ~/.config/zerknij/secrets.yaml
   nano ~/.config/zerknij/secrets.yaml
   ```
   Content:
   ```yaml
   version: 2
   atlassian:
     jira:
       email: <Atlassian account address>
       api_token: <Jira token>
     bitbucket:
       email: <Atlassian account address>
       api_token: <Bitbucket token with scopes>
   ```
   `atlassian.jira` is required when `config.yaml` has `atlassian.jira`, and `atlassian.bitbucket` when it has `atlassian.bitbucket`. Tokens and their Basic form are masked in logs.
3. **`config.yaml`:** add the `atlassian` section from `config.example.yaml` (`jira`, `bitbucket`, `dev_repo` with the path of this machine's working repo, and `branch`). `atlassian.jira.statuses` are status names exactly as in Jira (case and spaces). With a scoped Jira token set `atlassian.jira.api_base: https://api.atlassian.com/ex/jira/<cloudId>` (the `api.atlassian.com` gateway; the cloud ID is returned by `https://<site>.atlassian.net/_edge/tenant_info`); `atlassian.jira.site` stays the address used for links.
4. **Restart and check:**
   ```bash
   systemctl --user restart zerknij
   uv run zerknij doctor                    # ✔ also for sekrety, Jira, Bitbucket
   uv run zerknij watch jira bitbucket
   ```

## Google (M3)

Topics `calendar` (meetings with Meet, `meeting.soon` events), `chat` (unread in Google Chat) and `tasks` (Google Tasks) plus the actions `chat.open`, `tasks.complete`, `tasks.uncomplete`. All three topics use the work account `work`. The OAuth client file is the same on every machine, while each machine has its own token (`auth google`).

**First way: the settings panel's wizard** (`uv run zerknij settings`, "Moduły" → "Google" → "Otwórz kreator"), one account per run. It walks through the console steps below with links (project, the three APIs, the Chat app for the chat on a Workspace account, the consent screen, a "Desktop app" client). The consent screen of a project outside a Workspace organization is **External** and must be **published** ("Audience" → "Publish app", status "In production", no verification): in "Testing" Google revokes the consent after 7 days. Signing in then shows "Google hasn't verified this app" → "Advanced" → "Go to … (unsafe)". In a Workspace organization's project, "Internal" is enough. Then the wizard takes the account (`work` or `private`), its address and the client JSON (pasted or loaded; written to `~/.config/zerknij/google/client-<account>.json` with mode 600; empty keeps the saved address and file), the features read from that account (ticking one moves it to this account), the consent in the browser (Google sends you back to the panel; the token is checked and written as `auth google` does), and "Wgraj zmiany". A second account is a second run. The steps below are the manual way.

1. **Google Cloud console** (once, in a browser logged in to the work account). One project in your Workspace organization:
   - project: an existing one or a new one (https://console.cloud.google.com/projectcreate). If the organization does not allow creating projects, you need a Workspace administrator;
   - enable Calendar API, Google Chat API and Tasks API in it (the "Enable" button):
     - https://console.cloud.google.com/apis/library/calendar-json.googleapis.com
     - https://console.cloud.google.com/apis/library/chat.googleapis.com
     - https://console.cloud.google.com/apis/library/tasks.googleapis.com
   - consent screen: https://console.cloud.google.com/auth/overview → "Get started", app name `Zerknij`, support e-mail: your work address, **Audience: Internal** (no publishing; the token does not expire after 7 days);
   - OAuth client: https://console.cloud.google.com/auth/clients → "Create client" → type **Desktop app** → "Create" → "Download JSON";
   - **Chat App** (without it the Chat API answers 404): https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat, name `Zerknij`, avatar `https://developers.google.com/chat/images/quickstart-app-avatar.png`, description e.g. `Reads unread messages`, **interactive features disabled** ("Enable Interactive features" unchecked), "Save". Leave "Build this Chat app as a Workspace add-on" checked (unchecking it cannot be undone; this variant is known to work).
2. **Client file** (on every machine; from your downloads directory, e.g. `~/Downloads`):
   ```bash
   install -d -m 700 ~/.config/zerknij/google
   install -m 600 ~/Downloads/client_secret_<client-id>.json ~/.config/zerknij/google/client-work.json
   ```
3. **`config.yaml`:** add the `google` section from `config.example.yaml` (`accounts`, `calendar`, `chat` and `tasks`). `google.accounts.work.email` is the address of the account you log in with. `google.tasks.lists` is `all` or list titles exactly as in Google Tasks.
4. **Login** (on every machine, after step 3, because the command reads the address from the config):
   ```bash
   uv run zerknij auth google --account work
   ```
   Opens the browser. Choose the work account and **grant all permissions** on the consent screen. At the end the tab shows "Zerknij: zgoda zapisana" (consent saved), and the terminal the token path (`~/.config/zerknij/google/token-work.json`, 0600). With partial consent or a different account nothing is saved, and the message says what to do.
5. **Restart and check:**
   ```bash
   systemctl --user restart zerknij
   uv run zerknij doctor                    # ✔ also for google (work), kalendarz, chat, tasks
   uv run zerknij watch chat calendar tasks
   ```
6. **Update to the version with muted Chat spaces** (on every machine): the `chat` topic skips spaces muted in Google Chat (`spaceNotificationSetting`), which needs the new scope `chat.users.spacesettings`. After the update run `uv run zerknij auth google --account work` and grant all permissions. Until then the `chat` topic has the error "token bez wymaganych uprawnień, uruchom zerknij auth google --account work" (token lacks the required permissions). Then `uv run zerknij action source.refresh '{"topic": "chat"}'` or restart the service.

## Chrome (M4)

Topic `messengers` (unread counts from the Messenger and WhatsApp tab titles, a `new_item` event when it grows), switching to an existing tab in all open actions (`jira.open`, `bitbucket.open`, `chat.open`, `branch.open_ticket`, `branch.open_pr`), the `messengers.open` action and `meet.join` with auto-join in Meet. Messenger is the tab `https://www.facebook.com/messages/…` (messenger.com is not watched).

**First way: the settings panel's wizard** (`uv run zerknij settings`, section "Settings panel", "Moduły" → "Przeglądarka" → "Otwórz kreator"): it shows the `extensions/chrome` directory of this checkout to copy (step 1 below), "Pokaż token" shows the daemon's address and the API token to paste into the extension's options (step 2; the token is shown once and stored nowhere), and it waits until the extension connects (the `doctor` line). Steps 3–5 stay as below.

1. **Extension:** `chrome://extensions` → "Developer mode" (top right) → "Load unpacked" → the `extensions/chrome` directory of this machine's checkout (e.g. `~/zerknij/daemon/extensions/chrome`). The file dialog hides dot directories (e.g. `.worktrees`): Ctrl+H, or Ctrl+L and paste the path. The ID of the "Zerknij" extension is always `kbghafdjcclncoplmoeejlofdjoljihl` (key in `manifest.json`).
2. **Options:** on the extension "Details" → "Extension options": "Token daemona" from `cat ~/.config/zerknij/api_token`, "Adres daemona" empty (`ws://127.0.0.1:8765`) or matching `api.listen` → "Zapisz".
3. **Config (optional):** the `browser` section from `config.example.yaml`; without it the defaults from the example apply. `browser.meet` sets the microphone and camera for auto-join (both off by default). After a change `systemctl --user restart zerknij`.
4. **Memory Saver:** `chrome://settings/performance` → "Always keep these sites active" → add `facebook.com` and `web.whatsapp.com`. A discarded tab does not change its title, so the counter would freeze.
5. **Check:**
   ```bash
   uv run zerknij doctor            # ✔ rozszerzenie chrome: połączone, wersja 0.1.0
   uv run zerknij state messengers
   ```

After a `git pull` with changes in `extensions/chrome`: the reload icon next to "Zerknij" in `chrome://extensions`. The counter shows a drop (e.g. after reading) with a delay of about 5 s and a rise immediately, so a tab title flashing with a new message does not change the topic.

## Thunderbird (M5)

Topic `mail` (unread from the Inbox of each configured account in Thunderbird, `new_item` events) and the `mail.open` action. The Thunderbird extension collects the data and sends it to the daemon, so Thunderbird must be running: without it `mail` is `stale`. Each machine has its own Thunderbird accounts, its own extension installation (with that machine's token) and its own `mail` section in the config. Menu names below are from Thunderbird's English UI.

**First way: the settings panel's wizard.** Do steps 1, 2 and 6 below, then open the panel (`uv run zerknij settings`, section "Settings panel"), "Moduły" → turn "Poczta" on (or its "Otwórz kreator" button). The wizard: it packs the add-on of this checkout into `~/.local/state/zerknij/zerknij-thunderbird.xpi` (the state directory) and shows its path for "Install Add-on From File…" (step 3; the file dialog takes a pasted path after Ctrl+L); "Pokaż token" shows the daemon's address and the API token for the add-on's options (step 4; the token is shown once, stored nowhere); "Wgraj zmiany" turns the module on with no accounts yet (`mail: {}`) and restarts the daemon; it waits until the add-on connects and sends its accounts (while the module does not run, the line says why); you tick the accounts to show (addresses the add-on reports, configured ones ticked); you give each a label and its webmail (Gmail for `gmail.com` and `googlemail.com` addresses, otherwise the `https://` address of the inbox); "Wgraj zmiany" writes them and restarts the daemon. An empty list of accounts means Thunderbird has none or the add-on has not sent them yet. Step 5 is the manual way.

1. **Accounts in Thunderbird** (each machine separately), for example:
   - Gmail (work and private): via OAuth2 (Google login window). When the Workspace administrator disabled IMAP or blocks the app (e.g. `Error 400: access_not_configured`), the work account needs the administrator;
   - o2: first at https://poczta.o2.pl "Opcje" → "IMAP/POP" → "Włącz IMAP" (with two-step login create a "hasło do programu pocztowego", i.e. a mail client password), then in Thunderbird IMAP `poczta.o2.pl`, 993, SSL/TLS, SMTP `poczta.o2.pl`, 465, SSL/TLS;
   - Outlook.com: first in Outlook on the web "Settings → Mail → Forwarding and IMAP → Let devices and apps use IMAP" → "Save", then in Thunderbird IMAP `outlook.office365.com`, 993, SSL/TLS, OAuth2 authentication.
2. **Fast refresh of messages read in Gmail**, for every Gmail account. Without it, reading a mail in Gmail on the web may reach Thunderbird (and the daemon) hours later.
   - "Account Settings → Server Settings" → "Check for new messages every 1 minutes", "Allow immediate server notifications when new messages arrive" checked;
   - "Settings → General → Config Editor…" → search for `mail.server.server*.hostname` (the editor filters by preference name only, the asterisk works as a wildcard; searching for `imap.gmail.com` finds nothing and offers to create a useless entry) and read N from the rows with the value `imap.gmail.com`;
   - for every such N search for `mail.server.serverN.use_condstore` and `mail.server.serverN.force_select_imap` and set them to `true` (add a missing entry as Boolean with the + button);
   - restart Thunderbird.
3. **Packing and installing the extension** (from this machine's checkout). Before packing, `git status --short --ignored extensions/thunderbird` must print nothing (hidden files from subdirectories, e.g. editor backup copies, would end up in the XPI):
   ```bash
   mkdir -p dist
   (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/zerknij-thunderbird.xpi *)
   cp dist/zerknij-thunderbird.xpi "$(xdg-user-dir DOWNLOAD)/"
   ```
   In Thunderbird "Add-ons and Themes" → gear → "Install Add-on From File…" → `zerknij-thunderbird.xpi` from the downloads directory → "Add". The extension survives a Thunderbird restart. Update: pack and install the same way, without uninstalling (uninstalling erases the token from the options).
4. **Token in the extension options:** "Add-ons and Themes" → Zerknij → options: "Adres daemona" `ws://127.0.0.1:8765` (change only with a different `api.listen`) and "Token API", i.e. the content of `~/.config/zerknij/api_token` (`cat ~/.config/zerknij/api_token`), then "Zapisz".
5. **`config.yaml`** (the manual way): add the `mail` section from `config.example.yaml` with the addresses and labels of your accounts (address as in Thunderbird, case-insensitive), then `systemctl --user restart zerknij`. `accounts` may be empty (or left out): the module then runs and `mail` has no accounts and a count of 0.
6. **Thunderbird autostart in the background** (the command does not overwrite an existing file). `--headless` starts Thunderbird without a window: accounts synchronise and the extension connects to the daemon. `Exec=thunderbird --headless` works for the deb package and for the snap (`/snap/bin` is on the session `PATH`). Existing file without `--headless`: `sed -i 's/^Exec=thunderbird$/Exec=thunderbird --headless/' ~/.config/autostart/thunderbird.desktop`.
   ```bash
   mkdir -p ~/.config/autostart
   (set -C; cat > ~/.config/autostart/thunderbird.desktop) <<'EOF'
   [Desktop Entry]
   Type=Application
   Name=Thunderbird
   Exec=thunderbird --headless
   X-GNOME-Autostart-enabled=true
   EOF
   ```
7. **Check:**
   ```bash
   uv run zerknij doctor                    # ✔ rozszerzenie thunderbird: połączone, wersja 0.1.0
   uv run zerknij state mail                # accounts from mail.accounts
   ```

## Desktop (M7)

Topics `media` (player) and `mic` (microphone), actions `media.*`, `mic.*`, `session.lock` (screen lock like Super+L) and `macro.run`, the `macros` topic with macros from the config and built-in ones (`standup` labelled "Podsumowanie wczoraj", `branch.open_ticket`, `settings.open` labelled "Ustawienia daemona", which opens the settings panel in the browser as `zerknij settings` does; the `branch.open_pr` action has no macro) and the `macro.finished` event. Each machine has its own `macros` section (with `items`, `board` and `standup`) in `config.yaml`. Add them only once the service runs M7 code (`uv run zerknij install-service`): older code rejects unknown keys, and the service stays `failed`.

### Media

The `media` topic reads the player via MPRIS on the session bus (state, title, artist, album, cover art) and reacts to its changes. Spotify by default; the `media` section sets another player (MPRIS name without `org.mpris.MediaPlayer2.`):

```yaml
media:
  player: spotify
```

When the player is not running, the topic has `available: false`, and the actions `media.play_pause`, `media.next` and `media.previous` end with `unavailable`.

### Microphone

The `mic` topic (`muted`, `source`) is about the default audio source and has no configuration. The daemon keeps `pactl subscribe` running and reads the state with `pactl` (PulseAudio or PipeWire with `pipewire-pulse`). Actions: `mic.toggle_mute` and `mic.set_mute '{"muted": true}'`.

### Macros

A macro from the config is a list of steps executed in order. Each step is a map with a single key (`launch`, `browser.tab_group`, `browser.tabs`, `terminal`, `action` or `wait`) holding the step's fields and optionally `continue_on_error` (default `false`: a failing step stops the macro) and `timeout_s` (default 30 s, for `wait` `seconds` + 5 s, at most 600 s). Startup from `config.example.yaml`:

```yaml
macros:
  items:
    - id: startup
      label: Startup
      steps:
        - browser.tabs:
            tabs:
              - https://www.facebook.com/messages/
              - {url: "https://mail.google.com/mail/u/?authuser=jan.kowalski@example.com", title: jan.kowalski@example.com}
              - {url: "https://mail.google.com/mail/u/?authuser=jan.prywatny@example.org", title: jan.prywatny@example.org}
              - https://poczta.example.org/
              - https://web.whatsapp.com/
              - https://outlook.cloud.microsoft/mail/
              - https://tasks.google.com/?authuser=jan.kowalski@example.com
        - launch: {argv: [discord], skip_if_running: Discord}
        - launch: {argv: [spotify, --audio-api=pulseaudio], skip_if_running: spotify}
        - launch: {argv: [keepass2], skip_if_running: cli}
        - terminal:
            tabs:
              - {cwd: /home/user/work/app}
              - {cwd: /home/user/work/app, command: claude}
```

- **`browser.tab_group`:** a tab group in Chrome via the M4 extension. Tabs that are already open join the group without duplicates. Without a connected extension the daemon starts Chrome and waits for the connection.
- **`browser.tabs`:** tabs in Chrome without a group, via the M4 extension. `tabs` is a list of 1–20 items: a bare http(s) URL or a map `{url, title}`, where the optional `title` (1–200 characters) is a fragment of the tab title, compared case-insensitively. A tab matches an item when its URL starts with the origin and path of the item's URL (the query, e.g. `?authuser=`, does not count) and, with `title`, its title also contains `title`. A matching tab stays where it is (in its window and group, if any, without moving). A missing one opens in the background in the most recently active window (with no windows, in a new window). One tab counts for one item, and among several matching tabs the most recently used wins. At the end the first item's tab becomes active. A repeated macro duplicates nothing. Unlike `browser.tab_group` the step creates no group: the extension cannot see saved and closed groups, so `browser.tab_group` would create a second group with the same name. `title` tells Gmail accounts in one profile apart: after the redirect both have the URL `https://mail.google.com/mail/u/<number>/…`, and only the e-mail address in the tab title differs. A tab that is still loading may not have the e-mail in its title yet, so Startup repeated right after the first one may add a second tab for the same Gmail account. Without a connected extension the daemon starts Chrome with the first URL and waits for the connection; the extension does not duplicate that tab. The `open_tabs` command is known to the extension from this version of the repo: after `git pull` reload it in `chrome://extensions`, otherwise the step fails with `failed`.
- **`launch`:** `argv` is a list (no shell parsing), but the program starts through a login shell (`bash -lc`), so `PATH` is the same as in a terminal. That is why `spotify` from the snap works without a full path, even though the service does not have `/snap/bin` on its `PATH`. The application starts in its own systemd scope and survives a daemon restart and stop. The optional `env` adds environment variables.
- **`skip_if_running`:** a process name (`pgrep -x`), at most 15 characters, because the kernel truncates process names to 15 characters. When a process with that name is running, the step is skipped (`skipped: true`). The process name may differ from the program name: KeePass2 runs under Mono as `cli`. `doctor` checks the name while the application runs (item `makro <id>`), and the programs from `argv` in a login shell with the service `PATH` (`systemctl --user show-environment`).
- **`terminal`:** one new GNOME Terminal window with tabs (`cwd` and an optional one-line `command`). A tab with `command` runs it in `bash -ic` (with `.bashrc`, e.g. nvm), and a shell remains after it ends. Every tab gets the marker `ZERKNIJ_TAB=<macro>/<step>/<tab>` in its environment. When the macro is repeated, the daemon looks for the markers in the tab shells and opens only the missing tabs in a new window: a closed tab comes back on the next Startup, and open ones are not duplicated. When all are present, the step is skipped. Only the tab shell counts (a process whose parent is GNOME Terminal). A program started in a tab inherits the marker, but when it outlives the closed tab (e.g. a server from `npm run dev &`), it does not block restoring the tab. A tab opened by hand has no marker, so it does not count. After opening tabs the step waits up to 5 s for their shells to appear in the system, so a macro repeated right after the first one duplicates nothing. A tab inherits the environment of the service, not of the terminal the action was called from (e.g. the service `PATH` without `/snap/bin`). Programs added to `PATH` in `.bashrc` (e.g. `claude` via nvm) are available, because the tab shell reads `.bashrc`.
- **`action`:** a daemon action, e.g. `{action: {name: source.refresh, params: {topic: jira}}}`.
- **`wait`:** a pause, e.g. `{wait: {seconds: 2}}`.

A macro runs independently of the client that called it: a disconnect does not interrupt it. One instance of a given macro runs at a time; a second call gets `busy`. Before each step the daemon checks the session state: a screen lock (or a logout) stops the macro at the next step with the error `locked`, even with `continue_on_error`. The result of the last run (`last_run`) is in the `macros` topic and survives a daemon restart.

### Macro board

The Macros screen shows three favourite macros as status rows and the "Wszystkie" (all) tile, which opens a full-screen popup with an icon grid of all macros. The look and the favourites are set in the config; without them the screen works (a lightning icon in the macro color, favourites are the first three macros). The screen shows only the first 24 macros (favourites and "Wszystkie"); a favourite at a position above 24 does not appear on the screen.

- **`icon`:** optional icon name of a macro from the config, one of the 54 names listed below (glyphs from https://fonts.google.com/icons). A name outside the list is a config error.
- **`color`:** optional macro color, the same set as Chrome tab group colors: `grey`, `blue`, `red`, `yellow`, `green`, `pink`, `purple`, `cyan`, `orange`.
- **`macros.board.favorites`:** list of macro ids shown as favourites, at most 3, in the given order. An id is a macro id from `macros.items` or a built-in macro (`standup`, `branch.open_ticket`, `settings.open`). A repeated or unknown id is a config error. A built-in macro without its section (`standup` without `macros.standup`, `branch.open_ticket` without `atlassian.jira`) is simply skipped, so one list works on several machines. Without `macros.board` the favourites are the first three macros (in order: macros from the config, `standup`, `branch.open_ticket`). An explicit empty list (`favorites: []`) leaves only the "Wszystkie" tile.
- Built-in macros have a fixed look: `standup` (`record_voice_over`, `purple`), `branch.open_ticket` (`confirmation_number`, `blue`) and `settings.open` (`settings`, `grey`). Without `macros.board`, the first three available macros are the favourites, so with fewer than three of your own "Ustawienia daemona" is among them.

Icons (54): `mail`, `chat`, `forum`, `sms`, `event`, `schedule`, `videocam`, `music_note`, `mic`, `lock`, `task_alt`, `refresh`, `open_in_new`, `bolt`, `rocket_launch`, `record_voice_over`, `confirmation_number`, `merge`, `smart_toy`, `sync`, `history`, `apps`, `language`, `link`, `home`, `work`, `code`, `terminal`, `folder`, `description`, `bug_report`, `build`, `settings`, `search`, `cloud`, `database`, `dns`, `shopping_cart`, `payments`, `receipt_long`, `account_balance`, `school`, `star`, `favorite`, `bookmark`, `calendar_month`, `call`, `groups`, `person`, `photo_camera`, `monitoring`, `dashboard`, `map`, `memory`.

A macro link is an ordinary macro with a single `browser.tabs` step (the tab is switched to or, when missing, opened):

```yaml
macros:
  board:
    favorites: [startup, lock, standup]
  items:
    - id: jira
      label: Jira
      icon: confirmation_number
      color: blue
      steps:
        - browser.tabs:
            tabs:
              - https://demo.atlassian.net/jira/your-work
```

`doctor` (item `ulubione makra`, favourite macros) lists which favourites the daemon will publish and which it skipped (e.g. `pominięte: standup (brak sekcji standup)`).

### Standup

The built-in `standup` macro compiles a standup list: "Zrobione" (done: your tickets, assigned to you now or earlier, moved from `from_status` to `to_status` since the start of the previous working day from `workdays`), "W toku" (in progress: your tickets in `from_status`) and "Pushe" (pushes: your commits on remote branches of the repos in `repos`, after `git fetch`). `macros.standup` from `config.example.yaml`:

```yaml
macros:
  standup:
    repos: [/home/user/work/app]
    author_email: jan.kowalski@example.com
    from_status: In Dev
    to_status: To Test
    exclude_branches: ["origin/HEAD", "origin/master", "origin/main", "origin/develop", "origin/stable*", "origin/release*"]
    workdays: [mon, tue, wed, thu, fri]
```

- `author_email` is the commit author address (`git config user.email` in the repo).
- Status names exactly as in Jira. Without `atlassian.jira` the Jira sections are empty, and the result carries a warning.
- `exclude_branches` are remote branch patterns (as in `git log --exclude`) whose commits do not go into "Pushe".
- A Jira or `git fetch` error does not abort the standup: the result is partial, and the message goes into `warnings` and into the "Uwagi:" (notes) section at the end of the text.

`doctor` (item `standup`) checks that each repo is a git repository, that each `exclude_branches` pattern matches some remote branch and that the statuses exist in Jira. Branches outside the patterns without a ticket key (e.g. `hotfix-abc`) are listed as a note (count and up to 10 examples): they may be main branches worth adding to `exclude_branches`. `doctor` does not run `git fetch`, so remote branches are as of the last fetch.

### Check

```bash
systemctl --user restart zerknij
uv run zerknij doctor          # ✔ media (spotify), mic, makro startup, ulubione makra, standup
uv run zerknij watch media mic macros
```

## Computer stats

Topic `system` (the "Komputer" screen): CPU load, RAM with swap, CPU temperature, network traffic, usage of the `/` disk and the top 3 processes by CPU and RAM, read every 2 s from `/proc` and `/sys`, charts of the last 2 minutes. Nothing to configure: the topic is always enabled and has no section in `config.yaml`. History lives only in memory, so after a service restart the charts start empty.

`doctor` (item "statystyki komputera") shows the chosen temperature sensor, the network interfaces counted for traffic (physical only, without `lo`, bridges, `veth`, VPN and minikube networks) and the usage of the `/` disk.

Supported sensors (CPU package temperature only, in this order):
1. `coretemp` "Package id 0" (Intel);
2. `k10temp` "Tdie", otherwise "Tctl" (AMD);
3. `zenpower` "Tdie", otherwise "Tctl" (AMD, out-of-tree module);
4. the `x86_pkg_temp` zone from `/sys/class/thermal`.

The daemon does not read other chips (e.g. `dell_smm`, whose readout can stall the system for a moment). "brak czujnika" (no sensor) in `doctor` (and no temperature chart) usually means that the `coretemp` or `k10temp` module is not loaded (`lsmod | grep -E 'coretemp|k10temp'`).

Units on the display are powers of 1024 (`kB`, `MB`, `GB`, `TB`), as in `df -h` and `free -h`: 32 GiB of RAM is "32,0 GB".

## Discord

Topic `discord` (the "Czaty" tile on the Communication screen, together with Google Chat): conversations of the Discord app (snap) with the sender, the text of the last message and the unread count, plus the `discord.open` action (tapping a row raises the Discord window). The daemon listens on the session bus in monitor mode (Discord's notifications, their dismissal after reading and the counter from the app icon), without a token and without the Discord API. **First way: the settings panel's wizard** (`uv run zerknij settings`, "Moduły" → turn "Discord" on, or its "Otwórz kreator" button): "Sprawdź" shows the `doctor` line below (✔ whether or not Discord is running), "Wgraj zmiany" adds the section and restarts the daemon. The manual way is the section in `config.yaml` (without it the topic is `disabled`, and the action ends with `unavailable`):

```yaml
discord:
  command: [discord]   # argv of the discord.open action, via bash -lc like macro launch steps
```

Add it only once the service runs this stage's code (`uv run zerknij install-service`): older code rejects unknown keys.

Notifications must be enabled in Discord's settings (Notifications → desktop notifications). Discord sends them only when its window is not active and the status is not "Do Not Disturb", so messages read as they arrive in an open window do not reach the display. The unread counter comes from the app icon and drops after reading.

`doctor` (item "Discord", only with a `discord` section) shows:
- ✔ "Discord uruchomiony" (running) or ✔ "Discord nie działa" (not running);
- ✘ "odmowa monitora szyny DBus (…)" when the session bus refuses the monitor;
- ✘ "brak szyny sesji DBus" when `doctor` cannot see the session bus.

The conversation list lives only in memory: after a service restart (or a daemon restart after a bus error) it is empty until the next message. Conversation names, senders and texts never reach logs or error messages; logs carry only numbers (e.g. the number of Discord connections) and error class names.

## Display

The station's display is the `display/` directory of this repo (C on LVGL, in the browser via WebAssembly, 800×480). The daemon serves the built `index.html` under `/ui/` (token in the URL, like every endpoint), and `zerknij ui` opens it in a Chrome window. The display fetches the track's cover art through the daemon (`GET /api/v1/media/art`, only in an `active` session). Build requirements (cmake, ninja, emsdk 6.0.11) are in `display/README.md`.

1. Build the display:
   ```bash
   cd ~/zerknij/display
   source ~/emsdk/emsdk_env.sh
   emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web   # first time only
   cmake --build build-web -j8                             # output: build-web/index.html
   ```
2. In `~/.config/zerknij/config.yaml` the directory with the built display:
   ```yaml
   ui:
     dir: ~/zerknij/display/build-web
   ```
   Older daemon code rejects the unknown `ui` key (the service stays `failed`), so first run the service with the display code (`uv run zerknij install-service`).
3. Restart the service:
   ```bash
   systemctl --user restart zerknij
   ```
4. Open the display:
   ```bash
   uv run zerknij ui        # "Otwieram ekran w Chrome"
   ```
   A Chrome window in app mode, 800×480. The token reaches Chrome through the file `~/.local/state/zerknij/ui-start.html` (0600) with a redirect, not through process arguments. After every rebuild of the display it is enough to reload the window (Ctrl+R); no service restart needed.

The display scrolls through the layout's screens every 15 s (the default layout's, see "Layout"), a touch pauses scrolling for 60 s. The core key `carousel` changes the interval or turns scrolling off (the "Przewijanie ekranów" group on the panel's "Rdzeń" page):

```yaml
carousel:
  auto_advance: true   # false: the screen changes only when you touch it
  interval: 15         # seconds on one screen, 5 to 600
```

The daemon sends the key to the display in the `layout` topic (`carousel: {auto_advance, interval_s}`), so a panel save of it reloads the screens without a restart, as a `layout` save does. A display older than the key ignores it and keeps scrolling every 15 s. While the computer is locked it shows only a dimmed clock.

### Troubleshooting (display)

- **404 "Brak klienta ekranu: ustaw ui.dir w config.yaml i zbuduj display"** (in the window or from `zerknij ui`, exit code 1): `ui.dir` missing from the config or no `<ui.dir>/index.html`. Build the display (step 1), set `ui.dir` (step 2), restart the service.
- **Empty cover art (placeholder tile on the Music screen):** the player does not provide cover art (`art_url` empty in `uv run zerknij state media`), the daemon did not fetch it (type other than JPEG or PNG, `media_art_bad_type` in the log; file over 2 MB; network error) or the cover is a progressive JPEG the display does not decode. While locked there is deliberately no cover art.
- **"Brak połączenia z daemonem"** (no connection to the daemon): the service is not running (`systemctl --user status zerknij`) or the token in the window URL is stale (e.g. after deleting `api_token`); close the window and run `uv run zerknij ui` again. After the service starts the display reconnects by itself within a few seconds.
- **"Brak tokenu: otwórz przez zerknij ui"** (no token): the page was opened without a token in the URL (e.g. a hand-typed `http://127.0.0.1:8765/ui/`). Open the display with `uv run zerknij ui`.
- **"Nie można uruchomić ekranu"** (the display could not start): the browser did not start the program (e.g. a corrupt or incomplete `index.html` during a build). Rebuild the display and reload the window.

## Layout

The screens of the display come from the daemon's topic `layout`: a top bar of counters and up to eight screens (tabs), each a set of widgets on a grid of 6 columns by 4 rows. Without a `layout` key in `config.yaml` the daemon composes the default layout (below); a `layout` key replaces it completely, nothing is merged. You build the layout on the "Układ" page of the settings panel (`uv run zerknij settings`, "Settings panel" below), or write the key by hand. A save from the page reloads the screens of the board and the web display without restarting the daemon. The daemon reads a hand-edited key only at start, so that needs a restart (`systemctl --user restart zerknij`), and an invalid key stops the daemon like any other config error.

### The "Układ" page

The page edits the `layout` key as the other pages edit their sections: the change stays in the panel's draft until "Wgraj zmiany" ("Odrzuć" drops it), and the draft stays while you move between the panel's pages.

- **Screens and tiles.** Tabs are the screens (1 to 8; "+ ekran" adds one, the gear on the selected tab opens "Ustawienia ekranu": name, icon, color, "Usuń ekran"). The 6×4 grid shows the selected screen's widgets as tiles with the icon, the name and the size. Drag a widget type from the palette ("Przeciągnij na siatkę") onto the grid, move a tile by dragging, resize it by the handle in its bottom-right corner; a click on a tile opens its dialog (its options, the size range, "Usuń"). A move, resize or drop that would leave the grid, overlap another tile or break the size range is refused with a short note under the grid ("Widget wychodzi poza siatkę", "Tu stoi już inny widget", "Ten widget nie może mieć takiego rozmiaru"), and the tile stays where it was. Tabs are reordered by dragging.
- **Widgets that cannot be used.** A widget of a module that is off shows "moduł wyłączony" (it can stay on the screen and is unavailable, see above). A generic widget (`list`, `value`, `counter`) is chosen with a `topic` ("— wybierz —" until you pick one); a type that no topic offers a view for is greyed with "brak tematów z tym widokiem" and cannot be dragged. A tile for a widget type the daemon does not know (only from a hand edit) shows "nieznany widget": it can be moved and removed, not resized or configured. A generic widget without a `topic` is a validation error: its tile is marked and the save is refused with the same mark.
- **Bar.** "Pasek" holds the counter chips (up to 6, never a duplicate); "+ licznik" adds a typed counter or the `counter` view of a topic, chips are reordered by dragging.
- **The default.** Without a `layout` key the page shows the default layout with the note "Układ domyślny (złożony z włączonych modułów)"; the first edit copies it into the draft. "Przywróć domyślny" removes the key from the draft (no confirmation; "Odrzuć" undoes it before the save), so the save reloads the composed default.
- **A malformed key.** A `layout` value that does not have the documented structure (possible only after a hand edit while the daemon runs) is not edited: the page says "Klucz layout w config.yaml ma postać, której edytor nie obsługuje. Popraw go ręcznie albo przywróć układ domyślny." and offers only "Przywróć domyślny". A well-formed key that fails validation is edited as usual, with the errors marked on the tiles, tabs and the bar.

**Saving.** "Wgraj zmiany" with a draft that differs from the saved config only in `layout` and `carousel` (and with no change to `secrets.yaml`, and none still waiting for a restart from an earlier save) republishes the `layout` topic: the screens reload on the board and in the web display, the panel says "Zapisano, ekrany przeładowane" and the daemon keeps running. A save that also changes another key or `secrets.yaml` restarts the daemon as every save does ("Settings panel" below).

```yaml
layout:
  bar: [mail, jira, {counter: example}]    # up to 6 counters of the top bar
  screens:                                  # 1 to 8 screens, in the order of the tabs
    - name: Start                           # the tab's label, 1 to 24 characters
      icon: schedule                        # a macro icon name (protocol/macro_icons.json)
      color: orange                         # optional, one of the macro colors
      widgets:
        - {type: meeting_next, at: [0, 0], size: [3, 2]}
        - {type: weather_now, at: [3, 0], size: [3, 2]}
        - {type: list, at: [0, 2], size: [6, 2], options: {topic: example}}
```

- **Grid and placement.** `at: [column, row]` is the top-left cell (columns 0 to 5, rows 0 to 3), `size: [columns, rows]` the cells the widget covers; it must fit inside the 6×4 grid, and widgets of one screen must not overlap (touching is fine). Every widget has its `type`, `at` and `size`; `options` only where the table says so. A screen has `name`, `icon` and `widgets` (an empty list is allowed), and `color` is optional; `bar` and `screens` are both required.
- **Colors** are `grey`, `blue`, `red`, `yellow`, `green`, `pink`, `purple`, `cyan` and `orange`; **icons** are the names in `protocol/macro_icons.json`, the same as for macros.
- **Bar counters.** A bar entry is one of `mail`, `chats` (Google Chat and Discord together), `messengers`, `jira`, `bitbucket`, or `{counter: <topic>}` for the `counter` view of a module's topic (`view.<topic>.counter`, "Views and widgets" in `docs/modules.md`). An entry whose topic is off (or has no such view) is left out of the bar. The layout gives each counter the first screen with an available widget of its topic (what a tap on the counter shows), if any. Weather and the microphone are the bar's fixed part and not in `bar`.
- **A widget whose module is off** or whose `type` is unknown is not an error: the layout marks it unavailable (`module_off`, `unknown_type`). A `type: list`, `value` or `counter` with a `topic` that has no such view is likewise unavailable, not a config error.

Widget types, sizes `columns×rows` (minimum and maximum) and options:

| Type | Module | Topics | Options | Min | Max |
|---|---|---|---|---|---|
| `meeting_next` | google | `calendar` | | 3×2 | 6×2 |
| `meetings_today` | google | `calendar` | | 3×2 | 6×4 |
| `tasks` | google | `tasks` | | 2×3 | 6×4 |
| `weather_now` | weather | `weather` | | 3×2 | 6×4 |
| `weather_hours` | weather | `weather` | | 3×2 | 6×2 |
| `mail` | mail | `mail` | | 3×2 | 6×4 |
| `chats` | core | `chat`, `discord` | | 3×2 | 6×4 |
| `messenger` | browser | `messengers` | `app`: `messenger` or `whatsapp` | 3×1 | 6×4 |
| `jira` | atlassian | `jira` | | 2×3 | 6×4 |
| `bitbucket` | atlassian | `bitbucket` | | 2×3 | 6×4 |
| `agent_usage` | core | `claude_usage` or `codex_usage` | `agent`: `claude` or `codex` | 3×2 | 6×4 |
| `agent_sessions` | core | `claude_sessions` or `codex_sessions` | `agent`: `claude` or `codex` | 3×2 | 6×4 |
| `cpu`, `memory`, `temperature`, `network` | system | `system` | | 2×2 | 6×4 |
| `disk` | system | `system` | | 2×1 | 6×1 |
| `processes` | system | `system` | | 2×3 | 3×4 |
| `player` | media | `media` | | 4×3 | 6×4 |
| `mic` | mic | `mic` | | 2×1 | 6×1 |
| `macros` | macros | `macros` | | 2×2 | 6×4 |
| `list` | core | `view.<topic>.list` | `topic` (required) | 2×2 | 6×4 |
| `value` | core | `view.<topic>.value` | `topic` (required) | 1×1 | 3×2 |
| `counter` | core | `view.<topic>.counter` | `topic` (required) | 1×1 | 2×2 |

The generic `list`, `value` and `counter` show a view a module declares for its topic. Today the weather module has a `value` view (`options: {topic: weather}`); the module template shows how a module declares one ("Views and widgets" in `docs/modules.md`).

**Errors.** A mistake in `layout` stops `run` and shows in `doctor` as a config error with the place (`layout.screens.0.widgets.1`) and its text; an unknown key, a wrong type or a wrong option are reported like any other config error. The layout's own codes:

| Code | Place | Text (pl) |
|---|---|---|
| `core.error.layout_outside` | the widget | "widżet wychodzi poza siatkę 6×4" |
| `core.error.layout_overlap` | the later widget | "widżet zachodzi na wcześniejszy widżet" |
| `core.error.layout_size` | the widget's `size` | "rozmiar … poza zakresem … dla widgetu …" |
| `core.error.layout_screens` | `screens` | "ekranów musi być od 1 do 8" |
| `core.error.layout_bar` | `bar` or the entry | "pasek: najwyżej 6 pozycji, każda to mail, chats, messengers, jira, bitbucket albo licznik modułu" |
| `core.error.layout_icon` | the screen's `icon` | "nieznana ikona …; dozwolone: …" |
| `core.error.layout_color` | the screen's `color` | "nieznany kolor …; dozwolone: …" |

**The default layout** (no `layout` key) is today's seven screens, each with the widgets of the modules that are enabled, and the bar's counters of the enabled topics (`mail`, `chats`, `messengers`, `jira`, `bitbucket`, in this order). A screen with no widget left is dropped.

| Screen (icon) | Widgets |
|---|---|
| "Start" (`schedule`) | `meeting_next`, `meetings_today`, `weather_now` (`weather_hours` is not in the default layout; at 3×4 `weather_now` shows the hours itself) |
| "Komunikacja" (`forum`) | `mail`, `chats`, `messenger` (`messenger`), `messenger` (`whatsapp`) |
| "Praca" (`confirmation_number`) | `jira`, `bitbucket`, `tasks` |
| "Agenci" (`smart_toy`) | `agent_usage` and `agent_sessions` of Claude, then of Codex |
| "Komputer" (`memory`) | `cpu`, `memory`, `temperature`, `network`, `disk`, `processes` (all `system`, so all or none) |
| "Muzyka" (`music_note`) | `player`, `mic` |
| "Makra" (`bolt`) | `macros` |

With every widget of a screen present, each has its place from the screen's full arrangement (for "Start": `meeting_next` and `meetings_today` 3×2 one above the other, `weather_now` 3×4 beside them; for "Komunikacja": `mail` and `chats` 3×3 above the two `messenger`s, 3×1 each). With some missing, the remaining ones share the screen: one fills it (6×4), two are 3×4 each, three are 2×4 each, four are 3×2 each, in the screen's order; a widget is clamped to its maximum size, and when a share would be smaller than a widget's minimum the next larger arrangement is used with its extra places left empty, and when even the four-widget arrangement does not fit the minimums, the widgets keep their places from the screen's full arrangement. The topic `layout` of `uv run zerknij state layout` shows the result with every widget's topics and availability.

Writing a `layout` key replaces the default: the screens, their order and the bar are then exactly what the key says, including widgets of modules that are off (unavailable, see above).

## USB display (ESP32-S3)

The Waveshare ESP32-S3-Touch-LCD-7 board connects to the daemon with just a USB cable, through the board's native USB port (virtual serial port `/dev/ttyACM*`, VID:PID `303a:1001`). The daemon scans for ports every 2 s, waits for a greeting from the board and only then starts a session: the board gets its data through the same gate as the WebSocket, so while the computer is locked it shows only a dimmed clock. Config: `display_usb: {enabled: true}` in `config.yaml` (enabled by default; with `false` the daemon does not touch serial ports). Firmware code, building and ESP-IDF are described in `display/README.md`.

**The settings panel's wizard** (`uv run zerknij settings`, the "Otwórz kreator: Ekran USB" button on the "Rdzeń" card): "Sprawdź" looks for the udev rule below in the rule directories; without it (and with no board connected yet), it shows the command that adds it and applies it, to copy into a terminal (the panel runs no `sudo` itself), then unplug and replug the cable and "Sprawdź" again. The wizard then waits until the board connects, with the "ekran USB" line of `doctor`; with `display_usb.enabled: false` it points at the "Rdzeń" card. Flashing the firmware stays a manual step (below).

### udev rule (once, a `sudo` step)

Without the rule ModemManager may probe the new serial port and disturb the handshake, and a regular user has no access to `/dev/ttyACM*`. Create the file `/etc/udev/rules.d/70-zerknij-esp.rules` with one line:

```
ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"
```

Then reload the rules and trigger them for devices already plugged in:

```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
```

`ID_MM_DEVICE_IGNORE` makes ModemManager ignore the board, and `uaccess` gives the logged-in user access to the port without the `dialout` group and without logging in again. The `dialout` group (`sudo usermod -aG dialout $USER`, then log in again) remains a fallback. After loading the rule, unplug and replug the board's cable.

A rule file from before the rename, `70-deskstation-esp.rules`, keeps working unchanged: `doctor` reads the content of the rules, not the file names.

### Flashing the firmware

Only one program can have the port open, and after the handshake the daemon opens it exclusively. That is why firmware is flashed with the service stopped:

```bash
cd ~/zerknij/display
. ~/esp/esp-idf/export.sh
idf.py -C firmware -B firmware/build set-target esp32s3   # first time only (sdkconfig, registry components)
cmake --build firmware/build -j8      # build first: flash alone would rebuild the firmware on all cores
ls /dev/ttyACM*                       # the board's port
systemctl --user stop zerknij
idf.py -C firmware -B firmware/build -p /dev/ttyACM0 flash
systemctl --user start zerknij
```

After the service starts, the board connects by itself (usually within a dozen or so seconds). If flashing does not catch the board (e.g. the first flash onto a board with other firmware, visible in `lsusb` as a device other than `303a:1001`): hold BOOT, press RST, release BOOT and repeat `flash`. After such a flash the board stays in the bootloader, so press RST alone at the end.

### Check

```bash
uv run zerknij doctor             # "ekran USB: …" and "ekran USB: ModemManager: …"
uv run zerknij state health       # health.display_usb: state, port, firmware, since, problem
```

The "ekran USB" line is one of: disabled, no board connected, connected (port, firmware version, connection time) or an obstacle (no access to the port, incompatible link version). The "ekran USB: ModemManager" line is ✔ when ModemManager is not running or the udev rule with `ID_MM_DEVICE_IGNORE` for `303a` is present.

### Troubleshooting (USB display)

- **"Brak połączenia z daemonem" on the board:** check `systemctl --user status zerknij` and `uv run zerknij doctor`. The board keeps resending greetings, and after a failed handshake the daemon retries the port after 5, 10, 30 and 60 s. After stopping the daemon (`stop`) the message appears immediately, after killing the process within about 6 s. If nothing helps: replug the cable (a new plug-in resets the retry counters) or press RST on the board.
- **`doctor`: ✘ "brak dostępu do portu /dev/ttyACM…"** (no access to the port): no udev rule with `uaccess` (see above) or the user is not in the `dialout` group. After loading the rule, unplug and replug the cable; `doctor` reports this state from the service's `health`, not from opening the port itself.
- **`doctor`: ✘ "ModemManager może sondować płytkę"** (ModemManager may probe the board): ModemManager is running and there is no udev rule with `ID_MM_DEVICE_IGNORE`. Add it (see above).
- **`doctor`: ✘ "płytka z niezgodną wersją łącza"** (board with an incompatible link version): the firmware on the board speaks a different link version than the daemon. Flash current firmware (above).
- **"Port busy" or "Could not open /dev/ttyACM0" while flashing:** the service still holds the port. `systemctl --user stop zerknij` and repeat `idf.py … flash`. If the port is busy despite the stopped service: `fuser /dev/ttyACM0` (another program, e.g. a serial monitor).
- **Link logs:** `journalctl --user -u zerknij | grep usb_display`. Link events carry only fixed fields (event, port, codes, numbers), never frame content.
- **A second board or a second session:** the board gets a `busy` reply (close with code 4002) when another one is already connected.

## Settings panel

The daemon serves a settings panel under `http://127.0.0.1:<port>/settings/` (its files ship in the package, `src/zerknij/settings_ui/`, so it needs no `ui.dir`). It works when `api.listen` is `127.0.0.1:<port>` or `0.0.0.0:<port>`; otherwise `zerknij settings` answers "Panel ustawień wymaga api.listen na 127.0.0.1 albo 0.0.0.0". Its texts follow `ui.language` (`pl` or `en`).

```bash
uv run zerknij settings     # "Otwieram panel ustawień w przeglądarce"
```

The command asks the running daemon for a one-time login code (API token, valid 60 s, single use) and opens the browser of `zerknij ui` (`browser.chrome_command`) in a normal window at the file `~/.local/state/zerknij/settings-start.html` (0600), which sends the browser to `/settings/login?code=…`. The daemon swaps the code for a session cookie (`HttpOnly`, `SameSite=Strict`, 12 h, named after the port), signed with the key in `~/.local/state/zerknij/settings-cookie.key`, so a session survives a daemon restart. The API token never reaches the browser. Deleting the key file and restarting the daemon ends every panel session.

The panel answers only at `127.0.0.1:<port>`: a request with another `Host` (`localhost`, a LAN address, another name) gets 403 `bad_host`; a request with a foreign `Origin`, a change without `Origin`, or a `Sec-Fetch-Site` other than `same-origin` or `none` (the login excepted) gets 403 `bad_origin`.

Browsers do not isolate cookies by port, so the session cookie also reaches other programs listening on 127.0.0.1. The cookie alone opens only the panel's static files: API calls also need the per-tab session value (`X-Zerknij-Session`), which the login hands to the panel in the URL fragment and which never leaves the panel's origin (it lives in the tab's `sessionStorage`). A new tab therefore needs `zerknij settings` again.

The panel's pages are "Rdzeń" (core keys), "Moduły" (one card per module, with its wizard), "Makra" and "Układ" (the layout of the display's screens, see "Layout" above).

Edits stay in the panel's tab, across its pages, until "Wgraj zmiany" in the bar at the bottom of the window, shown while there are unsaved edits ("Odrzuć" drops them). A save in the panel checks both files as the daemon does at start and writes them only when their content changes. Before writing, it copies each file it replaces to `config.yaml.bak-panel` or `secrets.yaml.bak-panel` (mode 0600, overwritten by every save). `config.yaml` keeps its mode and `secrets.yaml` is written 0600. The panel writes plain YAML, so **a save drops the comments and the formatting** of a file it rewrites; restore them from the backup if needed. In a section switched off with `enabled: false`, dates and keys that are not text are written as text. A save is refused when the files changed since the panel loaded them (a hand edit; the panel reloads), and a `config.yaml` or `secrets.yaml` that is a symbolic link is not written. A save restarts the daemon, except one that changes only the `layout` and `carousel` keys (above, "Layout"): that one reloads the screens and restarts nothing. The restart works like this: the service through systemd, and a daemon started by hand (`zerknij run`) by itself, stopping as on Ctrl+C and executing the same command again (same process id). Only where it cannot do either the panel says "Zapisano. Uruchom daemona ponownie" (saved, restart the daemon).

The daemon reads `config.yaml` and `secrets.yaml` only at start. A hand edit of either file while the daemon runs takes effect after a restart (`systemctl --user restart zerknij`). A panel save after a hand edit is refused until the panel has read the files again (above); the next save then carries the hand edit, and since the panel compares with the config the daemon runs with, a hand edit of any key other than `layout` and `carousel` makes that save restart the daemon.

### Troubleshooting (settings panel)

- **"Sesja panelu wygasła albo nie istnieje"** (the session expired or does not exist): the session is older than 12 h, the key file was deleted, or the page was opened by hand or in a new tab (the session value lives in one tab). Run `uv run zerknij settings` again.
- **"Kod logowania jest nieważny albo został już użyty"** (invalid or used login code): the start page was opened more than 60 s after `zerknij settings`, or a second time. Run the command again.
- **403 `bad_host`:** the address in the browser is not `http://127.0.0.1:<port>` (e.g. `localhost`). Open the panel with `uv run zerknij settings`.
- **"Daemon nie odpowiada: …"** or **"Daemon odrzucił token …"**: as for `zerknij state`; check `systemctl --user status zerknij`.

## Day to day

| What | Command |
|---|---|
| logs | `journalctl --user -u zerknij -f` |
| stream preview | `uv run zerknij watch` or `uv run zerknij watch session clock` |
| state dump | `uv run zerknij state` or `uv run zerknij state weather` |
| refresh a topic | `uv run zerknij action source.refresh '{"topic": "weather"}'` |
| restart after a config change | `systemctl --user restart zerknij` |
| repos with reviews outside `atlassian.bitbucket.repos` | `uv run zerknij doctor --discover-repos` |
| open a ticket in Chrome | `uv run zerknij action jira.open '{"key": "DEMO-101"}'` |
| ticket from the current `atlassian.dev_repo` branch | `uv run zerknij action branch.open_ticket` |
| settings panel in the browser (the "Ustawienia daemona" macro) | `uv run zerknij action settings.open` |
| messenger counters | `uv run zerknij state messengers` |
| Messenger or WhatsApp tab | `uv run zerknij action messengers.open '{"app": "messenger"}'` |
| join a meeting | `uv run zerknij action meet.join '{"event_id": "<id from state calendar>"}'` |
| unread mail | `uv run zerknij state mail` |
| open a mail in webmail | `uv run zerknij action mail.open '{"id": "<id from state mail>"}'` |
| pack the Thunderbird extension | `mkdir -p dist && (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/zerknij-thunderbird.xpi *)` |
| Startup (macro from the config) | `uv run zerknij action macro.run '{"id": "startup"}'` |
| screen lock (like Super+L) | `uv run zerknij action session.lock` |
| standup text | `uv run zerknij action macro.run '{"id": "standup"}' \| python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["text"])'` |
| play and pause | `uv run zerknij action media.play_pause` |
| mute the microphone | `uv run zerknij action mic.toggle_mute` |
| display in an 800×480 Chrome window | `uv run zerknij ui` |
| settings panel in the browser | `uv run zerknij settings` |
| USB board and ModemManager state | `uv run zerknij doctor` ("ekran USB" lines) |

## Files

| Path | Content | Mode |
|---|---|---|
| `~/.config/zerknij/config.yaml` | configuration (template: `config.example.yaml`) | 0644 |
| `~/.config/zerknij/api_token` | API token, generated on first start | 0600 |
| `~/.config/zerknij/secrets.yaml` | Atlassian tokens (Jira, Bitbucket), created by hand | 0600 |
| `~/.config/zerknij/{config,secrets}.yaml.bak-v1[.N]` | version 1 originals, written by the rewrite to version 2 ("Config version 2") | mode of the original, secrets 0600 |
| `~/.config/zerknij/{config,secrets}.yaml.bak-panel` | the files before the last settings panel save that changed them, overwritten by every save ("Settings panel") | 0600 |
| `~/.config/zerknij/google/client-{work,private}.json` | OAuth client file (Desktop app) from the Google Cloud console, created by hand | 0600 |
| `~/.config/zerknij/google/token-{work,private}.json` | Google account token (with refresh token), written by `zerknij auth google` | 0600 |
| `~/.local/state/zerknij/state.db` | SQLite: last good state of topics, sets of seen IDs | 0600 |
| `~/.local/state/zerknij/ui-start.html` | redirect with the token for the display window (from `zerknij ui`) | 0600 |
| `~/.local/state/zerknij/zerknij-thunderbird.xpi` | the Thunderbird add-on packed by the mail wizard of the settings panel, overwritten each time | 0644 |
| `~/.local/state/zerknij/settings-start.html` | redirect with the one-time login code for the settings panel (from `zerknij settings`) | 0600 |
| `~/.local/state/zerknij/settings-cookie.key` | key signing the settings panel's session cookies, generated on first start | 0600 |
| `~/.config/systemd/user/zerknij.service` | service unit (from `install-service`) | 0644 |
| `~/.config/zerknij/claude-hook.sh` | Claude Code hook script (from `claude-hooks install`) | 0700 |
| `~/.claude/settings.json.bak-<time>` | copy of `settings.json` before every change by `claude-hooks` | mode of the original |
| `~/.config/zerknij/codex-hook.sh` | Codex hook script (from `codex-hooks install`, removed by `codex-hooks uninstall`) | 0700 |
| `~/.codex/hooks.json.bak-<time>` | copy of Codex's `hooks.json` before every change by `codex-hooks` (in `codex.codex_home` when set) | mode of the original |
| Chrome extension settings (token, daemon address) | in the Chrome profile (`chrome.storage.local`), removed together with the extension | — |
| `~/.config/autostart/thunderbird.desktop` | Thunderbird autostart in GNOME, created by hand | 0644 |
| `/etc/udev/rules.d/70-zerknij-esp.rules` (formerly `70-deskstation-esp.rules`) | udev rule for the USB display board (ModemManager ignores it, `uaccess`), created with `sudo` | 0644 |

## Troubleshooting

- **`session.state` stays `unknown`:** `zerknij doctor` shows which lock source is not working. The items `blokada: logind` and `blokada: GNOME ScreenSaver` check the buses in the terminal's environment, and the item `API daemona` (`wykrywanie blokady: logind=…, gnome=…`) in the service itself. `gnome=unavailable` only there means the service has no session bus (`DBUS_SESSION_BUS_ADDRESS` in the service environment: `systemctl --user show-environment`).
- **`token API: … ma uprawnienia 644`** (has permissions 644): `chmod 600 ~/.config/zerknij/api_token`, then `systemctl --user restart zerknij`.
- **Configuration error at startup:** the message points at the key, e.g. `weather.latitude: Input should be less than or equal to 90`. Unknown keys are errors on purpose, so that a typo does not pass silently. After such an error (and after a token file error) the service is not retried and stays `failed`. After fixing: `systemctl --user restart zerknij`.
- **`state_db_corrupt` in the log:** the corrupt state database was moved aside as `~/.local/state/zerknij/state.db.corrupt-<time>` and created anew. The daemon keeps running. Old copies are not cleaned up; you can delete them by hand.
- **`secrets.yaml ma uprawnienia 644`:** `chmod 600 ~/.config/zerknij/secrets.yaml`, then `systemctl --user restart zerknij`. Until then the service stays `failed` (a secrets error, like a config error, is not retried).
- **Unknown Jira status names (`error.kind = "config"` in the `jira` topic, ✘ `Jira: statusy` in `doctor`):** `atlassian.jira.statuses` must contain names exactly as in Jira, with spaces and case. The message lists unknown names and the closest existing ones, e.g. `"ToDev" (najbliższe: "To Dev")`. After fixing, `systemctl --user restart zerknij`.
- **`HTTP 401` from Jira with a scoped token:** a scoped token works only through the gateway; set `atlassian.jira.api_base: https://api.atlassian.com/ex/jira/<cloudId>` (cloud ID from `https://<site>.atlassian.net/_edge/tenant_info`) and restart the service.
- **PRs from a repo not in `atlassian.bitbucket.repos` are not visible:** `uv run zerknij doctor --discover-repos` prints repos with your reviews from the last 30 days outside the config; add them to `atlassian.bitbucket.repos` and restart the service.
- **`invalid_grant` or "token unieważniony" (token revoked) in a Google topic:** Google rejected the refresh token (e.g. access removed at https://myaccount.google.com/permissions or a password change). Run `uv run zerknij auth google --account work`. In an External project in "Testing" mode the token expires after 7 days; then publish the app (https://console.cloud.google.com/auth/audience → "Publish app") and log in again.
- **`Google Chat: HTTP 404 (brak konfiguracji Chat App …)`:** configure the Chat App (step 1 in "Google (M3)"). This error (`error.kind = "config"`) stops the `chat` topic until a restart, so afterwards `systemctl --user restart zerknij`.
- **Google rejects the `chat.users.spacesettings` scope during `auth google`:** add it on the project's OAuth consent screen (https://console.cloud.google.com/auth/scopes → "Add or remove scopes", enter `https://www.googleapis.com/auth/chat.users.spacesettings`), save and log in again.
- **`HTTP 403 (API wyłączone w projekcie Google Cloud …)`** (API disabled in the Google Cloud project): enable the missing API (Calendar, Chat or Tasks) in the OAuth client's project (step 1 in "Google (M3)"). A change in the console takes effect after a few minutes.
- **Login or API blocked by the Workspace administrator** (e.g. "Access blocked" on the consent screen): the administrator must allow the app from the consent screen (name `Zerknij`, `Deskstation` in installations from before the rename; the OAuth client ID) in the Google Workspace admin console, in the third-party app access settings. Then `auth google` again.
- **✘ `rozszerzenie chrome: niepołączone` (not connected) in `doctor`:** check the token and address in the extension options; errors in the service worker console (the "service worker" link next to the extension in `chrome://extensions`); the "Local network access" permission (`chrome://settings/content/siteDetails?site=chrome-extension%3A%2F%2Fkbghafdjcclncoplmoeejlofdjoljihl`; with Chrome 154 it was not needed in testing); finally reload the extension.
- **`messengers` `stale` with `Chrome niepołączony`:** as above. After a service restart the connection comes back within a few seconds.
- **Counter 0 despite a number in the tab title:** the tab URL after redirect must match `browser.watch`, and the number `browser.unread_regex`; after a change `systemctl --user restart zerknij`.
- **An action opens a new tab instead of switching:** the tab URL after redirect does not start with the URL the action opens.
- **The Chrome window does not come to the front, and GNOME shows "Chrome is ready":** a known Wayland limitation; the tab is switched anyway.
- **`meet.autojoin_failed`:** `reason` is `no_prejoin` (no pre-join screen), `no_join_button` (no join button, e.g. "Switch here" when the call is on another device), `toggle_failed` (the microphone or camera could not be set) or `no_result` (no result within 60 s: tab closed, account not logged in to this Chrome profile, Google login page). Auto-join works only in a tab opened by `meet.join`.
- **Two "Zerknij" entries in `chrome://extensions`** (e.g. from a worktree and from the repo): remove the unneeded one; removing it clears its settings, so check the token in the remaining one.
- **A new token works without a restart:** the daemon reloads `token-<account>.json` when the file changes. After `auth google` it is enough to run `uv run zerknij action source.refresh '{"topic": "chat"}'` (and likewise for `calendar` and `tasks`); otherwise the topics come back on the next attempt (after an `auth` error within 15 min).
- **`mail` `stale` with "Thunderbird niepołączony" and ✘ `rozszerzenie thunderbird` in `doctor`:** Thunderbird is not running, the extension is not installed, the options hold a wrong token or the config has no `mail` section (the daemon then refuses the extension's connection). After a service restart the extension reconnects by itself within 30 s.
- **Thunderbird in the background (`--headless`) and the Thunderbird window:** while a background copy runs, `thunderbird` will not show a window. To change accounts, extension options or redo an OAuth login: `pkill -f 'thunderbird-bin --headless'`, then `thunderbird`; when done close the window and run `setsid -f thunderbird --headless` (or log out and back in).
- **Thunderbird rejects the extension file** ("Cannot find id for addon" or a corrupt file): the archive was not packed from inside `extensions/thunderbird` (`manifest.json` must be at the archive root). Pack with the command from step 3 in "Thunderbird (M5)".
- **Unread count differs from Gmail on the web:** Gmail counts threads in the "Primary" tab, Thunderbird messages from all categories in the Inbox. Compare with the Inbox folder counter in Thunderbird.
- **A mail read in Gmail stays on the list for long:** the settings from step 2 in "Thunderbird (M5)" for that account.
- **An account is missing from `state mail`:** the address in `mail.accounts` differs from Thunderbird's, or Thunderbird does not have that account's Inbox folder yet (first synchronisation).
- **`mail.open` opens another account's Gmail or an empty search result:** the account from `authuser` must be logged in to this Chrome profile.
- **`Nie znaleziono programu … w PATH powłoki logowania`** (program not found in the login shell PATH; `launch` step, also ✘ `… nie ma w PATH powłoki logowania` for `makro <id>` in `doctor`): the program is not on the login shell's `PATH`. `doctor` checks the program with the service `PATH`, the same way `launch` will start it. The same in a terminal: `env PATH="$(systemctl --user show-environment | sed -n 's/^PATH=//p')" bash -lc 'command -v -- "$1"' bash <program>`. Give a program available only from `.bashrc` (e.g. from nvm) with its full path.
- **`nieznana ikona …; dozwolone: …` (unknown icon; allowed: …) at startup (config error):** the macro's `icon` is not in the icon list (section "Macro board"). The message lists the allowed names. Likewise `nieznany kolor …` (unknown color), and for `macros.board.favorites` the errors `id … powtarza się` (repeated), `nieznane makro …` (unknown macro) and more than 3 favourites. After fixing, `systemctl --user restart zerknij`.
- **A `launch` step starts a second copy of a running application:** `skip_if_running` does not match the process name. With the application running, `uv run zerknij doctor` suggests the name (✘ `skip_if_running <name>: działa <candidates>, popraw nazwę`); fix it in `config.yaml` and restart the service.
- **Terminal tabs get duplicated:** only tabs opened by the macro count (marker `ZERKNIJ_TAB`). A tab opened by hand, or before the order of steps or tabs in the macro changed, lacks the right marker; close it, and the next Startup opens a tab with the marker.
- **Standup warnings** (`warnings`, "Uwagi:" in the text): `git fetch <repo>: git: kod wyjścia N` (exit code N) usually means the service has no SSH agent with the key (`SSH_AUTH_SOCK` in `systemctl --user show-environment`). `git fetch` from the service does not ask for a passphrase, so the key must be in the agent (e.g. in the GNOME keyring after login). Details in `journalctl --user -u zerknij` (entry `git_failed`). The warning `Jira: …` is a Jira error as in the `jira` topic: the Jira sections are then empty, and the rest works.
- **`media` with `available: false` despite a running player:** `media.player` must be the player's MPRIS name. `busctl --user list | grep mpris` shows the names (`org.mpris.MediaPlayer2.<player>`); after a change `systemctl --user restart zerknij`.

## M6: Claude

Topics `claude_usage` (plan limits and statistics from `ccusage`) and `claude_sessions` (Claude Code session state from hooks).

### Wizard in the settings panel

The first way to set Claude up: `uv run zerknij settings`, the Claude card, its wizard button. The module is on by default, so the wizard has no save step; fix a path in the module's form (and save it there) when a check line says so.

1. **Limity planu i ccusage** (plan limits and ccusage), "Sprawdź": the `doctor` lines `claude: limity` and `claude: ccusage` for the section as drafted. The step passes when the limits are read; a failed `ccusage` line only points at the form (`ccusage_command`), because the limits work without it (see "ccusage and config").
2. **Hooki Claude Code** (Claude Code hooks), "Zainstaluj hooki": the same as `uv run zerknij claude-hooks install` (below): the added events or "już zainstalowane" (already installed), the copy of the previous `settings.json` and the hook script's path.
3. **Pierwsze zdarzenie** (first event): send any prompt in Claude Code; the wizard ends when the daemon receives a hook after the step began. A section switched off with `enabled: false` makes this step say "nie działa" (not running): turn the module on, save and restart the daemon.

The wizard writes the hook entries into the Claude Code settings of `CLAUDE_CONFIG_DIR` (default `~/.claude`), so an experimental instance (with `ZERKNIJ_CONFIG_DIR` set) adds its own entries there, next to the service's, unless `CLAUDE_CONFIG_DIR` points elsewhere; remove them with `uv run zerknij claude-hooks uninstall` in the instance's environment.

The manual way below stays.

### ccusage and config

1. `ccusage` on each machine separately. The default `claude.ccusage_command` is node and ccusage from nvm in the home directory (`~/.nvm/versions/node/v20.20.2/bin/node` and `~/.nvm/versions/node/v20.20.2/bin/ccusage`). When ccusage is missing, in a terminal with nvm loaded:
   ```bash
   npm install -g ccusage
   ```
2. With other paths (another Node version or no nvm): in `~/.config/zerknij/config.yaml` a `claude` section with this machine's paths (`node` and `ccusage`; `which node ccusage` in a terminal with nvm). The other keys have defaults as in `config.example.yaml`:
   ```yaml
   claude:
     ccusage_command:
       - /home/user/.nvm/versions/node/v20.20.2/bin/node
       - /home/user/.nvm/versions/node/v20.20.2/bin/ccusage
   ```
   Then `systemctl --user restart zerknij`.

The cost in `stats` (`cost_usd`) is `ccusage`'s estimate at API prices, not the plan's billing. The daemon reads the plan limits (`session_5h`, `weekly`) from the same endpoint as `/usage` in Claude Code, with the token from `~/.claude/.credentials.json`. It never writes the credentials file and never refreshes the token.

### Claude Code hooks

```bash
uv run zerknij claude-hooks install
```

- Adds six entries to `~/.claude/settings.json` (`SessionStart`, `UserPromptSubmit`, `Notification`, `PostToolUse`, `Stop`, `SessionEnd`) running `~/.config/zerknij/claude-hook.sh`. Other keys and other people's hooks stay.
- Before every change it writes a copy `settings.json.bak-<time>`, byte-identical to the original.
- Running it again duplicates nothing ("już zainstalowane", already installed, no new copy).
- The file is rewritten as JSON indented with 2 spaces, so its formatting may change (its content does not).
- Running Claude Code sessions pick up the change by themselves, without a restart.

Check: in a Claude Code session `/hooks` shows the new entries, and `uv run zerknij doctor` has ✔ for `claude: hooki`.

`uv run zerknij claude-hooks uninstall` removes only the Zerknij entries (also with a copy). The `claude-hook.sh` script stays.

### Troubleshooting (M6)

- **"Token Claude Code wygasł, uruchom Claude Code"** (Claude Code token expired, start Claude Code): Claude Code refreshes the token itself on startup. Then limits come back within 15 min at the latest, immediately after unlocking the screen, or after `uv run zerknij action source.refresh '{"topic": "claude_usage"}'`.
- **"Brak pliku poświadczeń Claude Code, zaloguj się w Claude Code"** (no Claude Code credentials file, log in to Claude Code): `~/.claude/.credentials.json` (or the file from `claude.credentials_file`) is missing. Log in to Claude Code (`claude`, then `/login`).
- **`ccusage: …` errors** (in `doctor` for `claude: ccusage`, `claude_stats_failed` in the log): `ccusage: nie można uruchomić (FileNotFoundError)` (cannot start) means a wrong path in `claude.ccusage_command`; `ccusage: kod wyjścia N` (exit code N) shows stderr in `journalctl --user -u zerknij` (entry `ccusage_failed`). Limits keep working, and `stats` stay from the last successful read.
- **Hooks do not work:** `uv run zerknij doctor`, the item `claude: hooki` says what is missing (entries, an up-to-date script after changing `api.listen`, `curl`). Usually running `uv run zerknij claude-hooks install` again is enough.
- **A stopped daemon does not disturb Claude Code:** the hook script waits for the daemon at most 1 s, always exits with code 0 and prints nothing.

## Codex

The `codex` module shows the Codex plan limits (`codex_usage`, from a short-lived `codex app-server`; the login stays in Codex) and Codex CLI sessions (`codex_sessions`, from hooks). It works only with a `codex` section in `~/.config/zerknij/config.yaml`.

### Wizard in the settings panel

The first way to set Codex up: `uv run zerknij settings`, the Codex card, its wizard button. The module is off by default; the wizard works from its draft while the module does not run, and its last step saves the section, which turns the module on.

1. **Polecenie Codex** (Codex command): `codex_command`, as in "Config" below; for the npm `codex` the absolute paths of `node` and `codex`, because the service does not see nvm's `PATH`.
2. **Program i limity** (program and limits), "Sprawdź": the `doctor` lines `codex: program` and `codex: limity` for the drafted section. The step passes when the program runs; a failed program line points back at the first step, and a failed limits line (e.g. `Codex: brak logowania`, not logged in) does not stop the wizard, because the sessions work without the limits.
3. **Hooki Codex** (Codex hooks), "Zainstaluj hooki": the same as `uv run zerknij codex-hooks install` (below), into `hooks.json` of the drafted `codex_home`: the added events or "już zainstalowane" (already installed), the copy of the previous `hooks.json`, the hook script's path and the two lines about trust.
4. **Zaufanie w Codexie** (trust in Codex): type `/hooks` in Codex and accept the Zerknij hooks.
5. **Hooki zaufane** (hooks trusted): the wizard asks Codex every 3 s and ends the wait when the `codex: zaufanie hooków` line is ✔; until then it shows that line (what is not trusted, or that Codex does not see the hooks).
6. **Zapis** (save): writes the `codex` section; then restart the daemon (`systemctl --user restart zerknij`) when the panel does not do it.

The wizard writes the hook entries into `hooks.json` of `CODEX_HOME` (default `~/.codex`, or the drafted `codex_home`), so an experimental instance (with `ZERKNIJ_CONFIG_DIR` set) adds its own entries there, next to the service's, unless `CODEX_HOME` points elsewhere; they run the instance's own `codex-hook.sh`, and Codex asks to trust them separately. Remove them with `uv run zerknij codex-hooks uninstall` in the instance's environment.

The manual way below stays.

### Config

```yaml
codex:
  codex_command:
    - /home/user/.nvm/versions/node/v20.20.2/bin/node
    - /home/user/.nvm/versions/node/v20.20.2/bin/codex
  codex_home: null        # null: $CODEX_HOME, else ~/.codex
  usage_interval_s: 300   # at least 60
```

- `codex_command` is a string or a list (an argv prefix), default `codex`. The npm `codex` is a `#!/usr/bin/env node` script, and the service's `PATH` has no nvm, so the service needs absolute paths of both `node` and `codex` (`which node codex` in a terminal with nvm). After a Node version change, update both paths.
- `codex_home` is Codex's data directory; the hooks go to `hooks.json` in it.
- `codex: {}` turns the module on with the defaults.

Then `systemctl --user restart zerknij`.

### Codex hooks

```bash
uv run zerknij codex-hooks install
```

- Adds seven entries to `~/.codex/hooks.json` (`SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PostToolUse`, `Stop`, `Interrupt`, `SessionEnd`), each running `~/.config/zerknij/codex-hook.sh <event>` with a 5 s timeout. Other keys, groups and other people's hooks stay.
- Before every change it writes a copy `hooks.json.bak-<time>`, byte-identical to the original; running it again duplicates nothing ("już zainstalowane", already installed, no new copy).
- An invalid `hooks.json` is left untouched; the command prints its path and what is wrong.
- The script forwards the hook body to the daemon (`POST /hooks/codex`, at most 1 s), prints `{}` for `Stop` and nothing for the other events, and always exits with code 0.

**Trust the hooks in Codex.** Codex skips new or changed hooks until you accept them: run `codex`, type `/hooks` and accept the Zerknij hooks. Zerknij never writes this trust itself. Changing the entries (e.g. `uninstall` and `install` again) may ask for trust again.

`uv run zerknij codex-hooks uninstall` removes only the Zerknij entries (with a copy) and the `codex-hook.sh` script.

### Check

`uv run zerknij doctor` has five Codex lines:

- `codex: program`: the version from `codex --version`.
- `codex: limity` (limits): the 5-hour and weekly windows; `—` for a window the plan does not have.
- `codex: hooki` (hooks): ✔ `7 hooków, skrypt …`; ✘ names the missing events, a stale script (after changing `api.listen`), or a missing `curl`.
- `codex: zaufanie hooków` (hook trust), read from `hooks/list` of the app-server: ✔ `zaufane (7)`; ✘ `niezaufane: …` (not trusted yet) or `zmienione od zaufania: …` (changed since trusted) means accepting them in `/hooks`; `Codex nie widzi hooków Zerknij` means Codex does not list them (run `codex-hooks install`, check `codex_home`).
- `codex: demon` (the Codex background daemon): ✔ `połączono` (connected) or `brak gniazda (Codex w tle nie działa)` (no socket, Codex not running in the background); ✘ when the socket does not answer.

### Troubleshooting (Codex)

- **`Codex: nie znaleziono programu`** (program not found): a wrong path in `codex.codex_command`; the service does not see nvm's `PATH`.
- **`Codex: app-server zakończył się`** (app-server exited) with an npm `codex` given alone: `/usr/bin/env node` found a system Node that is too old; use the list `[node, codex]`.
- **`Codex: brak logowania`** (not logged in): log in to Codex (`codex login` in a terminal).
- **Sessions do not show up:** `codex: hooki` and `codex: zaufanie hooków` in `doctor`. Usually `codex-hooks install` again and accepting the hooks in `/hooks` is enough.
- **A stopped daemon does not disturb Codex:** the hook script waits for the daemon at most 1 s and always exits with code 0.

## Windows 11

The daemon runs on Windows 11 (no other Windows version is supported) from a checkout, with the same topics, actions, privacy rules and board link as on Linux, started by a Task Scheduler task at logon. The sections above still describe each integration; this section lists only what differs on Windows. Design and live check results: `docs/superpowers/specs/2026-10-19-windows-daemon-design.md` and `docs/superpowers/plans/2026-10-19-windows-daemon.md` ("Live check results").

The commands are for Windows PowerShell 5.1 (the default `powershell`) and run in `daemon\` of the checkout unless stated otherwise. `<user>` is your Windows user name.

### Requirements

- Windows 11, up to date.
- [Git for Windows](https://git-scm.com/download/win) with the installer defaults (Claude Code runs its hooks in the Git Bash it installs), then `git config --global user.name` and `git config --global user.email`.
- uv, then `uv --version` in a new terminal (uv downloads Python 3.12 itself):
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
- For the Claude module: Node.js LTS (its installer puts `node` on the machine `PATH`), then `npm install -g ccusage`; Claude Code, logged in.
- For `terminal` macro steps: Windows Terminal (`wt.exe`). It ships with Windows 11; when it is missing, install it from the Microsoft Store.
- Optional, as on Linux: Chrome or Edge (extension), Spotify (installer or Microsoft Store version), Thunderbird, Codex CLI.

Not needed on Windows: `dbus-daemon`, `systemd`, the udev rule and ModemManager.

### Installation

1. **Checkout and dependencies.** Keep the checkout outside folders synced by OneDrive (Desktop and Documents often are):
   ```powershell
   git clone https://github.com/Dudeldel/zerknij.git C:\Users\<user>\src\zerknij
   cd C:\Users\<user>\src\zerknij\daemon
   uv sync
   ```
   The repo's `.gitattributes` keeps LF line endings whatever `core.autocrlf` is set to.
2. **Config** in `%APPDATA%\zerknij\` (the command does not overwrite an existing file):
   ```powershell
   New-Item -ItemType Directory -Force "$env:APPDATA\zerknij" | Out-Null
   if (-not (Test-Path "$env:APPDATA\zerknij\config.yaml")) { Copy-Item config.example.yaml "$env:APPDATA\zerknij\config.yaml" }
   notepad "$env:APPDATA\zerknij\config.yaml"
   ```
   Set `weather.latitude` and `weather.longitude`, then remove or adapt what in the example is meant for Linux:
   - `discord`: not available on Windows (see [Discord](#discord-1) below);
   - `claude.ccusage_command`: the example's nvm paths; without the key the Windows default applies (see [Claude and Codex](#claude-and-codex));
   - `macros.items` (`launch` and `terminal` steps) and `macros.standup.repos`: Linux programs and paths (Windows examples in [Macros](#macros-1));
   - `ui.dir`: the directory of a built web display (section "Display"), or remove the key;
   - `atlassian`, `google`, `mail`: as on Linux, or remove them (with `atlassian` the next step needs `secrets.yaml`).

   Write Windows paths in YAML in single quotes, e.g. `'C:\Users\<user>\work\app'` (inside double quotes a backslash starts an escape).
3. **Secrets** (only with `atlassian`), the counterpart of step 2 in [Atlassian (M2)](#atlassian-m2): create the file, make it owner-only (next section), then fill it in:
   ```powershell
   New-Item -ItemType File "$env:APPDATA\zerknij\secrets.yaml" | Out-Null
   icacls "$env:APPDATA\zerknij\secrets.yaml" /inheritance:r /grant:r "${env:USERDOMAIN}\${env:USERNAME}:F"
   notepad "$env:APPDATA\zerknij\secrets.yaml"
   ```
4. **Trial run** in the foreground (Ctrl+C stops it):
   ```powershell
   uv run zerknij run
   ```
   On Windows the daemon prints nothing in the terminal: it logs only to `%LOCALAPPDATA%\zerknij\logs\zerknij.log`, also when run like this. The first start creates `%APPDATA%\zerknij\api_token`, owner-only. In a second terminal `uv run zerknij state session` gives `"state": "active"`.
5. **Service.** Stop the trial run (the service will not start on a busy port), then:
   ```powershell
   uv run zerknij install-service
   uv run zerknij doctor          # every item with ✔
   ```

### Files and owner-only access

| What | Where |
|---|---|
| `config.yaml`, `secrets.yaml`, `api_token`, `google\`, `claude-hook.ps1`, `codex-hook.ps1` | `%APPDATA%\zerknij\` |
| `state.db`, `ui-start.html`, `logs\zerknij.log` | `%LOCALAPPDATA%\zerknij\` |
| Claude Code (`settings.json`, `.credentials.json`) | `%USERPROFILE%\.claude\` |
| Codex (`hooks.json`) | `%USERPROFILE%\.codex\` (or `CODEX_HOME`, `codex.codex_home`) |
| the daemon's Python | `daemon\.venv\` of the checkout (uv keeps its Python 3.12 in its own directory) |

Where Linux requires mode 0600 (`secrets.yaml`, `api_token`, `state.db`, the Google client and token files), Windows requires an owner-only ACL: inheritance from the folder turned off and a single entry, your account with full control. The daemon sets it on the files it creates itself (`api_token`, `state.db`, Google tokens, `ui-start.html`). A file you create or copy yourself (`secrets.yaml`, `google\client-work.json`) inherits the folder's ACL, and the daemon refuses it. `run` and `doctor` then print, e.g.:

```
C:\Users\<user>\AppData\Roaming\zerknij\secrets.yaml ma uprawnienia z dostępem dla innych (ACL); wymagane tylko dla właściciela (icacls "C:\Users\<user>\AppData\Roaming\zerknij\secrets.yaml" /inheritance:r /grant:r "<COMPUTER>\<user>:F")
```

Run the `icacls` command from the message (it names your account), then restart the daemon. The Google client file the same way, the counterpart of step 2 in [Google (M3)](#google-m3):

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\zerknij\google" | Out-Null
Copy-Item "$env:USERPROFILE\Downloads\client_secret_<client-id>.json" "$env:APPDATA\zerknij\google\client-work.json"
icacls "$env:APPDATA\zerknij\google\client-work.json" /inheritance:r /grant:r "${env:USERDOMAIN}\${env:USERNAME}:F"
```

`icacls <file>` shows the current entries; an owner-only file lists only your account.

### Service (Task Scheduler)

`uv run zerknij install-service` registers the task `Zerknij` in the Task Scheduler root folder (or updates it), without administrator rights, and starts it. It prints "Zainstalowano zadanie Zerknij w Harmonogramie zadań i uruchomiono daemona" (task installed and daemon started). The task:

- runs `daemon\.venv\Scripts\pythonw.exe -X utf8 -m zerknij run` of this checkout: no console window, UTF-8 mode (Polish characters from `git` and `ccusage`), as your account with standard rights;
- starts at your logon and once right after registration;
- repeats every minute, and a repetition starts nothing while the daemon runs ("do not start a new instance"). After a crash or "End task" the daemon is back within about a minute. Task Scheduler's own "restart on failure" setting covers only a start that fails (3 attempts a minute apart), not a process that exits, so the repetition does the restarting;
- retries a config or secrets error (exit code 2) every minute too: unlike Linux there is no exemption for exit code 2. `doctor` then shows ✘ `usługa (Harmonogram zadań)`: "zadanie Zerknij: gotowe, ostatni wynik 0x00000002" (ready, last result) and the log says what is wrong. After the fix the next repetition starts the daemon;
- has no time limit and runs on battery;
- ends only the daemon's own process: programs started by macros keep running.

As on Linux, changes in `daemon\src\` and `uv sync` reach the daemon on its next start. Run `uv run zerknij install-service` again after moving the checkout.

```powershell
schtasks /End /TN Zerknij; schtasks /Run /TN Zerknij                  # restart, e.g. after a config change
schtasks /Change /TN Zerknij /Disable; schtasks /End /TN Zerknij      # stop for longer (otherwise back within a minute)
uv run zerknij install-service                                        # enable and start again
Get-ScheduledTask Zerknij | Get-ScheduledTaskInfo                     # LastRunTime, LastTaskResult
```

`doctor` shows the task (✔ "zadanie Zerknij: działa", running; ✘ "brak zadania Zerknij (instalacja: zerknij install-service)" when there is no task, or its state and last result) and the line `logi` with the log path.

**Logs:** JSON lines in `%LOCALAPPDATA%\zerknij\logs\zerknij.log`, rotated at 5 MB with 3 older files (`zerknij.log.1` …). Startup errors (config, secrets, token, port) go there too, since `pythonw.exe` has no console. Follow them with:

```powershell
Get-Content "$env:LOCALAPPDATA\zerknij\logs\zerknij.log" -Wait -Tail 20
```

### Screen lock and sleep

Lock detection uses Windows session notifications (Win+L, lock, unlock, sign-out, console disconnect) and power notifications (sleep and wake, also on Modern Standby). `doctor` shows `blokada: WTS` ✔ "sesja <n>, stan: odblokowana" (session, unlocked) and in `API daemona` "wykrywanie blokady: wts=ok". A daemon started while the screen is locked starts as `locked`.

The daemon hides content from the moment the computer goes to sleep (`suspending`) until it wakes. After the wake the session is `active` again unless Windows asks for a sign-in, so the board would show content to whoever opens the lid. Set Settings → Accounts → Sign-in options → "If you've been away, when should Windows require you to sign in again?" to **"Every time"**: Windows then locks the session before sleep, and the board stays dimmed until you sign in.

Switching to another user counts as a lock (the console disconnect), and the content comes back only after you unlock your session.

### USB display (ESP32-S3)

- The board uses Windows' own USB serial driver: no driver to install. It shows up in Device Manager under "Ports (COM & LPT)" as a USB serial device `COMn`, which keeps its number across replugs. Other serial ports (e.g. a built-in modem) are ignored: the daemon looks only for `303a:1001`.
- `display_usb: {enabled: true}` as on Linux. `doctor` shows "ekran USB: podłączony: COM5, firmware …" (connected); there is no ModemManager line.
- **Port busy:** only one program can hold a COM port. While another one has it open (a serial monitor, `idf.py monitor`), the daemon cannot connect: `doctor` shows "ekran USB: brak podłączonej płytki" (no board connected) and the log has `usb_display_port_error` with `kind` `busy`. The daemon connects within a few seconds after the other program closes the port.
- The daemon opens the port without asserting DTR and RTS, so connecting and disconnecting do not reset the board. A serial monitor with default settings may reset it when it closes the port.
- **Sleep on a laptop:** with the lid closed the laptop may cut USB power, and the board goes dark. After the wake it boots again and reconnects by itself.
- **Flashing the firmware:** as in [Flashing the firmware](#flashing-the-firmware), with the port `COMn` instead of `/dev/ttyACM0`. Stop the daemon with `schtasks /Change /TN Zerknij /Disable; schtasks /End /TN Zerknij` (a plain `/End` brings it back within a minute) and start it again with `uv run zerknij install-service`.

### Computer stats

The `system` topic reads CPU, memory, swap, network, the system disk (`C:\`) and the top processes. Windows has no CPU temperature reading without administrator rights, so the "Komputer" screen shows the "Brak czujnika temperatury" card (no temperature sensor), and `doctor` "statystyki komputera" shows "temperatura CPU: brak czujnika". Virtual network adapters (`Loopback …`, `Połączenie lokalne* N` / `Local Area Connection* N`) do not count for traffic.

### Media and microphone

- **Media:** the player comes from the Windows media controls (the same ones as the media overlay of the volume keys). `media.player: spotify` (default) matches both the installer version (`Spotify.exe`) and the Microsoft Store version of Spotify. Other players, e.g. YouTube in Chrome, are ignored. Cover art comes from the player itself.
- **Microphone:** the `mic` topic is about the default recording device (Settings → System → Sound → Input); muting from the board shows in Windows, and muting in Windows shows on the board. Plugging in a headset that becomes the default device switches the topic to it.

### Macros

- **`launch`:** `argv` without a shell. `argv[0]` is looked up in the daemon's `PATH` (with `PATHEXT`, so `.exe` may be left out); give a program outside `PATH` with its full path. A `.cmd` or `.bat` file runs through `cmd.exe`, and only with arguments that `cmd.exe` would not interpret (no quotes and none of `&|<>^%!`). There is no login shell: `login_shell` makes no difference. The program starts detached and survives the end of the task. `env` adds environment variables, as on Linux.
- **`skip_if_running`:** the process name as in Task Manager's "Details" tab, without `.exe` and without regard to case (`Spotify` for `Spotify.exe`), among your own processes; at most 15 characters, as on Linux.
- **`terminal`:** tabs open in Windows Terminal, in its most recently used window (a new window when none is open), each as `powershell -NoExit -Command "<marker>; <command>"`. `command` is therefore a PowerShell command, and the tab title is the last folder of `cwd`. The marker `ZERKNIJ_TAB` works as on Linux: a repeated macro opens only the missing tabs. Only the tab's own `powershell.exe` (child of Windows Terminal) counts.
- **`action`:** `session.lock` locks like Win+L.
- **Standup:** `git` comes from `PATH` (the Git for Windows installer adds it); `git fetch` runs without a terminal, so it must not ask for a password or passphrase.

Example (the paths are this machine's; the installer version of Spotify lives in `%APPDATA%\Spotify\`):

```yaml
macros:
  items:
    - id: startup
      label: Startup
      icon: rocket_launch
      steps:
        - launch: {argv: ['C:\Users\<user>\AppData\Roaming\Spotify\Spotify.exe'], skip_if_running: Spotify}
        - terminal:
            tabs:
              - {cwd: 'C:\Users\<user>\work\app', command: git status}
              - {cwd: 'C:\Users\<user>\work\app', command: claude}
    - id: lock
      label: Zablokuj
      icon: lock
      steps:
        - action: {name: session.lock}
  standup:
    repos: ['C:\Users\<user>\work\app']
    author_email: jan.kowalski@example.com
    from_status: In Dev
    to_status: To Test
```

`doctor` checks the programs from `argv` (and `wt.exe` for `terminal` steps) with the `PATH` a task started at logon gets: the machine's `Path`, then your own, from the registry.

### Claude and Codex

**ccusage.** The default `claude.ccusage_command` on Windows is `node` from `PATH` with the globally installed ccusage script, `%APPDATA%\npm\node_modules\ccusage\src\cli.js` (after `npm install -g ccusage`). Leave the key out of the `claude` section unless Node or ccusage live elsewhere. The plan limits come from `%USERPROFILE%\.claude\.credentials.json`, as on Linux.

**Claude Code hooks:**

```powershell
uv run zerknij claude-hooks install
```

As on Linux (six entries, a backup `settings.json.bak-<time>`), but the script is `%APPDATA%\zerknij\claude-hook.ps1` (PowerShell) and each entry runs `powershell -NoProfile -ExecutionPolicy Bypass -File "C:/Users/<user>/AppData/Roaming/zerknij/claude-hook.ps1"`. Claude Code on Windows runs hook commands in Git Bash; one hook takes about 0.65 s (the start of PowerShell). `curl` is not needed.

**Codex.** Install the Codex CLI with OpenAI's installer, which puts `codex.exe` in `%LOCALAPPDATA%\Programs\OpenAI\Codex\bin` and adds it to your `PATH`:

```powershell
irm https://chatgpt.com/codex/install.ps1 | iex
```

A terminal opened before the installation does not see `codex`: open a new one, or refresh `PATH` in the old one:

```powershell
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
```

The same applies to the daemon: after installing Node or Codex restart the task (`schtasks /End /TN Zerknij; schtasks /Run /TN Zerknij`). Log in with `codex`, then enable the module with `codex: {}` in `config.yaml` (the default `codex_command`, plain `codex`, works) and install the hooks:

```powershell
uv run zerknij codex-hooks install
```

The seven entries in `%USERPROFILE%\.codex\hooks.json` have only the `command` field (no `command_windows`), because Codex on Windows runs hook commands in Windows PowerShell: each runs `%APPDATA%\zerknij\codex-hook.ps1` as a script block, `& ([scriptblock]::Create([IO.File]::ReadAllText('<script>'))) <event>`. Then accept the hooks in a new `codex` window with `/hooks`, as on Linux.

On Windows Codex sessions come from the hooks only: there is no connection to the Codex background daemon, and `doctor` shows `codex: demon` ✔ "pominięto: na tym systemie tylko hooki" (skipped: hooks only on this system).

Both hook scripts run with `-ExecutionPolicy Bypass` or as a script block, so the machine's execution policy does not matter. PowerShell in Constrained Language mode (AppLocker or WDAC policies on managed machines) blocks them.

### Chrome and Edge

Load the extension as in [Chrome (M4)](#chrome-m4), from `daemon\extensions\chrome` of this checkout: in Chrome `chrome://extensions`, in Edge `edge://extensions`, then "Developer mode" and "Load unpacked". The token for the options:

```powershell
Get-Content "$env:APPDATA\zerknij\api_token"
```

The daemon keeps one connection per extension (a newer one replaces the older), so load it in the browser you work in. When the extension is not connected, the daemon opens links in Chrome or, without Chrome, in Edge (both found through the registry's App Paths); `browser.chrome_command` overrides it.

### Thunderbird

As in [Thunderbird (M5)](#thunderbird-m5), except packing: PowerShell does not expand `*` for native programs, so the files are listed with `Get-ChildItem`. In `daemon\`, `git status --short --ignored extensions/thunderbird` must print nothing first:

```powershell
git status --short --ignored extensions/thunderbird
New-Item -ItemType Directory -Force dist | Out-Null
Push-Location extensions\thunderbird
uv run python -m zipfile -c ..\..\dist\zerknij-thunderbird.xpi (Get-ChildItem -Name)
Pop-Location
```

Then "Install Add-on From File…" with `dist\zerknij-thunderbird.xpi` and the token from `Get-Content "$env:APPDATA\zerknij\api_token"` in the extension options. Thunderbird must be running for the `mail` topic.

### Discord

Discord is not supported on Windows for now: the Linux module reads Discord's notifications from the session bus, which Windows does not have. With a `discord` section in `config.yaml`, `doctor` shows ✘ `moduł discord`: "Wymaga NotificationMonitor, niedostępne na tej platformie" (requires NotificationMonitor, not available on this platform), so leave the section out on Windows. A later version may read Discord's notifications from the Windows notification centre.

### Day to day (Windows)

| What | Command |
|---|---|
| logs | `Get-Content "$env:LOCALAPPDATA\zerknij\logs\zerknij.log" -Wait -Tail 20` |
| restart after a config change | `schtasks /End /TN Zerknij; schtasks /Run /TN Zerknij` |
| task state | `Get-ScheduledTask Zerknij \| Get-ScheduledTaskInfo` |
| API token | `Get-Content "$env:APPDATA\zerknij\api_token"` |
| refresh a topic | `uv run zerknij action source.refresh '{\"topic\": \"weather\"}'` |

Windows PowerShell 5.1 drops double quotes inside an argument it passes to a program, so the JSON parameters of `zerknij action` need `\"` as above (in Git Bash, and in PowerShell 7.3 or later, the Linux form works).

### Troubleshooting (Windows)

- **`… ma uprawnienia z dostępem dla innych (ACL); wymagane tylko dla właściciela (icacls …)`** (has permissions with access for others; owner-only required): run the `icacls` command from the message (section "Files and owner-only access"), then restart the task.
- **The daemon does not start:** the end of `%LOCALAPPDATA%\zerknij\logs\zerknij.log` has the reason, and `doctor` the task's last result (`0x00000002`: config or secrets error). The task retries every minute.
- **`usługa (Harmonogram zadań)`: "brak zadania Zerknij"** (no task) or **"wyłączone"** (disabled): `uv run zerknij install-service`.
- **The board shows content after waking the laptop:** Windows did not ask for a sign-in; set "Every time" (section "Screen lock and sleep").
- **The board does not connect:** another program holds the COM port (section "USB display"); otherwise unplug and replug the cable, or press RST on the board.
- **`Nie znaleziono programu … w PATH`** (`launch` step) or **`… nie ma w PATH`** (`doctor`, `makro <id>`): give the program's full path in `argv`. A program installed after the daemon started needs a task restart.
- **`Program … argument niedozwolony dla skryptu .cmd`:** a `.cmd`/`.bat` program with an argument `cmd.exe` would interpret; start the program's `.exe` instead.
- **Codex: `codex` not found:** see [Claude and Codex](#claude-and-codex) (`PATH` of an old terminal or of a daemon started before the installation).
- **Hooks do nothing on a managed machine:** PowerShell may be in Constrained Language mode (`$ExecutionContext.SessionState.LanguageMode` prints something other than `FullLanguage`); the hook scripts cannot run there.

## Windows: instalator

One `zerknij-setup-<version>.exe` installs Zerknij for the current Windows 11 user, without administrator rights and without a checkout, uv, Python, ESP-IDF or Node.js: the runtime (CPython 3.12 from python-build-standalone with the locked packages and the daemon), the web display, the Chrome/Edge extension, the Thunderbird add-on and the board's firmware. Everything else in [Windows 11](#windows-11) (integrations, lock, files) holds for an installed Zerknij too; only the commands there run in a checkout. Design: `docs/superpowers/specs/2026-11-02-windows-installer-design.md`, plan and live check results: `docs/superpowers/plans/2026-11-02-windows-installer.md`.

### Building (Linux)

The installer is built on Linux (pc30), with Inno Setup 6 under Wine in a Docker container. Needed:

- git, uv, and Docker usable without `sudo` (the user in the `docker` group);
- ESP-IDF v6.1 in `~/esp/esp-idf` and emsdk in `~/emsdk`, installed as in `display/README.md`;
- network on the first build: the python-build-standalone archive and the Inno Setup installer (both checked against SHA-256 values pinned in `build.py`, downloaded once into the cache), the packages, the firmware's registry components and the Debian image with Wine (about 1.9 GB, built once; a change to the `Dockerfile` builds a new one).

The build takes only committed files: a change to any tracked file of the repo, or an untracked file in `daemon/` or `display/`, stops it ("Niezatwierdzone zmiany w …; zbuduj z czystego drzewa"), so commit first. In one shell, from the repo root:

```bash
. ~/esp/esp-idf/export.sh
. ~/emsdk/emsdk_env.sh
cd daemon
uv run python tools/windows_installer/build.py
```

When `export.sh` fails on its Python environment (it picks a system Python without `venv`, or reports a broken `python_env`), put a Python 3.10 or newer with `venv` first on `PATH` in that shell before sourcing it. Two commands, not `PATH=… . export.sh` on one line: bash restores `PATH` after a sourced script with a prefix assignment, which drops what `export.sh` added.

```bash
export PATH=<dir with python3 ≥3.10 and venv>:$PATH
. ~/esp/esp-idf/export.sh
```

It prints one line per step (`[1/8] Czyste drzewo` … `[8/8] Instalator (Inno Setup w Dockerze)`): the runtime with the packages for Windows, the web display (`display/build-web`), the firmware (built afresh every time in `daemon/build/windows-installer/firmware-build` with its own `sdkconfig` from `sdkconfig.defaults`, so `display/firmware/build` and `display/firmware/sdkconfig` stay untouched; merged into one image at offset 0; its version, which the board reports, is `git describe --always --tags --dirty`), the tracked files of `extensions/chrome` and `extensions/thunderbird`, `bundle.json`, a check of the staged files, and the compilation. A missing tool is named with the command that provides it; a failed step prints the tool's output and exits with code 1. The result is `daemon/dist/zerknij-setup-<version>.exe`, where `<version>` is the `pyproject.toml` version plus the short commit (`0.1.0+a53a984`); the last line gives its size and SHA-256. The staged files and caches stay in `daemon/build/windows-installer/` (`stage/`, `cache/`, `work/`, `firmware-build/`, `sdkconfig`); `uv run python tools/windows_installer/build.py --check` checks an existing `stage/` again. A build takes about 2 minutes on pc30 once the Docker image exists.

### Installing

1. Copy the `.exe` to the Windows machine and run it. The installer is not signed, so when a downloaded file is opened from Explorer, SmartScreen stops it with "System Windows ochronił ten komputer" ("Filtr Microsoft Defender SmartScreen uniemożliwił uruchomienie nierozpoznanej aplikacji…"): click "Więcej informacji", then "Uruchom mimo to". A file copied from a USB stick or a network share, or started from PowerShell, usually runs without the prompt.
2. No UAC prompt: the program goes to `%LOCALAPPDATA%\Programs\Zerknij` (the wizard is in Polish; the folder is fixed).
3. At the end the installer runs `zerknij bundle-install`, hidden:
   - when there is no `%APPDATA%\zerknij\config.yaml` yet, it writes a minimal one (`ui.dir` pointing at the bundle's web display, `display_usb` on, the Claude module off until its wizard turns it on); an existing config is never touched;
   - it registers the Task Scheduler task `Zerknij` (at logon, the bundle's `pythonw.exe`; it replaces a checkout's task of the same name) and starts it;
   - it waits up to 20 s for the daemon's API. On failure the installer shows the reason (e.g. "Daemon nie odpowiada po 20 s; szczegóły w …\zerknij.log"); the files stay installed. A config or secrets file that does not load is named at once with its error (as `zerknij run` prints it), without the wait; the task is registered all the same and starts the daemon by itself once the file is fixed.
4. "Otwórz ustawienia" on the last page (checked) opens the settings panel in the browser.

The Start menu gets "Zerknij – ustawienia" (the settings panel) and "Zerknij – ekran" (the web display). Every command of the installation runs Python with `-s`, so packages in a user site directory (`%APPDATA%\Python\Python312\site-packages`) are never loaded. The program's files: `runtime\` (Python and the daemon), `share\ui\`, `share\extensions\`, `share\firmware\` and `bundle.json` (version and commit; `doctor` and the board wizard read it). Config, secrets and data are where a checkout keeps them (section "Files and owner-only access").

### Tray icon

The daemon shows a "Z" icon in the notification area: on Windows after login (or in the overflow behind "^"), on Ubuntu in the top bar's indicator area, left of the input-source indicator (a StatusNotifierItem; it needs the AppIndicator extension, `ubuntu-appindicators@ubuntu.com`, which is on by default on Ubuntu). It is orange while everything works and red on an error. The tooltip gives the display's state and the number of errors, e.g. "Zerknij: ekran podłączony, 2 błędy". On Windows a left or right click opens the menu, on Ubuntu a click:

- greyed-out status lines: the display ("Ekran: podłączony (COM5)" or "(/dev/ttyACM0)", "Ekran: niepodłączony", "Ekran: wyłączony", or its problem) and one line per failing source ("Pogoda: błąd");
- "Otwórz ekran" opens the web display, as "Zerknij – ekran" does;
- "Otwórz ustawienia" opens the settings panel logged in, as "Zerknij – ustawienia" does;
- "Zakończ" stops Zerknij until the next login. On Windows the icon goes and the task does not start the daemon again before you sign out and in; "Zerknij – ekran" or "Zerknij – ustawienia" from the Start menu starts it again earlier, so does running the installer again. On Linux it stops `zerknij.service` and the icon goes; the service does not start again before you sign out and in, and `zerknij ui` or `zerknij settings` start it earlier.

A daemon from a checkout (`install-service`) shows the same icon. `zerknij doctor` has a "zasobnik" line: always ✔, and without the StatusNotifierWatcher (the AppIndicator extension is off) it says so: "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)". Enable it with `gnome-extensions enable ubuntu-appindicators@ubuntu.com`; the icon comes back without restarting the daemon.

### First run in the settings panel

- **Modules:** turn on and set up the integrations in the panel; each has its wizard (weather needs no account). "Wgraj zmiany" saves the config and restarts the daemon.
- **Chrome or Edge:** the browser module's wizard shows the extension's folder, `%LOCALAPPDATA%\Programs\Zerknij\share\extensions\chrome`; load it in `chrome://extensions` or `edge://extensions` ("Developer mode", "Load unpacked") and paste the token from the wizard into the extension's options.
- **Thunderbird:** the mail module's wizard packs the add-on from `share\extensions\thunderbird` into an XPI file and shows its path for "Install Add-on From File…".
- **Board:** the board wizard's firmware step shows the version on the board and the one in the installer. When they differ, "Wgraj firmware" flashes `share\firmware\zerknij-<commit>.bin` over USB (the daemon releases the port while esptool runs) and shows the progress; then the board connects and shows data.

### Upgrade

Run the newer `setup.exe` over the installed one (same SmartScreen steps). Before copying anything the installer runs `zerknij service-stop`: it stops and disables the task and waits until the daemon's API no longer answers (a daemon started by hand counts too). If the daemon does not stop, the installer says "Nie udało się zatrzymać daemona Zerknij. Zamknij go i uruchom instalator ponownie." and changes nothing. Otherwise it replaces `runtime\` and `share\` as a whole and runs `bundle-install` as on the first install, which enables and starts the task again; config and data stay. A cancelled or failed upgrade after the daemon was stopped leaves the autostart task disabled; running `setup.exe` again re-enables it. A newer installer usually carries newer firmware: the board wizard offers it.

### Uninstall

Ustawienia → Aplikacje → Zainstalowane aplikacje → Zerknij → Odinstaluj. The uninstaller runs `zerknij bundle-uninstall` (stops the task and waits until the daemon's API no longer answers, then removes the task and the Claude Code and Codex hooks), then deletes the program folder, the Start menu shortcuts and **the user data**: `%APPDATA%\zerknij` (config, secrets, API token, Google tokens) and `%LOCALAPPDATA%\zerknij` (state, logs). Copy `%APPDATA%\zerknij` elsewhere first if you want to keep the config. If the daemon does not stop (e.g. started by hand), the uninstaller says "Daemon Zerknij dalej działa (może uruchomiony ręcznie), więc nic nie zostało usunięte. Zamknij go i uruchom odinstalowanie ponownie." and ends with everything in place, the autostart task included. The extension in Chrome/Edge and the add-on in Thunderbird stay; the uninstaller reminds you to remove them by hand in the browser's and Thunderbird's settings.
