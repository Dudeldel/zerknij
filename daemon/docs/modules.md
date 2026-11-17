# Adding an integration as a module

This guide walks you through adding an integration to the daemon by copying the module template. Paths are relative to `daemon/` unless they start with `display/` or `daemon/`, and every command runs from `daemon/` unless its block starts with `# in display/`. The design behind modules is in `docs/superpowers/specs/2026-10-12-modules-design.md`; the architecture summary is in the root `CLAUDE.md`.

Before you start: install the dependencies, and make sure `dbus-daemon` is installed (the tests start a private bus with it).

```sh
uv sync
```

The template is a working module: the package `src/zerknij/modules/_template/` (manifest id `example`) with its tests in `tests/modules/_template/`. It is exported as `TEMPLATE_MODULE` from `src/zerknij/modules/__init__.py` but never registered, so it never runs, never shows in `zerknij doctor` and never enters `protocol/schema.json`. Its tests and `tests/test_module_contract.py` keep it working as the core changes.

The template polls one HTTP endpoint with a bearer token, publishes the topic `example` (a list of items and their count, a counter on a locked screen), announces new items as `new_item` events, registers the action `example.open` (opens an item's URL through the browser module's `UrlOpener` service) and adds one `zerknij doctor` line.

The names a module uses, and where they are imported from:

```python
from zerknij.contracts.browser import URL_OPENER, UrlOpener
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus
from zerknij.core.http import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.core.http_errors import check_response, json_body, transport_failure
from zerknij.core.model import Strict, custom_error
from zerknij.core.modules import (
    CommandContext,
    CommandSpec,
    EventSpec,
    Module,
    ModuleConfigError,
    ModuleContext,
    ModuleParts,
    ServiceKey,
    TopicSpec,
)
from zerknij.core.new_items import announce_new_items
from zerknij.core.preview import preview
from zerknij.core.seen import SeenStore
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.core.store import StateStore
from zerknij.core.supervisor import EventSource, PollingSource, SourceContext
from zerknij.core.topics import ErrorKind
from zerknij.core.urls import is_web_url
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.platform.base import Capability, Platform
from zerknij.platform.launcher import LaunchError
```

## 1. When something should be a module

A module is one external service (an HTTP API, a browser or mail extension) or one desktop capability (media player, microphone, system stats). It owns everything about that integration: its config section, secrets, clients, topics, actions, events, routes, extension hubs, doctor checks and CLI commands. Nothing is wired by hand in `src/zerknij/app.py`: the daemon builds every module in `BUILTIN_MODULES`.

Modules share only through core contracts (topics, actions, events) and services declared in `src/zerknij/contracts/`. Files under `src/zerknij/modules/<id>/` import only `zerknij.core`, `zerknij.api`, the hub framework (`zerknij.hubs.base`, `zerknij.hubs.protocol`), `zerknij.contracts`, the neutral `zerknij.platform` modules, `zerknij.paths` and their own package. They never import `zerknij.config` or another module; `tests/test_module_contract.py` checks this on the AST.

If the work needs new OS-specific code (a DBus call, a new program to run), that code goes into `src/zerknij/platform/` behind a capability first (section 8); that is a change to the core, not part of a module.

## 2. Copy and rename

Choose the module id: lowercase, matching `[a-z][a-z0-9_]*` (enforced by `SectionSpec`). It is the config section, the secrets section, the package name and usually the topic name. Below, `<id>` is the id, `<Id>` its class-name form and `<ID>` its constant form; for an id quotes they are quotes, Quotes and QUOTES.

```sh
cp -r src/zerknij/modules/_template src/zerknij/modules/<id>
cp -r tests/modules/_template tests/modules/<id>
rm -rf src/zerknij/modules/<id>/__pycache__ tests/modules/<id>/__pycache__
perl -pi -e 's/_template/<id>/g; s/EXAMPLE/<ID>/g; s/Example/<Id>/g; s/example(?!\.com)/<id>/g' src/zerknij/modules/<id>/*.py src/zerknij/modules/<id>/i18n/*.json tests/modules/<id>/*.py
grep -rn --include='*.py' --include='*.json' 'TEMPLATE_MODULE\|example\|Przykład' src/zerknij/modules/<id> tests/modules/<id> | grep -v 'example\.com'
uv run ruff check --fix src tests
uv run ruff format src tests
```

The perl line replaces the package name and `example`, `Example`, `EXAMPLE` everywhere except in `example.com` addresses, which stay fake in tests. The ruff lines re-sort what the rename unsorted (`__all__` when the new section name sorts after `MODULE`) and reformat lines whose length changed. Then fix by hand what `grep` still finds and what only you can decide:

