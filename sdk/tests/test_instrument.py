import asyncio
from types import SimpleNamespace

from agent_tracer import (
    AgentTracer,
    AgentTracerCallbackHandler,
    instrument_mcp_tool,
)


class CapturingExporter:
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


# ------------------------------------------------------------------ OpenAI


def _make_fake_openai_sync():
    class FakeCompletions:
        def create(self, **kwargs):
            if kwargs.get("stream"):
                chunks = [
                    SimpleNamespace(
                        model="gpt-4.1",
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="Hel", tool_calls=None)
                            )
                        ],
                        usage=None,
                    ),
                    SimpleNamespace(
                        model="gpt-4.1",
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(
                                    content="lo",
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id="call_1",
                                            type="function",
                                            function=SimpleNamespace(
                                                name="search", arguments='{"q":'
                                            ),
                                        )
                                    ],
                                )
                            )
                        ],
                        usage=None,
                    ),
                    SimpleNamespace(
                        model="gpt-4.1",
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(
                                    content=None,
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id=None,
                                            type="function",
                                            function=SimpleNamespace(
                                                name=None, arguments='"docs"}'
                                            ),
                                        )
                                    ],
                                )
                            )
                        ],
                        usage=SimpleNamespace(
                            prompt_tokens=100,
                            completion_tokens=20,
                            prompt_tokens_details=SimpleNamespace(cached_tokens=40),
                        ),
                    ),
                ]
                return iter(chunks)
            return SimpleNamespace(
                model="gpt-4.1",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            role="assistant",
                            content="Checking...",
                            tool_calls=[
                                SimpleNamespace(
                                    id="call_abc",
                                    type="function",
                                    function=SimpleNamespace(
                                        name="lookup", arguments='{"id": 1}'
                                    ),
                                )
                            ],
                        )
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=120,
                    completion_tokens=30,
                    prompt_tokens_details=SimpleNamespace(cached_tokens=20),
                ),
            )

    class FakeResponses:
        def create(self, **kwargs):
            return SimpleNamespace(
                model="gpt-4.1",
                output_text="Done.",
                output=[],
                usage=SimpleNamespace(
                    input_tokens=50,
                    output_tokens=10,
                    input_tokens_details=SimpleNamespace(cached_tokens=10),
                ),
            )

    return SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions()),
        responses=FakeResponses(),
    )


def _make_fake_openai_async():
    class FakeAsyncCompletions:
        async def create(self, **kwargs):
            if kwargs.get("stream"):
                async def _gen():
                    yield SimpleNamespace(
                        model="gpt-4.1-mini",
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="Hi ", tool_calls=None)
                            )
                        ],
                        usage=None,
                    )
                    yield SimpleNamespace(
                        model="gpt-4.1-mini",
                        choices=[
                            SimpleNamespace(
                                delta=SimpleNamespace(content="there", tool_calls=None)
                            )
                        ],
                        usage=SimpleNamespace(prompt_tokens=30, completion_tokens=5),
                    )

                return _gen()
            return SimpleNamespace(
                model="gpt-4.1-mini",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(role="assistant", content="Pong", tool_calls=None)
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=15, completion_tokens=3),
            )

    return SimpleNamespace(chat=SimpleNamespace(completions=FakeAsyncCompletions()))


