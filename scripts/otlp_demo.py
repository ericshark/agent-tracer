import os

import httpx
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool
from openai import OpenAI
from openinference.instrumentation import using_session
from openinference.instrumentation.langchain import LangChainInstrumentor
from openinference.instrumentation.openai import OpenAIInstrumentor
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

provider = TracerProvider()
sink = InMemorySpanExporter()
provider.add_span_processor(SimpleSpanProcessor(sink))
LangChainInstrumentor().instrument(tracer_provider=provider)
OpenAIInstrumentor().instrument(tracer_provider=provider)


def respond(request):
    return httpx.Response(
        200,
        json=dict(
            id="chatcmpl-demo",
            object="chat.completion",
            model="gpt-4o-mini",
            created=1700000000,
            choices=[
                dict(
                    index=0,
                    finish_reason="tool_calls",
                    message=dict(
                        role="assistant",
                        content=None,
                        tool_calls=[
                            dict(
                                id="call_1",
                                type="function",
                                function=dict(name="weather", arguments='{"city":"Paris"}'),
                            )
                        ],
                    ),
                )
            ],
        ),
    )


client = OpenAI(api_key="unused", http_client=httpx.Client(transport=httpx.MockTransport(respond)))


@tool
def weather(city: str) -> str:
    """Look up weather."""
    raise ValueError("Forecast unavailable")


def agent(question):
    result = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[dict(role="user", content=question)],
        tools=[
            dict(
                type="function",
                function=dict(name="weather", parameters=weather.args_schema.model_json_schema()),
            )
        ],
    )
    call = result.choices[0].message.tool_calls[0]
    import json

    return weather.invoke(json.loads(call.function.arguments))


with using_session("demo-session"):
    try:
        RunnableLambda(agent).invoke("Weather in Paris?")
    except ValueError as exc:
        assert str(exc) == "Forecast unavailable"
batch = encode_spans(sink.get_finished_spans())
for group in batch.resource_spans:
    group.resource.ClearField("attributes")
    for scope in group.scope_spans:
        for span in scope.spans:
            if span.status.message:
                span.status.message = "ValueError: Forecast unavailable"
            for event in span.events:
                for attr in event.attributes:
                    if attr.key == "exception.stacktrace":
                        attr.value.string_value = "ValueError: Forecast unavailable"

payload = batch.SerializeToString()
if os.getenv("FIXTURE_PATH"):
    from pathlib import Path

    Path(os.environ["FIXTURE_PATH"]).write_bytes(payload)
else:
    response = httpx.post(
        os.environ["AGENT_TRACER_BASE_URL"].rstrip("/") + "/v1/traces",
        content=payload,
        timeout=75,
        headers={
            "Content-Type": "application/x-protobuf",
            "Authorization": "Bearer " + os.environ["AGENT_TRACER_API_KEY"],
        },
    )
    response.raise_for_status()
    print("Sent demo-session", response.status_code)
