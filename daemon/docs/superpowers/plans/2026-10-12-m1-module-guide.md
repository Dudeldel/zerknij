# M1 plan 3/3: guide and module template — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make adding an integration a contained task for contributors: a step-by-step guide and a module template that stays tested (#17), so that a module built only from them passes its tests.

**Architecture:** Builds on plans 1 and 2 (merged): every integration is a module in `src/zerknij/modules/<id>/`, the daemon is composed from `BUILTIN_MODULES`. The template is a real, importable module package `src/zerknij/modules/_template/` that is **not** in `BUILTIN_MODULES` (so it never runs, never shows in `doctor`, never enters `protocol/schema.json`), with its tests in `tests/modules/_template/`; the contract test and the template's own tests keep it working as the core evolves. The guide `daemon/docs/modules.md` walks through copying it. The done-when check is a dry run: a fresh agent with only the guide and the template builds a throwaway module in a scratch worktree; gaps it hits are fixed in the guide/template.

**Tech Stack:** Python 3.12, uv, pydantic 2, aiohttp, httpx + respx, pytest, mypy strict, ruff.

**How to read this plan:** as plans 1 and 2: binding names and requirements, acceptance tests; the implementer writes the code in TDD. The guide and template are in English; user-facing texts inside the template (doctor detail, disabled texts) follow the project rule (Polish).

**Issues closed:** #17, then #13 (epic) and the M1 milestone.

---

## Ground rules

Same as plans 1 and 2 (worktree `feat/m1-guide`, full check green per task, English commits without attribution lines, no unrequested features). The template demonstrates the contract; it must not become a real integration: its HTTP endpoint is `https://api.example.com/…` and it is exercised only with `respx` in tests.

### Task G1: Module template

**Files:**
- Create: `src/zerknij/modules/_template/__init__.py`, `config.py`, `secrets.py`, `client.py`, `source.py`, `actions.py`, `checks.py`
- Create: `tests/modules/_template/__init__.py`, `test_manifest.py`, `test_client.py`, `test_source.py`, `test_actions.py`, `test_checks.py`, `test_app.py`
- Modify: `tests/test_module_contract.py` (checks also run over the template), `src/zerknij/modules/__init__.py` (a `TEMPLATE_MODULE` name next to `BUILTIN_MODULES`, documented as never registered)

**Requirements (what the template demonstrates, one small piece of each kind):**
- **Manifest** (`MODULE` in `__init__.py`): id `_template` is rejected by `SectionSpec`'s id pattern, so the template uses id `example`; package name `_template`, manifest id `example`. Section `example`, not default-enabled. One topic `example` with lock policy `counter` and a count function. No events of its own; shows `new_item` through the core helper (`core/new_items.py`). Requires service `URL_OPENER` (for its action); no platform capabilities (a comment in the manifest shows where `requires_platform` would go).
- **Config** (`config.py`): `ExampleConfig(Strict)` with `url` (validated with `core.urls.is_web_url`, default `https://api.example.com/status`) and `interval_s` (default 300, minimum 30), plus `EXAMPLE_SECTION`.
- **Secrets** (`secrets.py`): `ExampleSecrets(SecretsModel)` with `api_token: SecretStr`, required whenever the section is enabled (`required_secrets` returns `("api_token",)`).
- **Client** (`client.py`): uses `ctx.http()`'s client; one `async fetch_status() -> dict` call with a bearer token; error messages built only from constants (service name, HTTP status, exception class), as the project requires.
- **Source** (`source.py`): `PollingSource` publishing `ExampleData` (pydantic, a list of items with `id`, `title`, `url`, and `count`), using `max_items`, announcing new items with the core helper.
- **Action** (`actions.py`): `example.open` opening an item URL through `UrlOpener`, rejecting unknown ids with `ActionError`.
- **Doctor check** (`checks.py`): one check named `example` that fetches once and reports the item count, or the constant-only error.
- **Comments**: each file starts with a short docstring saying what a contributor changes there; no "TODO" markers.

