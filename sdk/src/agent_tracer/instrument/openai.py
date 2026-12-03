"""One-line OpenAI SDK auto-instrumentor (lazy import; zero hard dependency).

Wraps ``chat.completions.create`` and (when present) ``responses.create`` for
both sync and async clients, including streaming calls with TTFT, tool calls,
uncached input tokens, output tokens, and cached prompt tokens.
"""

from __future__ import annotations

import functools
import inspect
import sys
from typing import Any

from ._base import InstrumentationHandle, existing_handle, obj_get


def _normalize_tool_calls(raw_calls: Any) -> list[dict[str, Any]]:
    if not raw_calls:
        return []
    out: list[dict[str, Any]] = []
    for tc in raw_calls:
        fn = obj_get(tc, "function")
        entry: dict[str, Any] = {
            "id": obj_get(tc, "id"),
            "type": obj_get(tc, "type", "function"),
        }
        if fn is not None:
            entry["function"] = {
                "name": obj_get(fn, "name"),
                "arguments": obj_get(fn, "arguments"),
            }
        else:
            entry["name"] = obj_get(tc, "name")
            entry["arguments"] = obj_get(tc, "arguments")
        out.append({k: v for k, v in entry.items() if v is not None})
    return out


def _apply_openai_usage(span: Any, usage: Any) -> None:
    if usage is None:
        return
    # Chat Completions uses prompt_tokens / completion_tokens;
    # Responses API uses input_tokens / output_tokens.
    prompt = obj_get(usage, "prompt_tokens")
    if prompt is None:
        prompt = obj_get(usage, "input_tokens")
    completion = obj_get(usage, "completion_tokens")
    if completion is None:
        completion = obj_get(usage, "output_tokens")

    prompt_details = obj_get(usage, "prompt_tokens_details") or obj_get(
        usage, "input_tokens_details"
    )
    cached = obj_get(prompt_details, "cached_tokens")

    completion_details = obj_get(usage, "completion_tokens_details") or obj_get(
        usage, "output_tokens_details"
    )
    reasoning = obj_get(completion_details, "reasoning_tokens")

    uncached_input = prompt
    if prompt is not None and cached is not None:
        uncached_input = max(0, int(prompt) - int(cached))

    span.set_usage(
        input_tokens=uncached_input,
        output_tokens=completion,
        cache_read_tokens=cached,
        reasoning_tokens=reasoning,
    )


def _extract_chat_response(span: Any, response: Any) -> None:
    model = obj_get(response, "model")
    if model:
        span.set_model(str(model))
    _apply_openai_usage(span, obj_get(response, "usage"))

    choices = obj_get(response, "choices") or []
    if choices:
        msg = obj_get(choices[0], "message")
        if msg is not None:
            role = obj_get(msg, "role") or "assistant"
            content = obj_get(msg, "content")
            tool_calls = _normalize_tool_calls(obj_get(msg, "tool_calls"))
            output: dict[str, Any] = {"role": role, "content": content}
            if tool_calls:
                output["tool_calls"] = tool_calls
            span.set_output(output)
            return
    span.set_output(response)


def _extract_responses_output(span: Any, response: Any) -> None:
    model = obj_get(response, "model")
    if model:
        span.set_model(str(model))
    _apply_openai_usage(span, obj_get(response, "usage"))

    output_items = obj_get(response, "output") or []
    tool_calls: list[dict[str, Any]] = []
    texts: list[str] = []
    for item in output_items:
        item_type = obj_get(item, "type")
        if item_type == "function_call":
            tool_calls.append(
                {
                    "id": obj_get(item, "call_id") or obj_get(item, "id"),
                    "type": "function",
                    "function": {
                        "name": obj_get(item, "name"),
                        "arguments": obj_get(item, "arguments"),
                    },
                }
            )
        elif item_type == "message":
            for part in obj_get(item, "content") or []:
                text = obj_get(part, "text")
                if isinstance(text, str):
                    texts.append(text)
    output_text = obj_get(response, "output_text")
    content = output_text if isinstance(output_text, str) and output_text else "".join(texts)
    out: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        out["tool_calls"] = tool_calls
    span.set_output(out)


