"""Provider registry: which booking site a config talks to (``provider = "megabox"``).

Entries are ``"module:Class"`` strings so the config validator can check names without
importing a provider's (possibly heavy) dependencies. See docs/EXTENDING.md.
"""
from __future__ import annotations

import importlib

DEFAULT_PROVIDER = "megabox"

REGISTRY: dict[str, str] = {
    "megabox": "megabooker.providers.megabox:MegaboxProvider",
}


def available() -> list[str]:
    return sorted(REGISTRY)


def register(name: str, target: str) -> None:
    """Register a provider as ``"package.module:ClassName"`` (no import happens here)."""
    if not name or not name.replace("_", "").replace("-", "").isalnum() or name != name.lower():
        raise ValueError(f"provider name must be lowercase letters/digits/-/_, got {name!r}")
    if ":" not in target:
        raise ValueError(f"provider target must look like 'package.module:Class', got {target!r}")
    REGISTRY[name] = target


def provider_class(name: str = DEFAULT_PROVIDER):
    if name not in REGISTRY:
        raise KeyError(f"unknown provider {name!r} (available: {', '.join(available())})")
    mod, _, cls = REGISTRY[name].partition(":")
    return getattr(importlib.import_module(mod), cls)


def get(name: str | None = None):
    """-> a provider instance (default: megabox)."""
    return provider_class(name or DEFAULT_PROVIDER)()


def for_config(cfg: dict):
    return get((cfg or {}).get("provider") or DEFAULT_PROVIDER)