**Acceptance tests (`tests/modules/_template/`):**
- `test_manifest.py`: the manifest fields exactly (section id, not default-enabled, topic `example` counter with the count of `ExampleData`, requires `URL_OPENER`, no commands).
- `test_client.py` (respx): success returns the payload; HTTP 401 and a timeout give the constant messages; the response body never appears in the error.
- `test_source.py`: publishes `ExampleData`; respects `max_items`; first poll seeds `seen`, a later new item emits `new_item`.
- `test_actions.py`: `example.open` opens through a `RecordingOpener`; unknown id → `ActionError`.
- `test_checks.py`: ok line and error line.
- `test_app.py`: `make_daemon(modules=[*BUILTIN_MODULES, TEMPLATE_MODULE], example=…)` (the template's section is accepted through `make_daemon`'s `sections` handling from plan 1, C4) with secrets → topic `ok` over the WebSocket API, counter while locked, action works; without the section → `"Brak sekcji example w config.yaml"`.
- Contract test: the template passes the same import, manifest and privacy rules as built-in modules; `TEMPLATE_MODULE not in BUILTIN_MODULES`; `full_catalog()` (built-ins) has no `example` topic, so `protocol/schema.json` is unchanged.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(modules): tested module template`

### Task G2: Guide

**Files:**
- Create: `daemon/docs/modules.md`
- Modify: root `CLAUDE.md` (link in "Architecture"), `daemon/CLAUDE.md` (link), `display/CLAUDE.md` (link from the display side of a new topic)

**Requirements — the guide covers, in this order, with the exact commands:**
1. When something should be a module (one external service or one desktop capability; shares only through core contracts and services).
2. Copy and rename: `src/zerknij/modules/_template/` → `src/zerknij/modules/<id>/`, `tests/modules/_template/` → `tests/modules/<id>/`, the names to replace (`example`, `Example`, `EXAMPLE`), registering `MODULE` in `BUILTIN_MODULES` (position = doctor order).
3. Config section: model, defaults, validation, `default_enabled`, the `enabled: false` switch, how it appears in `config.yaml` (v2) and `config.example.yaml` (add a commented example), migrations only if an existing key changes (`config_migration.py` chain).
4. Secrets: `SecretsModel`, `required_secrets`, mode 0600, masking (`mask_values`, `ctx.mask`/`ctx.unmask` for runtime tokens), never putting secret or response content into messages.
5. Topic: data model, `PollingSource` vs `EventSource`, `max_items`, `new_item` and `core/new_items.py`, volatile topics; the lock policy decision (`visible` only for content harmless on a locked screen, `counter` with a count function, otherwise `hidden`), and that the pinned privacy test must be updated deliberately in the same commit.
6. Actions: naming `<id>.<verb>`, `ActionError` texts, validation of parameters, using services (`ctx.service`).
7. Services between modules: when to add one to `contracts/` (only when a second module needs it), `provides`/`requires`/`optional_requires`.
8. Platform capabilities: `requires_platform` vs `optional_platform`, never importing `zerknij.platform.linux`.
9. Doctor checks and CLI commands (`CommandSpec`, `parent`).
10. Setup wizard: the reserved `setup` slot, format defined by the settings panel spec (#49).
11. Protocol and display: regenerate `protocol/schema.json` (`uv run zerknij schema > protocol/schema.json`), add `protocol/samples/*.json` and update the sample count in `tests/test_protocol_samples.py`, then the display side (`display/src/model/ds_topics.*`, `ds_proto.c`, `display/src/ui/scr_*.c`) as described in `display/CLAUDE.md`.
12. Tests: what each template test file shows, `make_daemon(modules=…)`, `fake_platform`, respx, no real programs/buses/ports (the guards), the full check command.
13. Checklist (copyable) of every step above.

**Acceptance tests:** a test in `tests/test_module_guide.py` asserts that every path, command and name the guide mentions exists (it parses backticked paths like `src/zerknij/...`, `tests/...`, `protocol/...` and checks they exist in the repo, and that the names `BUILTIN_MODULES`, `TEMPLATE_MODULE`, `SectionSpec`, `SecretsModel`, `TopicSpec`, `ServiceKey`, `CommandSpec`, `ModuleContext`, `ModuleParts` are importable from the paths the guide gives).

- [ ] Tests first, red
- [ ] Write the guide, full check green
- [ ] Commit `docs: guide for adding an integration as a module`

### Task G3: Dry run with a fresh agent (done-when of #17)

**Requirements:**
- Controller starts a fresh agent (no conversation context) in a scratch worktree `git worktree add ../zerknij-dryrun -b dryrun/module-guide` with this brief only: "Read `daemon/docs/modules.md` and follow it to add a module `quotes` that polls `https://api.example.com/quotes` (JSON list of `{id, text, author, url}`) and shows the number of quotes as a counter topic, with an action `quotes.open`. Use only the guide, the template and the code it points to. Do not change anything outside what the guide tells you to change. Report every place where the guide was missing, wrong or ambiguous."
- The dry-run module is a throwaway: it is never merged, and the worktree and branch are deleted afterwards. Display-side steps (guide step 11, C code) are skipped in the dry run; the agent only reports whether the guide's description of them is clear.
- Pass condition: the dry-run module's tests and the full check pass in the scratch worktree without the agent touching core code, and the agent's report lists no blocking gaps.
- Every gap reported is fixed in the guide or template on `feat/m1-guide` (with tests if the template changes), then the dry run is repeated once with a fresh agent if any gap was blocking.

- [ ] Run the dry run, collect the report
- [ ] Fix gaps, repeat if needed
- [ ] Commit fixes `docs: fixes to the module guide from the dry run`
- [ ] Delete the dry-run worktree and branch

### Task G4: Merge and close M1

- [ ] Full check green; `git merge --ff-only feat/m1-guide`, push; CI green on `main`.
- [ ] On pc30: restart the service after `uv sync`; `zerknij doctor` unchanged (the template never runs).
- [ ] Tick #17, then #13 (epic) in the GitHub project (Done); tell the user M1 is finished and what remains for the Latitude (`git pull`, `uv sync`, service restart).
