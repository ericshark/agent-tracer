"""OTLP/HTTP JSON & Protobuf → native trace/span translation.

Lets existing OpenTelemetry-instrumented apps (e.g. via OpenInference or
OpenTelemetry GenAI semantic conventions) point their OTLP HTTP exporter at
Agent Tracer:

    OTEL_EXPORTER_OTLP_ENDPOINT=https://tracer.example.com
    (the exporter appends /v1/traces)

Supports both ``application/json`` and ``application/x-protobuf`` payloads.
"""

import base64
import binascii
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from app.schemas.ingest import SpanErrorIn, SpanIn, TraceIn

logger = logging.getLogger(__name__)

_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SPAN_ID_RE = re.compile(r"^[0-9a-f]{16}$")

# OpenInference span kinds → native kinds
_OI_KIND_MAP = {
    "AGENT": "AGENT",
    "LLM": "LLM",
    "TOOL": "TOOL",
    "CHAIN": "CHAIN",
    "RETRIEVER": "RETRIEVER",
    "EMBEDDING": "EMBEDDING",
    "GUARDRAIL": "GUARDRAIL",
    "RERANKER": "RETRIEVER",
    "EVALUATOR": "GUARDRAIL",
}

# OpenTelemetry GenAI semantic convention `gen_ai.operation.name` → native kinds
_GEN_AI_OP_MAP = {
    "chat": "LLM",
    "text_completion": "LLM",
    "execute_tool": "TOOL",
    "embeddings": "EMBEDDING",
    "invoke_agent": "AGENT",
}


def _b64_id_to_hex(raw_value: Any) -> str:
    """Convert protobuf `MessageToDict` base64-encoded bytes IDs to lowercase hex."""
    if not isinstance(raw_value, str) or not raw_value:
        return ""
    try:
        return base64.b64decode(raw_value, validate=True).hex()
    except (binascii.Error, ValueError):
        return raw_value


def decode_otlp_protobuf(raw_bytes: bytes) -> dict[str, Any]:
    """Decode binary OTLP `ExportTraceServiceRequest` into a JSON-compatible dict."""
    req = ExportTraceServiceRequest()
    try:
        req.ParseFromString(raw_bytes)
    except DecodeError as exc:
        raise ValueError("Invalid OTLP protobuf body") from exc
    payload = MessageToDict(req, preserving_proto_field_name=False)
    for resource_spans in payload.get("resourceSpans", []):
        for scope_spans in resource_spans.get("scopeSpans", []):
            for span in scope_spans.get("spans", []):
                for field in ("traceId", "spanId", "parentSpanId"):
                    if field in span:
                        span[field] = _b64_id_to_hex(span[field])
    return payload


def encode_otlp_protobuf_response() -> bytes:
    """Serialize an empty OTLP `ExportTraceServiceResponse`."""
    return ExportTraceServiceResponse().SerializeToString()


def _anyvalue(value: dict[str, Any]) -> Any:
    """Decode an OTLP AnyValue."""
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return value["doubleValue"]
    if "boolValue" in value:
        return value["boolValue"]
    if "arrayValue" in value:
        return [_anyvalue(v) for v in value["arrayValue"].get("values", [])]
    if "kvlistValue" in value:
        return {
            kv["key"]: _anyvalue(kv.get("value", {}))
            for kv in value["kvlistValue"].get("values", [])
        }
    if "bytesValue" in value:
        return value["bytesValue"]
    return None


