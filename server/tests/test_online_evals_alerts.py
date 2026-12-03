import hashlib
import hmac
import socket
import uuid
from datetime import timedelta

import httpx
import pytest
from app.core import alerts
from app.core.jobs import drain_jobs
from app.core.online_evals import should_sample_trace
from app.models import utcnow

from tests.conftest import make_span


def test_deterministic_sampling():
    tid = uuid.uuid4().hex
    assert should_sample_trace(tid, 0.0) is False
    assert should_sample_trace(tid, 1.0) is True
    # Deterministic across repeated calls
    first = should_sample_trace(tid, 0.5)
    for _ in range(10):
        assert should_sample_trace(tid, 0.5) is first

    # Roughly 50% across 500 distinct traces
    hits = sum(1 for i in range(500) if should_sample_trace(f"{i:032x}", 0.5))
    assert 200 <= hits <= 300


def test_ssrf_webhook_validator(monkeypatch):
    # Reject non-HTTPS
    with pytest.raises(alerts.WebhookValidationError, match="HTTPS"):
        alerts.validate_webhook_url_sync("http://hooks.example.com/alert")

    # Reject localhost & private literal IPs
    for bad in (
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://192.168.1.10/hook",
        "https://[::1]/hook",
        "https://[fc00::1]/hook",
        "https://[fe80::1]/hook",
        "https://[::ffff:127.0.0.1]/hook",
        "https://user:pass@hooks.example.com/hook",
    ):
        with pytest.raises(alerts.WebhookValidationError):
            alerts.validate_webhook_url_sync(bad)

    # DNS resolving to private IP -> rejected
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 443))],
    )
    with pytest.raises(alerts.WebhookValidationError, match="private"):
        alerts.validate_webhook_url_sync("https://rebind.example.com/hook")

    # DNS resolving to public IP -> accepted
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    assert alerts.validate_webhook_url_sync("https://hooks.example.com/alert") == (
        "https://hooks.example.com/alert"
    )


