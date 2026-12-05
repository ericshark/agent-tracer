import socket
import uuid

import pytest
from app.models import Project
from sqlalchemy import select

from tests.conftest import make_span, session_headers


async def _register(client, email: str, name: str):
    resp = await client.post(
        "/api/auth/register",
        json={"email": email, "name": name, "password": "sup3r-secret-pw"},
    )
    assert resp.status_code == 201, resp.text
    headers = session_headers(resp)
    client.cookies.clear()
    return headers, resp.json()


@pytest.mark.asyncio
async def test_orgs_rbac_matrix_cross_org_isolation_and_audit_log(client, monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    owner_headers, owner = await _register(client, "owner@team.dev", "Owner")
    admin_headers, admin = await _register(client, "admin@team.dev", "Admin")
    member_headers, member = await _register(client, "member@team.dev", "Member")
    viewer_headers, viewer = await _register(client, "viewer@team.dev", "Viewer")
    outsider_headers, _outsider = await _register(client, "outsider@other.dev", "Outsider")

    # Owner automatically gets a personal org on registration
    orgs = (await client.get("/api/orgs", headers=owner_headers)).json()
    assert len(orgs) == 1
    org_id = orgs[0]["id"]
    assert orgs[0]["my_role"] == "owner"

    # Invite admin, member, and viewer
    for email, role, target_headers in (
        ("admin@team.dev", "admin", admin_headers),
        ("member@team.dev", "member", member_headers),
        ("viewer@team.dev", "viewer", viewer_headers),
    ):
        inv = await client.post(
            f"/api/orgs/{org_id}/invites",
            json={"email": email, "role": role},
            headers=owner_headers,
        )
        assert inv.status_code == 201, inv.text
        token = inv.json()["token"]

        # Wrong user cannot accept someone else's invite
        wrong = await client.post(
            "/api/invites/accept", json={"token": token}, headers=outsider_headers
        )
        assert wrong.status_code == 403

        accepted = await client.post(
            "/api/invites/accept", json={"token": token}, headers=target_headers
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["my_role"] == role

    # Owner creates a project in org, creates API key, ingests a trace
    proj = (
        await client.post(
            "/api/projects",
            json={"name": "Shared Agent", "organization_id": org_id},
            headers=owner_headers,
        )
    ).json()
    project_id = proj["id"]
    assert proj["organization_id"] == org_id
    assert proj["my_role"] == "owner"

    key_resp = await client.post(
        f"/api/projects/{project_id}/api-keys",
        json={"name": "prod-key"},
        headers=owner_headers,
    )
    assert key_resp.status_code == 201
    api_key = key_resp.json()["key"]
    key_id = key_resp.json()["id"]

    tid = uuid.uuid4().hex
    ingest = await client.post(
        "/v1/ingest",
        json={
            "traces": [{"trace_id": tid, "name": "agent-run", "session_id": "s1", "status": "ok"}],
            "spans": [
                make_span(
                    trace_id=tid,
                    name="llm-step",
                    kind="LLM",
                    model="claude-sonnet-5",
                    input={"messages": [{"role": "user", "content": "hi"}]},
                )
            ],
        },
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert ingest.status_code == 200
    trace_pk = (
        await client.get(f"/api/projects/{project_id}/traces", headers=owner_headers)
    ).json()["items"][0]["id"]
    span_pk = (
        await client.get(f"/api/traces/{trace_pk}", headers=owner_headers)
    ).json()["spans"][0]["id"]

    # --- 1. Cross-org outsider gets 404 everywhere ---
    r = await client.get(f"/api/projects/{project_id}", headers=outsider_headers)
    assert r.status_code == 404
    r = await client.get(f"/api/traces/{trace_pk}", headers=outsider_headers)
    assert r.status_code == 404
    r = await client.get(f"/api/orgs/{org_id}/members", headers=outsider_headers)
    assert r.status_code == 404

    # --- 2. Viewer: can read, blocked (403) from member & admin actions ---
    assert (
        await client.get(f"/api/projects/{project_id}", headers=viewer_headers)
    ).status_code == 200
    assert (
        await client.get(f"/api/projects/{project_id}/traces", headers=viewer_headers)
    ).status_code == 200
    assert (
        await client.get(f"/api/projects/{project_id}/sessions", headers=viewer_headers)
    ).status_code == 200
    assert (
        await client.get(
            f"/api/projects/{project_id}/search", params={"q": "hi"}, headers=viewer_headers
        )
    ).status_code == 200
    assert (
        await client.get(f"/api/orgs/{org_id}/members", headers=viewer_headers)
    ).status_code == 200

    # Viewer blocked from member mutations
    assert (
        await client.post(
            f"/api/traces/{trace_pk}/scores",
            json={"name": "quality", "value": 0.9},
            headers=viewer_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/projects/{project_id}/datasets",
            json={"name": "ds1"},
            headers=viewer_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/spans/{span_pk}/replays",
            json={"provider": "simulation"},
            headers=viewer_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/projects/{project_id}/playground/run",
            json={
                "targets": [{"model": "claude-sonnet-5", "provider": "simulation"}],
                "messages": [{"role": "user", "content": "hi"}],
            },
            headers=viewer_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/traces/{trace_pk}/shares", json={}, headers=viewer_headers
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/projects/{project_id}/views",
            json={"name": "v", "filters": {}},
            headers=viewer_headers,
        )
    ).status_code == 403
    assert (
        await client.get(f"/api/orgs/{org_id}/audit-logs", headers=viewer_headers)
    ).status_code == 403

    # --- 3. Member: allowed member mutations, blocked (403) from admin actions ---
    assert (
        await client.post(
            f"/api/traces/{trace_pk}/scores",
            json={"name": "quality", "value": 0.9},
            headers=member_headers,
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/projects/{project_id}/datasets",
            json={"name": "ds-member"},
            headers=member_headers,
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/spans/{span_pk}/replays",
            json={"provider": "simulation"},
            headers=member_headers,
        )
    ).status_code == 201
    share_resp = await client.post(
        f"/api/traces/{trace_pk}/shares", json={}, headers=member_headers
    )
    assert share_resp.status_code == 201
    share_id = share_resp.json()["id"]
    assert (
        await client.delete(f"/api/shares/{share_id}", headers=member_headers)
    ).status_code == 200

    # Member blocked from admin mutations
    assert (
        await client.post(
            f"/api/projects/{project_id}/api-keys",
            json={"name": "nope"},
            headers=member_headers,
        )
    ).status_code == 403
    assert (
        await client.put(
            f"/api/projects/{project_id}/credentials",
            json={"provider": "openai", "api_key": "sk-1234567890"},
            headers=member_headers,
        )
    ).status_code == 403
    assert (
        await client.patch(
            f"/api/projects/{project_id}",
            json={"name": "Renamed"},
            headers=member_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/projects/{project_id}/alerts",
            json={
                "name": "Err",
                "metric": "error_rate",
                "comparator": "gt",
                "threshold": 0.1,
                "webhook_url": "https://hooks.example.com/a",
            },
            headers=member_headers,
        )
    ).status_code == 403
    assert (
        await client.get(f"/api/orgs/{org_id}/audit-logs", headers=member_headers)
    ).status_code == 403

    # --- 4. Admin: allowed admin actions + audit trail verification ---
    cred = await client.put(
        f"/api/projects/{project_id}/credentials",
        json={"provider": "openai", "api_key": "sk-admin-key-123456"},
        headers=admin_headers,
    )
    assert cred.status_code == 200
    assert (
        await client.delete(
            f"/api/projects/{project_id}/credentials/openai", headers=admin_headers
        )
    ).status_code == 204
    alert = await client.post(
        f"/api/projects/{project_id}/alerts",
        json={
            "name": "Latency Alert",
            "metric": "p95_latency_ms",
            "comparator": "gt",
            "threshold": 2000,
            "webhook_url": "https://hooks.example.com/latency",
        },
        headers=admin_headers,
    )
    assert alert.status_code == 201
    alert_id = alert.json()["id"]
    assert (
        await client.delete(f"/api/alerts/{alert_id}", headers=admin_headers)
    ).status_code == 204
    assert (
        await client.delete(
            f"/api/projects/{project_id}/api-keys/{key_id}", headers=admin_headers
        )
    ).status_code == 200

    # Admin can update viewer -> member, but cannot demote sole owner
    role_upd = await client.patch(
        f"/api/orgs/{org_id}/members/{viewer['id']}",
        json={"role": "member"},
        headers=admin_headers,
    )
    assert role_upd.status_code == 200
    assert role_upd.json()["role"] == "member"

    demote_owner = await client.patch(
        f"/api/orgs/{org_id}/members/{owner['id']}",
        json={"role": "admin"},
        headers=admin_headers,
    )
    assert demote_owner.status_code == 403

    owner_self_demote = await client.patch(
        f"/api/orgs/{org_id}/members/{owner['id']}",
        json={"role": "admin"},
        headers=owner_headers,
    )
    assert owner_self_demote.status_code == 400

    # Remove viewer from org
    rem = await client.delete(
        f"/api/orgs/{org_id}/members/{viewer['id']}", headers=admin_headers
    )
    assert rem.status_code == 204

    # Delete project
    del_proj = await client.delete(f"/api/projects/{project_id}", headers=admin_headers)
    assert del_proj.status_code == 204

    # Verify AuditLog recorded every required action
    logs_resp = await client.get(
        f"/api/orgs/{org_id}/audit-logs", params={"limit": 100}, headers=owner_headers
    )
    assert logs_resp.status_code == 200
    actions = {entry["action"] for entry in logs_resp.json()["items"]}
    expected_actions = {
        "org.invite_created",
        "org.invite_accepted",
        "org.member_role_changed",
        "org.member_removed",
        "api_key.created",
        "api_key.revoked",
        "credential.upserted",
        "credential.deleted",
        "share.created",
        "share.revoked",
        "alert_rule.created",
        "alert_rule.deleted",
        "project.deleted",
    }
    missing = expected_actions - actions
    assert not missing, f"Missing audit actions: {missing}"

    # Filter audit logs by action
    filtered = await client.get(
        f"/api/orgs/{org_id}/audit-logs",
        params={"action": "project.deleted"},
        headers=owner_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1


@pytest.mark.parametrize("remove_departing_member", [False, True])
async def test_delete_account_preserves_shared_workspace(client, engine, remove_departing_member):
    owner_headers, owner = await _register(client, "departing@team.dev", "Departing owner")
    next_headers, next_owner = await _register(client, "successor@team.dev", "New owner")
    org = await client.post("/api/orgs", json={"name": "Shared Team"}, headers=owner_headers)
    assert org.status_code == 201, org.text
    org_url = f"/api/orgs/{org.json()['id']}"
    invite = await client.post(
        f"{org_url}/invites",
        json={"email": next_owner["email"], "role": "viewer"},
        headers=owner_headers,
    )
    assert invite.status_code == 201, invite.text
    accepted = await client.post(
        "/api/invites/accept", json={"token": invite.json()["token"]}, headers=next_headers
    )
    assert accepted.status_code == 200, accepted.text

    project = await client.post(
        "/api/projects",
        json={"name": "Shared Agent", "organization_id": org.json()["id"]},
        headers=owner_headers,
    )
    assert project.status_code == 201, project.text
    project_url = f"/api/projects/{project.json()['id']}"
    key_response = await client.post(
        f"{project_url}/api-keys", json={"name": "Existing key"}, headers=owner_headers
    )
    assert key_response.status_code == 201, key_response.text
    ingest_headers = {"Authorization": f"Bearer {key_response.json()['key']}"}
    recorded = await client.post(
        "/v1/ingest", json={"spans": [make_span()]}, headers=ingest_headers
    )
    assert recorded.status_code == 200, recorded.text

    blocked = await client.request(
        "DELETE", "/api/auth/me", json={"password": "sup3r-secret-pw"}, headers=owner_headers
    )
    assert blocked.status_code == 409
    assert "Shared Team" in blocked.json()["detail"]
    assert (await client.get("/api/auth/me", headers=owner_headers)).status_code == 200
    assert (await client.get(project_url, headers=next_headers)).status_code == 200

    promoted = await client.patch(
        f"{org_url}/members/{next_owner['id']}", json={"role": "owner"}, headers=owner_headers
    )
    assert promoted.status_code == 200, promoted.text
    if remove_departing_member:
        removed = await client.delete(f"{org_url}/members/{owner['id']}", headers=next_headers)
        assert removed.status_code == 204, removed.text

    deleted = await client.request(
        "DELETE", "/api/auth/me", json={"password": "sup3r-secret-pw"}, headers=owner_headers
    )
    assert deleted.status_code == 204, deleted.text
    assert (await client.get("/api/auth/me", headers=owner_headers)).status_code == 401
    preserved = await client.get(project_url, headers=next_headers)
    assert preserved.status_code == 200, preserved.text
    assert preserved.json()["my_role"] == "owner"
    async with engine.connect() as conn:
        owner_id = await conn.scalar(
            select(Project.owner_id).where(Project.id == uuid.UUID(project.json()["id"]))
        )
    assert str(owner_id) == next_owner["id"]
    traces = await client.get(f"{project_url}/traces", headers=next_headers)
    assert traces.status_code == 200, traces.text
    assert len(traces.json()["items"]) == 1
    still_ingests = await client.post(
        "/v1/ingest", json={"spans": [make_span()]}, headers=ingest_headers
    )
    assert still_ingests.status_code == 200, still_ingests.text