def _attributes(raw: list[dict[str, Any]] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for kv in raw or []:
        key = kv.get("key")
        if key:
            out[key] = _anyvalue(kv.get("value", {}))
    return out


def _nanos_to_dt(nanos: Any) -> datetime | None:
    try:
        n = int(nanos)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return datetime.fromtimestamp(n / 1e9, tz=UTC)


def _maybe_json(value: Any, mime: str | None) -> Any:
    if isinstance(value, str) and (mime == "application/json" or value[:1] in "[{"):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def _int_attr(attrs: dict[str, Any], key: str) -> int | None:
    v = attrs.get(key)
    if v is None or isinstance(v, bool):
        return None
    try:
        parsed = int(v)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _first_int_attr(attrs: dict[str, Any], *keys: str) -> int | None:
    for key in keys:
        val = _int_attr(attrs, key)
        if val is not None:
            return val
    return None


def otlp_to_traces_and_spans(payload: dict[str, Any]) -> tuple[list[TraceIn], list[SpanIn]]:
    """Translate an OTLP ExportTraceServiceRequest dict into synthesized traces + spans."""
    traces_by_id: dict[str, TraceIn] = {}
    spans: list[SpanIn] = []
    for resource_spans in payload.get("resourceSpans", []):
        resource_attrs = _attributes((resource_spans.get("resource") or {}).get("attributes"))
        release_val = resource_attrs.get("service.version")
        env_val = resource_attrs.get("deployment.environment.name") or resource_attrs.get(
            "deployment.environment"
        )
        resource_meta = {
            k: v
            for k, v in resource_attrs.items()
            if k not in ("service.version", "deployment.environment", "deployment.environment.name")
            and v is not None
        }
        has_trace_meta = bool(release_val or env_val or resource_meta)

        for scope_spans in resource_spans.get("scopeSpans", []):
            for raw in scope_spans.get("spans", []):
                span = _translate_span(raw)
                if span is None:
                    continue
                spans.append(span)
                attrs = span.attributes or {}
                session = next(
                    (
                        value
                        for source in (attrs, resource_attrs)
                        for key in ("session.id", "gen_ai.conversation.id")
                        if isinstance(value := source.get(key), str) and value
                    ),
                    None,
                )
                if (has_trace_meta or session) and span.trace_id not in traces_by_id:
                    traces_by_id[span.trace_id] = TraceIn(
                        trace_id=span.trace_id,
                        release=str(release_val)[:128] if release_val is not None else None,
                        environment=str(env_val)[:64] if env_val is not None else None,
                        metadata=resource_meta or None,
                    )
                if session:
                    trace = traces_by_id[span.trace_id]
                    if not trace.session_id or not span.parent_span_id:
                        trace.session_id = session[:255]
    return list(traces_by_id.values()), spans


def otlp_to_spans(payload: dict[str, Any]) -> list[SpanIn]:
    """Translate an OTLP ExportTraceServiceRequest (JSON) into native spans."""
    _, spans = otlp_to_traces_and_spans(payload)
    return spans


def _messages(raw: Any) -> list[dict]:
    """Extract text and tool calls. Keep original parts in Attributes."""
    values = _maybe_json(raw, "application/json")
    if not isinstance(values, list):
        return []
    messages = []
    for value in values:
        message = _maybe_json(value, "application/json")
        if not isinstance(message, dict) or not isinstance(message.get("role"), str):
            continue
        parts = message.get("parts")
        if isinstance(parts, list):
            parts = [p for p in parts if isinstance(p, dict)]
            text = [p["content"] for p in parts if isinstance(p.get("content"), str)]
            calls = [
                dict(id=p.get("id"), name=p["name"], input=_maybe_json(p.get("arguments"), None))
                for p in parts
                if p.get("type") == "tool_call" and isinstance(p.get("name"), str)
            ]
            if not text and not calls:
                continue
            message = dict(role=message["role"], content="".join(text))
            if calls:
                message["tool_calls"] = calls
        messages.append(message)
    return messages


def _translate_span(raw: dict[str, Any]) -> SpanIn | None:
    trace_id = str(raw.get("traceId", "")).lower()
    span_id = str(raw.get("spanId", "")).lower()
    if not _TRACE_ID_RE.match(trace_id) or not _SPAN_ID_RE.match(span_id):
        logger.warning("Skipping OTLP span with malformed ids: %s/%s", trace_id, span_id)
        return None

    parent_raw = str(raw.get("parentSpanId", "") or "").lower()
    parent: str | None = parent_raw or None
    if parent is not None and not _SPAN_ID_RE.match(parent):
        logger.warning("Skipping OTLP span %s with malformed parentSpanId: %s", span_id, parent)
        return None

    attrs = _attributes(raw.get("attributes"))
    started_at = _nanos_to_dt(raw.get("startTimeUnixNano"))
    ended_at = _nanos_to_dt(raw.get("endTimeUnixNano"))
    if started_at is None:
        return None

    oi_kind = str(attrs.pop("openinference.span.kind", "") or "").upper()
    kind = _OI_KIND_MAP.get(oi_kind, "UNKNOWN")
    if kind == "UNKNOWN":
        gen_ai_op = str(attrs.get("gen_ai.operation.name") or "").lower()
        kind = _GEN_AI_OP_MAP.get(gen_ai_op, "UNKNOWN")

    status_obj = raw.get("status") or {}
    status_code = status_obj.get("code")
    is_error = status_code in (2, "STATUS_CODE_ERROR")
    status = "error" if is_error else ("ok" if ended_at else "running")

    input_value = _maybe_json(attrs.pop("input.value", None), attrs.pop("input.mime_type", None))
    output_value = _maybe_json(attrs.pop("output.value", None), attrs.pop("output.mime_type", None))

    if kind in ("LLM", "AGENT"):
        if input_value is None and (messages := _messages(attrs.get("gen_ai.input.messages"))):
            input_value = {"messages": messages}
        if output_value is None and (outputs := _messages(attrs.get("gen_ai.output.messages"))):
            output_value = outputs[0]
        if isinstance(output_value, dict) and isinstance(
            choices := output_value.get("choices"), list
        ):
            if (
                choices
                and isinstance(choices[0], dict)
                and isinstance(choices[0].get("message"), dict)
            ):
                attrs["output.value"] = output_value
                output_value = choices[0]["message"]
    elif kind == "TOOL":
        if input_value is None:
            input_value = _maybe_json(attrs.get("gen_ai.tool.call.arguments"), None)
        if output_value is None:
            output_value = _maybe_json(attrs.get("gen_ai.tool.call.result"), None)

    model = (
        attrs.pop("llm.model_name", None)
        or attrs.pop("gen_ai.request.model", None)
        or attrs.pop("gen_ai.response.model", None)
    )
    input_tokens = _first_int_attr(attrs, "llm.token_count.prompt", "gen_ai.usage.input_tokens")
    output_tokens = _first_int_attr(
        attrs, "llm.token_count.completion", "gen_ai.usage.output_tokens"
    )
    cache_read_tokens = _first_int_attr(
        attrs,
        "gen_ai.usage.cache_read_input_tokens",
        "llm.token_count.prompt_details.cache_read",
    )
    cache_creation_tokens = _first_int_attr(
        attrs,
        "gen_ai.usage.cache_creation_input_tokens",
        "llm.token_count.prompt_details.cache_write",
    )

    error: SpanErrorIn | None = None
    events_out: list[dict[str, Any]] = []
    for event in raw.get("events", []) or []:
        event_attrs = _attributes(event.get("attributes"))
        event_entry = {
            "name": event.get("name", "event"),
            "timestamp": (_nanos_to_dt(event.get("timeUnixNano")) or started_at).isoformat(),
            "attributes": event_attrs,
        }
        events_out.append(event_entry)
        if event.get("name") == "exception" and error is None:
            error = SpanErrorIn(
                type=event_attrs.get("exception.type"),
                message=event_attrs.get("exception.message"),
                stacktrace=event_attrs.get("exception.stacktrace"),
            )
    if is_error and error is None:
        error = SpanErrorIn(
            type=str(attrs.get("error.type") or "Error")[:255], message=status_obj.get("message")
        )

    return SpanIn(
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id=parent,
        name=str(raw.get("name") or "span")[:255],
        kind=kind,
        status=status,
        started_at=started_at,
        ended_at=ended_at,
        input=input_value,
        output=output_value,
        attributes=attrs or None,
        events=events_out or None,
        model=str(model)[:128] if model else None,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_creation_tokens=cache_creation_tokens,
        error=error,
    )
