import uuid

import pytest
from httpx import AsyncClient

from tests.conftest import make_span


@pytest.mark.asyncio
async def test_sessions_and_user_analytics(user_client, project, api_key):
    client, headers, _user = user_client
    project_id = project["id"]

    t1, t2, t3, t_exp = (uuid.uuid4().hex for _ in range(4))
    payload = {
        "traces": [
            {
                "trace_id": t1,
                "name": "turn-1",
                "session_id": "sess-alpha",
                "user_id": "user-alice",
                "status": "ok",
                "started_at": "2026-08-04T12:00:00+00:00",
                "ended_at": "2026-08-04T12:00:02+00:00",
            },
            {
                "trace_id": t2,
                "name": "turn-2",
                "session_id": "sess-alpha",
                "user_id": "user-alice",
                "status": "error",
                "started_at": "2026-08-04T12:01:00+00:00",
                "ended_at": "2026-08-04T12:01:03+00:00",
            },
            {
                "trace_id": t3,
                "name": "solo-run",
                "session_id": "sess-beta",
                "user_id": "user-bob",
                "status": "ok",
                "started_at": "2026-08-04T12:05:00+00:00",
                "ended_at": "2026-08-04T12:05:01+00:00",
            },
            {
                "trace_id": t_exp,
                "name": "exp-run",
                "session_id": "sess-exp",
                "user_id": "user-exp",
                "environment": "experiment",
                "status": "ok",
                "started_at": "2026-08-04T12:10:00+00:00",
                "ended_at": "2026-08-04T12:10:01+00:00",
            },
        ],
        "spans": [
            make_span(
                trace_id=t1,
                name="agent-1",
                kind="AGENT",
                status="ok",
                started_at="2026-08-04T12:00:00+00:00",
                ended_at="2026-08-04T12:00:02+00:00",
                input={"question": "Book flight to Rome"},
                output={"reply": "Found 3 flights"},
                input_tokens=100,
                output_tokens=50,
                cost_usd=0.01,
            ),
            make_span(
                trace_id=t2,
                name="agent-2",
                kind="AGENT",
                status="error",
                started_at="2026-08-04T12:01:00+00:00",
                ended_at="2026-08-04T12:01:03+00:00",
                input={"question": "Pick cheapest"},
                output=None,
                input_tokens=120,
                output_tokens=20,
                cost_usd=0.02,
            ),
            make_span(
                trace_id=t3,
                name="agent-3",
                kind="AGENT",
                status="ok",
                started_at="2026-08-04T12:05:00+00:00",
                ended_at="2026-08-04T12:05:01+00:00",
                input_tokens=80,
                output_tokens=40,
                cost_usd=0.005,
            ),
            make_span(
                trace_id=t_exp,
                name="exp-root",
                kind="AGENT",
                status="ok",
                started_at="2026-08-04T12:10:00+00:00",
                ended_at="2026-08-04T12:10:01+00:00",
            ),
        ],
    }
    resp = await client.post(
        "/v1/ingest", json=payload, headers={"Authorization": f"Bearer {api_key}"}
    )
    assert resp.status_code == 200, resp.text

    # List sessions (experiments excluded)
    resp = await client.get(f"/api/projects/{project_id}/sessions", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert [s["session_id"] for s in body["items"]] == ["sess-beta", "sess-alpha"]

    alpha = body["items"][1]
    assert alpha["trace_count"] == 2
    assert alpha["error_count"] == 1
    assert alpha["total_input_tokens"] == 220
    assert alpha["total_output_tokens"] == 70
    assert alpha["total_cost_usd"] == pytest.approx(0.03, rel=1e-4)
    assert alpha["total_duration_ms"] == pytest.approx(5000.0, rel=1e-2)
    assert alpha["user_id"] == "user-alice"
    assert alpha["latest_trace_name"] == "turn-2"

    # Search and filter by user_id
    resp = await client.get(
        f"/api/projects/{project_id}/sessions",
        params={"q": "alpha", "user_id": "user-alice"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["session_id"] == "sess-alpha"

    # Session detail: chronological order + root span previews
    resp = await client.get(
        f"/api/projects/{project_id}/sessions/sess-alpha", headers=headers
    )
    assert resp.status_code == 200, resp.text
    detail = resp.json()
    assert detail["session_id"] == "sess-alpha"
    assert detail["trace_count"] == 2
    assert detail["error_count"] == 1
    assert [tr["name"] for tr in detail["traces"]] == ["turn-1", "turn-2"]
    assert detail["traces"][0]["root_input"] == {"question": "Book flight to Rome"}
    assert detail["traces"][0]["root_output"] == {"reply": "Found 3 flights"}

    # Missing session -> 404
    missing = await client.get(
        f"/api/projects/{project_id}/sessions/does-not-exist", headers=headers
    )
    assert missing.status_code == 404

    # User analytics (experiments excluded)
    resp = await client.get(f"/api/projects/{project_id}/users", headers=headers)
    assert resp.status_code == 200, resp.text
    users_body = resp.json()
    assert users_body["total"] == 2
    by_uid = {u["user_id"]: u for u in users_body["items"]}
    assert "user-exp" not in by_uid
    assert by_uid["user-alice"]["trace_count"] == 2
    assert by_uid["user-alice"]["session_count"] == 1
    assert by_uid["user-alice"]["error_count"] == 1
    assert by_uid["user-alice"]["error_rate"] == pytest.approx(0.5)
    assert by_uid["user-alice"]["total_tokens"] == 290
    assert by_uid["user-alice"]["total_cost_usd"] == pytest.approx(0.03, rel=1e-4)

    # Search users
    resp = await client.get(
        f"/api/projects/{project_id}/users", params={"q": "bob"}, headers=headers
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["user_id"] == "user-bob"


@pytest.mark.asyncio
async def test_sessions_empty_project(client: AsyncClient, user_client, project):
    client, headers, _ = user_client
    resp = await client.get(f"/api/projects/{project['id']}/sessions", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["items"] == []
    assert resp.json()["total"] == 0