class _OpenAIStreamAccumulator:
    def __init__(self, span: Any, span_cm: Any, is_responses: bool = False) -> None:
        self._span = span
        self._span_cm = span_cm
        self._is_responses = is_responses
        self._texts: list[str] = []
        self._tool_calls: dict[int, dict[str, Any]] = {}
        self._closed = False

    def observe_chunk(self, chunk: Any) -> None:
        if self._is_responses:
            event_type = obj_get(chunk, "type")
            if event_type == "response.output_text.delta":
                self._span.mark_first_token()
                delta = obj_get(chunk, "delta")
                if isinstance(delta, str):
                    self._texts.append(delta)
            elif event_type == "response.completed":
                resp = obj_get(chunk, "response")
                if resp is not None:
                    _extract_responses_output(self._span, resp)
            else:
                delta = obj_get(chunk, "delta")
                if isinstance(delta, str):
                    self._span.mark_first_token()
                    self._texts.append(delta)
            return

        model = obj_get(chunk, "model")
        if model:
            self._span.set_model(str(model))
        usage = obj_get(chunk, "usage")
        if usage is not None:
            _apply_openai_usage(self._span, usage)

        choices = obj_get(chunk, "choices") or []
        if not choices:
            return
        delta = obj_get(choices[0], "delta")
        if delta is None:
            return
        content = obj_get(delta, "content")
        if content:
            self._span.mark_first_token()
            self._texts.append(str(content))
        raw_tcs = obj_get(delta, "tool_calls") or []
        if raw_tcs:
            self._span.mark_first_token()
            for idx_fallback, tc in enumerate(raw_tcs):
                idx = obj_get(tc, "index", idx_fallback)
                entry = self._tool_calls.setdefault(
                    idx,
                    {
                        "id": None,
                        "type": obj_get(tc, "type", "function"),
                        "function": {"name": "", "arguments": ""},
                    },
                )
                tc_id = obj_get(tc, "id")
                if tc_id:
                    entry["id"] = tc_id
                fn = obj_get(tc, "function")
                if fn is not None:
                    name = obj_get(fn, "name")
                    if name:
                        entry["function"]["name"] += str(name)
                    args = obj_get(fn, "arguments")
                    if args:
                        entry["function"]["arguments"] += str(args)

    def finish(self, exc_info: tuple[Any, Any, Any] = (None, None, None)) -> None:
        if self._closed:
            return
        self._closed = True
        if self._span.output is None and (self._texts or self._tool_calls):
            out: dict[str, Any] = {"role": "assistant", "content": "".join(self._texts)}
            if self._tool_calls:
                out["tool_calls"] = [
                    {k: v for k, v in self._tool_calls[i].items() if v is not None}
                    for i in sorted(self._tool_calls)
                ]
            self._span.set_output(out)
        self._span_cm.__exit__(*exc_info)


class _OpenAISyncStream:
    def __init__(self, stream: Any, acc: _OpenAIStreamAccumulator) -> None:
        self._stream = stream
        self._acc = acc
        self._iter: Any = None

    def __iter__(self) -> _OpenAISyncStream:
        self._iter = iter(self._stream)
        return self

    def __next__(self) -> Any:
        if self._iter is None:
            self._iter = iter(self._stream)
        try:
            chunk = next(self._iter)
        except StopIteration:
            self._acc.finish()
            raise
        except BaseException:
            self._acc.finish(sys.exc_info())
            raise
        self._acc.observe_chunk(chunk)
        return chunk

    def __enter__(self) -> _OpenAISyncStream:
        if hasattr(self._stream, "__enter__"):
            self._stream.__enter__()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        try:
            if hasattr(self._stream, "__exit__"):
                return self._stream.__exit__(exc_type, exc, tb)
            return False
        finally:
            self._acc.finish((exc_type, exc, tb))

    def close(self) -> None:
        try:
            if hasattr(self._stream, "close"):
                self._stream.close()
        finally:
            self._acc.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class _OpenAIAsyncStream:
    def __init__(self, stream: Any, acc: _OpenAIStreamAccumulator) -> None:
        self._stream = stream
        self._acc = acc
        self._aiter: Any = None

    def __aiter__(self) -> _OpenAIAsyncStream:
        self._aiter = self._stream.__aiter__()
        return self

    async def __anext__(self) -> Any:
        if self._aiter is None:
            self._aiter = self._stream.__aiter__()
        try:
            chunk = await self._aiter.__anext__()
        except StopAsyncIteration:
            self._acc.finish()
            raise
        except BaseException:
            self._acc.finish(sys.exc_info())
            raise
        self._acc.observe_chunk(chunk)
        return chunk

    async def __aenter__(self) -> _OpenAIAsyncStream:
        if hasattr(self._stream, "__aenter__"):
            await self._stream.__aenter__()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        try:
            if hasattr(self._stream, "__aexit__"):
                return await self._stream.__aexit__(exc_type, exc, tb)
            return False
        finally:
            self._acc.finish((exc_type, exc, tb))

    async def close(self) -> None:
        try:
            if hasattr(self._stream, "close"):
                res = self._stream.close()
                if inspect.isawaitable(res):
                    await res
        finally:
            self._acc.finish()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def _build_chat_input(kwargs: dict[str, Any]) -> Any:
    messages = kwargs.get("messages")
    inp: dict[str, Any] = {}
    if messages is not None:
        inp["messages"] = messages
    for key in ("tools", "temperature", "max_tokens", "max_completion_tokens"):
        if key in kwargs and kwargs[key] is not None:
            inp[key] = kwargs[key]
    return inp or None


