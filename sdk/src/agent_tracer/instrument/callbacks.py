"""Framework callback handler (LangChain / LangGraph) and MCP tool helper.

Both are zero-dependency and duck-typed so applications do not need optional
packages installed at import time.
"""

from __future__ import annotations

import functools
import inspect
import threading
from collections.abc import Callable
from typing import Any

from ..client import current_span, current_trace
from ..ids import new_span_id, new_trace_id
from ..spans import SpanHandle, TraceHandle
from ._base import obj_get


def _serialized_name(serialized: dict[str, Any] | None, fallback: str) -> str:
    if isinstance(serialized, dict):
        name = serialized.get("name")
        if name:
            return str(name)
        sid = serialized.get("id")
        if isinstance(sid, list) and sid:
            return str(sid[-1])
    return fallback


class AgentTracerCallbackHandler:
    """Lightweight LangChain / LangGraph compatible callback handler.

    Pass an instance via ``callbacks=[AgentTracerCallbackHandler(tracer)]``
    (or ``config={"callbacks": [handler]}`` in LangGraph).
    """

    # LangChain inspects these flags on callback handlers.
    ignore_llm = False
    ignore_chat_model = False
    ignore_chain = False
    ignore_agent = False
    ignore_retriever = False
    ignore_retry = True
    raise_error = False

    def __init__(self, tracer: Any, *, trace_name: str | None = None) -> None:
        self._tracer = tracer
        self._trace_name = trace_name
        self._lock = threading.Lock()
        self._spans: dict[str, SpanHandle] = {}

    def _start_span(
        self,
        *,
        run_id: Any,
        parent_run_id: Any,
        name: str,
        kind: str,
        input: Any = None,
        model: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> SpanHandle:
        rid = str(run_id)
        prid = str(parent_run_id) if parent_run_id is not None else None
        with self._lock:
            parent = self._spans.get(prid) if prid else None

        implicit_trace: TraceHandle | None = None
        if parent is not None:
            trace_id = parent.trace_id
            parent_span_id: str | None = parent.span_id
        else:
            active_trace = current_trace()
            active_span = current_span()
            if active_trace is not None:
                trace_id = active_trace.trace_id
                parent_span_id = active_span.span_id if active_span else None
            else:
                trace_id = new_trace_id()
                parent_span_id = None
                implicit_trace = TraceHandle(
                    self._tracer,
                    trace_id,
                    self._trace_name or name,
                    environment=self._tracer.environment,
                    release=self._tracer.release,
                )
                self._tracer._exporter.enqueue_trace(implicit_trace.to_payload())

        span = SpanHandle(
            tracer=self._tracer,
            trace_id=trace_id,
            span_id=new_span_id(),
            parent_span_id=parent_span_id,
            name=name,
            kind=kind,
            input=input,
            attributes=attributes,
            model=model,
        )
        span._implicit_trace = implicit_trace
        self._tracer._exporter.enqueue_span(span.to_payload(partial=True))
        with self._lock:
            self._spans[rid] = span
        return span

    def _pop_span(self, run_id: Any) -> SpanHandle | None:
        with self._lock:
            return self._spans.pop(str(run_id), None)

    def _get_span(self, run_id: Any) -> SpanHandle | None:
        with self._lock:
            return self._spans.get(str(run_id))

    # ---------------------------------------------------------------- chains

    def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any] | Any,
        *,
        run_id: Any,
        parent_run_id: Any = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        span_name = name or _serialized_name(serialized, "chain")
        attrs: dict[str, Any] = {}
        if tags:
            attrs["tags"] = list(tags)
        if metadata:
            attrs["metadata"] = metadata
        kind = "AGENT" if "agent" in span_name.lower() else "CHAIN"
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            name=span_name,
            kind=kind,
            input=inputs,
            attributes=attrs or None,
        )

    def on_chain_end(self, outputs: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.set_output(outputs)
            span.end()

    def on_chain_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.record_exception(error)
            span.end()

    # ------------------------------------------------------------ LLM / chat

    def on_llm_start(
        self,
        serialized: dict[str, Any] | None,
        prompts: list[str],
        *,
        run_id: Any,
        parent_run_id: Any = None,
        invocation_params: dict[str, Any] | None = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        params = invocation_params or {}
        model = params.get("model") or params.get("model_name") or _serialized_name(
            serialized, "llm"
        )
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            name=name or str(model),
            kind="LLM",
            input={"prompts": prompts},
            model=str(model),
        )

    def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: list[list[Any]],
        *,
        run_id: Any,
        parent_run_id: Any = None,
        invocation_params: dict[str, Any] | None = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        params = invocation_params or {}
        model = params.get("model") or params.get("model_name") or _serialized_name(
            serialized, "chat"
        )
        flat_msgs: list[dict[str, Any]] = []
        for batch in messages or []:
            for msg in batch:
                flat_msgs.append(
                    {
                        "role": obj_get(msg, "type") or obj_get(msg, "role") or "user",
                        "content": obj_get(msg, "content"),
                    }
                )
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            name=name or str(model),
            kind="LLM",
            input={"messages": flat_msgs},
            model=str(model),
        )

    def on_llm_new_token(self, token: str, *, run_id: Any, **kwargs: Any) -> None:
        span = self._get_span(run_id)
        if span is not None:
            span.mark_first_token()

    def on_llm_end(self, response: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is None:
            return
        generations = obj_get(response, "generations") or []
        texts: list[str] = []
        usage_meta: Any = None
        for batch in generations:
            for gen in batch or []:
                text = obj_get(gen, "text")
                msg = obj_get(gen, "message")
                if text:
                    texts.append(str(text))
                elif msg is not None and obj_get(msg, "content"):
                    texts.append(str(obj_get(msg, "content")))
                if usage_meta is None and msg is not None:
                    usage_meta = obj_get(msg, "usage_metadata")
        llm_output = obj_get(response, "llm_output") or {}
        token_usage = obj_get(llm_output, "token_usage") or usage_meta
        if token_usage:
            span.set_usage(
                input_tokens=obj_get(token_usage, "prompt_tokens")
                or obj_get(token_usage, "input_tokens"),
                output_tokens=obj_get(token_usage, "completion_tokens")
                or obj_get(token_usage, "output_tokens"),
            )
        model_name = obj_get(llm_output, "model_name")
        if model_name:
            span.set_model(str(model_name))
        if texts:
            span.set_output({"role": "assistant", "content": "".join(texts)})
        span.end()

    def on_llm_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.record_exception(error)
            span.end()

    # ----------------------------------------------------------------- tools

    def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: Any,
        parent_run_id: Any = None,
        inputs: dict[str, Any] | None = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        span_name = name or _serialized_name(serialized, "tool")
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            name=span_name,
            kind="TOOL",
            input=inputs if inputs is not None else input_str,
        )

    def on_tool_end(self, output: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.set_output(output)
            span.end()

    def on_tool_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.record_exception(error)
            span.end()

    # ------------------------------------------------------------ retrievers

    def on_retriever_start(
        self,
        serialized: dict[str, Any] | None,
        query: str,
        *,
        run_id: Any,
        parent_run_id: Any = None,
        name: str | None = None,
        **kwargs: Any,
    ) -> None:
        span_name = name or _serialized_name(serialized, "retriever")
        self._start_span(
            run_id=run_id,
            parent_run_id=parent_run_id,
            name=span_name,
            kind="RETRIEVER",
            input={"query": query},
        )

    def on_retriever_end(self, documents: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            serialized_docs = [
                {
                    "page_content": obj_get(d, "page_content"),
                    "metadata": obj_get(d, "metadata"),
                }
                if not isinstance(d, (dict, str))
                else d
                for d in (documents or [])
            ]
            span.set_output(serialized_docs)
            span.end()

    def on_retriever_error(self, error: BaseException, *, run_id: Any, **kwargs: Any) -> None:
        span = self._pop_span(run_id)
        if span is not None:
            span.record_exception(error)
            span.end()

    # ---------------------------------------------------------------- agents

    def on_agent_action(self, action: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._get_span(run_id)
        if span is not None:
            span.add_event(
                "agent.action",
                {
                    "tool": obj_get(action, "tool"),
                    "tool_input": obj_get(action, "tool_input"),
                },
            )

    def on_agent_finish(self, finish: Any, *, run_id: Any, **kwargs: Any) -> None:
        span = self._get_span(run_id)
        if span is not None:
            span.add_event("agent.finish", {"return_values": obj_get(finish, "return_values")})


def instrument_mcp_tool(
    tracer: Any,
    name: str | None = None,
    *,
    capture_args: bool = True,
    capture_result: bool = True,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator helper that traces an MCP tool handler as a ``TOOL`` span."""

    def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
        tool_name = name or getattr(func, "__name__", "mcp_tool")

        def build_input(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
            if not capture_args:
                return None
            try:
                bound = inspect.signature(func).bind_partial(*args, **kwargs)
                bound.apply_defaults()
                return {
                    k: v for k, v in bound.arguments.items() if k not in ("self", "cls")
                }
            except (TypeError, ValueError):
                return None

        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                with tracer.tool(
                    tool_name,
                    input=build_input(args, kwargs),
                    attributes={"mcp.tool": tool_name},
                ) as span:
                    result = await func(*args, **kwargs)
                    if capture_result:
                        span.set_output(result)
                    return result

            return async_wrapper

        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            with tracer.tool(
                tool_name,
                input=build_input(args, kwargs),
                attributes={"mcp.tool": tool_name},
            ) as span:
                result = func(*args, **kwargs)
                if capture_result:
                    span.set_output(result)
                return result

        return sync_wrapper

    return decorate


__all__ = ["AgentTracerCallbackHandler", "instrument_mcp_tool"]