- Every copied file's docstring: each one says what to change in that file; rewrite them all to describe the module.
- The generic item wording the rename leaves: `<Id>Item`, `item_url`, `parse_items`, the Polish texts with "element" ("brak elementu…", "elementów: …") and the test data; rename them to the module's domain.
- `src/zerknij/modules/<id>/__init__.py`: `name=` (the module's human-readable Polish name; the daemon does not show it anywhere yet, `zerknij doctor` names modules by id); `package=__name__` stays as is.
- `src/zerknij/modules/<id>/i18n/pl.json` and `en.json`: the module's name in both languages, under the key `<id>.name` (the Polish one equals `name=`; section 13).
- `src/zerknij/modules/<id>/config.py`: the default `url` (the real endpoint) and the fields (section 3). The tests follow the default: `test_app.py` mocks `URL` from `test_source.py` and builds the config without `url`, so change `URL` in `test_source.py` and the expected default in `test_config.py` together with it.
- `src/zerknij/modules/<id>/client.py`: `SERVICE` is the service name used in every error message.
- The Polish texts: `NOT_FOUND` in `actions.py`, the doctor detail in `checks.py`.
- `tests/modules/<id>/test_manifest.py`: replace `TEMPLATE_MODULE is MODULE` with `MODULE in BUILTIN_MODULES` (import `BUILTIN_MODULES` from `zerknij.modules`), and update the asserted fields.
- `tests/modules/<id>/test_app.py`: replace `MODULES = [*BUILTIN_MODULES, TEMPLATE_MODULE]` with `MODULES = BUILTIN_MODULES` (the module is now registered; adding it twice fails).

Remove what the integration does not need, with its tests:

- No action: delete `actions.py` and `tests/modules/<id>/test_actions.py`; in `__init__.py` drop the `register_<id>_actions` import and call, the `URL_OPENER` import and `requires=(URL_OPENER,)`; in `test_manifest.py` expect `requires == ()`; in `test_app.py` drop the `ChromeOpener` swap, the `RecordingOpener` and the action request at the end.
- No HTTP: delete `client.py` and `tests/modules/<id>/test_client.py`; the source and the doctor check then read their data their own way, and their tests replace the `respx` routes with that.
- No doctor check: delete `checks.py` and `tests/modules/<id>/test_checks.py`, and drop `checks=` from `ModuleParts` in `_build`.
- No secrets:
  - delete `secrets.py`;
  - `config.py`: drop the `<Id>Secrets` import, `_required_secrets`, `secrets_model=` and `required_secrets=`, and type the section as `SectionSpec[<Id>Config, SecretsModel]` (import `SecretsModel` from `zerknij.core.sections`);
  - `__init__.py`: drop the `<Id>Secrets` import, the `ctx.secrets` check with its `ModuleConfigError` (and that import), the token argument, and use `SecretsModel` as the second type parameter in both `ModuleContext[<Id>Config, SecretsModel]` and `Module[<Id>Config, SecretsModel]`;
  - `client.py`: drop the `token` parameter, the `Authorization` header and the `SecretStr` import (or keep the client's own authentication, if the service has one without secrets);
  - in the tests, delete `tests/modules/_template/test_config.py::test_secrets_mask_the_token` and `tests/modules/_template/test_app.py::test_without_secrets_the_daemon_does_not_start` (in their copies);
  - `test_source.py`: drop `TOKEN` and the `SecretStr` import, and the token where it builds the client; drop `TOKEN` from the imports and the client calls in `test_client.py`, `test_checks.py`, `test_config.py` and `test_app.py`;
  - `test_client.py`: drop the `Authorization` assertion and the `route =` assignment it used;
  - `test_app.py`: drop `SECRETS`, `secrets=SECRETS`, and the now unused `<Id>Secrets`, `Secrets` and `StartupError` imports;
  - `test_manifest.py`: drop the `<Id>Secrets` import and the `required_secrets(...) == ("api_token",)` assertion, and expect `secrets_model is None`.

Register the module in `src/zerknij/modules/__init__.py`: import the package and add `<id>.MODULE` to `BUILTIN_MODULES`. The position is the order of the `zerknij doctor` lines and of the module's topics in `hello` and snapshots, so append it at the end unless there is a reason to group it with a related module. The daemon's topic order is `session` and `clock`, then every module's topics in registry order (each module's in manifest order), then `health`. Add the id at the same position to `FINAL_ORDER` in `tests/test_module_contract.py` (`tests/test_module_contract.py::test_builtin_modules_are_in_the_final_order`), the one place that pins the registry order; the other tests derive their expectations from `BUILTIN_MODULES`.

With the module registered, the suite also fails in the deliberate pins handled later, in the same commit: the lock policy (section 5), `protocol/schema.json` and the protocol samples (section 11).

## 3. Config section

`config.py` holds the section model and its `SectionSpec`:

- The model subclasses `Strict` (`src/zerknij/core/model.py`): unknown keys are errors and instances are immutable. Give every field a default when a sensible one exists, and validate in the model (`Field(ge=…)`, `field_validator`); `is_web_url` from `src/zerknij/core/urls.py` checks an http(s) URL with a host. Validation messages are Polish, like the rest of the CLI output.
- A validator rejects a value with `custom_error(code, message, **params)` from `zerknij.core.model`, never with `raise ValueError(...)` (`tests/test_validation_codes.py::test_no_value_error_in_validators` reads `config.py` and `secrets.py` of every module). The error's type is the code, `<id>.error.<name>`; `message` is the Polish CLI text with `{param}` placeholders; the parameters are `str` or `int` (format a float into a `str`; a list of `str` is `Joined(items, sep)` from the same module, filled into `message` with `sep` and written `{name|sep}` in the catalog; pass `repr(value)` where the text shows a value in quotes). The settings panel renders the same error from the catalogs (section 13): add `<id>.error.<name>` to both `pl.json` and `en.json`, the Polish text equal to `message` with every literal brace doubled (`{{`), the English one natural. A validator of a secrets model never passes the value as a parameter. Put a parameter that holds user input last in the call, because pydantic fills the placeholders one after another. Add a row for the code to `CONFIG_CASES` in `tests/test_validation_codes.py` (an invalid config that gives it), or to `SECRETS_CASES` for a secrets-model validator (an invalid secrets file): its tests check the code, both texts and that the Polish text renders `message`.
- The settings panel renders the section's form from its JSON Schema, so every field needs one of the shapes of `src/zerknij/settings/shapes.py`: `string` (also URL and regex fields, validated on the server), `path`, `integer` and `number` (with their bounds), `boolean`, `enum` (a `Literal`), `string_list`, `number_list`, `object_list` (a list of nested models), `object` (a nested model), `secret` (a `SecretStr`, in the secrets model), `optional` (`X | None` of another shape), `fixed_key_map` (`dict[Literal[...], Model]`), `constant_or` (`Literal[...] | X`) and `tagged_union_list` (a list of a tagged union, `{kind: {fields}}` in YAML, as the macro steps). A field outside them (e.g. `dict[str, int]`) fails `tests/settings/test_shapes_contract.py::test_every_builtin_section_renders_from_shapes`, and the secrets model has to pass `test_secrets_models_render` there too. The form shows a `default_factory`'s value as the field's default (the schema export calls it), so keep factories cheap and without side effects.
- pydantic's own errors (`Field(ge=…)`, a wrong type, an unknown key) keep their type and need no code; their texts are `error.<type>` in the core catalogs, and `tests/test_validation_codes.py::test_reachable_pydantic_codes_have_texts` fails when a new field reaches a type that has none. `validate_config_raw` and `validate_secrets_raw` give every error as `FieldError(path, code, params, message)`, which `config_from_raw` and `secrets_from_raw` print for the CLI.
- `SectionSpec.default_enabled` (default `False`, as in the template): `False` runs the module only when `config.yaml` has its section; `True` runs it without a section, on the model's defaults. `True` is only for modules that need no secrets and no network, like `system`, `mic` and `media`: with required secrets the daemon refuses to start for every user who has not added them, and the module runs (and polls) in every `make_daemon` test. A default-enabled module also builds in `tests/test_doctor.py::test_run_checks_with_config_adds_claude_checks_and_is_read_only`, so add its doctor lines to `BUILT_LINES` there. An empty section (`<id>:` with nothing under it) of a module that is not default-enabled counts as absent; write `<id>: {}` to enable it on defaults.
- Every section accepts `enabled: false`, which switches the module off and keeps the other keys unvalidated. It is not a field of your model (`config_from_raw` in `src/zerknij/config.py` strips it).
- The loader reports a module without its section as `Brak sekcji <id> w config.yaml` and a switched-off one as `Wyłączony w config.yaml (enabled: false)` (`src/zerknij/core/loader.py`). A topic of a module that does not run is `disabled` with that reason.
- An optional part of a section (a subsection that may be missing) can leave single topics without a source: return them in `ModuleParts.disabled_topics` with the reason.

In `~/.config/zerknij/config.yaml` (version 2) the section is a top-level key named after the module id, next to the core keys:

```yaml
version: 2
api: {listen: 127.0.0.1:8765}
<id>:
  url: https://api.example.com/status
  interval_s: 300
```

Add the section at the end of `config.example.yaml`, commented out (every line starting with `#`), with a short comment on what it does and where its secrets go, in the style of the file (its comments are Polish). For the template it would read:

```yaml
# Przykład: lista elementów z api.example.com; token w ~/.config/zerknij/secrets.yaml (0600),
# w sekcji example.
# example:
#   url: https://api.example.com/status
#   interval_s: 300                  # co ile sekund, najmniej 30
```

It stays commented because the file must equal the migrated v1 fixture (`tests/test_config.py::test_example_config_is_v2_and_matches_the_migrated_v1_fixture`). If the user has to obtain a token or set anything up, add a section to `docs/setup.md`.

Migrations are needed only when a change renames or moves a key that existing config files already have; a new module or a new optional key needs none. Today the only migration is v1 to v2 (`migrate_config_1_to_2` and `migrate_secrets_1_to_2` in `src/zerknij/config_migration.py`, `CONFIG_VERSION = 2`). The spec plans further versions as a chain of one function per version step (like `migrate_config_1_to_2`), each tested on a sample file; that chain does not exist yet, so the first such change also wires the version dispatch in `config_from_raw` (`src/zerknij/config.py`) and `migrate_files`.

## 4. Secrets

Secrets never go into `config.yaml`. `secrets.py` holds a `SecretsModel` subclass with `SecretStr` fields; the section's `SectionSpec` names it in `secrets_model=` and lists the fields required while the section is enabled in `required_secrets=` (a function of the section config, so a field can be required only when a subsection exists, as in `src/zerknij/modules/atlassian/config.py`). A module without secrets deletes `secrets.py`, drops `secrets_model` and `required_secrets`, uses `SecretsModel` as the second type parameter, and its `_build` needs no `ctx.secrets` check.

The user writes them in `~/.config/zerknij/secrets.yaml` under the module id:

```yaml
version: 2
<id>:
  api_token: "..."
```

`load_secrets` (`src/zerknij/secrets.py`) refuses a file readable or writable by anyone but its owner (it asks for `chmod 600`) and a file missing a required field, and the daemon does not start. `ctx.secrets` is still typed as optional (it is `None` for a `Daemon` built without secrets), so the template's `_build` turns `None` into `ModuleConfigError`, which stops the start with exit code 2 (not retried).

Masking: every `SecretStr` in the loaded secrets goes to the log masker through `SecretsModel.mask_values()` before the daemon starts. A secret obtained at runtime (an OAuth access token, a refreshed token) goes through `ctx.mask` when you get it and `ctx.unmask` when it is replaced (not reference counted; see `src/zerknij/modules/google/__init__.py`).

Never put a secret or response content into a message. `SourceFailure` messages end up in the `health` topic, which stays visible on a locked screen, and `ActionError` messages are shown on the client that called the action. Build them only from constants: the service name, the HTTP status, the exception class name. The helpers in `src/zerknij/core/http_errors.py` (`check_response`, `json_body`, `transport_failure`) do this for HTTP; log a parse error by its class name only. The template tests put `SEKRET` into responses and assert that it never reaches a message.

## 5. Topic

The data model is a pydantic model in the module's package (`<Id>Data` in `source.py`); it is part of the protocol (section 11). Declare it in the manifest's `topics` as a `TopicSpec`. Use the core helpers: `preview` (`src/zerknij/core/preview.py`) shortens free text to one line.

A source publishes it:

- `PollingSource` (`src/zerknij/core/supervisor.py`): `topic`, `poll()` returning the model or raising `SourceFailure(ErrorKind…, message)`, and `interval()` in seconds until the next poll. The Supervisor retries a failure with a delay that depends on `ErrorKind`. The template's source is one.
- `EventSource`: `run(ctx)` runs until cancelled and publishes through its `SourceContext` (`SourceContext.publish(data)`, `SourceContext.fail(kind, message)`, `SourceContext.emit(kind, data)`). Use it for push data (DBus signals, an extension hub); examples are `src/zerknij/modules/mic/source.py` and `src/zerknij/modules/media/source.py`.
- `ctx.max_items` is `api.max_items` from the config (default 20): trim long lists to it, and keep the full number in a separate field (the template's `count`).
- `new_item`: call `announce_new_items` (`src/zerknij/core/new_items.py`) at the very end of `poll()`, with no `await` between it and the `return`, with all items, not only the trimmed ones. The first call for a topic only seeds `ctx.seen`. The event `new_item` is declared by the core (`src/zerknij/core_topics.py`); do not declare it again.
- Volatile topic: `TopicSpec(..., volatile=True)` together with `volatile = True` on the source (the loader rejects a mismatch). It lives only in memory, without SQLite, so there is nothing `stale` after a restart; the core uses it for fast-changing data (`system`, `discord`).
- A source must be the only one for its topic, and every source topic must be declared in the manifest.

The lock policy (`TopicSpec.lock`) decides what leaves the daemon while the session is not `active` (lock, suspend, logout, or `unknown`):

- `"visible"`: the full data. Only for content harmless on a locked screen (today `clock`, `session`, `weather`, `health`).
- `"counter"`: `status: "redacted"` with `data: {count: N}`, where N comes from the `count` function on the topic data (`TopicSpec.count`, required for a counter and forbidden otherwise); with `privacy.show_counts: false`, or when the function raises or returns something that is not a count, `data` is `null`. The template's `example_count` reads its `count` field.
- `"hidden"` (the default): `status: "redacted"` with `data: null`. Use it whenever unsure.

`tests/core/test_privacy.py::test_pinned_policy_of_full_catalog` pins the policy of every topic: add the topic to `PINNED_VISIBLE`, `PINNED_COUNTS` (with the count of its data in `protocol/samples/snapshot_active.json`) or `PINNED_HIDDEN`. Update it deliberately, in the same commit as the `TopicSpec`.

The module's own events (other than `new_item`) are declared in the manifest's `events` as `EventSpec(kind, locked_fields)`, emitted with `ctx.events.emit(kind, data)`, and keep only the scalar fields in `EventSpec.locked_fields` while locked (none by default). Locked fields are pinned in `PINNED_EVENT_FIELDS` of the same test.

### Views and widgets

The display draws screens from the layout (`docs/setup.md`, "Layout"): a grid of widgets, each bound to topics. A module takes part in two ways, both optional.

**A view** lets the generic widgets `list`, `value` and `counter` show the module's topic without display code. `TopicSpec.views` maps a shape (`list`, `value` or `counter`) to a function from the topic's validated model to that shape's model (`ListView`, `ValueView`, `CounterView` in `src/zerknij/core/views.py`). The catalog derives a topic `view.<topic>.<shape>` from each entry; it is registered, listed in `hello` and in snapshots like any topic, also when no layout uses it. The core publishes it (`ViewPublisher`), so a module has no source for it:

- It is volatile (recomputed from the source, never saved) and mirrors the source's `status`, `updated_at` and error (`disabled` and `error` included); it is not listed in `health`.
- It has the source's lock policy: a `visible` source gives a `visible` view, a `hidden` one a `hidden` view, and a `counter` source a `counter` view, whose count the publisher takes from the source's `count` function and puts into the view's `count`, overwriting what the function set (a `counter`-shape function still sets `count`, which that shape requires; `list` and `value` views leave it empty).
- A function that raises, or returns another model, makes the view `error` with the constant message `Widok: <exception class>`, never topic content. The text limits are in `src/zerknij/core/views.py` (`TEXT_CHARS`, `HEADER_CHARS`, `BADGE_CHARS`, `MAX_ITEMS`): a longer text fails validation, so cut free text with `preview(text, TEXT_CHARS)` and the items with `MAX_ITEMS`.
- A list item's `action` is a `ViewAction(name, params)` that a tap runs through the action registry as any action (`params` at most 128 bytes as JSON); a name no module registered is dropped from the item (and logged once as `view_action_unknown`). An item's `icon` is a macro icon name (`protocol/macro_icons.json`).
- A topic of a module must not start with `view.`.

The weather module declares a `value` view, the current temperature rounded with the description (`src/zerknij/modules/weather/__init__.py`):

```python
from zerknij.core.modules import TopicSpec
from zerknij.core.preview import preview
from zerknij.core.views import TEXT_CHARS, ValueView


def weather_value(data: WeatherData) -> ValueView:
    return ValueView(
        label="Pogoda",
        value=f"{_round_temp(data.temp_c)}°",
        detail=preview(data.description, TEXT_CHARS),
    )


TopicSpec("weather", WeatherData, lock="visible", views={"value": weather_value})
```

The derived topic is `view.weather.value`; a layout shows it with `{type: value, options: {topic: weather}}`. The template declares a `list` view (`example_list` in `src/zerknij/modules/_template/__init__.py`) on its counter topic: each item carries a `ViewAction` for `example.open`, and while locked the view has only the topic's count. A module's `counter` view can also stand in the layout's top bar, `bar: [{counter: <topic>}]`.

**A widget** is a screen part with a type name the layout refers to, declared in `Module.widgets` as a `WidgetSpec`:

- `type`: unique across the core and every module (a type declared twice is an error in `full_catalog()`), e.g. `weather_now`.
- `topics`: a function from the widget's options to the topics it reads; `fixed_topics("weather")` for a widget that always reads the same ones. The widget is available when at least one of them is registered and not `disabled`; otherwise the layout marks it `module_off`.
- `min_size` and `max_size`: `(columns, rows)` on the 6×4 grid; the layout rejects a size outside the range (`core.error.layout_size`).
- `options`: a `Strict` model of the widget's options (the layout validates them with it), or `None` for a widget without options.
- `defaults`: `DefaultPlacement(screen, order, options)` puts the widget on a default screen (`start`, `comm`, `work`, `agents`, `system`, `music` or `macros`) at position `order` among that screen's widgets. Without it the widget appears only when the user's layout names it.
- `icon`: a macro icon name (`protocol/macro_icons.json`) the settings panel's layout editor shows on the widget's tile and in its palette; a keyword argument, `"dashboard"` when left out.
- The widget's name in the editor is a text key you add to both language catalogs of the module (`modules/<id>/i18n/pl.json` and `en.json`): `<id>.widget.<type>`, e.g. `weather.widget.weather_now`. A core widget's key is `panel.layout.widget.<type>` in the core catalogs. `tests/test_i18n_catalogs.py` (`test_every_widget_has_a_name`) pins the names of the built-in widgets in both languages.
- The editor's tiles are pictures of the widget as the display draws it (`src/zerknij/settings_ui/widgets/`: one JPEG per type, per value of its `Literal` options and per size from `min_size` to `max_size`, and their `index.json`). A new widget type, a changed size range or option, or a changed look on the display regenerates them: build the display for the host (`display/CLAUDE.md`), then `uv run python tools/widget_images.py` (`--build` names another host build directory) and commit the changed pictures; `tests/settings/test_widget_images.py` fails while a picture of the catalog is missing or left over. A widget with no picture (e.g. before they are regenerated) is a plain tile in the editor.

```python
from zerknij.core.modules import DefaultPlacement, WidgetSpec, fixed_topics

WidgetSpec(
    "weather_now",
    fixed_topics("weather"),
    (3, 2),
    (6, 4),
    defaults=(DefaultPlacement("start", 2),),
    icon="cloud",
)
```

The widgets of the built-in modules and the core's own (`chats`, `agent_usage`, `agent_sessions`, `list`, `value`, `counter`; `src/zerknij/layout/core_widgets.py`) are listed in `docs/setup.md`. A widget that spans several modules' topics belongs in the core. The daemon only declares the type, its sizes and topics; what the display draws for a type is display code, except for the generic widgets, which draw any view.

## 6. Actions

Register actions in `build` with `ctx.registry.register(name, ParamsModel, handler)` (`src/zerknij/core/actions.py`; default timeout 30 s, `timeout_s=` to change it):

- Name them `<id>.<verb>` (`example.open`, `media.play_pause`).
- The parameters are a pydantic model with `extra="forbid"`; the registry validates them and answers `invalid_params`. The template's `OpenParams` requires a non-empty `id`.
- The handler is `async`, takes the parameters model and returns a JSON-able `dict`.
- Fail with `ActionError(code, message)`. Codes in use: `not_found`, `failed`, `unavailable`, `busy`, `timeout`. The message is shown on the display, so it is Polish and built from constants: never the client's parameters, never topic or response content. Name the action at the start (`example.open: …`).
- Take URLs and other targets from the module's own data (the template looks the item up in the topic by `id`), not from the client.
- Use other modules only through services: `ctx.service(KEY)` for a key in `requires`, `ctx.optional_service(KEY)` (may be `None`) for one in `optional_requires`. The template gets the `UrlOpener` with `ctx.service(URL_OPENER)` and passes it to the action at registration.

The registry rejects every action with `locked` while the session is not `active`; an action does not check that itself.

## 7. Services between modules

A service is an interface one module provides and others use. Its `Protocol` and its `ServiceKey` live in `src/zerknij/contracts/` (e.g. `URL_OPENER` and `UrlOpener` in `src/zerknij/contracts/browser.py`); `contracts` imports only `zerknij.core`, the standard library and pydantic. Add one only when a second module needs it; until then keep the code inside the module.

- `provides=(KEY,)` in the manifest, and the object in `ModuleParts.services` (`{KEY: obj}`); the loader checks they match.
- `requires=(KEY,)`: the module runs only when an enabled module provides it; otherwise it is disabled with `Wymaga <name> z modułu <provider>, który jest wyłączony`, or with `Wymaga <name>, którego nie dostarcza żaden moduł` when no module provides it (`src/zerknij/core/loader.py`).
- `optional_requires=(KEY,)`: the module runs anyway and gets `None` from `ctx.optional_service` when the provider is off (see `macros`).

Modules are built in dependency order (providers first); a cycle is an error caught by `tests/test_module_contract.py`. The template requires `URL_OPENER`, so it runs only with the `browser` module enabled.

## 8. Platform capabilities

OS-specific features come from the platform layer as capabilities (`Capability` in `src/zerknij/platform/base.py`): `SessionLock`, `MediaControl`, `Microphone`, `AppLauncher`, `Terminal`, `ServiceInstaller`, `SystemStats`, `SerialPorts`, `NotificationMonitor`. A module reads them from `ctx.platform` (fields `launcher`, `media`, `microphone`, `terminal`, `stats`, `notifications`, …).

- `requires_platform=frozenset({Capability.AppLauncher})`: without it the module is disabled (`Wymaga AppLauncher, niedostępne na tej platformie`), so in `build` the field is set (the built-in modules `assert` it, e.g. `src/zerknij/modules/browser/__init__.py`).
- `optional_platform=frozenset({…})`: the module runs anyway and checks the field for `None` (see `macros`, whose launch and terminal steps need `AppLauncher` and `Terminal`).

Never import `zerknij.platform.linux`: `tests/test_platform_boundary.py` fails on it and on OS-specific calls outside `src/zerknij/platform/`. Tests pass capabilities in with `fake_platform` (section 12).

## 9. Doctor checks and CLI commands

Doctor checks are `async` functions without arguments returning a list of `Check` (`src/zerknij/core/checks.py`), returned in `ModuleParts.checks`; bind their arguments with `functools.partial`, as the template does with `check_example`. `zerknij doctor` builds every enabled module as the daemon does, on an in-memory database and core objects that never start, then runs the checks; so `build` must not start tasks, open connections or call the service. A module that does not run gets one line with its reason instead. `ModuleParts.optional_checks` maps a doctor option to a check run only with it (today only `--discover-repos`, Atlassian).

A `Check` carries catalog keys, not finished text, so the settings panel and `zerknij doctor` can render it in any language. `Check("example.check_name", True, "example.check.items", {"count": len(items)})` is the line of the template; `check_example` in `src/zerknij/modules/_template/checks.py` shows it with a failing branch.

- `name` and `code` are literal keys (`tests/test_check_codes.py` fails on a variable or a key missing in `pl` or `en`); a name with a variable part gets `name_params` (`media ({player})` in `src/zerknij/modules/media/checks.py`). The module's keys are `<id>.check_name` for the name (several names: `<id>.check_name.<x>`) and `<id>.check.<what>` for the details (`weather.check.forecast`, `mic.check.default_source`) in `src/zerknij/modules/<id>/i18n/{pl,en}.json`; keys that are not specific to the module (`check.no_capability`, `check.no_session_bus`, `check.message`) are in the core catalogs and used by their code.
- Parameters are `str`, `int`, a nested `Message` or a list of them. Format numbers, paths and times into a `str` yourself, as an f-string would, and put words such as yes and no in the catalog and pass them as a nested `Message` (the mic check passes `Message("mic.check.yes")`), never as a literal in the parameters.
- Text that comes from a runtime failure (`SourceFailure.message`, a platform error) is not translated: pass it as `{"message": exc.message}` of `check.message`.
- `hint_code` and `hint_params` give a hint that `zerknij doctor` prints after the detail with one space (`check.service_logs_hint` after `check.service_state`). A fix text that must be joined differently stays in the detail text, so the output keeps its exact form.
- Write the Polish and the English text together: the English one is natural English, not a word-for-word copy.

A CLI command is a `CommandSpec` in the manifest's `commands`:

- `name`, `help` (Polish), `configure(parser)` adding its arguments, and `run(args, ctx) -> int` returning the exit code;
- `ctx` is a `CommandContext`: `load_config()` returns the loaded config, read with `.section(<ID>_SECTION)`; `client_url()` is the daemon's address;
- `parent="auth"` puts it under a group (`zerknij auth <name>`); the groups are listed in `_GROUP_HELP` in `src/zerknij/cli.py`, today only `auth`. Without `parent` it is a top-level command.

Examples: `AUTH_GOOGLE_COMMAND` in `src/zerknij/modules/google/login.py` (`zerknij auth google`) and `CLAUDE_HOOKS_COMMAND` in `src/zerknij/modules/claude/hooks.py` (`zerknij claude-hooks`).

## 10. Setup wizard

A module whose setup needs more than its form (a token to obtain, a connection to test, a list to choose from, a sign-in) declares a wizard in `Module.setup`: a `SetupSpec` from `src/zerknij/core/setup.py`. The settings panel walks the user through its steps and renders each one itself; the module writes no JS, only async handlers, by convention in `modules/<id>/setup.py`. Examples: `modules/discord/setup.py` (a check and a save), `modules/browser/setup.py` (values to copy, the token, a wait for its hub), `modules/mail/setup.py` (a packed add-on, the token, a save that starts the module, a wait for its hub, a choice by handler and a form). Without a wizard, leave `setup` as `None`: the panel shows the form only (`system`, `mic`, `media`; `macros` has its own editor).

```python
from zerknij.core.setup import CheckStep, ChooseStep, FormStep, SaveStep, SetupSpec

setup=SetupSpec(
    steps=(
        FormStep("account", fields=("site",), secret_fields=("api_token",)),
        CheckStep("connection", check_connection),
        ChooseStep("projects", project_options, multiple=True, field="projects"),
        SaveStep("save"),
    )
)
```

Steps (each `key` matches `[a-z][a-z0-9_]*` and is unique in the wizard):

- `InfoStep(key, links=(Link(label_key, url),), values=handler)`: text and links; `values` returns `CopyValue`s shown with a "Kopiuj" button (a path, a command).
- `FormStep(key, fields=…, secret_fields=…, inputs=(Input(key, kind),), links=…, submit=handler)`: fields of the section and of its secrets model as dotted paths, rendered as in the module's form; `Input` is a value that is not config (`text`, `textarea` with `upload=True` for a file, `select` with `options`; `keep=True` on a text or a select sends its value with every later step's request in `SetupContext.inputs` too, across a restart and an OAuth trip, e.g. which account the run sets up in `modules/google/setup.py`); `submit` checks them when the user moves on. `links` are buttons opening a page in a new tab: `Link(label_key, url, field="jira.api_token")` stands next to that field (where to create a token, `modules/atlassian/setup.py`), a `Link` without `field` above the form.
- `CheckStep(key, handler)` and `ActionStep(key, handler, button=None)`: a button that tests something or does something; the step passes when the outcome is ok. `button` names a shared catalog key for an action's button (e.g. the core's `wizard.show_token`).
- Shared steps of the extension wizards are in `src/zerknij/api/setup_steps.py`: `ActionStep("token", show_api_token, button=TOKEN_BUTTON)` shows the daemon's `ws://` address and the API token for an extension's options (the token a `CopyValue(secret=True)`, the one place it reaches the panel), `missing_extension_dir(path)` answers an info step's `values` handler whose directory is not there (a handler may return a `StepOutcome` instead of the values), and `extension_line(hub)` and `not_running_line(ctx, restart_hint=…)` give a wait for an extension `doctor`'s lines (`modules/browser/setup.py`, `modules/mail/setup.py`).
- `ChooseStep(key, options, field=…, multiple=…, search=…, apply=…, min_query=1)`: `options` returns `Option(label, value, selected)` (with `search`, for `ctx.inputs["query"]`; the panel searches only from `min_query` characters), or `Choices(options, lines)` to add lines (e.g. why a step is skipped); the choice goes into `field`, or to `apply` (`ctx.inputs["chosen"]`), never both. An empty list without lines shows the line "nic nie znaleziono" (with `search`, only after a query of `min_query` characters).
- `OAuthStep(key, start, finish)`: `start(ctx, redirect_uri, state)` returns an `OAuthBegin(url, pending)` with the provider's authorization URL (carrying `state` and `redirect_uri`); the daemon receives the redirect at `/settings/oauth/callback` and calls `finish(ctx, pending, query)` with the redirect's query. The daemon checks `state` and binds the result to the panel session that started it.
- `SaveStep(key)`: saves the draft and restarts the daemon; the wizard resumes at the next step. Put one at the end, and one in the middle when later steps need the module running (a hub to connect to, `ModuleParts.setup_state`). Secrets typed in the wizard live only in the page: a reload, a restart or the trip to an OAuth provider drops them, so save them before such a step when later steps need them; what is drafted after the last `save` is dropped when the wizard ends.
- `WaitStep(key, handler, interval_s=2.0)`: the panel polls `handler` until its `WaitOutcome` is done (an extension connected, a first hook event after `ctx.inputs["started_at"]`).

