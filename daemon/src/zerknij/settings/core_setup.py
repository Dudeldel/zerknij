"""Wizards of the core keys (plan, note 21): a core key has no module, so no `Module.setup`.

`CORE_SETUPS` maps a core key of `config.yaml` (e.g. `display_usb`) to its wizard; the wizard
engine serves them next to the modules' wizards, and their texts are in the core catalogs
(`<key>.setup.<step>.title`). Empty until the board wizard (S21).
"""

from zerknij.core.setup import SetupSpec

__all__ = ["CORE_SETUPS"]

CORE_SETUPS: dict[str, SetupSpec] = {}
