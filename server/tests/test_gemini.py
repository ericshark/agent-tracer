import httpx
import pytest
from app.core import llm
from app.core.pricing import estimate_cost, resolve_price
from app.core.provider_urls import provider_url


@pytest.mark.asyncio
async def test_gemini_pricing_and_infer_provider():
    assert resolve_price("gemini-2.5-pro") is not None
    assert resolve_price("gemini-2.5-flash") is not None
    assert resolve_price("gemini-2.5-flash-lite") is not None
    assert resolve_price("gpt-5") is not None
    assert resolve_price("gpt-4.1-nano") is not None
    assert resolve_price("o4-mini") is not None
    assert resolve_price("deepseek-chat") is not None
    assert resolve_price("deepseek-reasoner") is not None

    cost = estimate_cost("gemini-2.5-flash", 1_000_000, 1_000_000, cache_read_tokens=1_000_000)
    assert cost == pytest.approx(0.15 + 0.60 + 0.0375, rel=1e-6)

    assert llm.infer_provider("gemini-2.5-flash", {"gemini": ("k", None)}) == "gemini"
    assert llm.infer_provider("gemini-2.5-pro", {}) == "simulation"
    assert llm.infer_provider("deepseek-chat", {"openai": ("k", None)}) == "openai"
    assert (
        provider_url("gemini", None) == "https://generativelanguage.googleapis.com"
    )


@pytest.mark.asyncio
async def test_gemini_rest_call_structured_tools_cached_and_retry(monkeypatch):
    captured_requests: list[tuple[str, dict, dict]] = []
    attempts = {"count": 0}

    class FakeClient:
        async def post(self, url: str, *, json: dict, headers: dict):
            attempts["count"] += 1
            captured_requests.append((url, json, headers))
            req = httpx.Request("POST", url)
            if attempts["count"] == 1:
                return httpx.Response(429, headers={"retry-after": "0"}, request=req)
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"text": '{"ok": true}'},
                                    {
                                        "functionCall": {
                                            "name": "lookup_weather",
                                            "args": {"city": "Tokyo"},
                                        }
                                    },
                                ]
                            },
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 500,
                        "cachedContentTokenCount": 200,
                        "candidatesTokenCount": 40,
                    },
                },
                request=req,
            )

    monkeypatch.setattr(llm, "get_http_client", lambda: FakeClient())

    req = llm.LLMRequest(
        provider="gemini",
        model="gemini-2.5-flash",
        system="Be concise.",
        messages=[
            {"role": "user", "content": "Weather in Tokyo?"},
            {"role": "assistant", "content": "Checking..."},
            {"role": "user", "content": "Please hurry."},
        ],
        max_tokens=512,
        params={"temperature": 0.2, "top_p": 0.9},
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "lookup_weather",
                    "description": "Lookup weather",
                    "parameters": {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "additionalProperties": False,
                    },
                },
            }
        ],
        json_schema={
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "additionalProperties": False,
        },
    )
    res = await llm.complete(req, {"gemini": ("AIza-test-key-1234", None)})
    assert attempts["count"] == 2
    url, body, headers = captured_requests[-1]
    assert url == (
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    )
    assert headers["x-goog-api-key"] == "AIza-test-key-1234"
    assert body["systemInstruction"] == {"parts": [{"text": "Be concise."}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert "additionalProperties" not in body["generationConfig"]["responseSchema"]
    assert body["generationConfig"]["temperature"] == 0.2
    assert body["generationConfig"]["topP"] == 0.9
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "lookup_weather"

    assert res.text == '{"ok": true}'
    assert res.output["tool_calls"] == [{"name": "lookup_weather", "input": {"city": "Tokyo"}}]
    assert res.output["stop_reason"] == "STOP"
    # Uncached input = 500 - 200 = 300
    assert res.input_tokens == 300
    assert res.output_tokens == 40
    assert res.cache_read_tokens == 200


@pytest.mark.asyncio
async def test_anthropic_forwards_temperature_without_top_p(monkeypatch):
    seen_bodies: list[dict] = []

    class FakeUsage:
        input_tokens = 10
        output_tokens = 5
        cache_read_input_tokens = None
        cache_creation_input_tokens = None

    class FakeTextBlock:
        type = "text"
        text = "hello"

    class FakeResponse:
        stop_reason = "end_turn"
        content = [FakeTextBlock()]
        usage = FakeUsage()

    class FakeMessages:
        async def create(self, **kwargs):
            seen_bodies.append(kwargs)
            return FakeResponse()

    class FakeAsyncAnthropic:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

    import anthropic

    monkeypatch.setattr(anthropic, "AsyncAnthropic", FakeAsyncAnthropic)

    # Temperature alone -> forwarded
    await llm.complete(
        llm.LLMRequest(
            provider="anthropic",
            model="claude-sonnet-5",
            messages=[{"role": "user", "content": "hi"}],
            params={"temperature": 0.3},
        ),
        {"anthropic": ("sk-ant-test-key", None)},
    )
    assert seen_bodies[-1]["temperature"] == 0.3

    # Temperature + top_p -> temperature omitted
    await llm.complete(
        llm.LLMRequest(
            provider="anthropic",
            model="claude-sonnet-5",
            messages=[{"role": "user", "content": "hi"}],
            params={"temperature": 0.3, "top_p": 0.9},
        ),
        {"anthropic": ("sk-ant-test-key", None)},
    )
    assert "temperature" not in seen_bodies[-1]


@pytest.mark.asyncio
async def test_gemini_credential_and_playground_multi_model(user_client, project, monkeypatch):
    client, headers, _ = user_client
    project_id = project["id"]

    # Save Gemini credential via API
    put = await client.put(
        f"/api/projects/{project_id}/credentials",
        json={"provider": "gemini", "api_key": "AIzaSyTestKey1234567890"},
        headers=headers,
    )
    assert put.status_code == 200, put.text
    assert put.json()["provider"] == "gemini"

    # Mock Gemini HTTP call for playground
    class FakeClient:
        async def post(self, url: str, *, json: dict, headers: dict):
            req = httpx.Request("POST", url)
            prompt_text = json["contents"][0]["parts"][0]["text"]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {"parts": [{"text": f"Gemini saw: {prompt_text}"}]},
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 12},
                },
                request=req,
            )

    monkeypatch.setattr(llm, "get_http_client", lambda: FakeClient())

    # Run playground across Gemini + Simulation concurrently with variable substitution
    run = await client.post(
        f"/api/projects/{project_id}/playground/run",
        json={
            "system": "Answer for {{city}}.",
            "messages": [{"role": "user", "content": "Best food in {{city}}?"}],
            "variables": {"city": "Osaka"},
            "max_tokens": 256,
            "targets": [
                {"model": "gemini-2.5-flash", "provider": "gemini"},
                {"model": "claude-sonnet-5", "provider": "simulation"},
            ],
        },
        headers=headers,
    )
    assert run.status_code == 200, run.text
    results = run.json()["results"]
    assert len(results) == 2
    assert results[0]["status"] == "ok"
    assert results[0]["provider"] == "gemini"
    assert "Best food in Osaka?" in results[0]["output"]["content"]
    assert results[0]["cost_usd"] is not None
    assert results[1]["status"] == "ok"
    assert results[1]["provider"] == "simulation"
    assert "Osaka" in results[1]["output"]["content"]