def test_instrument_openai_sync_streaming_responses_idempotency_and_uninstrument():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)
    client = _make_fake_openai_sync()

    handle1 = tracer.instrument_openai(client)
    handle2 = tracer.instrument_openai(client)  # idempotent: must not double-wrap
    assert handle1 is handle2

    # 1. Sync non-streaming chat completion
    client.chat.completions.create(
        model="gpt-4.1", messages=[{"role": "user", "content": "check order 1"}]
    )
    span = exporter.completed_spans()[-1]
    assert span["kind"] == "LLM" and span["model"] == "gpt-4.1"
    assert span["input"]["messages"] == [{"role": "user", "content": "check order 1"}]
    assert span["output"]["content"] == "Checking..."
    assert span["output"]["tool_calls"][0]["function"]["name"] == "lookup"
    assert span["input_tokens"] == 100  # 120 prompt - 20 cached
    assert span["cache_read_tokens"] == 20
    assert span["output_tokens"] == 30

    # 2. Sync streaming chat completion
    stream = client.chat.completions.create(
        model="gpt-4.1", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    chunks = list(stream)
    assert len(chunks) == 3
    stream_span = exporter.completed_spans()[-1]
    assert stream_span["ttft_ms"] is not None and stream_span["ttft_ms"] >= 0
    assert stream_span["output"]["content"] == "Hello"
    assert stream_span["output"]["tool_calls"][0]["function"] == {
        "name": "search",
        "arguments": '{"q":"docs"}',
    }
    assert stream_span["input_tokens"] == 60  # 100 - 40 cached
    assert stream_span["cache_read_tokens"] == 40
    assert stream_span["output_tokens"] == 20

    # 3. Responses API
    client.responses.create(model="gpt-4.1", input="hello", instructions="be brief")
    resp_span = exporter.completed_spans()[-1]
    assert resp_span["output"] == {"role": "assistant", "content": "Done."}
    assert resp_span["input_tokens"] == 40 and resp_span["cache_read_tokens"] == 10

    # 4. Uninstrument restores original methods cleanly
    count_before = len(exporter.completed_spans())
    handle1.uninstrument()
    client.chat.completions.create(model="gpt-4.1", messages=[])
    assert len(exporter.completed_spans()) == count_before


def test_instrument_openai_async_and_streaming():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)
    client = _make_fake_openai_async()
    tracer.instrument_openai(client)

    async def run():
        await client.chat.completions.create(
            model="gpt-4.1-mini", messages=[{"role": "user", "content": "ping"}]
        )
        stream = await client.chat.completions.create(
            model="gpt-4.1-mini", messages=[{"role": "user", "content": "hi"}], stream=True
        )
        collected = [c async for c in stream]
        assert len(collected) == 2

    asyncio.run(run())
    non_stream, streamed = exporter.completed_spans()
    assert non_stream["output"] == {"role": "assistant", "content": "Pong"}
    assert streamed["output"] == {"role": "assistant", "content": "Hi there"}
    assert streamed["ttft_ms"] is not None
    assert streamed["input_tokens"] == 30 and streamed["output_tokens"] == 5


# --------------------------------------------------------------- Anthropic


def _make_fake_anthropic_sync():
    class FakeStreamManager:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        @property
        def text_stream(self):
            yield "Part 1 "
            yield "Part 2"

        def get_final_message(self):
            return SimpleNamespace(
                model="claude-sonnet-5",
                role="assistant",
                content=[SimpleNamespace(type="text", text="Part 1 Part 2")],
                usage=SimpleNamespace(
                    input_tokens=40,
                    output_tokens=12,
                    cache_read_input_tokens=200,
                    cache_creation_input_tokens=50,
                ),
            )

    class FakeMessages:
        def create(self, **kwargs):
            return SimpleNamespace(
                model="claude-sonnet-5",
                role="assistant",
                content=[
                    SimpleNamespace(type="text", text="Let me check."),
                    SimpleNamespace(
                        type="tool_use", id="tu_1", name="get_weather", input={"city": "NYC"}
                    ),
                ],
                usage=SimpleNamespace(
                    input_tokens=80,
                    output_tokens=25,
                    cache_read_input_tokens=300,
                    cache_creation_input_tokens=100,
                ),
            )

        def stream(self, **kwargs):
            return FakeStreamManager()

    return SimpleNamespace(messages=FakeMessages())


def _make_fake_anthropic_async():
    class FakeAsyncStreamManager:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def __aiter__(self):
            async def _events():
                yield SimpleNamespace(
                    type="message_start",
                    message=SimpleNamespace(
                        model="claude-opus-5",
                        usage=SimpleNamespace(
                            input_tokens=22,
                            cache_read_input_tokens=10,
                            cache_creation_input_tokens=5,
                        ),
                    ),
                )
                yield SimpleNamespace(
                    type="content_block_delta",
                    delta=SimpleNamespace(type="text_delta", text="Async "),
                )
                yield SimpleNamespace(
                    type="content_block_delta",
                    delta=SimpleNamespace(type="text_delta", text="reply"),
                )
                yield SimpleNamespace(
                    type="message_delta",
                    usage=SimpleNamespace(output_tokens=9),
                )

            return _events()

    class FakeAsyncMessages:
        async def create(self, **kwargs):
            return SimpleNamespace(
                model="claude-opus-5",
                role="assistant",
                content=[SimpleNamespace(type="text", text="OK")],
                usage=SimpleNamespace(input_tokens=10, output_tokens=2),
            )

        def stream(self, **kwargs):
            return FakeAsyncStreamManager()

    return SimpleNamespace(messages=FakeAsyncMessages())


