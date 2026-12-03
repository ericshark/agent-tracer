"""One-line Anthropic SDK auto-instrumentor (lazy import; zero hard dependency).

Wraps ``messages.create`` and ``messages.stream`` for both sync and async
clients, capturing system prompt, messages, text + ``tool_use`` blocks, TTFT,
``cache_read_input_tokens``, and ``cache_creation_input_tokens``.
"""

from __future__ import annotations

import functools
import inspect
import json
import sys
from typing import Any

from ._base import InstrumentationHandle, existing_handle, obj_get


def _apply_anthropic_usage(span: Any, usage: Any) -> None:
    if usage is None:
        return
    span.set_usage(
        input_tokens=obj_get(usage, "input_tokens"),
        output_tokens=obj_get(usage, "output_tokens"),
        cache_read_tokens=obj_get(usage, "cache_read_input_tokens"),
        cache_creation_tokens=obj_get(usage, "cache_creation_input_tokens"),
    )


def _extract_anthropic_message(span: Any, message: Any) -> None:
    model = obj_get(message, "model")
    if model:
        span.set_model(str(model))
    _apply_anthropic_usage(span, obj_get(message, "usage"))

    blocks = obj_get(message, "content") or []
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in blocks:
        btype = obj_get(block, "type")
        if btype == "text":
            text = obj_get(block, "text")
            if isinstance(text, str):
                texts.append(text)
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": obj_get(block, "id"),
                    "type": "tool_use",
                    "name": obj_get(block, "name"),
                    "input": obj_get(block, "input"),
                }
            )
    output: dict[str, Any] = {
        "role": obj_get(message, "role") or "assistant",
        "content": "".join(texts),
    }
    if tool_calls:
        output["tool_calls"] = tool_calls
    span.set_output(output)


class _AnthropicStreamAccumulator:
    def __init__(self, span: Any, span_cm: Any) -> None:
        self._span = span
        self._span_cm = span_cm
        self._texts: list[str] = []
        self._tool_blocks: dict[int, dict[str, Any]] = {}
        self._tool_json_parts: dict[int, list[str]] = {}
        self._closed = False

    def observe_text(self, text: str) -> None:
        if text:
            self._span.mark_first_token()
            self._texts.append(text)

    def observe_event(self, event: Any) -> None:
        etype = obj_get(event, "type")
        if etype == "message_start":
            msg = obj_get(event, "message")
            if msg is not None:
                model = obj_get(msg, "model")
                if model:
                    self._span.set_model(str(model))
                _apply_anthropic_usage(self._span, obj_get(msg, "usage"))
        elif etype == "content_block_start":
            idx = obj_get(event, "index", len(self._tool_blocks))
            block = obj_get(event, "content_block")
            if obj_get(block, "type") == "tool_use":
                self._span.mark_first_token()
                self._tool_blocks[idx] = {
                    "id": obj_get(block, "id"),
                    "type": "tool_use",
                    "name": obj_get(block, "name"),
                    "input": obj_get(block, "input") or {},
                }
                self._tool_json_parts[idx] = []
        elif etype == "content_block_delta":
            delta = obj_get(event, "delta")
            dtype = obj_get(delta, "type")
            if dtype == "text_delta":
                text = obj_get(delta, "text")
                if isinstance(text, str) and text:
                    self._span.mark_first_token()
                    self._texts.append(text)
            elif dtype == "input_json_delta":
                idx = obj_get(event, "index", 0)
                part = obj_get(delta, "partial_json")
                if isinstance(part, str) and part:
                    self._span.mark_first_token()
                    self._tool_json_parts.setdefault(idx, []).append(part)
        elif etype == "message_delta":
            _apply_anthropic_usage(self._span, obj_get(event, "usage"))

    def observe_final_message(self, message: Any) -> None:
        if message is not None:
            _extract_anthropic_message(self._span, message)

    def finish(self, exc_info: tuple[Any, Any, Any] = (None, None, None)) -> None:
        if self._closed:
            return
        self._closed = True
        if self._span.output is None and (self._texts or self._tool_blocks):
            tool_calls: list[dict[str, Any]] = []
            for idx in sorted(self._tool_blocks):
                block = dict(self._tool_blocks[idx])
                raw_json = "".join(self._tool_json_parts.get(idx, []))
                if raw_json:
                    try:
                        block["input"] = json.loads(raw_json)
                    except ValueError:
                        block["input"] = raw_json
                tool_calls.append(block)
            output: dict[str, Any] = {"role": "assistant", "content": "".join(self._texts)}
            if tool_calls:
                output["tool_calls"] = tool_calls
            self._span.set_output(output)
        self._span_cm.__exit__(*exc_info)


