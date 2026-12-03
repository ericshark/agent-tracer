"""One-line Google GenAI (`google-genai`) auto-instrumentor (lazy import).

Wraps ``models.generate_content`` and ``models.generate_content_stream`` for
sync and async (``client.aio.models``) clients.
"""

from __future__ import annotations

import functools
import inspect
import sys
from typing import Any

from ._base import InstrumentationHandle, existing_handle, obj_get


def _apply_genai_usage(span: Any, usage: Any) -> None:
    if usage is None:
        return
    prompt = obj_get(usage, "prompt_token_count")
    candidates = obj_get(usage, "candidates_token_count")
    cached = obj_get(usage, "cached_content_token_count")
    thoughts = obj_get(usage, "thoughts_token_count")

    uncached_input = prompt
    if prompt is not None and cached is not None:
        uncached_input = max(0, int(prompt) - int(cached))

    span.set_usage(
        input_tokens=uncached_input,
        output_tokens=candidates,
        cache_read_tokens=cached,
        reasoning_tokens=thoughts,
    )


def _extract_parts(response: Any) -> tuple[str, list[dict[str, Any]]]:
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    candidates = obj_get(response, "candidates") or []
    if candidates:
        content = obj_get(candidates[0], "content")
        for part in obj_get(content, "parts") or []:
            text = obj_get(part, "text")
            if isinstance(text, str):
                texts.append(text)
            fc = obj_get(part, "function_call")
            if fc is not None:
                tool_calls.append(
                    {
                        "type": "function",
                        "name": obj_get(fc, "name"),
                        "input": obj_get(fc, "args"),
                    }
                )
    if not texts:
        text_attr = obj_get(response, "text")
        if isinstance(text_attr, str):
            texts.append(text_attr)
    return "".join(texts), tool_calls


def _extract_genai_response(span: Any, response: Any) -> None:
    model = obj_get(response, "model_version")
    if model:
        span.set_model(str(model))
    _apply_genai_usage(span, obj_get(response, "usage_metadata"))
    text, tool_calls = _extract_parts(response)
    output: dict[str, Any] = {"role": "assistant", "content": text}
    if tool_calls:
        output["tool_calls"] = tool_calls
    span.set_output(output)


def _build_genai_input(
    args: tuple[Any, ...], kwargs: dict[str, Any], bound: bool
) -> tuple[str, Any]:
    # Signature: generate_content(self, *, model, contents, config=None)
    offset = 0 if bound else 1
    model = kwargs.get("model") or (args[offset] if len(args) > offset else "gemini")
    contents = kwargs.get("contents")
    if contents is None and len(args) > offset + 1:
        contents = args[offset + 1]
    config = kwargs.get("config")
    system = obj_get(config, "system_instruction")
    if isinstance(contents, str):
        payload: dict[str, Any] = {"messages": [{"role": "user", "content": contents}]}
    else:
        payload = {"contents": contents}
    if system is not None:
        payload["system"] = system
    return str(model), payload


class _GenAISyncStream:
    def __init__(self, stream: Any, span: Any, span_cm: Any) -> None:
        self._stream = stream
        self._span = span
        self._span_cm = span_cm
        self._texts: list[str] = []
        self._tool_calls: list[dict[str, Any]] = []
        self._closed = False
        self._it: Any = None

    def _finish(self, exc_info: tuple[Any, Any, Any] = (None, None, None)) -> None:
        if self._closed:
            return
        self._closed = True
        if self._span.output is None and (self._texts or self._tool_calls):
            out: dict[str, Any] = {"role": "assistant", "content": "".join(self._texts)}
            if self._tool_calls:
                out["tool_calls"] = self._tool_calls
            self._span.set_output(out)
        self._span_cm.__exit__(*exc_info)

    def __iter__(self) -> _GenAISyncStream:
        self._it = iter(self._stream)
        return self

    def __next__(self) -> Any:
        if self._it is None:
            self._it = iter(self._stream)
        try:
            chunk = next(self._it)
        except StopIteration:
            self._finish()
            raise
        except BaseException:
            self._finish(sys.exc_info())
            raise
        self._span.mark_first_token()
        _apply_genai_usage(self._span, obj_get(chunk, "usage_metadata"))
        text, tool_calls = _extract_parts(chunk)
        if text:
            self._texts.append(text)
        if tool_calls:
            self._tool_calls.extend(tool_calls)
        return chunk

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


