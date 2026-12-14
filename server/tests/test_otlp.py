import gzip
import uuid

from app.config import get_settings
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span as OtlpSpan
from opentelemetry.proto.trace.v1.trace_pb2 import Status as OtlpStatus


def auth(api_key: str) -> dict:
    return {"Authorization": f"Bearer {api_key}"}


def otlp_payload(trace_id: str, span_id: str) -> dict:
    """A representative OTLP/HTTP JSON export with OpenInference attributes."""
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "my-agent"}}]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "openinference.instrumentation"},
                        "spans": [
                            {
                                "traceId": trace_id,
                                "spanId": span_id,
                                "name": "ChatCompletion",
                                "kind": 3,
                                "startTimeUnixNano": "1754300000000000000",
                                "endTimeUnixNano": "1754300002500000000",
                                "status": {"code": 1},
                                "attributes": [
                                    {
                                        "key": "openinference.span.kind",
                                        "value": {"stringValue": "LLM"},
                                    },
                                    {
                                        "key": "llm.model_name",
                                        "value": {"stringValue": "claude-sonnet-5"},
                                    },
                                    {
                                        "key": "llm.token_count.prompt",
                                        "value": {"intValue": "230"},
                                    },
                                    {
                                        "key": "llm.token_count.completion",
                                        "value": {"intValue": "120"},
                                    },
                                    {
                                        "key": "input.value",
                                        "value": {
                                            "stringValue": (
                                                '{"messages": [{"role": "user",'
                                                ' "content": "summarize"}]}'
                                            )
                                        },
                                    },
                                    {
                                        "key": "input.mime_type",
                                        "value": {"stringValue": "application/json"},
                                    },
                                    {
                                        "key": "output.value",
                                        "value": {"stringValue": "A summary."},
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }


async def test_otlp_ingest_maps_openinference(user_client, project, api_key):
    client, headers, _user = user_client
    trace_id = uuid.uuid4().hex
    response = await client.post(
        "/v1/traces", json=otlp_payload(trace_id, "ab" * 8), headers=auth(api_key)
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"partialSuccess": {}}

    listed = await client.get(f"/api/projects/{project['id']}/traces", headers=headers)
    trace = listed.json()["items"][0]
    assert trace["llm_call_count"] == 1
    assert trace["input_tokens"] == 230

    detail = await client.get(f"/api/traces/{trace['id']}", headers=headers)
    span = detail.json()["spans"][0]
    assert span["kind"] == "LLM"
    assert span["model"] == "claude-sonnet-5"
    assert span["input"] == {"messages": [{"role": "user", "content": "summarize"}]}
    assert span["output"] == "A summary."
    assert span["duration_ms"] == 2500.0
    # cost derived from the pricing table
    assert span["cost_usd"] is not None


async def test_otlp_exception_event_maps_to_error(user_client, project, api_key):
    client, headers, _user = user_client
    trace_id = uuid.uuid4().hex
    payload = otlp_payload(trace_id, "cd" * 8)
    span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    span["status"] = {"code": 2, "message": "boom"}
    span["events"] = [
        {
            "name": "exception",
            "timeUnixNano": "1754300001000000000",
            "attributes": [
                {"key": "exception.type", "value": {"stringValue": "ValueError"}},
                {"key": "exception.message", "value": {"stringValue": "bad input"}},
            ],
        }
    ]
    await client.post("/v1/traces", json=payload, headers=auth(api_key))

    listed = await client.get(f"/api/projects/{project['id']}/traces?status=error", headers=headers)
    trace = listed.json()["items"][0]
    detail = await client.get(f"/api/traces/{trace['id']}", headers=headers)
    span_out = detail.json()["spans"][0]
    assert span_out["status"] == "error"
    assert span_out["error_type"] == "ValueError"
    assert span_out["error_message"] == "bad input"


async def test_otlp_rejects_malformed_body(client, api_key):
    response = await client.post(
        "/v1/traces",
        content=b"not json",
        headers={**auth(api_key), "Content-Type": "application/json"},
    )
    assert response.status_code == 400


async def test_otlp_protobuf_and_resource_attributes(user_client, project, api_key):
    client, headers, _ = user_client
    trace_bytes = uuid.uuid4().bytes
    root_bytes = uuid.uuid4().bytes[:8]
    child_bytes = uuid.uuid4().bytes[:8]

    req = ExportTraceServiceRequest()
    rs = req.resource_spans.add()
    rs.resource.attributes.extend(
        [
            KeyValue(key="service.name", value=AnyValue(string_value="billing-agent")),
            KeyValue(key="service.version", value=AnyValue(string_value="2.4.1")),
            KeyValue(key="deployment.environment.name", value=AnyValue(string_value="staging")),
        ]
    )
    ss = rs.scope_spans.add()

    root = ss.spans.add(
        trace_id=trace_bytes,
        span_id=root_bytes,
        name="run-agent",
        start_time_unix_nano=1754300000000000000,
        end_time_unix_nano=1754300003000000000,
        status=OtlpStatus(code=OtlpStatus.STATUS_CODE_OK),
    )
    root.attributes.append(
        KeyValue(key="gen_ai.operation.name", value=AnyValue(string_value="invoke_agent"))
    )

    llm = ss.spans.add(
        trace_id=trace_bytes,
        span_id=child_bytes,
        parent_span_id=root_bytes,
        name="chat claude-sonnet-5",
        start_time_unix_nano=1754300000100000000,
        end_time_unix_nano=1754300001500000000,
        status=OtlpStatus(code=OtlpStatus.STATUS_CODE_OK),
    )
    llm.attributes.extend(
        [
            KeyValue(key="gen_ai.operation.name", value=AnyValue(string_value="chat")),
            KeyValue(key="gen_ai.system", value=AnyValue(string_value="anthropic")),
            KeyValue(key="gen_ai.request.model", value=AnyValue(string_value="claude-sonnet-5")),
            KeyValue(key="gen_ai.usage.input_tokens", value=AnyValue(int_value=150)),
            KeyValue(key="gen_ai.usage.output_tokens", value=AnyValue(int_value=45)),
            KeyValue(key="gen_ai.usage.cache_read_input_tokens", value=AnyValue(int_value=500)),
            KeyValue(key="gen_ai.usage.cache_creation_input_tokens", value=AnyValue(int_value=100)),
        ]
    )

    resp = await client.post(
        "/v1/traces",
        content=req.SerializeToString(),
        headers={**auth(api_key), "Content-Type": "application/x-protobuf"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/x-protobuf")
    # Response must parse cleanly as ExportTraceServiceResponse
    parsed_resp = ExportTraceServiceResponse()
    parsed_resp.ParseFromString(resp.content)

    listed = await client.get(
        f"/api/projects/{project['id']}/traces?environment=staging", headers=headers
    )
    traces = listed.json()["items"]
    assert len(traces) == 1
    trace = traces[0]
    assert trace["release"] == "2.4.1"
    assert trace["environment"] == "staging"

    detail = (await client.get(f"/api/traces/{trace['id']}", headers=headers)).json()
    assert detail["meta"]["service.name"] == "billing-agent"
    by_name = {s["name"]: s for s in detail["spans"]}
    assert by_name["run-agent"]["kind"] == "AGENT"
    llm_span = by_name["chat claude-sonnet-5"]
    assert llm_span["kind"] == "LLM"
    assert llm_span["parent_span_id"] == root_bytes.hex()
    assert llm_span["model"] == "claude-sonnet-5"
    assert llm_span["input_tokens"] == 150
    assert llm_span["output_tokens"] == 45
    assert llm_span["cache_read_tokens"] == 500
    assert llm_span["cache_creation_tokens"] == 100
    assert llm_span["attributes"]["gen_ai.system"] == "anthropic"


async def test_otlp_gzip_and_zip_bomb_protection(user_client, project, api_key, monkeypatch):
    client, headers, _ = user_client
    trace_id = uuid.uuid4().hex
    raw_json = (
        f'{{"resourceSpans":[{{"resource":{{"attributes":[{{"key":"deployment.environment",'
        f'"value":{{"stringValue":"prod"}}}}]}},"scopeSpans":[{{"spans":[{{'
        f'"traceId":"{trace_id}","spanId":"{"11" * 8}","name":"tool-run",'
        f'"startTimeUnixNano":"1754300000000000000","endTimeUnixNano":"1754300001000000000",'
        f'"attributes":[{{"key":"gen_ai.operation.name","value":{{"stringValue":"execute_tool"}}}},'
        f'{{"key":"llm.token_count.prompt_details.cache_read","value":{{"intValue":"75"}}}}]}}]}}]}}]}}'
    ).encode()

    resp = await client.post(
        "/v1/traces",
        content=gzip.compress(raw_json),
        headers={
            **auth(api_key),
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
    )
    assert resp.status_code == 200, resp.text
    listed = (await client.get(f"/api/projects/{project['id']}/traces", headers=headers)).json()
    assert listed["items"][0]["environment"] == "prod"
    detail = (await client.get(f"/api/traces/{listed['items'][0]['id']}", headers=headers)).json()
    assert detail["spans"][0]["kind"] == "TOOL"
    assert detail["spans"][0]["cache_read_tokens"] == 75

    # Invalid gzip -> 400
    bad_gz = await client.post(
        "/v1/traces",
        content=b"not-gzip",
        headers={
            **auth(api_key),
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
    )
    assert bad_gz.status_code == 400

    # Zip bomb: small compressed payload that expands beyond max_ingest_body_bytes -> 413
    monkeypatch.setattr(get_settings(), "max_ingest_body_bytes", 1024)
    bomb = gzip.compress(b"A" * 50_000)
    assert len(bomb) < 1024
    bomb_resp = await client.post(
        "/v1/traces",
        content=bomb,
        headers={
            **auth(api_key),
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
    )
    assert bomb_resp.status_code == 413


async def test_otlp_genai_kinds_and_malformed_hex_ids_skipped(user_client, project, api_key):
    client, headers, _ = user_client
    valid_trace = uuid.uuid4().hex
    payload = {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            # Malformed non-hex traceId (32 chars, not hex)
                            {
                                "traceId": "z" * 32,
                                "spanId": "11" * 8,
                                "name": "bad-trace",
                                "startTimeUnixNano": "1754300000000000000",
                            },
                            # Malformed parentSpanId
                            {
                                "traceId": valid_trace,
                                "spanId": "22" * 8,
                                "parentSpanId": "not-valid-hex!!",
                                "name": "bad-parent",
                                "startTimeUnixNano": "1754300000000000000",
                            },
                            # Valid embeddings span
                            {
                                "traceId": valid_trace,
                                "spanId": "33" * 8,
                                "name": "embed",
                                "startTimeUnixNano": "1754300000000000000",
                                "endTimeUnixNano": "1754300000500000000",
                                "attributes": [
                                    {
                                        "key": "gen_ai.operation.name",
                                        "value": {"stringValue": "embeddings"},
                                    }
                                ],
                            },
                            # Valid text_completion span
                            {
                                "traceId": valid_trace,
                                "spanId": "44" * 8,
                                "parentSpanId": "33" * 8,
                                "name": "complete",
                                "startTimeUnixNano": "1754300000600000000",
                                "endTimeUnixNano": "1754300001000000000",
                                "attributes": [
                                    {
                                        "key": "gen_ai.operation.name",
                                        "value": {"stringValue": "text_completion"},
                                    }
                                ],
                            },
                        ]
                    }
                ]
            }
        ]
    }
    resp = await client.post("/v1/traces", json=payload, headers=auth(api_key))
    assert resp.status_code == 200, resp.text

    listed = (await client.get(f"/api/projects/{project['id']}/traces", headers=headers)).json()
    assert len(listed["items"]) == 1
    detail = (await client.get(f"/api/traces/{listed['items'][0]['id']}", headers=headers)).json()
    kinds = {s["name"]: s["kind"] for s in detail["spans"]}
    assert kinds == {"embed": "EMBEDDING", "complete": "LLM"}


async def test_otlp_rejects_corrupt_protobuf(client, api_key):
    resp = await client.post(
        "/v1/traces",
        content=b"\xff\xff\xff\xff\xff\xff",
        headers={**auth(api_key), "Content-Type": "application/x-protobuf"},
    )
    assert resp.status_code == 400
    # Ensure OtlpSpan import is exercised for protobuf wire sanity
    assert OtlpSpan is not None


async def test_openinference_agent_export(user_client, project, api_key):
    from pathlib import Path

    client, headers, _ = user_client
    payload = Path(__file__).with_name("fixtures").joinpath("langchain-openai.pb").read_bytes()
    response = await client.post(
        "/v1/traces",
        content=payload,
        headers={**auth(api_key), "Content-Type": "application/x-protobuf"},
    )
    assert response.status_code == 200
    trace = (await client.get(f"/api/projects/{project['id']}/traces", headers=headers)).json()[
        "items"
    ][0]
    detail = (await client.get(f"/api/traces/{trace['id']}", headers=headers)).json()
    assert detail["session_id"] == "demo-session"
    spans = {s["kind"]: s for s in detail["spans"]}
    model, tool = spans["LLM"], spans["TOOL"]
    assert model["parent_span_id"] == tool["parent_span_id"] == spans["AGENT"]["span_id"]
    assert model["model"] == "gpt-4o-mini"
    assert model["input"]["messages"][0]["content"] == "Weather in Paris?"
    assert model["output"]["tool_calls"][0]["function"]["name"] == "weather"
    assert "llm.tools.0.tool.json_schema" in model["attributes"]
    assert tool["input"] == "Paris" and "Forecast unavailable" in tool["error_message"]


async def test_genai_message_parts(user_client, project, api_key):
    import json

    client, headers, _ = user_client
    payload = otlp_payload(uuid.uuid4().hex, "ab" * 8)
    values = {
        "gen_ai.operation.name": "chat",
        "gen_ai.conversation.id": "abc",
        "gen_ai.input.messages": json.dumps(
            [dict(role="user", parts=[dict(type="text", content="hi")])]
        ),
        "gen_ai.output.messages": json.dumps(
            [
                dict(
                    role="assistant",
                    parts=[
                        dict(type="text", content="hello"),
                        dict(type="tool_call", name="lookup", arguments={"x": 1}),
                    ],
                )
            ]
        ),
    }
    payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"] = [
        dict(key=k, value=dict(stringValue=v)) for k, v in values.items()
    ]
    assert (await client.post("/v1/traces", json=payload, headers=auth(api_key))).status_code == 200
    trace = (await client.get(f"/api/projects/{project['id']}/traces", headers=headers)).json()[
        "items"
    ][0]
    detail = (await client.get(f"/api/traces/{trace['id']}", headers=headers)).json()
    assert detail["session_id"] == "abc"
    span = detail["spans"][0]
    assert span["input"]["messages"] == [dict(role="user", content="hi")]
    assert span["output"]["content"] == "hello"
    assert span["output"]["tool_calls"][0]["input"] == {"x": 1}
    assert span["attributes"]["gen_ai.output.messages"] == values["gen_ai.output.messages"]