class _AnthropicSyncTextStream:
    def __init__(self, inner: Any, acc: _AnthropicStreamAccumulator) -> None:
        self._inner = inner
        self._acc = acc

    def __iter__(self) -> _AnthropicSyncTextStream:
        self._it = iter(self._inner)
        return self

    def __next__(self) -> str:
        chunk = next(self._it)
        self._acc.observe_text(str(chunk))
        return chunk


class _AnthropicAsyncTextStream:
    def __init__(self, inner: Any, acc: _AnthropicStreamAccumulator) -> None:
        self._inner = inner
        self._acc = acc

    def __aiter__(self) -> _AnthropicAsyncTextStream:
        self._ait = self._inner.__aiter__()
        return self

    async def __anext__(self) -> str:
        chunk = await self._ait.__anext__()
        self._acc.observe_text(str(chunk))
        return chunk


class _AnthropicSyncStream:
    """Wraps both `messages.create(stream=True)` iterators and `messages.stream()` CMs."""

    def __init__(self, stream: Any, acc: _AnthropicStreamAccumulator, *, is_cm: bool) -> None:
        self._raw = stream
        self._inner = stream
        self._acc = acc
        self._is_cm = is_cm
        self._it: Any = None

    @property
    def text_stream(self) -> Any:
        return _AnthropicSyncTextStream(self._inner.text_stream, self._acc)

    def get_final_message(self) -> Any:
        msg = self._inner.get_final_message()
        self._acc.observe_final_message(msg)
        return msg

    def __iter__(self) -> _AnthropicSyncStream:
        self._it = iter(self._inner)
        return self

    def __next__(self) -> Any:
        if self._it is None:
            self._it = iter(self._inner)
        try:
            event = next(self._it)
        except StopIteration:
            if not self._is_cm:
                self._acc.finish()
            raise
        except BaseException:
            if not self._is_cm:
                self._acc.finish(sys.exc_info())
            raise
        self._acc.observe_event(event)
        return event

    def __enter__(self) -> _AnthropicSyncStream:
        if hasattr(self._raw, "__enter__"):
            self._inner = self._raw.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        try:
            if exc_type is None and hasattr(self._inner, "get_final_message"):
                try:
                    self._acc.observe_final_message(self._inner.get_final_message())
                except Exception:
                    pass
            if hasattr(self._raw, "__exit__"):
                return self._raw.__exit__(exc_type, exc, tb)
            return False
        finally:
            self._acc.finish((exc_type, exc, tb))

    def close(self) -> None:
        try:
            if hasattr(self._inner, "close"):
                self._inner.close()
        finally:
            self._acc.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _AnthropicAsyncStream:
    """Wraps both async `messages.create(stream=True)` and async `messages.stream()` CMs."""

    def __init__(self, stream: Any, acc: _AnthropicStreamAccumulator, *, is_cm: bool) -> None:
        self._raw = stream
        self._inner = stream
        self._acc = acc
        self._is_cm = is_cm
        self._ait: Any = None

    @property
    def text_stream(self) -> Any:
        return _AnthropicAsyncTextStream(self._inner.text_stream, self._acc)

    async def get_final_message(self) -> Any:
        msg = await self._inner.get_final_message()
        self._acc.observe_final_message(msg)
        return msg

    def __aiter__(self) -> _AnthropicAsyncStream:
        self._ait = self._inner.__aiter__()
        return self

    async def __anext__(self) -> Any:
        if self._ait is None:
            self._ait = self._inner.__aiter__()
        try:
            event = await self._ait.__anext__()
        except StopAsyncIteration:
            if not self._is_cm:
                self._acc.finish()
            raise
        except BaseException:
            if not self._is_cm:
                self._acc.finish(sys.exc_info())
            raise
        self._acc.observe_event(event)
        return event

    async def __aenter__(self) -> _AnthropicAsyncStream:
        if hasattr(self._raw, "__aenter__"):
            self._inner = await self._raw.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        try:
            if exc_type is None and hasattr(self._inner, "get_final_message"):
                try:
                    msg = self._inner.get_final_message()
                    if inspect.isawaitable(msg):
                        msg = await msg
                    self._acc.observe_final_message(msg)
                except Exception:
                    pass
            if hasattr(self._raw, "__aexit__"):
                return await self._raw.__aexit__(exc_type, exc, tb)
            return False
        finally:
            self._acc.finish((exc_type, exc, tb))

    async def close(self) -> None:
        try:
            if hasattr(self._inner, "close"):
                res = self._inner.close()
                if inspect.isawaitable(res):
                    await res
        finally:
            self._acc.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _open_anthropic_span(tracer: Any, kwargs: dict[str, Any]) -> Any:
    model = str(kwargs.get("model") or "anthropic")
    messages = kwargs.get("messages")
    system = kwargs.get("system")
    return tracer.llm(
        model=model,
        messages=messages,
        system=system,
        attributes={"gen_ai.system": "anthropic"},
    )