class _GenAIAsyncStream:
    def __init__(self, stream: Any, span: Any, span_cm: Any) -> None:
        self._stream = stream
        self._span = span
        self._span_cm = span_cm
        self._texts: list[str] = []
        self._tool_calls: list[dict[str, Any]] = []
        self._closed = False
        self._ait: Any = None

    def _finish(self, exc_info: tuple[Any, Any, Any] = (None, None, None)) -> None:
        if self._closed:
            return
        self._closed = True
        if self._span.output is None and (self._texts or self._tool_calls):
            out: dict[str, Any] = {"role": "assistant", "content": "".join(self._texts)}
            if self._tool_calls:
                out["tool_calls"] = self._tool_calls
            self._span.set_output(out)
        self._span_cm.__exit__(*exc_info)

    def __aiter__(self) -> _GenAIAsyncStream:
        self._ait = self._stream.__aiter__()
        return self

    async def __anext__(self) -> Any:
        if self._ait is None:
            self._ait = self._stream.__aiter__()
        try:
            chunk = await self._ait.__anext__()
        except StopAsyncIteration:
            self._finish()
            raise
        except BaseException:
            self._finish(sys.exc_info())
            raise
        self._span.mark_first_token()
        _apply_genai_usage(self._span, obj_get(chunk, "usage_metadata"))
        text, tool_calls = _extract_parts(chunk)
        if text:
            self._texts.append(text)
        if tool_calls:
            self._tool_calls.extend(tool_calls)
        return chunk

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def _make_generate_wrapper(
    tracer: Any,
    original: Any,
    *,
    is_async: bool,
    is_stream: bool,
    bound: bool,
) -> Any:
    if is_async:

        @functools.wraps(original)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            model, payload = _build_genai_input(args, kwargs, bound)
            span_cm = tracer.llm(
                model=model,
                input=payload,
                attributes={"gen_ai.system": "google_genai"},
            )
            span = span_cm.__enter__()
            try:
                response = await original(*args, **kwargs)
            except BaseException:
                span_cm.__exit__(*sys.exc_info())
                raise
            if is_stream or hasattr(response, "__aiter__"):
                return _GenAIAsyncStream(response, span, span_cm)
            try:
                _extract_genai_response(span, response)
            finally:
                span_cm.__exit__(None, None, None)
            return response

        return async_wrapper

    @functools.wraps(original)
    def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        model, payload = _build_genai_input(args, kwargs, bound)
        span_cm = tracer.llm(
            model=model,
            input=payload,
            attributes={"gen_ai.system": "google_genai"},
        )
        span = span_cm.__enter__()
        try:
            response = original(*args, **kwargs)
        except BaseException:
            span_cm.__exit__(*sys.exc_info())
            raise
        if is_stream or (
            hasattr(response, "__iter__")
            and hasattr(response, "__next__")
            and not isinstance(response, (dict, list, str, bytes))
        ):
            return _GenAISyncStream(response, span, span_cm)
        try:
            _extract_genai_response(span, response)
        finally:
            span_cm.__exit__(None, None, None)
        return response

    return sync_wrapper


def _patch_models(
    handle: InstrumentationHandle,
    tracer: Any,
    models_obj: Any,
    *,
    force_async: bool | None = None,
) -> InstrumentationHandle | None:
    if models_obj is None:
        return None
    existing = existing_handle(models_obj, "generate_content") or existing_handle(
        models_obj, "generate_content_stream"
    )
    if existing is not None:
        return existing

    bound = not inspect.isclass(models_obj)
    for attr, is_stream in (
        ("generate_content", False),
        ("generate_content_stream", True),
    ):
        fn = getattr(models_obj, attr, None)
        if fn is None:
            continue
        is_async = (
            force_async
            if force_async is not None
            else (inspect.iscoroutinefunction(fn) or inspect.isasyncgenfunction(fn))
        )
        # Note: async generator functions return an async iterator immediately without await.
        if is_stream and inspect.isasyncgenfunction(fn):

            @functools.wraps(fn)
            def async_gen_wrapper(*args: Any, _orig: Any = fn, **kwargs: Any) -> Any:
                model, payload = _build_genai_input(args, kwargs, bound)
                span_cm = tracer.llm(
                    model=model,
                    input=payload,
                    attributes={"gen_ai.system": "google_genai"},
                )
                span = span_cm.__enter__()
                try:
                    stream = _orig(*args, **kwargs)
                except BaseException:
                    span_cm.__exit__(*sys.exc_info())
                    raise
                return _GenAIAsyncStream(stream, span, span_cm)

            handle.add_patch(models_obj, attr, async_gen_wrapper)
        else:
            handle.add_patch(
                models_obj,
                attr,
                _make_generate_wrapper(
                    tracer, fn, is_async=is_async, is_stream=is_stream, bound=bound
                ),
            )
    return None


def instrument_google_genai(tracer: Any, client: Any = None) -> InstrumentationHandle:
    """Instrument a Google GenAI client, or global classes if `client is None`."""
    handle = InstrumentationHandle()

    if client is not None:
        found = _patch_models(handle, tracer, getattr(client, "models", None))
        aio = getattr(client, "aio", None)
        found_aio = _patch_models(
            handle, tracer, getattr(aio, "models", None) if aio is not None else None
        )
        if not handle._patches and (found is not None or found_aio is not None):
            return found or found_aio  # type: ignore[return-value]
        return handle

    try:
        from google.genai.models import AsyncModels, Models
    except ImportError as exc:
        raise ImportError(
            "google-genai package is required for global instrument_google_genai(); "
            "install google-genai or pass a client instance"
        ) from exc

    found_sync = _patch_models(handle, tracer, Models, force_async=False)
    found_async = _patch_models(handle, tracer, AsyncModels, force_async=True)
    if not handle._patches and (found_sync is not None or found_async is not None):
        return found_sync or found_async  # type: ignore[return-value]
    return handle


__all__ = ["instrument_google_genai"]
