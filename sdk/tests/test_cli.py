import json
import sys
import types

import httpx
from agent_tracer import AgentTracer, evaluator
from agent_tracer.api import ApiClient
from agent_tracer.cli import main


class _Sink:
    def enqueue_span(self, payload):
        pass

    def enqueue_trace(self, payload):
        pass

    def enqueue_score(self, payload):
        pass

    def flush(self, timeout=10.0):
        return True

    def shutdown(self, timeout=10.0):
        pass


def _register_fake_module(monkeypatch):
    mod = types.ModuleType("fake_eval_target")

    def upper_task(case):
        return str(case).upper()

    @evaluator("exact")
    def exact_eval(output, expected):
        return output == expected

    mod.upper_task = upper_task  # type: ignore[attr-defined]
    mod.exact_eval = exact_eval  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fake_eval_target", mod)


def _make_factory(compare_payload=None, score_summary=None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, dict(request.url.params), body))
        if request.url.path == "/v1/datasets/capitals":
            return httpx.Response(
                200,
                json={
                    "id": "ds-1",
                    "name": "capitals",
                    "item_count": 2,
                    "items": [
                        {"id": "i1", "input": "paris", "expected_output": "PARIS"},
                        {"id": "i2", "input": "tokyo", "expected_output": "TOKYO"},
                    ],
                },
            )
        if request.url.path == "/v1/experiments":
            return httpx.Response(201, json={"id": "exp-cand", "status": "running"})
        if request.url.path.endswith("/items"):
            return httpx.Response(201, json={"accepted": len(body["items"])})
        if request.url.path.endswith("/complete"):
            return httpx.Response(
                200,
                json={
                    "id": "exp-cand",
                    "status": "completed",
                    "summary": {
                        "scores": score_summary
                        or {"exact": {"mean": 1.0}, "correctness": {"mean": 0.9}}
                    },
                },
            )
        if request.url.path == "/v1/experiments/compare":
            if compare_payload == "missing":
                return httpx.Response(404, json={"detail": "No approved baseline"})
            return httpx.Response(200, json=compare_payload or {})
        return httpx.Response(404, json={"detail": "not found"})

    def factory(**kwargs):
        tracer = AgentTracer(exporter=_Sink(), ui_base_url=kwargs.get("ui_base_url"))
        tracer._api = ApiClient(
            kwargs.get("base_url") or "http://collector.invalid",
            kwargs.get("api_key") or "at_test",
            transport=httpx.MockTransport(handler),
        )
        tracer.datasets._api = tracer._api
        return tracer

    return factory, calls


def test_cli_eval_passes_min_scores_and_writes_markdown(monkeypatch, tmp_path, capsys):
    _register_fake_module(monkeypatch)
    factory, calls = _make_factory()
    md_out = tmp_path / "report.md"

    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--name",
            "pr-42",
            "--evaluators",
            "fake_eval_target:exact_eval",
            "--server-evaluators",
            "correctness",
            "--min-score",
            "exact=0.9",
            "--min-score",
            "correctness=0.8",
            "--concurrency",
            "2",
            "--markdown-out",
            str(md_out),
            "--ui-url",
            "https://ui.example.com",
        ],
        tracer_factory=factory,
    )

    assert code == 0
    stdout = capsys.readouterr().out
    assert "### Gate Passed" in stdout
    assert "https://ui.example.com/experiments/exp-cand" in stdout
    assert md_out.read_text(encoding="utf-8") == stdout
    created = next(b for _, path, _, b in calls if path == "/v1/experiments")
    assert created["evaluators"] == ["correctness"]


def test_cli_eval_fails_on_min_score_threshold(monkeypatch, capsys):
    _register_fake_module(monkeypatch)
    factory, _ = _make_factory(score_summary={"exact": {"mean": 0.5}})

    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--name",
            "low-score",
            "--min-score",
            "exact=0.8",
        ],
        tracer_factory=factory,
    )

    assert code == 1
    stdout = capsys.readouterr().out
    assert "### Gate Failed" in stdout
    assert "below minimum threshold" in stdout


def test_cli_eval_fails_on_statistically_significant_regression(monkeypatch, capsys):
    _register_fake_module(monkeypatch)
    compare = {
        "baseline_id": "exp-base",
        "scores": {
            "exact": [
                {"experiment_id": "exp-base", "mean": 1.0, "count": 10},
                {
                    "experiment_id": "exp-cand",
                    "mean": 0.6,
                    "count": 10,
                    "paired": 10,
                    "delta": -0.4,
                    "improved": 0,
                    "regressed": 4,
                    "unchanged": 6,
                    "ci_low": -0.65,
                    "ci_high": -0.15,
                },
            ]
        },
    }
    factory, calls = _make_factory(compare_payload=compare, score_summary={"exact": {"mean": 0.6}})

    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--name",
            "regressed",
            "--baseline",
            "exp-base",
            "--fail-on-regression",
        ],
        tracer_factory=factory,
    )

    assert code == 1
    stdout = capsys.readouterr().out
    assert "REGRESSION" in stdout
    assert "+0 / -4" in stdout
    assert "[-0.6500, -0.1500]" in stdout
    compare_call = next(c for c in calls if c[1] == "/v1/experiments/compare")
    assert compare_call[2] == {"ids": "exp-base,exp-cand"}


def test_cli_eval_inconclusive_ci_does_not_fail_regression_gate(monkeypatch):
    _register_fake_module(monkeypatch)
    compare = {
        "baseline_id": "exp-base",
        "scores": {
            "exact": [
                {"experiment_id": "exp-base", "mean": 0.8, "count": 10},
                {
                    "experiment_id": "exp-cand",
                    "mean": 0.75,
                    "count": 10,
                    "delta": -0.05,
                    "improved": 1,
                    "regressed": 2,
                    "unchanged": 7,
                    "ci_low": -0.2,
                    "ci_high": 0.1,
                },
            ]
        },
    }
    factory, _ = _make_factory(compare_payload=compare, score_summary={"exact": {"mean": 0.75}})

    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--name",
            "noisy",
            "--baseline",
            "exp-base",
            "--fail-on-regression",
        ],
        tracer_factory=factory,
    )
    assert code == 0


def test_cli_eval_rejects_bad_min_score_syntax(monkeypatch, capsys):
    _register_fake_module(monkeypatch)
    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--min-score",
            "badformat",
        ]
    )
    assert code == 2
    assert "Invalid --min-score" in capsys.readouterr().err


def test_gate_without_paired_scores():
    from agent_tracer.cli import evaluate_gate

    run = types.SimpleNamespace(
        id="b", name="candidate", status="completed", items=[], scores={}, error_count=0, url=""
    )
    ok, _, report = evaluate_gate(
        run,
        comparison={"baseline_id": "a", "coverage": {"b": {"scored": 0, "edited": 1}}},
        min_scores={},
        fail_on_regression=True,
    )
    assert not ok and "Gate Inconclusive" in report and "1 edited" in report


def test_missing_approved_baseline_is_inconclusive(monkeypatch, capsys):
    _register_fake_module(monkeypatch)
    factory, _ = _make_factory(compare_payload="missing")
    code = main(
        [
            "eval",
            "--module",
            "fake_eval_target:upper_task",
            "--dataset",
            "capitals",
            "--baseline",
            "approved",
            "--fail-on-regression",
        ],
        tracer_factory=factory,
    )
    report = capsys.readouterr().out
    assert code == 1 and "Gate Inconclusive" in report and "baseline unavailable" in report
