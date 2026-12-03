import json

import pytest
from agent_tracer import AgentTracer, default_redactor
from agent_tracer.redact import REDACTED
from agent_tracer.serialize import safe_json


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


def test_default_redactor_scrubs_secrets_and_pii_recursively():
    payload = {
        "auth": "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secretpayload.sig",
        "openai": "key is sk-proj-abcdefghijklmnop123456",
        "anthropic": "token sk-ant-api03-secretvalue12345",
        "tracer": "at_live_1234567890abcdef",
        "aws": "AKIAIOSFODNN7EXAMPLE",
        "nested": [
            {"email": "Contact alice.smith@example.com for help"},
            {"ssn": "SSN 123-45-6789"},
            {"card": "Pay with 4111-1111-1111-1111 or 4532 0151 1283 0366"},
            {"not_a_card": "Order ID 1234567890123456"},  # fails Luhn
        ],
        "count": 42,
        "ok": True,
        "none": None,
    }
    redacted = default_redactor(payload)

    assert redacted["auth"] == f"Authorization: Bearer {REDACTED}"
    assert "sk-proj-" not in redacted["openai"] and REDACTED in redacted["openai"]
    assert "sk-ant-" not in redacted["anthropic"] and REDACTED in redacted["anthropic"]
    assert "at_live_" not in redacted["tracer"] and REDACTED in redacted["tracer"]
    assert "AKIA" not in redacted["aws"] and REDACTED in redacted["aws"]
    assert redacted["nested"][0]["email"] == f"Contact {REDACTED} for help"
    assert redacted["nested"][1]["ssn"] == f"SSN {REDACTED}"
    assert redacted["nested"][2]["card"] == f"Pay with {REDACTED} or {REDACTED}"
    assert redacted["nested"][3]["not_a_card"] == "Order ID 1234567890123456"
    assert redacted["count"] == 42 and redacted["ok"] is True and redacted["none"] is None


def test_tracer_redact_true_scrubs_spans_traces_errors_and_scores():
    exporter = CapturingExporter()
    tracer = AgentTracer(exporter=exporter, redact=True)

    with pytest.raises(RuntimeError), tracer.trace(
        "support", metadata={"customer": "bob@example.com"}
    ):
        with tracer.tool("lookup", input={"token": "sk-ant-api03-supersecret"}) as span:
            span.set_attribute("header", "Bearer abcdefgh12345678")
            span.add_event("audit", {"ssn": "123-45-6789"})
            span.score("note", 1, comment="contact bob@example.com", metadata={"k": "at_12345678"})
            raise RuntimeError("failed using sk-1234567890abcdef1234")

    span = exporter.completed_spans()[0]
    assert span["input"] == {"token": REDACTED}
    assert span["attributes"] == {"header": f"Bearer {REDACTED}"}
    assert span["events"][0]["attributes"] == {"ssn": REDACTED}
    assert "sk-1234567890" not in span["error"]["message"]
    assert REDACTED in span["error"]["message"]
    assert "sk-1234567890" not in span["error"]["stacktrace"]

    assert exporter.traces[0]["metadata"] == {"customer": REDACTED}
    assert exporter.scores[0]["comment"] == f"contact {REDACTED}"
    assert exporter.scores[0]["metadata"] == {"k": REDACTED}


def test_tracer_custom_redactor_callable():
    exporter = CapturingExporter()

    def custom(value):
        if isinstance(value, dict):
            return {k: ("***" if k == "password" else custom(v)) for k, v in value.items()}
        if isinstance(value, str):
            return value.replace("TOPSECRET", "***")
        return value

    tracer = AgentTracer(exporter=exporter, redact=custom)
    with tracer.span("login", input={"user": "ada", "password": "pw"}) as span:
        span.set_output("code=TOPSECRET")

    span = exporter.completed_spans()[0]
    assert span["input"] == {"user": "ada", "password": "***"}
    assert span["output"] == "code=***"
    # Structural fields must remain intact
    assert len(span["trace_id"]) == 32
    assert span["status"] == "ok"


def test_tracer_rejects_invalid_redact_argument():
    with pytest.raises(TypeError):
        AgentTracer(exporter=CapturingExporter(), redact="invalid")  # type: ignore[arg-type]


def test_safe_json_fast_path_skips_json_roundtrip(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("json.dumps/loads should not run on small plain JSON values")

    monkeypatch.setattr(json, "dumps", boom)
    monkeypatch.setattr(json, "loads", boom)

    original = {"messages": [{"role": "user", "content": "hello"}], "n": 3, "ok": True, "x": 1.5}
    result = safe_json(original)
    assert result == original
    # Detached copy so later mutation of caller dict does not alter span snapshot
    original["messages"].append({"role": "assistant", "content": "mutated"})
    assert len(result["messages"]) == 1
    assert safe_json("plain string") == "plain string"
    assert safe_json(42) == 42
    assert safe_json(None) is None
