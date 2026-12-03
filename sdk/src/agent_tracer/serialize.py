from __future__ import annotations

import json
import math
from typing import Any

MAX_VALUE_BYTES = 64 * 1024
# Worst-case JSON expansion for a Python str is 6 bytes per char (\uXXXX) + 2 quotes.
_SAFE_STR_LEN = (MAX_VALUE_BYTES - 2) // 6


class _NeedsFallback(Exception):
    pass


def _copy_if_plain_json(value: Any, budget: list[int], seen: set[int]) -> Any:
    """Fast-path plain JSON validation, shallow-detached copy, and size estimate.

    Raises ``_NeedsFallback`` if ``value`` contains non-JSON types, cycles, or
    may exceed ``MAX_VALUE_BYTES`` once JSON-encoded.
    """
    t = type(value)
    if value is None or t is bool:
        budget[0] -= 5
        if budget[0] < 0:
            raise _NeedsFallback
        return value
    if t is int:
        budget[0] -= 22  # 64-bit signed int upper bound
        if budget[0] < 0:
            raise _NeedsFallback
        return value
    if t is float:
        if not math.isfinite(value):
            raise _NeedsFallback
        budget[0] -= 26
        if budget[0] < 0:
            raise _NeedsFallback
        return value
    if t is str:
        # Worst-case JSON expansion is 6 bytes per char (\uXXXX) + 2 quotes.
        if len(value) > _SAFE_STR_LEN:
            raise _NeedsFallback
        budget[0] -= len(value) * 6 + 2
        if budget[0] < 0:
            raise _NeedsFallback
        return value
    if t is list:
        obj_id = id(value)
        if obj_id in seen:
            raise _NeedsFallback
        budget[0] -= 2 + len(value)
        if budget[0] < 0:
            raise _NeedsFallback
        seen.add(obj_id)
        try:
            return [_copy_if_plain_json(item, budget, seen) for item in value]
        finally:
            seen.remove(obj_id)
    if t is dict:
        obj_id = id(value)
        if obj_id in seen:
            raise _NeedsFallback
        budget[0] -= 2 + len(value) * 2
        if budget[0] < 0:
            raise _NeedsFallback
        seen.add(obj_id)
        try:
            out: dict[str, Any] = {}
            for k, v in value.items():
                if type(k) is not str:
                    raise _NeedsFallback
                est_k = len(k) + 2 if k.isascii() else len(k) * 6 + 2
                budget[0] -= est_k
                if budget[0] < 0:
                    raise _NeedsFallback
                out[k] = _copy_if_plain_json(v, budget, seen)
            return out
        finally:
            seen.remove(obj_id)
    raise _NeedsFallback


def safe_json(value: Any) -> Any:
    """Return a JSON-serializable version of `value`, truncated if oversized.

    Avoids ``json.loads(json.dumps(...))`` round-trips when ``value`` already
    consists of plain JSON primitives/containers under ``MAX_VALUE_BYTES``.
    """
    if value is None:
        return None
    t = type(value)
    if t is bool or t is int:
        return value
    if t is float and math.isfinite(value):
        return value
    if t is str and len(value) <= _SAFE_STR_LEN:
        return value

    if t is dict or t is list:
        try:
            return _copy_if_plain_json(value, [MAX_VALUE_BYTES], set())
        except _NeedsFallback:
            pass

    try:
        encoded = json.dumps(value, default=str)
    except (TypeError, ValueError):
        return {"_repr": repr(value)[:2000]}
    if len(encoded) > MAX_VALUE_BYTES:
        return {"_truncated": True, "preview": encoded[:MAX_VALUE_BYTES]}
    return json.loads(encoded)
