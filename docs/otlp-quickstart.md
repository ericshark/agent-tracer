# Import a LangChain agent and OpenAI call

Use Python 3.12 in a fresh virtual environment from the repository root. Start the API and create a project write key. Set `AGENT_TRACER_API_KEY` in your shell. Use the API origin for `AGENT_TRACER_BASE_URL`.

```bash
python -m pip install langchain-core==1.9.4 openai==3.69.0 openinference-instrumentation==0.1.86 openinference-instrumentation-langchain==0.1.93 openinference-instrumentation-openai==0.1.80 opentelemetry-sdk==1.46.1 opentelemetry-exporter-otlp-proto-http==1.46.1
export AGENT_TRACER_BASE_URL=http://127.0.0.1:8000
export OPENINFERENCE_HIDE_INPUTS=true OPENINFERENCE_HIDE_OUTPUTS=true
python scripts/otlp_demo.py
```

The [example](../scripts/otlp_demo.py) instruments both libraries, mocks OpenAI locally, and sends one protobuf batch to `/v1/traces`. No model key is needed. Open session **demo-session**. Expand **agent** and select **ChatCompletion** to see the model. Select **weather** and open Error to see the intentional forecast failure.

Keep both hide flags set **before instrumentation** for sensitive workloads. They hide the sample message and tool input. Review exception text, metadata, tool schemas, session IDs and other exporters separately. Agent Tracer stores raw attributes. Use opaque session IDs and filter sensitive attributes before export.

For this synthetic example only, run the following to see the user message in Input and the weather call and arguments in Output.

```bash
OPENINFERENCE_HIDE_INPUTS=false OPENINFERENCE_HIDE_OUTPUTS=false python scripts/otlp_demo.py
```

For ongoing export, use the same instrumentors and provider with the following processor in place of the demo's in-memory sink and manual upload.

```python
import os
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
    endpoint=os.environ["AGENT_TRACER_BASE_URL"].rstrip("/") + "/v1/traces",
    headers={"Authorization": "Bearer " + os.environ["AGENT_TRACER_API_KEY"]},
)))
```

Use `using_session` as in the demo and flush the provider before exiting. For GenAI spans, the importer also recognizes `gen_ai.conversation.id` and text and tool calls in message parts. The inspector shows the first output choice. Inspect Attributes for the full export and unsupported parts. Tool execution and multimodal replay are outside this example.

To regenerate the integration fixture, set `FIXTURE_PATH=server/tests/fixtures/langchain-openai.pb` on the synthetic unhidden command. This writes the sanitized batch locally and skips upload. Run `python -m pytest tests/test_otlp.py` from server with the project dependencies.