def test_instrument_anthropic_sync_and_async():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)
    client = _make_fake_anthropic_sync()
    handle = tracer.instrument_anthropic(client)
    assert tracer.instrument_anthropic(client) is handle

    client.messages.create(
        model="claude-sonnet-5",
        system="Be concise",
        messages=[{"role": "user", "content": "Weather?"}],
    )
    span = exporter.completed_spans()[-1]
    assert span["input"] == {
        "messages": [{"role": "user", "content": "Weather?"}],
        "system": "Be concise",
    }
    assert span["output"]["content"] == "Let me check."
    assert span["output"]["tool_calls"][0]["name"] == "get_weather"
    assert span["input_tokens"] == 80
    assert span["output_tokens"] == 25
    assert span["cache_read_tokens"] == 300
    assert span["cache_creation_tokens"] == 100

    with client.messages.stream(
        model="claude-sonnet-5", messages=[{"role": "user", "content": "Stream"}]
    ) as stream:
        text = "".join(stream.text_stream)
    assert text == "Part 1 Part 2"
    stream_span = exporter.completed_spans()[-1]
    assert stream_span["ttft_ms"] is not None
    assert stream_span["output"] == {"role": "assistant", "content": "Part 1 Part 2"}
    assert stream_span["cache_read_tokens"] == 200
    assert stream_span["cache_creation_tokens"] == 50

    async_client = _make_fake_anthropic_async()
    tracer.instrument_anthropic(async_client)

    async def run_async():
        await async_client.messages.create(model="claude-opus-5", messages=[])
        async with async_client.messages.stream(model="claude-opus-5", messages=[]) as s:
            events = [e async for e in s]
            assert len(events) == 4

    asyncio.run(run_async())
    async_stream_span = exporter.completed_spans()[-1]
    assert async_stream_span["output"] == {"role": "assistant", "content": "Async reply"}
    assert async_stream_span["ttft_ms"] is not None
    assert async_stream_span["input_tokens"] == 22
    assert async_stream_span["output_tokens"] == 9
    assert async_stream_span["cache_read_tokens"] == 10
    assert async_stream_span["cache_creation_tokens"] == 5

    tracer.uninstrument()
    before = len(exporter.completed_spans())
    client.messages.create(model="claude-sonnet-5", messages=[])
    assert len(exporter.completed_spans()) == before


# ----------------------------------------------------------- Google GenAI


def test_instrument_google_genai_sync_async_and_streaming():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)

    class FakeModels:
        def generate_content(self, *, model, contents, config=None):
            return SimpleNamespace(
                model_version=model,
                text="Gemini reply",
                candidates=[],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=90,
                    candidates_token_count=15,
                    cached_content_token_count=30,
                    thoughts_token_count=7,
                ),
            )

        def generate_content_stream(self, *, model, contents, config=None):
            yield SimpleNamespace(text="Gem", candidates=[], usage_metadata=None)
            yield SimpleNamespace(
                text="ini",
                candidates=[],
                usage_metadata=SimpleNamespace(prompt_token_count=20, candidates_token_count=4),
            )

    class FakeAsyncModels:
        async def generate_content(self, *, model, contents, config=None):
            return SimpleNamespace(
                model_version=model,
                text="Async Gemini",
                candidates=[],
                usage_metadata=SimpleNamespace(prompt_token_count=12, candidates_token_count=3),
            )

        async def generate_content_stream(self, *, model, contents, config=None):
            async def _gen():
                yield SimpleNamespace(text="A", candidates=[], usage_metadata=None)
                yield SimpleNamespace(text="B", candidates=[], usage_metadata=None)

            return _gen()

    client = SimpleNamespace(
        models=FakeModels(),
        aio=SimpleNamespace(models=FakeAsyncModels()),
    )
    handle = tracer.instrument_google_genai(client)
    assert tracer.instrument_google_genai(client) is handle

    client.models.generate_content(model="gemini-2.5-pro", contents="Hi")
    span = exporter.completed_spans()[-1]
    assert span["model"] == "gemini-2.5-pro"
    assert span["output"] == {"role": "assistant", "content": "Gemini reply"}
    assert span["input_tokens"] == 60  # 90 - 30 cached
    assert span["cache_read_tokens"] == 30
    assert span["reasoning_tokens"] == 7
    assert span["output_tokens"] == 15

    chunks = list(client.models.generate_content_stream(model="gemini-2.5-flash", contents="Go"))
    assert len(chunks) == 2
    s_span = exporter.completed_spans()[-1]
    assert s_span["output"] == {"role": "assistant", "content": "Gemini"}
    assert s_span["ttft_ms"] is not None

    async def run_async():
        await client.aio.models.generate_content(model="gemini-2.5-pro", contents="Hi")
        stream = await client.aio.models.generate_content_stream(
            model="gemini-2.5-flash", contents="Go"
        )
        items = [c async for c in stream]
        assert len(items) == 2

    asyncio.run(run_async())
    assert exporter.completed_spans()[-2]["output"] == {
        "role": "assistant",
        "content": "Async Gemini",
    }
    assert exporter.completed_spans()[-1]["output"] == {"role": "assistant", "content": "AB"}
    assert exporter.completed_spans()[-1]["ttft_ms"] is not None

    handle.uninstrument()
    before = len(exporter.completed_spans())
    client.models.generate_content(model="gemini-2.5-pro", contents="Hi")
    assert len(exporter.completed_spans()) == before


