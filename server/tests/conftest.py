import os
import uuid

# Configure the app before it is imported.
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-production")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("CORS_ORIGINS", "http://test")

import pytest
from app.api.deps import auth_rate_limiter, ingest_rate_limiter, share_rate_limiter
from app.api.live import reset_live_state
from app.db import enable_sqlite_foreign_keys, set_engine_for_testing
from app.main import app
from app.models import Base
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite://")


@pytest.fixture
async def engine():
    if TEST_DATABASE_URL.startswith("sqlite"):
        engine = create_async_engine(
            TEST_DATABASE_URL,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        enable_sqlite_foreign_keys(engine)
    else:
        engine = create_async_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
        if not TEST_DATABASE_URL.startswith("sqlite"):
            await conn.execute(
                text(
                    """
                    ALTER TABLE spans
                    ADD COLUMN search_vector tsvector
                    GENERATED ALWAYS AS (
                        to_tsvector(
                            'english',
                            coalesce(name, '') || ' ' ||
                            coalesce(model, '') || ' ' ||
                            coalesce(error_message, '') || ' ' ||
                            coalesce(left(input #>> '{}', 8192), '') || ' ' ||
                            coalesce(left(output #>> '{}', 8192), '')
                        )
                    ) STORED
                    """
                )
            )
            await conn.execute(
                text("CREATE INDEX ix_spans_search_vector ON spans USING GIN (search_vector)")
            )
    set_engine_for_testing(engine)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
async def client(engine):
    auth_rate_limiter.reset()
    ingest_rate_limiter.reset()
    share_rate_limiter.reset()
    reset_live_state()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test", headers={"Origin": "http://test"}
    ) as client:
        yield client


@pytest.fixture
async def user_client(client: AsyncClient):
    """Client with a registered user; returns (client, auth headers, user dict)."""
    email = f"dev-{uuid.uuid4().hex[:8]}@example.com"
    response = await client.post(
        "/api/auth/register",
        json={"email": email, "name": "Dev User", "password": "sup3r-secret-pw"},
    )
    assert response.status_code == 201, response.text
    headers = session_headers(response)
    client.cookies.clear()
    return client, headers, response.json()


@pytest.fixture
async def project(user_client):
    client, headers, _user = user_client
    response = await client.post(
        "/api/projects", json={"name": "Test Project"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
async def api_key(user_client, project):
    client, headers, _user = user_client
    response = await client.post(
        f"/api/projects/{project['id']}/api-keys",
        json={"name": "test key"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["key"]


def session_headers(response):
    return {"Cookie": f"at_session={response.cookies['at_session']}"}


def make_span(
    trace_id: str | None = None,
    span_id: str | None = None,
    parent: str | None = None,
    **overrides,
) -> dict:
    span = {
        "trace_id": trace_id or uuid.uuid4().hex,
        "span_id": (span_id or uuid.uuid4().hex[:16]),
        "parent_span_id": parent,
        "name": overrides.pop("name", "test-span"),
        "kind": overrides.pop("kind", "AGENT"),
        "status": overrides.pop("status", "ok"),
        "started_at": overrides.pop("started_at", "2026-08-04T12:00:00+00:00"),
        "ended_at": overrides.pop("ended_at", "2026-08-04T12:00:01+00:00"),
    }
    span.update(overrides)
    return span
