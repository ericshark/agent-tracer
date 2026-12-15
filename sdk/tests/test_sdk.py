import asyncio

import pytest
from agent_tracer import AgentTracer, current_span, current_trace


class CapturingExporter:
    """Test double that records everything the tracer would ship."""

    def __init__(self):
        self.spans = []
        self.traces = []
        self.scores = []

    def enqueue_span(self, payload):
        self.spans.append(payload)

    def enqueue_trace(self, payload):
        self.traces.append(payload)

    def enqueue_score(self, payload):
        self.scores.append(payload)

    def flush(self, timeout=10.0):
        return True

    def shutdown(self, timeout=10.0):
        pass

    def completed_spans(self):
        return [s for s in self.spans if s["status"] != "running"]


@pytest.fixture
def tracer_and_exporter():
    exporter = CapturingExporter()
    return AgentTracer(exporter=exporter), exporter


def test_trace_and_nested_spans(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.trace("run", session_id="s-1", metadata={"env": "test"}):
        with tracer.agent("router"):
            msgs = [{"role": "user", "content": "hi"}]
            with tracer.llm(model="claude-opus-5", messages=msgs) as llm:
                llm.set_output("hello").set_usage(input_tokens=10, output_tokens=5)
            with tracer.tool("search", input={"q": "docs"}) as tool:
                tool.set_output([1, 2, 3])

    completed = exporter.completed_spans()
    assert [s["name"] for s in completed] == ["claude-opus-5", "search", "router"]

    llm_span, tool_span, agent_span_payload = completed
    assert llm_span["kind"] == "LLM"
    assert llm_span["model"] == "claude-opus-5"
    assert llm_span["input"] == {"messages": [{"role": "user", "content": "hi"}]}
    assert llm_span["output"] == "hello"
    assert llm_span["input_tokens"] == 10
    assert llm_span["parent_span_id"] == agent_span_payload["span_id"]

    assert tool_span["kind"] == "TOOL"
    assert tool_span["parent_span_id"] == agent_span_payload["span_id"]

    assert agent_span_payload["parent_span_id"] is None
    trace_ids = {s["trace_id"] for s in completed}
    assert len(trace_ids) == 1

    # Trace lifecycle: initial record, root-span close, context-exit close.
    assert exporter.traces[0]["name"] == "run"
    assert exporter.traces[0]["session_id"] == "s-1"
    assert exporter.traces[-1]["status"] == "ok"


def test_span_start_shipped_immediately(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.span("outer"):
        running = [s for s in exporter.spans if s["status"] == "running"]
        assert len(running) == 1
        assert running[0]["name"] == "outer"


def test_exception_recorded_and_reraised(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with pytest.raises(ValueError, match="kaboom"), tracer.trace("failing-run"):
        with tracer.tool("broken"):
            raise ValueError("kaboom")

    span = exporter.completed_spans()[0]
    assert span["status"] == "error"
    assert span["error"]["type"] == "ValueError"
    assert span["error"]["message"] == "kaboom"
    assert "ValueError: kaboom" in span["error"]["stacktrace"]
    assert exporter.traces[-1]["status"] == "error"


def test_implicit_trace_created(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.tool("standalone") as span:
        assert current_trace() is not None
        assert current_span() is span
    assert current_trace() is None

    assert len(exporter.traces) >= 2  # created + closed
    assert exporter.traces[0]["name"] == "standalone"
    assert exporter.traces[-1]["status"] == "ok"
    assert exporter.completed_spans()[0]["parent_span_id"] is None


def test_observe_decorator_sync(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe(kind="TOOL")
    def lookup(city: str, units: str = "C"):
        return {"temp": 21, "city": city}

    assert lookup("Paris") == {"temp": 21, "city": "Paris"}
    span = exporter.completed_spans()[0]
    assert span["name"] == "lookup"
    assert span["kind"] == "TOOL"
    assert span["input"] == {"city": "Paris", "units": "C"}
    assert span["output"] == {"temp": 21, "city": "Paris"}


def test_observe_decorator_async(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe(kind="AGENT", name="pipeline")
    async def run(x: int):
        await asyncio.sleep(0)
        return x * 2

    assert asyncio.run(run(21)) == 42
    span = exporter.completed_spans()[0]
    assert span["name"] == "pipeline"
    assert span["kind"] == "AGENT"
    assert span["output"] == 42


def test_observe_decorator_captures_errors(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe
    def explode():
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError):
        explode()
    span = exporter.completed_spans()[0]
    assert span["status"] == "error"
    assert span["error"]["type"] == "RuntimeError"


def test_events_and_attributes(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.span("step") as span:
        span.set_attribute("retry", 2)
        span.add_event("cache.miss", {"key": "abc"})
    payload = exporter.completed_spans()[0]
    assert payload["attributes"] == {"retry": 2}
    assert payload["events"][0]["name"] == "cache.miss"
    assert payload["events"][0]["attributes"] == {"key": "abc"}


def test_oversized_values_truncated(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.span("big") as span:
        span.set_output("y" * 200_000)
    payload = exporter.completed_spans()[0]
    assert payload["output"]["_truncated"] is True


def test_unserializable_values_survive(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    class Weird:
        def __repr__(self):
            return "<weird object>"

    with tracer.span("odd") as span:
        span.set_output({"obj": Weird()})
    payload = exporter.completed_spans()[0]
    assert payload["output"]["obj"] == "<weird object>"


def test_disabled_without_api_key(monkeypatch):
    monkeypatch.delenv("AGENT_TRACER_API_KEY", raising=False)
    tracer = AgentTracer()  # no key → no-op, must not raise
    with tracer.trace("run"), tracer.span("noop") as span:
        span.set_output("fine")
    assert tracer.flush() is True


def test_ids_are_w3c_format(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.span("x"):
        pass
    span = exporter.completed_spans()[0]
    assert len(span["trace_id"]) == 32
    assert len(span["span_id"]) == 16
    int(span["trace_id"], 16)
    int(span["span_id"], 16)


def test_threaded_spans_do_not_leak_context(tracer_and_exporter):
    import threading

    tracer, exporter = tracer_and_exporter
    results = {}

    def worker(name):
        with tracer.span(name):
            results[name] = current_span().name

    threads = [threading.Thread(target=worker, args=(f"t{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == {f"t{i}": f"t{i}" for i in range(4)}
    # each thread created its own implicit trace
    trace_ids = {s["trace_id"] for s in exporter.completed_spans()}
    assert len(trace_ids) == 4


def test_trace_dimensions_and_extended_usage():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter, environment="staging", release="1.2.3")
    with tracer.trace("run", user_id="u-1", tags=["beta"]):
        with tracer.llm(model="claude-opus-5-5", messages=[]) as llm:
            llm.mark_first_token()
            llm.set_usage(
                input_tokens=10, output_tokens=5, cache_read_tokens=100, reasoning_tokens=3
            )
    trace = exporter.traces[-1]
    assert trace["user_id"] == "u-1" and trace["tags"] == ["beta"]
    assert trace["environment"] == "staging" and trace["release"] == "1.2.3"
    span = exporter.spans[-1]
    assert span["cache_read_tokens"] == 100 and span["reasoning_tokens"] == 3
    assert span["ttft_ms"] is not None and span["ttft_ms"] >= 0


def test_scores_target_span_trace_or_explicit_ids(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    tracer.score("dropped", 1)  # no active trace: ignored, never raises
    with tracer.trace("run") as trace:
        with tracer.tool("search") as span:
            span.score("relevance", 0.7, comment="ok")
        trace.score("resolved", True)
        tracer.score("tone", "friendly")
    tracer.score("feedback", 1, trace_id="a" * 32, external_id="fb-1")

    by_name = {s["name"]: s for s in exporter.scores}
    assert set(by_name) == {"relevance", "resolved", "tone", "feedback"}
    assert by_name["relevance"]["span_id"] == span.span_id
    assert by_name["relevance"]["comment"] == "ok"
    assert "span_id" not in by_name["resolved"] and by_name["resolved"]["value"] is True
    assert by_name["tone"]["trace_id"] == trace.trace_id
    assert by_name["feedback"]["external_id"] == "fb-1"


def test_sibling_root_spans_do_not_prematurely_close_explicit_trace(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.trace("multi-step"):
        with tracer.span("step-1"):
            pass
        # Explicit trace must still be open (no "ok" trace event emitted yet).
        assert all(t.get("status") != "ok" for t in exporter.traces)
        with tracer.span("step-2"):
            pass
        assert all(t.get("status") != "ok" for t in exporter.traces)
    assert exporter.traces[-1]["status"] == "ok"


def test_tracer_context_manager_calls_shutdown():
    shutdown_called = False

    class TrackedExporter(CapturingExporter):
        def shutdown(self, timeout=10.0):
            nonlocal shutdown_called
            shutdown_called = True

    with AgentTracer(exporter=TrackedExporter()) as tracer:
        with tracer.span("inside"):
            pass
    assert shutdown_called is True


def test_observe_sync_generator_streams_ttft_and_closes_on_finish(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe(kind="LLM", name="stream-chat")
    def generate(prompt: str):
        yield "hello "
        yield prompt

    gen = generate("world")
    # Span is not finished while iterating
    first = next(gen)
    assert first == "hello "
    assert exporter.completed_spans() == []
    rest = list(gen)
    assert rest == ["world"]

    span = exporter.completed_spans()[0]
    assert span["name"] == "stream-chat"
    assert span["kind"] == "LLM"
    assert span["input"] == {"prompt": "world"}
    assert span["output"] == "hello world"
    assert span["ttft_ms"] is not None and span["ttft_ms"] >= 0
    assert span["status"] == "ok"


def test_observe_async_generator_streams_and_captures_errors(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe(kind="LLM")
    async def astream(n: int):
        for i in range(n):
            await asyncio.sleep(0)
            yield f"tok{i}-"

    @tracer.observe(kind="LLM")
    async def afailing():
        yield "partial"
        raise ValueError("stream broke")

    async def run():
        out = [chunk async for chunk in astream(3)]
        assert out == ["tok0-", "tok1-", "tok2-"]
        with pytest.raises(ValueError, match="stream broke"):
            async for _ in afailing():
                pass

    asyncio.run(run())
    ok_span, err_span = exporter.completed_spans()
    assert ok_span["output"] == "tok0-tok1-tok2-"
    assert ok_span["ttft_ms"] is not None
    assert err_span["status"] == "error"
    assert err_span["error"]["type"] == "ValueError"
    assert err_span["output"] == "partial"


def test_observe_generator_early_break_closes_cleanly_and_bounds_output(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter

    @tracer.observe(kind="CHAIN")
    def big_stream():
        for _ in range(100):
            yield "x" * 2000

    out = []
    for chunk in big_stream():
        out.append(chunk)
        if len(out) == 40:
            break

    span = exporter.completed_spans()[0]
    assert span["status"] == "ok"
    assert span["output"]["_truncated"] is True
    assert span["ttft_ms"] is not None


def test_trace_git_test_results_and_span_prompt_linkage(tracer_and_exporter):
    tracer, exporter = tracer_and_exporter
    with tracer.trace("duel-run") as trace:
        trace.set_git_info(
            branch="worktree/fix-1",
            base_branch="main",
            commit_sha="1234567",
            patch="diff --git a/a.py b/a.py\n+ok\n",
            files_changed=1,
            additions=1,
            deletions=0,
        )
        trace.set_test_results(
            status="passed",
            passed=8,
            failed=0,
            coverage_pct=91.5,
            command="pytest",
        )
        with tracer.llm(
            model="claude-sonnet-5",
            messages=[{"role": "user", "content": "fix test"}],
            prompt_name="coder",
            prompt_revision="v3",
        ) as llm:
            llm.set_output("fixed")

    final_trace = exporter.traces[-1]
    assert final_trace["git"]["branch"] == "worktree/fix-1"
    assert final_trace["git"]["files_changed"] == 1
    assert final_trace["test_results"]["status"] == "passed"
    assert final_trace["test_results"]["passed"] == 8
    assert final_trace["test_results"]["coverage_pct"] == 91.5

    llm_span = exporter.completed_spans()[0]
    assert llm_span["attributes"]["prompt.name"] == "coder"
    assert llm_span["attributes"]["prompt.revision"] == "v3"
