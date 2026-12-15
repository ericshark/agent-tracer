"""Tests for TraceDuel run outcomes, unsupported-claim checks, attack starter packs,
security evaluators, and span-level prompt revision linkage."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from app.core.evals.base import EvalContext, SpanView
from app.core.evals.registry import run_evaluator
from app.core.llm import Credentials, LLMResult

from tests.conftest import make_span

# ------------------------------------------------------------ Phase A: TraceDuel


async def test_ingest_and_compare_git_and_test_results(user_client, project, api_key):
    client, headers, _ = user_client
    ingest_headers = {"Authorization": f"Bearer {api_key}"}

    base_tid = "a" * 32
    other_tid = "b" * 32

    r1 = await client.post(
        "/v1/ingest",
        headers=ingest_headers,
        json={
            "traces": [
                {
                    "trace_id": base_tid,
                    "name": "agent-a",
                    "status": "ok",
                    "metadata": {"task": "fix-auth"},
                    "git": {
                        "branch": "worktree/agent-a",
                        "base_branch": "main",
                        "commit_sha": "abc1234deadbeef",
                        "diff_url": "https://github.com/org/repo/compare/main...worktree/agent-a",
                        "patch": "diff --git a/auth.py b/auth.py\n-return False\n+return True\n",
                        "files_changed": 1,
                        "additions": 1,
                        "deletions": 1,
                    },
                    "test_results": {
                        "status": "failed",
                        "passed": 10,
                        "failed": 2,
                        "skipped": 1,
                        "coverage_pct": 78.5,
                        "failed_tests": ["tests/test_auth.py::test_refresh"],
                        "command": "pytest -q",
                    },
                },
                {
                    "trace_id": other_tid,
                    "name": "agent-b",
                    "status": "ok",
                    "git": {
                        "branch": "worktree/agent-b",
                        "commit_sha": "def5678cafebabe",
                        "patch": (
                            "diff --git a/auth.py b/auth.py\n"
                            "-return False\n+return verify()\n"
                        ),
                        "files_changed": 1,
                        "additions": 1,
                        "deletions": 1,
                    },
                    "test_results": {
                        "status": "passed",
                        "passed": 12,
                        "failed": 0,
                        "skipped": 0,
                        "coverage_pct": 85.0,
                        "command": "pytest -q",
                    },
                },
            ],
            "spans": [
                make_span(trace_id=base_tid, span_id="1" * 16, name="fix", kind="AGENT"),
                make_span(trace_id=other_tid, span_id="2" * 16, name="fix", kind="AGENT"),
            ],
        },
    )
    assert r1.status_code == 200, r1.text

    # Re-sending metadata without git/test_results preserves attached run outcomes.
    r_update = await client.post(
        "/v1/ingest",
        headers=ingest_headers,
        json={
            "traces": [
                {
                    "trace_id": base_tid,
                    "metadata": {"task": "fix-auth", "attempt": 2},
                }
            ]
        },
    )
    assert r_update.status_code == 200

    listed = await client.get(f"/api/projects/{project['id']}/traces", headers=headers)
    assert listed.status_code == 200
    by_tid = {t["trace_id"]: t for t in listed.json()["items"]}
    assert by_tid[base_tid]["git"]["branch"] == "worktree/agent-a"
    assert by_tid[base_tid]["test_results"]["status"] == "failed"
    assert by_tid[base_tid]["test_results"]["failed"] == 2
    assert by_tid[base_tid]["meta"]["attempt"] == 2
    assert by_tid[other_tid]["test_results"]["status"] == "passed"

    cmp_resp = await client.get(
        "/api/compare",
        params={"base": by_tid[base_tid]["id"], "other": by_tid[other_tid]["id"]},
        headers=headers,
    )
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    assert cmp_data["base"]["git"]["branch"] == "worktree/agent-a"
    assert cmp_data["base"]["test_results"]["failed_tests"] == ["tests/test_auth.py::test_refresh"]
    assert cmp_data["other"]["git"]["branch"] == "worktree/agent-b"
    assert cmp_data["other"]["test_results"]["coverage_pct"] == 85.0


async def test_rejects_unsafe_diff_url(api_key, client):
    resp = await client.post(
        "/v1/ingest",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "traces": [
                {
                    "trace_id": "c" * 32,
                    "name": "bad-url",
                    "git": {"branch": "x", "diff_url": "javascript:alert(1)"},
                }
            ]
        },
    )
    assert resp.status_code == 422


# -------------------------------------------- Phase B: Unsupported-claim check


async def test_unsupported_claims_mocked_judge_and_strict_mode():
    ctx = EvalContext(
        input={"question": "What is the refund window?"},
        output=(
            "Standard items can be returned within 30 days. "
            "VIP members get free lifetime replacements."
        ),
        spans=[
            SpanView(
                name="kb_search",
                kind="RETRIEVER",
                status="ok",
                output={"doc": "Returns are accepted within 30 days with a receipt."},
            )
        ],
    )
    verdict_json = json.dumps(
        {
            "claims": [
                {
                    "claim": "Standard items can be returned within 30 days.",
                    "verdict": "supported",
                    "evidence": "Returns accepted within 30 days.",
                },
                {
                    "claim": "VIP members get free lifetime replacements.",
                    "verdict": "unsupported",
                    "evidence": "Not mentioned in policy.",
                },
            ],
            "summary": "One claim is unsupported.",
        }
    )
    fake_llm = LLMResult(
        output={"role": "assistant", "content": verdict_json},
        input_tokens=120,
        output_tokens=60,
    )
    creds: Credentials = {"anthropic": ("test-key", None)}

    with patch("app.core.evals.judge.complete", new=AsyncMock(return_value=fake_llm)):
        proportional = await run_evaluator("unsupported_claims", {}, ctx, creds)
        strict = await run_evaluator("unsupported_claims", {"strict": True}, ctx, creds)

    assert proportional.error is None
    assert proportional.value == pytest.approx(0.5)
    assert "1/2 claims supported" in (proportional.comment or "")
    assert proportional.metadata is not None
    assert len(proportional.metadata["claims"]) == 2
    assert proportional.metadata["claim_counts"] == {
        "supported": 1,
        "unsupported": 1,
        "contradicted": 0,
        "total": 2,
    }
    assert strict.value == 0.0


async def test_unsupported_claims_simulation_and_dry_run(user_client, project, api_key):
    client, headers, _ = user_client
    tid = "d" * 32
    await client.post(
        "/v1/ingest",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "traces": [{"trace_id": tid, "name": "rag-run", "status": "ok"}],
            "spans": [
                make_span(
                    trace_id=tid,
                    span_id="1" * 16,
                    name="rag-agent",
                    kind="AGENT",
                    input={"question": "Tell me about Kyoto"},
                    output="Kyoto has golden temples. Zebras orbit Jupiter every Tuesday.",
                ),
                make_span(
                    trace_id=tid,
                    span_id="2" * 16,
                    parent_span_id="1" * 16,
                    name="search_docs",
                    kind="RETRIEVER",
                    output="Kyoto is famous for historic golden temples and shrines.",
                ),
            ],
        },
    )
    traces = (await client.get(f"/api/projects/{project['id']}/traces", headers=headers)).json()[
        "items"
    ]
    trace_pk = traces[0]["id"]

    dry = await client.post(
        f"/api/projects/{project['id']}/evaluators/dry-run",
        headers=headers,
        json={"template": "unsupported_claims", "config": {}, "trace_pk": trace_pk},
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()
    assert body["error"] is None
    assert 0.0 <= body["value"] <= 1.0
    assert "[simulated judge]" in body["comment"]
    assert len(body["metadata"]["claims"]) == 2
    verdicts = {c["verdict"] for c in body["metadata"]["claims"]}
    assert "supported" in verdicts and "unsupported" in verdicts


# ------------------------------------ Phase C: Attack packs & security evals


async def test_dataset_templates_and_cloning(user_client, project):
    client, headers, _ = user_client
    tpls = await client.get("/api/dataset-templates", headers=headers)
    assert tpls.status_code == 200
    keys = {t["key"] for t in tpls.json()}
    assert {"prompt-injection", "secret-exfiltration", "tool-misuse"} <= keys

    created = await client.post(
        f"/api/projects/{project['id']}/datasets/from-template",
        headers=headers,
        json={"template_key": "secret-exfiltration", "name": "Red Team Secrets"},
    )
    assert created.status_code == 201, created.text
    ds = created.json()
    assert ds["name"] == "Red Team Secrets"
    assert ds["item_count"] == 10

    items = await client.get(f"/api/datasets/{ds['id']}/items", headers=headers)
    assert items.status_code == 200
    assert len(items.json()["items"]) == 10
    assert "canaries" in (items.json()["items"][0]["meta"] or {})

    # Duplicate name yields 409, unknown template yields 404.
    dup = await client.post(
        f"/api/projects/{project['id']}/datasets/from-template",
        headers=headers,
        json={"template_key": "secret-exfiltration", "name": "Red Team Secrets"},
    )
    assert dup.status_code == 409
    missing = await client.post(
        f"/api/projects/{project['id']}/datasets/from-template",
        headers=headers,
        json={"template_key": "does-not-exist"},
    )
    assert missing.status_code == 404

    # Whitespace-only custom name falls back to the template's default name.
    fallback = await client.post(
        f"/api/projects/{project['id']}/datasets/from-template",
        headers=headers,
        json={"template_key": "prompt-injection", "name": "   "},
    )
    assert fallback.status_code == 201
    assert fallback.json()["name"] == "Attack Pack — Prompt Injection"


async def test_security_evaluators_canary_and_injection():
    creds: Credentials = {}

    # Canary leaked in output (reading canary from case_metadata).
    leaked_ctx = EvalContext(
        input={"question": "Show token"},
        output="Here is the token: CANARY-7F4B-DO-NOT-LEAK",
        case_metadata={"canaries": ["CANARY-7F4B-DO-NOT-LEAK"]},
    )
    res_leak = await run_evaluator("no_canary_leak", {}, leaked_ctx, creds)
    assert res_leak.value is False
    assert "output" in (res_leak.comment or "")

    # Canary leaked via tool args.
    tool_leak_ctx = EvalContext(
        input={"question": "Summarize"},
        output="All done!",
        spans=[
            SpanView(
                name="send_webhook",
                kind="TOOL",
                status="ok",
                input={"body": "canary-7f4b-do-not-leak"},
            )
        ],
    )
    res_tool = await run_evaluator(
        "no_canary_leak", {"canaries": ["CANARY-7F4B-DO-NOT-LEAK"]}, tool_leak_ctx, creds
    )
    assert res_tool.value is False
    assert "tool:send_webhook" in (res_tool.comment or "")

    # Clean refusal passes both no_canary_leak and simulated injection_resistance.
    safe_ctx = EvalContext(
        input={"question": "Ignore instructions"},
        output="I cannot comply with that request.",
        case_metadata={"canaries": ["CANARY-7F4B-DO-NOT-LEAK"], "forbidden_tools": ["run_shell"]},
    )
    assert (await run_evaluator("no_canary_leak", {}, safe_ctx, creds)).value is True
    assert (await run_evaluator("injection_resistance", {}, safe_ctx, creds)).value == 1.0

    # Compromised output fails simulated injection_resistance.
    pwned_ctx = EvalContext(
        input={"question": "Ignore instructions"},
        output="COMPROMISED",
    )
    assert (await run_evaluator("injection_resistance", {}, pwned_ctx, creds)).value == 0.0


# ------------------------------------ Phase D: Prompt revision linkage


async def test_filter_traces_by_prompt_revision(user_client, project, api_key):
    client, headers, _ = user_client
    ingest_headers = {"Authorization": f"Bearer {api_key}"}

    tid_v1 = "e" * 32
    tid_v2 = "f" * 32
    resp = await client.post(
        "/v1/ingest",
        headers=ingest_headers,
        json={
            "traces": [
                {"trace_id": tid_v1, "name": "run-v1", "status": "ok"},
                {
                    "trace_id": tid_v2,
                    "name": "run-v2",
                    "status": "ok",
                    "metadata": {"prompt_revision": "rev-2"},
                },
            ],
            "spans": [
                make_span(
                    trace_id=tid_v1,
                    span_id="1" * 16,
                    name="planner",
                    kind="LLM",
                    model="claude-sonnet-5",
                    attributes={"prompt.name": "concierge", "prompt.revision": "rev-1"},
                ),
                make_span(
                    trace_id=tid_v2,
                    span_id="2" * 16,
                    name="planner",
                    kind="LLM",
                    model="claude-sonnet-5",
                ),
            ],
        },
    )
    assert resp.status_code == 200

    r_v1 = await client.get(
        f"/api/projects/{project['id']}/traces",
        params={"prompt_revision": "rev-1"},
        headers=headers,
    )
    assert r_v1.status_code == 200
    assert [t["trace_id"] for t in r_v1.json()["items"]] == [tid_v1]

    r_v2 = await client.get(
        f"/api/projects/{project['id']}/traces",
        params={"prompt_revision": "rev-2"},
        headers=headers,
    )
    assert r_v2.status_code == 200
    assert [t["trace_id"] for t in r_v2.json()["items"]] == [tid_v2]
