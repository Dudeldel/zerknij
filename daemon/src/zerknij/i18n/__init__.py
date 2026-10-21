"""Text catalogs of the core (`pl.json`, `en.json` here) and of the modules (`<module>/i18n/`).

A catalog is a flat JSON object `{key: text}`: sorted keys, 2-space indent, no ASCII escapes, a
trailing newline. Rendering and the placeholder grammar are in `zerknij.core.i18n`.
"""

import json
from collections.abc import Mapping, Sequence
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Any

from zerknij.core.i18n import Language, Texts, TextsError, merge_catalogs
from zerknij.core.modules import Module
from zerknij.modules import BUILTIN_MODULES

__all__ = ["core_catalog", "load_texts", "module_catalog"]

_cache: dict[tuple[Language, tuple[tuple[str, str], ...]], Texts] = {}


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _read(path: Traversable, label: str) -> dict[str, str]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    except (OSError, ValueError) as exc:
        raise TextsError(f"{label}: cannot read the catalog ({exc})") from exc
    if not isinstance(raw, dict) or not all(isinstance(text, str) for text in raw.values()):
        raise TextsError(f"{label}: the catalog is not a flat object of texts")
    return raw


def core_catalog(language: Language) -> dict[str, str]:
    return _read(files(__name__) / f"{language}.json", f"core {language}")


def module_catalog(module: Module[Any, Any], language: Language) -> dict[str, str]:
    path = files(module.package) / "i18n" / f"{language}.json"
    return _read(path, f"module {module.id} ({module.package}) {language}")


def load_texts(language: Language, modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES) -> Texts:
    """The merged catalog of the core and `modules` (cached per language and modules)."""
    cache_key = (language, tuple((module.id, module.package) for module in modules))
    texts = _cache.get(cache_key)
    if texts is None:
        ids = [module.id for module in modules]
        if len(set(ids)) != len(ids):
            raise TextsError(
                f"duplicate module ids: {sorted({i for i in ids if ids.count(i) > 1})}"
            )
        catalogs: Mapping[str, Mapping[str, str]] = {
            module.id: module_catalog(module, language) for module in modules
        }
        texts = merge_catalogs(language, core_catalog(language), catalogs)
        _cache[cache_key] = texts
    return texts