@pytest.mark.asyncio
async def test_online_eval_auto_runs_on_live_trace(user_client, project, api_key):
    client, headers, _ = user_client
    project_id = project["id"]

    # Create a deterministic "contains" evaluator
    ev_resp = await client.post(
        f"/api/projects/{project_id}/evaluators",
        json={
            "name": "has-itinerary",
            "template": "contains",
            "config": {"substring": "itinerary", "ignore_case": True},
        },
        headers=headers,
    )
    assert ev_resp.status_code == 201, ev_resp.text
    evaluator_id = ev_resp.json()["id"]

    # Create an OnlineEvalRule matching trace_name="concierge" with 100% sample rate
    rule_resp = await client.post(
        f"/api/projects/{project_id}/online-eval-rules",
        json={
            "evaluator_id": evaluator_id,
            "enabled": True,
            "sample_rate": 1.0,
            "filter_name": "concierge",
        },
        headers=headers,
    )
    assert rule_resp.status_code == 201, rule_resp.text
    rule_id = rule_resp.json()["id"]

    # Ingest a matching live trace AND an experiment trace (which must be skipped)
    live_tid = uuid.uuid4().hex
    exp_tid = uuid.uuid4().hex
    ingest = await client.post(
        "/v1/ingest",
        json={
            "traces": [
                {"trace_id": live_tid, "name": "travel-concierge", "status": "ok"},
                {
                    "trace_id": exp_tid,
                    "name": "travel-concierge",
                    "environment": "experiment",
                    "status": "ok",
                },
            ],
            "spans": [
                make_span(
                    trace_id=live_tid,
                    name="travel-concierge",
                    output={"reply": "Here is your itinerary for Tokyo."},
                ),
                make_span(
                    trace_id=exp_tid,
                    name="travel-concierge",
                    output={"reply": "Here is your itinerary for Paris."},
                ),
            ],
        },
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert ingest.status_code == 200, ingest.text

    ran = await drain_jobs()
    assert ran == 1

    # Verify live trace received the evaluator score
    traces = (await client.get(f"/api/projects/{project_id}/traces", headers=headers)).json()[
        "items"
    ]
    live_trace = next(t for t in traces if t["trace_id"] == live_tid)
    scores = (await client.get(f"/api/traces/{live_trace['id']}/scores", headers=headers)).json()
    assert len(scores) == 1
    assert scores[0]["name"] == "has-itinerary"
    assert scores[0]["value"] == 1.0
    assert scores[0]["source"] == "evaluator"

    # Update and delete rule CRUD check
    patch = await client.patch(
        f"/api/online-eval-rules/{rule_id}",
        json={"enabled": False, "sample_rate": 0.25},
        headers=headers,
    )
    assert patch.status_code == 200
    assert patch.json()["enabled"] is False
    assert patch.json()["sample_rate"] == 0.25

    delete = await client.delete(f"/api/online-eval-rules/{rule_id}", headers=headers)
    assert delete.status_code == 204


@pytest.mark.asyncio
async def test_alert_rules_hmac_cooldown_and_test_delivery(
    user_client, project, api_key, monkeypatch
):
    client, headers, _ = user_client
    project_id = project["id"]

    # Stub DNS to return a public IP for hooks.example.com
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    # Reject private URL on create
    bad_resp = await client.post(
        f"/api/projects/{project_id}/alerts",
        json={
            "name": "Bad SSRF",
            "metric": "error_rate",
            "comparator": "gt",
            "threshold": 0.1,
            "webhook_url": "https://127.0.0.1/hook",
        },
        headers=headers,
    )
    assert bad_resp.status_code == 422

    # Create valid alert rule with secret
    secret = "whsec_super_secret_key"
    create = await client.post(
        f"/api/projects/{project_id}/alerts",
        json={
            "name": "High Error Rate",
            "metric": "error_rate",
            "comparator": "gt",
            "threshold": 0.4,
            "window_minutes": 60,
            "cooldown_minutes": 30,
            "webhook_url": "https://hooks.example.com/alerts",
            "webhook_secret": secret,
        },
        headers=headers,
    )
    assert create.status_code == 201, create.text
    rule = create.json()
    assert rule["has_secret"] is True

    # Ingest 1 error trace + 1 ok trace => error_rate = 0.5 > 0.4
    now = utcnow()
    t1, t2 = uuid.uuid4().hex, uuid.uuid4().hex
    ingest = await client.post(
        "/v1/ingest",
        json={
            "traces": [
                {
                    "trace_id": t1,
                    "name": "t1",
                    "status": "error",
                    "started_at": now.isoformat(),
                    "ended_at": (now + timedelta(seconds=1)).isoformat(),
                },
                {
                    "trace_id": t2,
                    "name": "t2",
                    "status": "ok",
                    "started_at": now.isoformat(),
                    "ended_at": (now + timedelta(seconds=1)).isoformat(),
                },
            ],
            "spans": [
                make_span(
                    trace_id=t1,
                    status="error",
                    started_at=now.isoformat(),
                    ended_at=(now + timedelta(seconds=1)).isoformat(),
                ),
                make_span(
                    trace_id=t2,
                    status="ok",
                    started_at=now.isoformat(),
                    ended_at=(now + timedelta(seconds=1)).isoformat(),
                ),
            ],
        },
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert ingest.status_code == 200

    # Capture outbound webhook deliveries
    delivered: list[tuple[str, bytes, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        delivered.append((str(request.url), request.content, dict(request.headers)))
        return httpx.Response(200, text="ok")

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        # First evaluation fires the alert
        fired = await alerts.evaluate_alert_rules(
            now=now + timedelta(seconds=5), http_client=mock_client
        )
        assert fired == 1
        assert len(delivered) == 1
        url, body_bytes, hdrs = delivered[0]
        assert url == "https://hooks.example.com/alerts"
        expected_sig = "sha256=" + hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()
        assert hdrs.get("x-agent-tracer-signature") == expected_sig

        # Second evaluation within 30m cooldown does NOT re-fire
        fired_again = await alerts.evaluate_alert_rules(
            now=now + timedelta(minutes=10), http_client=mock_client
        )
        assert fired_again == 0

        # Third evaluation after 30m cooldown fires again
        fired_after = await alerts.evaluate_alert_rules(
            now=now + timedelta(minutes=35), http_client=mock_client
        )
        assert fired_after == 1
    finally:
        await mock_client.aclose()

    # Check alert-events endpoint
    events = (await client.get(f"/api/projects/{project_id}/alert-events", headers=headers)).json()
    assert len(events) == 2
    assert all(e["status"] == "sent" for e in events)
    assert events[0]["alert_rule_name"] == "High Error Rate"

    # Test webhook delivery via API (/test) with mocked deliver_webhook
    async def fake_deliver(url, payload, *, secret=None, http_client=None):
        assert payload["event"] == "alert.test"
        return True, None

    monkeypatch.setattr(alerts, "deliver_webhook", fake_deliver)
    test_resp = await client.post(f"/api/alerts/{rule['id']}/test", headers=headers)
    assert test_resp.status_code == 200
    assert test_resp.json()["status"] == "sent"

    # Delete rule
    del_resp = await client.delete(f"/api/alerts/{rule['id']}", headers=headers)
    assert del_resp.status_code == 204
