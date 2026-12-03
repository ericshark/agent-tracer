import uuid

import pytest

from tests.conftest import make_span


@pytest.mark.asyncio
async def test_span_search_and_saved_views(user_client, project, api_key):
    client, headers, _ = user_client
    project_id = project["id"]

    t1, t2, t_exp = (uuid.uuid4().hex for _ in range(3))
    ingest = await client.post(
        "/v1/ingest",
        json={
            "traces": [
                {"trace_id": t1, "name": "support-ticket", "status": "error"},
                {"trace_id": t2, "name": "flight-booking", "status": "ok"},
                {
                    "trace_id": t_exp,
                    "name": "exp-flight",
                    "environment": "experiment",
                    "status": "ok",
                },
            ],
            "spans": [
                make_span(
                    trace_id=t1,
                    name="billing-lookup",
                    kind="TOOL",
                    status="error",
                    input={"invoice_id": "INV-9988"},
                    output={"error": "timeout"},
                    error={"type": "TimeoutError", "message": "upstream stripe timeout"},
                ),
                make_span(
                    trace_id=t2,
                    name="plan-flight",
                    kind="LLM",
                    status="ok",
                    model="gemini-2.5-flash",
                    input={"messages": [{"role": "user", "content": "Fly to Kyoto in spring"}]},
                    output={"role": "assistant", "content": "Direct flights to Kansai airport."},
                ),
                make_span(
                    trace_id=t_exp,
                    name="exp-kyoto",
                    kind="LLM",
                    status="ok",
                    input={"messages": [{"role": "user", "content": "Kyoto experiment"}]},
                ),
            ],
        },
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert ingest.status_code == 200

    # Search inside span output/input (excludes experiment traces)
    res = await client.get(
        f"/api/projects/{project_id}/search", params={"q": "Kyoto"}, headers=headers
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "plan-flight"
    assert body["items"][0]["trace_name"] == "flight-booking"
    assert "Kyoto" in body["items"][0]["snippet"]

    # Search inside error_message with kind + status filters
    res = await client.get(
        f"/api/projects/{project_id}/search",
        params={"q": "stripe", "kind": "TOOL", "status": "error"},
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["total"] == 1
    assert res.json()["items"][0]["name"] == "billing-lookup"

    # Kind mismatch returns 0
    res = await client.get(
        f"/api/projects/{project_id}/search",
        params={"q": "stripe", "kind": "LLM"},
        headers=headers,
    )
    assert res.status_code == 200
    assert res.json()["total"] == 0

    # Saved Views CRUD
    created = await client.post(
        f"/api/projects/{project_id}/views",
        json={
            "name": "Prod Errors",
            "filters": {"status": "error", "environment": "production", "q": "billing"},
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    view = created.json()
    assert view["name"] == "Prod Errors"
    assert view["filters"]["status"] == "error"

    listed = await client.get(f"/api/projects/{project_id}/views", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["id"] == view["id"]

    deleted = await client.delete(
        f"/api/projects/{project_id}/views/{view['id']}", headers=headers
    )
    assert deleted.status_code == 204
    listed_after = await client.get(f"/api/projects/{project_id}/views", headers=headers)
    assert listed_after.json() == []
