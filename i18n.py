"""Minimal i18n support for SeaCorr."""
from __future__ import annotations
import json, os
from typing import Callable

_RESOURCES: dict[str, dict[str, str]] = {}
_ACTIVE = "en_US"
_LISTENERS: list[Callable[[str], None]] = []


def _res_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n")


def load_resources() -> None:
    global _RESOURCES
    rdir = _res_dir()
    for code in ("zh_CN", "en_US"):
        path = os.path.join(rdir, f"{code}.json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                _RESOURCES[code] = json.load(f)


def set_language(code: str) -> None:
    global _ACTIVE
    if code not in ("zh_CN", "en_US"):
        code = "en_US"
    _ACTIVE = code
    for cb in list(_LISTENERS):
        try:
            cb(code)
        except Exception:
            pass


def language() -> str:
    return _ACTIVE


def tr(key: str, **kwargs) -> str:
    table = _RESOURCES.get(_ACTIVE) or _RESOURCES.get("en_US") or {}
    text = table.get(key, key)
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, ValueError):
            pass
    return text


def on_language_changed(callback: Callable[[str], None]) -> None:
    if callback not in _LISTENERS:
        _LISTENERS.append(callback)


def remove_listener(callback: Callable[[str], None]) -> None:
    if callback in _LISTENERS:
        _LISTENERS.remove(callback)