def _build_responses_input(kwargs: dict[str, Any]) -> Any:
    raw_input = kwargs.get("input")
    instructions = kwargs.get("instructions")
    if instructions is not None:
        if isinstance(raw_input, list):
            return {"system": instructions, "messages": raw_input}
        return {"system": instructions, "input": raw_input}
    return raw_input


def _is_stream_response(response: Any, stream_flag: bool) -> bool:
    if stream_flag:
        return True
    return hasattr(response, "__aiter__") or (
        hasattr(response, "__iter__")
        and not isinstance(response, (dict, list, str, bytes))
        and hasattr(response, "__next__")
    )


def _make_wrapper(
    tracer: Any,
    original: Any,
    *,
    is_async: bool,
    is_responses: bool,
    is_bound: bool,
) -> Any:
    input_builder = _build_responses_input if is_responses else _build_chat_input
    extractor = _extract_responses_output if is_responses else _extract_chat_response
    default_name = "openai.responses" if is_responses else "openai.chat"

    if is_async:

        @functools.wraps(original)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            model = str(kwargs.get("model") or default_name)
            span_cm = tracer.llm(
                model=model,
                input=input_builder(kwargs),
                attributes={"gen_ai.system": "openai"},
            )
            span = span_cm.__enter__()
            try:
                response = await original(*args, **kwargs)
            except BaseException:
                span_cm.__exit__(*sys.exc_info())
                raise
            if _is_stream_response(response, bool(kwargs.get("stream"))):
                acc = _OpenAIStreamAccumulator(span, span_cm, is_responses=is_responses)
                return _OpenAIAsyncStream(response, acc)
            try:
                extractor(span, response)
            finally:
                span_cm.__exit__(None, None, None)
            return response

        return async_wrapper

    @functools.wraps(original)
    def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        model = str(kwargs.get("model") or default_name)
        span_cm = tracer.llm(
            model=model,
            input=input_builder(kwargs),
            attributes={"gen_ai.system": "openai"},
        )
        span = span_cm.__enter__()
        try:
            response = original(*args, **kwargs)
        except BaseException:
            span_cm.__exit__(*sys.exc_info())
            raise
        if _is_stream_response(response, bool(kwargs.get("stream"))):
            acc = _OpenAIStreamAccumulator(span, span_cm, is_responses=is_responses)
            return _OpenAISyncStream(response, acc)
        try:
            extractor(span, response)
        finally:
            span_cm.__exit__(None, None, None)
        return response

    return sync_wrapper


def _patch_resource(
    handle: InstrumentationHandle,
    tracer: Any,
    resource: Any,
    attr: str,
    *,
    is_responses: bool,
    force_async: bool | None = None,
) -> InstrumentationHandle | None:
    if resource is None or not hasattr(resource, attr):
        return None
    existing = existing_handle(resource, attr)
    if existing is not None:
        return existing
    original = getattr(resource, attr)
    is_async = (
        force_async
        if force_async is not None
        else inspect.iscoroutinefunction(original)
    )
    wrapper = _make_wrapper(
        tracer,
        original,
        is_async=is_async,
        is_responses=is_responses,
        is_bound=not inspect.isclass(resource),
    )
    handle.add_patch(resource, attr, wrapper)
    return None


def instrument_openai(tracer: Any, client: Any = None) -> InstrumentationHandle:
    """Instrument an OpenAI client instance, or the global `openai` classes if `client is None`."""
    handle = InstrumentationHandle()

    if client is not None:
        chat = getattr(client, "chat", None)
        completions = getattr(chat, "completions", None)
        found = _patch_resource(
            handle, tracer, completions, "create", is_responses=False
        )
        responses = getattr(client, "responses", None)
        found_resp = _patch_resource(
            handle, tracer, responses, "create", is_responses=True
        )
        if not handle._patches and (found is not None or found_resp is not None):
            return found or found_resp  # type: ignore[return-value]
        return handle

    try:
        from openai.resources.chat.completions import AsyncCompletions, Completions
    except ImportError as exc:
        raise ImportError(
            "openai package is required for global instrument_openai(); "
            "install openai or pass a client instance"
        ) from exc

    found_sync = _patch_resource(
        handle, tracer, Completions, "create", is_responses=False, force_async=False
    )
    found_async = _patch_resource(
        handle, tracer, AsyncCompletions, "create", is_responses=False, force_async=True
    )
    try:
        from openai.resources.responses import AsyncResponses, Responses
    except ImportError:
        Responses = AsyncResponses = None  # type: ignore[assignment]
    if Responses is not None:
        _patch_resource(
            handle, tracer, Responses, "create", is_responses=True, force_async=False
        )
    if AsyncResponses is not None:
        _patch_resource(
            handle, tracer, AsyncResponses, "create", is_responses=True, force_async=True
        )
    if not handle._patches and (found_sync is not None or found_async is not None):
        return found_sync or found_async  # type: ignore[return-value]
    return handle


__all__ = ["instrument_openai"]