# ---------------------------------------------- LangChain callbacks & MCP


def test_langchain_callback_handler_builds_nested_tree_and_records_ttft():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)
    cb = AgentTracerCallbackHandler(tracer)

    cb.on_chain_start({"name": "SupportAgent"}, {"question": "refund?"}, run_id="r-chain")
    cb.on_chat_model_start(
        {"id": ["ChatOpenAI"]},
        [[SimpleNamespace(type="human", content="refund?")]],
        run_id="r-llm",
        parent_run_id="r-chain",
        invocation_params={"model": "gpt-4.1"},
    )
    cb.on_llm_new_token("Yes", run_id="r-llm")
    cb.on_llm_end(
        SimpleNamespace(
            generations=[[SimpleNamespace(text="Yes, within 30 days.")]],
            llm_output={"token_usage": {"prompt_tokens": 25, "completion_tokens": 6}},
        ),
        run_id="r-llm",
    )
    cb.on_tool_start({"name": "policy_lookup"}, "refund", run_id="r-tool", parent_run_id="r-chain")
    cb.on_tool_end({"window_days": 30}, run_id="r-tool")
    cb.on_retriever_start(
        {"name": "docs"}, "refund policy", run_id="r-ret", parent_run_id="r-chain"
    )
    cb.on_retriever_error(RuntimeError("index offline"), run_id="r-ret")
    cb.on_chain_end({"answer": "Yes, within 30 days."}, run_id="r-chain")

    by_name = {s["name"]: s for s in exporter.completed_spans()}
    chain_span = by_name["SupportAgent"]
    llm_span = by_name["gpt-4.1"]
    tool_span = by_name["policy_lookup"]
    ret_span = by_name["docs"]

    assert chain_span["kind"] == "AGENT" and chain_span["parent_span_id"] is None
    assert llm_span["parent_span_id"] == chain_span["span_id"]
    assert llm_span["ttft_ms"] is not None
    assert llm_span["input_tokens"] == 25 and llm_span["output_tokens"] == 6
    assert tool_span["parent_span_id"] == chain_span["span_id"] and tool_span["kind"] == "TOOL"
    assert ret_span["status"] == "error" and ret_span["error"]["type"] == "RuntimeError"
    assert len({s["trace_id"] for s in exporter.completed_spans()}) == 1


def test_instrument_mcp_tool_sync_and_async():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter)

    @instrument_mcp_tool(tracer)
    def read_ticket(ticket_id: int) -> dict:
        return {"id": ticket_id, "status": "open"}

    @instrument_mcp_tool(tracer, "async_search")
    async def search(query: str) -> list:
        await asyncio.sleep(0)
        return [query]

    assert read_ticket(7) == {"id": 7, "status": "open"}
    assert asyncio.run(search("billing")) == ["billing"]

    sync_span, async_span = exporter.completed_spans()
    assert sync_span["kind"] == "TOOL" and sync_span["attributes"] == {"mcp.tool": "read_ticket"}
    assert sync_span["input"] == {"ticket_id": 7}
    assert async_span["name"] == "async_search"
    assert async_span["attributes"] == {"mcp.tool": "async_search"}
    assert async_span["output"] == ["billing"]