def _make_create_wrapper(tracer: Any, original: Any, *, is_async: bool) -> Any:
    if is_async:

        @functools.wraps(original)
        async def async_create(*args: Any, **kwargs: Any) -> Any:
            span_cm = _open_anthropic_span(tracer, kwargs)
            span = span_cm.__enter__()
            try:
                response = await original(*args, **kwargs)
            except BaseException:
                span_cm.__exit__(*sys.exc_info())
                raise
            if kwargs.get("stream") or hasattr(response, "__aiter__"):
                return _AnthropicAsyncStream(
                    response, _AnthropicStreamAccumulator(span, span_cm), is_cm=False
                )
            try:
                _extract_anthropic_message(span, response)
            finally:
                span_cm.__exit__(None, None, None)
            return response

        return async_create

    @functools.wraps(original)
    def sync_create(*args: Any, **kwargs: Any) -> Any:
        span_cm = _open_anthropic_span(tracer, kwargs)
        span = span_cm.__enter__()
        try:
            response = original(*args, **kwargs)
        except BaseException:
            span_cm.__exit__(*sys.exc_info())
            raise
        if kwargs.get("stream") or (
            hasattr(response, "__iter__")
            and hasattr(response, "__next__")
            and not isinstance(response, (dict, list, str, bytes))
        ):
            return _AnthropicSyncStream(
                response, _AnthropicStreamAccumulator(span, span_cm), is_cm=False
            )
        try:
            _extract_anthropic_message(span, response)
        finally:
            span_cm.__exit__(None, None, None)
        return response

    return sync_create


def _make_stream_wrapper(tracer: Any, original: Any, *, is_async_client: bool) -> Any:
    # Note: Anthropic's `AsyncMessages.stream(...)` is a *synchronous* method that
    # returns an `AsyncMessageStreamManager` (an async context manager).
    @functools.wraps(original)
    def stream_wrapper(*args: Any, **kwargs: Any) -> Any:
        span_cm = _open_anthropic_span(tracer, kwargs)
        span = span_cm.__enter__()
        try:
            manager = original(*args, **kwargs)
        except BaseException:
            span_cm.__exit__(*sys.exc_info())
            raise
        acc = _AnthropicStreamAccumulator(span, span_cm)
        if is_async_client or hasattr(manager, "__aenter__"):
            return _AnthropicAsyncStream(manager, acc, is_cm=True)
        return _AnthropicSyncStream(manager, acc, is_cm=True)

    return stream_wrapper


def _patch_messages_obj(
    handle: InstrumentationHandle,
    tracer: Any,
    messages_obj: Any,
    *,
    force_async: bool | None = None,
) -> InstrumentationHandle | None:
    if messages_obj is None:
        return None
    existing = existing_handle(messages_obj, "create") or existing_handle(
        messages_obj, "stream"
    )
    if existing is not None:
        return existing

    create_fn = getattr(messages_obj, "create", None)
    is_async = (
        force_async
        if force_async is not None
        else (inspect.iscoroutinefunction(create_fn) if create_fn is not None else False)
    )
    if create_fn is not None:
        handle.add_patch(
            messages_obj,
            "create",
            _make_create_wrapper(tracer, create_fn, is_async=is_async),
        )
    stream_fn = getattr(messages_obj, "stream", None)
    if stream_fn is not None:
        handle.add_patch(
            messages_obj,
            "stream",
            _make_stream_wrapper(tracer, stream_fn, is_async_client=is_async),
        )
    return None


def instrument_anthropic(tracer: Any, client: Any = None) -> InstrumentationHandle:
    """Instrument an Anthropic client, or global `anthropic` classes if `client is None`."""
    handle = InstrumentationHandle()

    if client is not None:
        messages = getattr(client, "messages", None)
        found = _patch_messages_obj(handle, tracer, messages)
        if not handle._patches and found is not None:
            return found
        return handle

    try:
        from anthropic.resources.messages import AsyncMessages, Messages
    except ImportError as exc:
        raise ImportError(
            "anthropic package is required for global instrument_anthropic(); "
            "install anthropic or pass a client instance"
        ) from exc

    found_sync = _patch_messages_obj(handle, tracer, Messages, force_async=False)
    found_async = _patch_messages_obj(handle, tracer, AsyncMessages, force_async=True)
    if not handle._patches and (found_sync is not None or found_async is not None):
        return found_sync or found_async  # type: ignore[return-value]
    return handle


__all__ = ["instrument_anthropic"]
