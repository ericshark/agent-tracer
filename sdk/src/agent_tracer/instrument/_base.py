"""Shared helpers for idempotent, reversible auto-instrumentation."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_WRAPPED_ATTR = "_agent_tracer_wrapped"
_HANDLE_ATTR = "_agent_tracer_handle"


class InstrumentationHandle:
    """Returned by `instrument_*` helpers; call `.uninstrument()` to restore originals."""

    def __init__(self, patches: list[tuple[Any, str, Any, bool]] | None = None) -> None:
        # Each entry is (target, attr_name, original_value, existed_in_dict)
        self._patches: list[tuple[Any, str, Any, bool]] = list(patches or [])
        self._active = True

    def add_patch(
        self, target: Any, attr: str, wrapper: Callable[..., Any]
    ) -> bool:
        """Patch `target.attr` with `wrapper` idempotently.

        Returns True if a new patch was applied, False if already wrapped.
        """
        current = getattr(target, attr, None)
        if current is None or getattr(current, _WRAPPED_ATTR, False):
            return False
        # Preserve whether the attribute lived directly on target.__dict__
        target_dict = getattr(target, "__dict__", {})
        existed = attr in target_dict
        original = target_dict[attr] if existed else current
        setattr(wrapper, _WRAPPED_ATTR, True)
        setattr(wrapper, _HANDLE_ATTR, self)
        setattr(target, attr, wrapper)
        self._patches.append((target, attr, original, existed))
        return True

    def uninstrument(self) -> None:
        if not self._active:
            return
        self._active = False
        for target, attr, original, existed in reversed(self._patches):
            try:
                if existed:
                    setattr(target, attr, original)
                else:
                    if attr in getattr(target, "__dict__", {}):
                        delattr(target, attr)
                    else:
                        setattr(target, attr, original)
            except Exception:
                pass
        self._patches.clear()

    def __enter__(self) -> InstrumentationHandle:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.uninstrument()


def existing_handle(target: Any, attr: str) -> InstrumentationHandle | None:
    current = getattr(target, attr, None)
    if current is not None and getattr(current, _WRAPPED_ATTR, False):
        return getattr(current, _HANDLE_ATTR, None)
    return None


def obj_get(obj: Any, key: str, default: Any = None) -> Any:
    """Read an attribute or dict key cleanly from SDK objects or plain dicts."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)
