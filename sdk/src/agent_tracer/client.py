
from __future__ import annotations

import contextvars
import functools
import inspect
import logging
import os
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from .api import ApiClient
from .datasets import DatasetsClient
from .exporter import BatchExporter, ExporterLike, NoopExporter
from .ids import new_span_id, new_trace_id
from .redact import default_redactor
from .serialize import MAX_VALUE_BYTES, safe_json
from .spans import SpanHandle, TraceHandle

logger = logging.getLogger("agent_tracer")

_current_trace: contextvars.ContextVar[TraceHandle | None] = contextvars.ContextVar(
    "agent_tracer_current_trace", default=None
)
_current_span: contextvars.ContextVar[SpanHandle | None] = contextvars.ContextVar(
    "agent_tracer_current_span", default=None
)


class AgentTracer:
    """Entry point for instrumenting an application.

        from agent_tracer import AgentTracer

        tracer = AgentTracer(api_key="at_…", base_url="http://localhost:8000")

        with tracer.trace("support-run", session_id="user-42"):
            with tracer.agent("router"):
                with tracer.llm(model="claude-opus-5", messages=msgs) as llm:
                    reply = call_model(msgs)
                    llm.set_output(reply).set_usage(input_tokens=812, output_tokens=310)

    Spans are exported by a background thread; nothing here blocks the host
    application. If no API key is available the tracer becomes a no-op.
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        flush_interval: float = 0.5,
        exporter: ExporterLike | None = None,
        environment: str | None = None,
        release: str | None = None,
        ui_base_url: str | None = None,
        redact: Callable[[Any], Any] | bool | None = None,
    ) -> None:
        # Stamped on every trace unless overridden per trace.
        self.environment = environment or os.environ.get("AGENT_TRACER_ENVIRONMENT")
        self.release = release or os.environ.get("AGENT_TRACER_RELEASE")
        self.ui_base_url = ui_base_url or os.environ.get("AGENT_TRACER_UI_URL")
        if redact is True:
            self._redactor: Callable[[Any], Any] | None = default_redactor
        elif callable(redact):
            self._redactor = redact
        elif redact in (None, False):
            self._redactor = None
        else:
            raise TypeError("redact must be a bool, callable, or None")
        self._instrumentations: list[Any] = []
        api_key = api_key or os.environ.get("AGENT_TRACER_API_KEY")
        base_url = (
            base_url
            or os.environ.get("AGENT_TRACER_BASE_URL")
            or "http://localhost:8000"
        )
        self._api = ApiClient(base_url, api_key)
        #: Dataset management — `tracer.datasets.get("name")`.
        self.datasets = DatasetsClient(self._api)
        if exporter is not None:
            self._exporter: ExporterLike = exporter
        elif api_key:
            self._exporter = BatchExporter(base_url, api_key, flush_interval=flush_interval)
        else:
            logger.warning(
                "agent-tracer: no API key configured (AGENT_TRACER_API_KEY) — tracing disabled"
            )
            self._exporter = NoopExporter()

    def _prepare_value(self, value: Any) -> Any:
        prepared = safe_json(value)
        if self._redactor is None or prepared is None:
            return prepared
        redacted = self._redactor(prepared)
        return safe_json(redacted)

    # ---------------------------------------------------------------- traces

    @contextmanager
    def trace(
        self,
        name: str,
        *,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        trace_id: str | None = None,
        user_id: str | None = None,
        tags: list[str] | None = None,
        environment: str | None = None,
        release: str | None = None,
        git: dict[str, Any] | None = None,
        test_results: dict[str, Any] | None = None,
    ) -> Iterator[TraceHandle]:
        """Open a trace: one end-to-end execution of your agent.

        `user_id`, `tags`, `environment` and `release` are dimensions you can
        filter and group by in the dashboard. `git` and `test_results` attach
        branch/patch and test-suite outcomes for coding-agent comparison.
        """
        handle = TraceHandle(
            self,
            trace_id or new_trace_id(),
            name,
            session_id=session_id,
            metadata=metadata,
            user_id=user_id,
            tags=tags,
            environment=environment or self.environment,
            release=release or self.release,
            git=git,
            test_results=test_results,
        )
        self._exporter.enqueue_trace(handle.to_payload())
        token = _current_trace.set(handle)
        try:
            yield handle
        except BaseException:
            handle.status = "error"
            raise
        else:
            if handle.status is None:
                handle.status = "ok"
        finally:
            _current_trace.reset(token)
            self._exporter.enqueue_trace(handle.to_payload())

    # ----------------------------------------------------------------- spans

    @contextmanager
    def span(
        self,
        name: str,
        *,
        kind: str = "CHAIN",
        input: Any = None,
        attributes: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Iterator[SpanHandle]:
        """Open a span inside the current trace (a trace is created implicitly
        if none is active). Exceptions are recorded and re-raised."""
        trace = _current_trace.get()
        implicit_trace_token = None
        implicit_trace: TraceHandle | None = None
        if trace is None:
            trace = TraceHandle(
                self,
                new_trace_id(),
                name,
                environment=self.environment,
                release=self.release,
            )
            self._exporter.enqueue_trace(trace.to_payload())
            implicit_trace_token = _current_trace.set(trace)
            implicit_trace = trace

        parent = _current_span.get()
        span = SpanHandle(
            tracer=self,
            trace_id=trace.trace_id,
            span_id=new_span_id(),
            parent_span_id=parent.span_id if parent else None,
            name=name,
            kind=kind,
            input=input,
            attributes=attributes,
            model=model,
        )
        span._trace = trace
        span._implicit_trace = implicit_trace
        # Ship the start immediately so the live view shows in-flight work.
        self._exporter.enqueue_span(span.to_payload(partial=True))
        span_token = _current_span.set(span)
        try:
            yield span
        except BaseException as exc:
            span.record_exception(exc)
            raise
        finally:
            _current_span.reset(span_token)
            if implicit_trace_token is not None:
                _current_trace.reset(implicit_trace_token)
            span.end()

    def agent(self, name: str, **kwargs: Any) -> Any:
        """Span for one agent step / run."""
        return self.span(name, kind="AGENT", **kwargs)

    def tool(self, name: str, **kwargs: Any) -> Any:
        """Span for a tool invocation."""
        return self.span(name, kind="TOOL", **kwargs)

    def chain(self, name: str, **kwargs: Any) -> Any:
        """Span for an intermediate pipeline step."""
        return self.span(name, kind="CHAIN", **kwargs)

    def retriever(self, name: str, **kwargs: Any) -> Any:
        """Span for a retrieval / vector-search step."""
        return self.span(name, kind="RETRIEVER", **kwargs)

    def llm(
        self,
        model: str,
        *,
        name: str | None = None,
        messages: list | None = None,
        system: str | None = None,
        input: Any = None,
        prompt_name: str | None = None,
        prompt_revision: str | None = None,
        attributes: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Span for a model call. Pass the request `messages` (and optional
        `system`); record the response with `set_output()` / `set_usage()`."""
        if input is None and (messages is not None or system is not None):
            input = {"messages": messages or []}
            if system is not None:
                input["system"] = system
        merged_attrs = dict(attributes or {})
        if prompt_name:
            merged_attrs["prompt.name"] = prompt_name
        if prompt_revision:
            merged_attrs["prompt.revision"] = prompt_revision
        return self.span(
            name or model,
            kind="LLM",
            input=input,
            model=model,
            attributes=merged_attrs or None,
            **kwargs,
        )

    # ------------------------------------------------------------- decorator

    def observe(
        self,
        name_or_func: Any = None,
        *,
        kind: str = "CHAIN",
        name: str | None = None,
        capture_args: bool = True,
        capture_result: bool = True,
    ) -> Callable:
        """Decorator form: trace a function as a span.

            @tracer.observe(kind="TOOL")
            def search(query: str) -> list: ...

        Works on both sync and async functions.
        """

        def decorate(func: Callable) -> Callable:
            span_name = name or getattr(func, "__name__", "span")

            def build_input(args: tuple, kwargs: dict) -> Any:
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

            if inspect.isasyncgenfunction(func):

                @functools.wraps(func)
                async def async_gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                    span_cm = self.span(span_name, kind=kind, input=build_input(args, kwargs))
                    span = span_cm.__enter__()
                    chunks: list[Any] = []
                    approx_chars = 0
                    all_strings = True
                    truncated = False
                    exc_info: tuple[Any, Any, Any] = (None, None, None)
                    try:
                        async for chunk in func(*args, **kwargs):
                            span.mark_first_token()
                            if capture_result and not truncated:
                                approx_chars, all_strings, truncated = _accumulate_chunk(
                                    chunks, chunk, approx_chars, all_strings
                                )
                            yield chunk
                    except GeneratorExit:
                        raise
                    except BaseException:
                        exc_info = sys.exc_info()
                        raise
                    finally:
                        if capture_result and (chunks or truncated):
                            span.set_output(
                                _finalize_stream_output(chunks, all_strings, truncated)
                            )
                        span_cm.__exit__(*exc_info)

                return async_gen_wrapper

            if inspect.isgeneratorfunction(func):

                @functools.wraps(func)
                def sync_gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                    span_cm = self.span(span_name, kind=kind, input=build_input(args, kwargs))
                    span = span_cm.__enter__()
                    chunks: list[Any] = []
                    approx_chars = 0
                    all_strings = True
                    truncated = False
                    exc_info: tuple[Any, Any, Any] = (None, None, None)
                    try:
                        for chunk in func(*args, **kwargs):
                            span.mark_first_token()
                            if capture_result and not truncated:
                                approx_chars, all_strings, truncated = _accumulate_chunk(
                                    chunks, chunk, approx_chars, all_strings
                                )
                            yield chunk
                    except GeneratorExit:
                        raise
                    except BaseException:
                        exc_info = sys.exc_info()
                        raise
                    finally:
                        if capture_result and (chunks or truncated):
                            span.set_output(
                                _finalize_stream_output(chunks, all_strings, truncated)
                            )
                        span_cm.__exit__(*exc_info)

                return sync_gen_wrapper

            if inspect.iscoroutinefunction(func):

                @functools.wraps(func)
                async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                    with self.span(
                        span_name, kind=kind, input=build_input(args, kwargs)
                    ) as span:
                        result = await func(*args, **kwargs)
                        if capture_result:
                            span.set_output(result)
                        return result

                return async_wrapper

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                with self.span(span_name, kind=kind, input=build_input(args, kwargs)) as span:
                    result = func(*args, **kwargs)
                    if capture_result:
                        span.set_output(result)
                    return result

            return wrapper

        if callable(name_or_func):  # bare @tracer.observe
            return decorate(name_or_func)
        if isinstance(name_or_func, str):
            name = name or name_or_func
        return decorate

    # ---------------------------------------------------------------- scores

    def score(
        self,
        name: str,
        value: float | bool | str,
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
        comment: str | None = None,
        metadata: dict[str, Any] | None = None,
        external_id: str | None = None,
    ) -> None:
        """Record a quality score: a number, a boolean, or a category label.

        Targets the given `trace_id` (and optional `span_id`); without one it
        scores the trace that is currently active. Pass `external_id` to make
        a score idempotent — sending it again updates the earlier value.

            tracer.score("user_feedback", 1, trace_id=saved_trace_id)
        """
        if trace_id is None:
            active = _current_trace.get()
            if active is None:
                logger.warning("agent-tracer: score(%r) outside a trace was dropped", name)
                return
            trace_id = active.trace_id
        payload: dict[str, Any] = {"trace_id": trace_id, "name": name, "value": value}
        if span_id is not None:
            payload["span_id"] = span_id
        if comment is not None:
            redacted_comment = self._prepare_value(comment)
            payload["comment"] = (
                redacted_comment if isinstance(redacted_comment, str) else str(redacted_comment)
            )
        if metadata is not None:
            payload["metadata"] = self._prepare_value(metadata)
        if external_id is not None:
            payload["external_id"] = external_id
        self._exporter.enqueue_score(payload)

    # ------------------------------------------------------- instrumentation

    def instrument_openai(self, client: Any = None) -> Any:
        """Auto-instrument OpenAI `chat.completions.create` and `responses.create`."""
        from .instrument.openai import instrument_openai

        handle = instrument_openai(self, client=client)
        self._instrumentations.append(handle)
        return handle

    def instrument_anthropic(self, client: Any = None) -> Any:
        """Auto-instrument Anthropic `messages.create` and `messages.stream`."""
        from .instrument.anthropic import instrument_anthropic

        handle = instrument_anthropic(self, client=client)
        self._instrumentations.append(handle)
        return handle

    def instrument_google_genai(self, client: Any = None) -> Any:
        """Auto-instrument Google GenAI `models.generate_content[_stream]`."""
        from .instrument.google_genai import instrument_google_genai

        handle = instrument_google_genai(self, client=client)
        self._instrumentations.append(handle)
        return handle

    def uninstrument(self) -> None:
        """Restore all auto-instrumentors registered on this tracer."""
        while self._instrumentations:
            handle = self._instrumentations.pop()
            try:
                handle.uninstrument()
            except Exception:
                pass

    # ----------------------------------------------------------- experiments

    def experiment(self, name: str, **kwargs: Any) -> Any:
        """Run `task` over a dataset and score the results.

        See `agent_tracer.experiments.run_experiment` for the arguments:
        `dataset`, `task`, `evaluators`, `server_evaluators`, `concurrency`,
        `metadata`, `wait`, `timeout`, `ui_base_url`.
        """
        from .experiments import run_experiment

        return run_experiment(self, name, **kwargs)

    async def async_experiment(self, name: str, **kwargs: Any) -> Any:
        """Run an async `task` natively on the caller's event loop over a dataset.

        Accepts the same keyword arguments as `experiment()`.
        """
        from .experiments import async_run_experiment

        return await async_run_experiment(self, name, **kwargs)

    # -------------------------------------------------------------- plumbing

    def _finish_span(self, span: SpanHandle) -> None:
        self._exporter.enqueue_span(span.to_payload())
        # Auto-close only implicit traces; explicit `with tracer.trace(...)`
        # closes in its own `finally:` block so sibling root spans never
        # prematurely mark the trace complete.
        implicit_trace = getattr(span, "_implicit_trace", None)
        if implicit_trace is not None and span.parent_span_id is None:
            implicit_trace.status = "error" if span.status == "error" else "ok"
            self._exporter.enqueue_trace(implicit_trace.to_payload())

    def flush(self, timeout: float = 10.0) -> bool:
        """Block until all queued telemetry has been delivered."""
        return self._exporter.flush(timeout)

    def shutdown(self, timeout: float = 10.0) -> None:
        self._exporter.shutdown(timeout)
        self._api.close()

    def __enter__(self) -> AgentTracer:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown()