A handler gets a `SetupContext` (`ctx`): `SetupContext.draft` (the section as drafted), `SetupContext.draft_secrets` (secrets typed in this run, raw), `SetupContext.inputs`, `SetupContext.secrets` (the saved secrets model or `None`), `SetupContext.config` (the saved section model or `None`; e.g. to use saved credentials only for the saved host), `SetupContext.state` (the running module's `ModuleParts.setup_state`, or `None`), `SetupContext.disabled` (why the module does not run, the loader's reason as a `Message`, or `None`; a wait after a mid-wizard `save` shows it, as the mail wizard does), `SetupContext.http` (a factory of HTTP clients: close each one), `SetupContext.platform`, `SetupContext.services` (every running module's services), `SetupContext.store`, `SetupContext.clock`, `SetupContext.client_url` and `SetupContext.language`. It returns a `StepOutcome(ok, lines, draft, values)`: `lines` are `Check`s (section 9), `draft` maps dotted paths to new values (`None` deletes). Handlers follow the rules of the module's client code: error texts from constants, never a response body or a secret in a line, a log or an exception. The engine adds its own guard: a handler that raises or runs longer than 30 s (a poll 10 s) gives one line `check.setup_failed` with the exception's class name, except a `SourceFailure`, whose constant-only message (the one `health` would show) becomes the line through `check.message`: an `options` handler has no lines of its own, so it lets its client's `SourceFailure` propagate (`modules/weather/setup.py`). A typed secret quoted in an answer is masked. A secret the user asks to see (a token to paste elsewhere) is a `CopyValue(…, secret=True)` returned from an action.

Texts go into the module's catalogs (section 13): `<id>.setup.<step>.title` for every step and optionally `.body`; an input's label `<id>.setup.<step>.<input>` and a select option's `<id>.setup.<step>.<input>.<option>`; a link's `label_key`; an action's button `<id>.setup.<step>.button` (default "Sprawdź"). `tests/test_i18n_catalogs.py::test_every_wizard_step_has_texts` checks the required ones. Test the handlers with `respx` and fakes, building a `SetupContext` by hand, and assert the manifest's `setup` in `test_manifest.py`; the engine itself is tested over a sample wizard (`tests/helpers/sample_modules.py`, `tests/settings/test_wizard_api.py`). A wizard does not replace `docs/setup.md`: keep the manual way described there.

## 11. Protocol and display

The topic model is part of the daemon ↔ display contract in `protocol/`. After adding a topic or changing its fields:

```sh
uv run zerknij schema > protocol/schema.json
```

`tests/test_schema.py::test_schema_file_is_current` fails until the file is regenerated, and `tests/test_module_contract.py::test_every_schema_topic_is_declared_once_by_a_module_or_the_core` checks that every schema topic has one declaration.

The samples in `protocol/samples/` are written by hand (`json.dumps(indent=2, ensure_ascii=False)` layout, no real user data, no timestamp after the samples' clock, 2026-10-06 09:41 +02:00):

- `protocol/samples/topic_<id>_ok.json`: the topic with `status: "ok"`, the same state as in the snapshot.
- `protocol/samples/hello.json`: the topic in `topics`, at its position in the daemon's order.
- The `health` topic's `data.sources`: an entry for the new topic in `protocol/samples/snapshot_active.json`, `protocol/samples/snapshot_locked.json` and `protocol/samples/topic_health_ok.json` (the order of `sources` is free; append it).
- `protocol/samples/snapshot_active.json`: the same state; `protocol/samples/snapshot_locked.json`: what `PrivacyGate` makes of it while locked (section 5).
- For a module with `views`: no `health` entry (a view is not a source), but the derived topics are in `hello.json` and `protocol/samples/snapshot_active.json`, and `protocol/samples/snapshot_locked.json` has what the gate makes of them; a sample per shape (`topic_view.weather.value_ok.json`, `topic_view_list_ok.json`) as for a topic. The `layout` topic's data lists the topics each widget reads: a new widget type with `defaults` changes `protocol/samples/topic_layout_ok.json`, the default layout of every module on.
- For an event of the module: an `event_*.json` sample (and its locked form when it has locked fields) and its entry in `EVENT_KEYS`.

`tests/test_protocol_samples.py` checks the samples against the models and the privacy projection; update the file count in `tests/test_protocol_samples.py::test_samples_exist` and the topic count in `tests/test_protocol_samples.py::test_hello_lists_all_topics_in_daemon_order`.

The display skips topics it does not know (`test_unknown_topic_in_snapshot_skipped` in `display/tests/test_proto.c`), so a module works without display changes. To show the topic (conventions in `display/CLAUDE.md`; the `discord` topic is a recent complete example):

1. Topic id: add `DS_T_<ID>` before `DS_T__COUNT` in the `ds_topic_t` enum (`display/src/model/ds_topics.h`), its name at the same index in `k_topic_names` and its data kind in `k_topic_kinds` (`display/src/model/ds_topics.c`). A topic with a struct of its own gets a `DS_TK_<ID>` in `ds_topic_kind_t` before the view kinds; topics with the same struct and parser share a kind (`claude_sessions` and `codex_sessions` are both `DS_TK_AGENT_SESSIONS`). `DS_T__COUNT` sizes `health.sources[]`; `display/tests/test_app.c` and `display/tests/test_model.c` assert its value (also as the last topic plus one); update both.
2. Data: a `ds_<id>_t` struct in `display/src/model/ds_topics.h` with fixed arrays bounded by `DS_MAX_ITEMS`, its size in `k_kind_size` and an accessor `ds_model_<id>` (a `DS_ACCESSOR` line in `display/src/model/ds_model.c`, declared in `display/src/model/ds_model.h`). The model keeps every topic in a slot (`ds_slot_t`: the topic's name, kind, meta and data in one block from the allocator hook `ds_model_set_alloc`); `ds_model_init` gives each known topic a slot, and a change mask has a bit per slot index (`ds_model_mask`, `DS_SLOT_BIT`). On lock or disconnect `ds_model_clear_content` zeroes every slot except clock, session and weather, so the new topic needs no entry for that.
3. Parser: a `parse_<id>` function and its `case` in `parse_topic_data` (`display/src/model/ds_proto.c`); it returns the item count, or -1 for a topic without one. The locked form (`status: "redacted"` with `{count}`) needs nothing per topic: `apply_topic` stores it in `redacted_count`.
4. Tests: parse the new samples in `display/tests/test_proto.c` (the topic, its locked form, wrong field types) and the model in `display/tests/test_model.c` (reset and clear); add the sample to the list in `display/tests/test_proto_fuzz.c`.
5. Widget: the display draws the screens of the daemon's `layout` topic, so a topic is shown by a widget type: `display/src/ui/w_<type>.{h,c}` with its `ds_widget_type_t` (name and minimum size as in the module's `WidgetSpec`; `display/tests/test_widget_runtime.c` compares every registered type with `protocol/widget_sizes.json`), one line in `ds_widget_register_all` (`display/src/ui/ds_widgets_all.c`), its source in `display/cmake/ds_sources.cmake` and tests with snapshots in `display/tests/test_w_<group>.c`; Discord is drawn by the `chats` widget in `display/src/ui/w_chats.c`. Views need nothing on the display: the generic `list`, `value` and `counter` widgets draw them.
6. Snapshots: `DS_UPDATE_SNAPSHOTS=1 ctest --test-dir build-host` rewrites the baselines in `display/tests/snapshots/`; look at every changed PNG before committing.

## 12. Tests

Each template test file shows one part; keep them and change them with the code:

- `tests/modules/_template/test_manifest.py`: the manifest field by field (section, default-enabled, topics with the lock policy, events, platform, services, commands) and the counter function.
- `tests/modules/_template/test_config.py`: section defaults and validation, and that the secrets are masked and required.
- `tests/modules/_template/test_client.py`: the request (bearer token) with `respx`, and that HTTP errors, timeouts, connection errors and non-JSON bodies give constant messages without the response text.
- `tests/modules/_template/test_source.py`: the published data, `max_items`, the first poll seeding `seen` and a later new item announced as `new_item`, and an unexpected response shape.
- `tests/modules/_template/test_actions.py`: the action with `RecordingOpener` (`tests/helpers/opener.py`), an unknown `id` and a launch error.
- `tests/modules/_template/test_checks.py`: the doctor line when it works and when it fails.
- `tests/modules/_template/test_app.py`: the module inside a real daemon: the topic over the WebSocket API, the counter while locked, the action over HTTP, the topic disabled without the section, and the daemon refusing to start without secrets.

Helpers:

- `make_daemon` (`tests/test_app.py`) builds a daemon on a bus address (the `private_bus` fixture, or `NO_BUS` from the same file when the test never touches the bus) with `modules=` (default `BUILTIN_MODULES`), `secrets=`, `platform=` and a module's section passed by its id (`<id>=<Id>Config(...)`). `private_bus` comes from `tests/helpers/fake_dbus.py` (a private `dbus-daemon`, never the real session bus), `export_desktop` from the same file fakes the session for lock tests, `wait_until` (`tests/helpers/wait.py`) waits for a condition.
- `fake_platform` (`tests/helpers/platform.py`) builds a `Platform` with only the capabilities a test passes.
- `FakeClock` (`tests/helpers/clock.py`) for time, `make_config` (`tests/helpers/config.py`) for a config.
- `respx` mocks HTTP: the `respx_mock` fixture. Tests never reach the network.

The autouse fixtures in `tests/conftest.py` guard the machine: `HOME`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` in a temporary directory, fakes of `systemd-run`, `systemctl`, `gnome-terminal`, `pactl`, `pgrep` and `codex` that fail with exit code 97, the session bus on a socket that does not exist, and an aborted test on opening a real `ttyACM*`/`ttyUSB*`. A test that needs one of those programs or buses provides a fake; never call real programs, buses or ports.

Run the module's tests, then the full check (`uv run ruff format src tests` fixes what the format check reports):

```sh
uv run pytest tests/modules/<id> -q
uv run pytest -q
uv run mypy src
uv run ruff check src tests
uv run ruff format --check src tests
```

The display's C tests parse the samples too (`display/tests/test_proto.c`, `display/tests/test_model.c`, `display/tests/test_proto_fuzz.c`), so after changing `protocol/samples/` run them as well (keep `-j8` or lower on a shared machine):

```sh
# in display/
cmake -B build-host -G Ninja -DDS_PLATFORM=host
cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
```

## 13. Texts and translations

The settings panel shows texts in Polish and English (`ui.language`, default `pl`). They live in flat JSON catalogs, one per language: the core's in `src/zerknij/i18n/` and the module's in `src/zerknij/modules/<id>/i18n/` (`pl.json`, `en.json`; `Module.package`, the import name your manifest passes as `package=__name__`, tells the loader where they are). The CLI output is not translated.

- A catalog is a flat `{key: text}` object, canonical: sorted keys, 2-space indent, no ASCII escapes, a trailing newline. Both languages have the same keys.
- Every key of a module starts with `<id>.` and the catalog has `<id>.name`, the module's name (in Polish equal to `Module.name`). A key outside the prefix, or a duplicate, fails the load with `TextsError`; the core's keys start with `panel.`, `wizard.`, `error.`, `core.`, `check.`, `check_name.`, `disabled.` or `display_usb.`.
- Code refers to a text by a `Message(code, params)` from `zerknij.core.i18n` (`to_json()` sends it to the panel); `load_texts(language)` from `zerknij.i18n` gives the `Texts` that renders it with `render(message)`. A missing key renders as the key and logs `i18n_missing_key` once; a missing parameter is a `TextsError`.
- Placeholders: `{name}`; a list parameter is joined with `, ` or with the separator after a bar, `{name|; }`; `{{` and `}}` are literal braces; a `Message` parameter is rendered recursively in the same language. Floats, dates and octal modes are formatted by the caller into a `str`. The same grammar is rendered by the panel's JS; `tests/fixtures/i18n_vectors.json` holds the cases both sides pass.

`tests/test_i18n_catalogs.py` checks every built-in module and the template.

## 14. Checklist

```
[ ] 1. One service or one desktop capability; no imports from other modules or zerknij.config
[ ] 2. Copied src/zerknij/modules/_template and tests/modules/_template to <id>, renamed example/Example/EXAMPLE
[ ] 2. Removed the parts the integration does not need (action, HTTP client, doctor check, secrets)
[ ] 2. Fixed by hand: every docstring, item wording, name, SERVICE, default url (with URL in the tests), Polish texts, test_manifest.py, test_app.py
[ ] 2. MODULE in BUILTIN_MODULES at its position, the id at the same position in FINAL_ORDER
[ ] 3. Section model (Strict, defaults, validation), default_enabled decided
[ ] 3. Validators raise custom_error with a code <id>.error.<name>, texts in both catalogs, a row in CONFIG_CASES
[ ] 3. Commented section in config.example.yaml; docs/setup.md if the user has to set something up
[ ] 3. Migration only if an existing key changed
[ ] 4. Secrets model, required_secrets, ctx.mask/ctx.unmask for runtime secrets
[ ] 4. Error messages from constants only, tested with a marker in the response
[ ] 5. Topic model, source (PollingSource or EventSource), max_items, new_item, volatile decided
[ ] 5. Lock policy decided; tests/core/test_privacy.py pinned sets updated in the same commit
[ ] 5. Views (TopicSpec.views) and widgets (Module.widgets) only if the generic or a dedicated widget should show the topic
[ ] 5. A new or changed widget: pictures regenerated (tools/widget_images.py) after the display draws it
[ ] 6. Actions named <id>.<verb>, parameter model, constant ActionError texts, services via ctx.service
[ ] 7. Services in contracts/ only when a second module needs them; provides/requires/optional_requires
[ ] 8. requires_platform or optional_platform; no zerknij.platform.linux import
[ ] 9. Doctor checks without side effects in build; CommandSpec (parent="auth" or none)
[ ] 10. setup: a SetupSpec with handlers in setup.py and texts for every step, or None (form only)
[ ] 11. protocol/schema.json regenerated; samples added (health sources too); sample and topic counts updated
[ ] 11. Display side, if shown: topic id, data struct, parser, C tests, screen or tile, snapshots
[ ] 12. Module tests adapted; full check green (pytest, mypy, ruff check, ruff format --check)
[ ] 12. Display tests green (cmake, ctest in display/) after changing protocol/samples
[ ] 13. package=__name__ in the manifest; i18n/pl.json and en.json with <id>.name (and the keys of any new text), canonical, same keys
```