_MAX_STREAM_CHUNKS = 2000


def _accumulate_chunk(
    chunks: list[Any], chunk: Any, approx_chars: int, all_strings: bool
) -> tuple[int, bool, bool]:
    """Bounded chunk accumulator for streaming `@observe` generators."""
    if isinstance(chunk, str):
        remaining = MAX_VALUE_BYTES - approx_chars
        if remaining <= 0:
            return approx_chars, all_strings, True
        if len(chunk) > remaining:
            chunks.append(chunk[:remaining])
            return MAX_VALUE_BYTES, all_strings, True
        chunks.append(chunk)
        return approx_chars + len(chunk), all_strings, False

    all_strings = False
    if len(chunks) >= _MAX_STREAM_CHUNKS:
        return approx_chars, all_strings, True
    est = len(repr(chunk))
    if approx_chars + est > MAX_VALUE_BYTES:
        return approx_chars, all_strings, True
    chunks.append(chunk)
    return approx_chars + est, all_strings, False


def _finalize_stream_output(chunks: list[Any], all_strings: bool, truncated: bool) -> Any:
    if all_strings:
        joined = "".join(chunks)
        if truncated:
            return {"_truncated": True, "preview": joined[:MAX_VALUE_BYTES]}
        return joined
    if truncated:
        return {"_truncated": True, "chunks": chunks}
    return chunks


def current_span() -> SpanHandle | None:
    """The span currently active in this task/thread, if any."""
    return _current_span.get()


def current_trace() -> TraceHandle | None:
    """The trace currently active in this task/thread, if any."""
    return _current_trace.get()
