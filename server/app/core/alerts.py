"""Real-time threshold alerting engine with strict SSRF-safe HTTPS webhook delivery."""

import asyncio
import hashlib
import hmac
import json
import logging
import math
import socket
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.scores import NOT_EXPERIMENT
from app.core.security import decrypt_secret
from app.core.timeutil import as_utc
from app.db import get_session_factory
from app.models import AlertEvent, AlertRule, Score, Trace, utcnow

logger = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SECONDS = 10.0
SIGNATURE_HEADER = "X-Agent-Tracer-Signature"


class WebhookValidationError(ValueError):
    """Raised when a webhook URL violates HTTPS or SSRF safety rules."""


def _is_forbidden_ip(addr: IPv4Address | IPv6Address) -> bool:
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def validate_webhook_url_sync(url: str) -> str:
    """Validate an alert webhook URL: HTTPS only and must resolve exclusively to public IPs."""
    if not url or len(url) > 512:
        raise WebhookValidationError("Webhook URL is required and must be <= 512 characters")
    if any(c.isspace() or ord(c) < 32 for c in url) or "\\" in url:
        raise WebhookValidationError("Webhook URL contains invalid characters")

    parsed = urlsplit(url)
    if parsed.scheme != "https":
        raise WebhookValidationError("Webhook URL must use HTTPS")
    if not parsed.hostname:
        raise WebhookValidationError("Webhook URL must include a valid hostname")
    if parsed.username is not None or parsed.password is not None:
        raise WebhookValidationError("Webhook URL must not contain embedded credentials")

    hostname = parsed.hostname.lower().rstrip(".")
    if hostname in ("localhost", "localhost.localdomain"):
        raise WebhookValidationError("Webhook URL cannot target localhost")

    # Immediately reject literal private/reserved IPv4 or IPv6 addresses.
    try:
        literal_ip = ip_address(hostname)
    except ValueError:
        literal_ip = None
    if literal_ip is not None and _is_forbidden_ip(literal_ip):
        raise WebhookValidationError("Webhook URL cannot target private or internal IP addresses")

    port = parsed.port or 443
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise WebhookValidationError(f"Webhook hostname could not be resolved: {hostname}") from exc

    if not infos:
        raise WebhookValidationError(f"Webhook hostname resolved to no addresses: {hostname}")

    for _family, _socktype, _proto, _canonname, sockaddr in infos:
        ip_str = sockaddr[0]
        # Strip IPv6 zone identifier if present.
        if "%" in ip_str:
            ip_str = ip_str.split("%", 1)[0]
        try:
            resolved = ip_address(ip_str)
        except ValueError as exc:
            raise WebhookValidationError("Webhook resolved to an invalid IP address") from exc
        if _is_forbidden_ip(resolved):
            raise WebhookValidationError(
                "Webhook URL resolves to a private, loopback, or reserved IP address"
            )

    return url


async def validate_webhook_url(url: str) -> str:
    return await asyncio.to_thread(validate_webhook_url_sync, url)


def sign_webhook_payload(body_bytes: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def deliver_webhook(
    url: str,
    payload: dict[str, Any],
    *,
    secret: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[bool, str | None]:
    """Validate target URL against SSRF and POST JSON payload with optional HMAC signature."""
    try:
        await validate_webhook_url(url)
    except WebhookValidationError as exc:
        return False, str(exc)

    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "AgentTracer-Alerts/1.0",
    }
    if secret:
        headers[SIGNATURE_HEADER] = sign_webhook_payload(body_bytes, secret)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=WEBHOOK_TIMEOUT_SECONDS,
        follow_redirects=False,
        trust_env=False,
    )
    try:
        response = await client.post(
            url,
            content=body_bytes,
            headers=headers,
            timeout=WEBHOOK_TIMEOUT_SECONDS,
        )
        if 200 <= response.status_code < 300:
            return True, None
        return False, f"HTTP {response.status_code}: {response.text[:500]}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"[:1000]
    finally:
        if owns_client:
            await client.aclose()


async def compute_alert_metric(
    db: AsyncSession, rule: AlertRule, now: datetime
) -> float | None:
    cutoff = now - timedelta(minutes=rule.window_minutes)
    if rule.metric == "score_mean":
        if not rule.score_name:
            return None
        rows = (
            await db.execute(
                select(Score.value)
                .join(Trace, Score.trace_pk == Trace.id)
                .where(
                    Score.project_id == rule.project_id,
                    Score.name == rule.score_name,
                    Score.created_at >= cutoff,
                    Score.value.is_not(None),
                    NOT_EXPERIMENT,
                )
            )
        ).scalars().all()
        if not rows:
            return None
        return round(sum(float(v) for v in rows) / len(rows), 6)

    trace_rows = (
        await db.execute(
            select(Trace.status, Trace.started_at, Trace.ended_at, Trace.cost_usd).where(
                Trace.project_id == rule.project_id,
                Trace.started_at >= cutoff,
                NOT_EXPERIMENT,
            )
        )
    ).all()
    if not trace_rows:
        return None

    if rule.metric == "error_rate":
        errors = sum(1 for st, _, _, _ in trace_rows if st == "error")
        return round(errors / len(trace_rows), 6)

    if rule.metric == "cost_usd":
        return round(sum(float(cost or 0.0) for _, _, _, cost in trace_rows), 6)

    if rule.metric == "p95_latency_ms":
        durations: list[float] = []
        for _, started_at, ended_at, _ in trace_rows:
            if ended_at is not None:
                dur = (as_utc(ended_at) - as_utc(started_at)).total_seconds() * 1000.0
                if dur >= 0:
                    durations.append(dur)
        if not durations:
            return None
        durations.sort()
        idx = min(len(durations) - 1, max(0, math.ceil(len(durations) * 0.95) - 1))
        return round(durations[idx], 3)

    return None


def is_threshold_breached(value: float, comparator: str, threshold: float) -> bool:
    if comparator == "lt":
        return value < threshold
    return value > threshold


def in_cooldown(rule: AlertRule, now: datetime) -> bool:
    if rule.last_triggered_at is None:
        return False
    last = as_utc(rule.last_triggered_at)
    return last + timedelta(minutes=rule.cooldown_minutes) > now


async def trigger_alert_rule(
    db: AsyncSession,
    rule: AlertRule,
    metric_value: float,
    now: datetime,
    *,
    is_test: bool = False,
    http_client: httpx.AsyncClient | None = None,
) -> AlertEvent:
    secret = (
        decrypt_secret(rule.webhook_secret_encrypted)
        if rule.webhook_secret_encrypted
        else None
    )
    payload = {
        "event": "alert.test" if is_test else "alert.triggered",
        "alert_rule_id": str(rule.id),
        "alert_name": rule.name,
        "project_id": str(rule.project_id),
        "metric": rule.metric,
        "score_name": rule.score_name,
        "comparator": rule.comparator,
        "threshold": rule.threshold,
        "metric_value": metric_value,
        "window_minutes": rule.window_minutes,
        "triggered_at": now.isoformat(),
    }
    ok, error = await deliver_webhook(
        rule.webhook_url, payload, secret=secret, http_client=http_client
    )
    event = AlertEvent(
        alert_rule_id=rule.id,
        project_id=rule.project_id,
        triggered_at=now,
        metric_value=metric_value,
        threshold=rule.threshold,
        status="sent" if ok else "failed",
        error=error,
    )
    db.add(event)
    if not is_test:
        rule.last_triggered_at = now
    await db.flush()
    return event


async def evaluate_alert_rules(
    db: AsyncSession | None = None,
    *,
    now: datetime | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> int:
    """Evaluate all enabled alert rules once, respecting cooldowns. Returns triggered count."""
    current = now or utcnow()

    async def _run(session: AsyncSession) -> int:
        rules = list(
            (await session.execute(select(AlertRule).where(AlertRule.enabled.is_(True)))).scalars()
        )
        triggered = 0
        for rule in rules:
            if in_cooldown(rule, current):
                continue
            value = await compute_alert_metric(session, rule, current)
            if value is None:
                continue
            if not is_threshold_breached(value, rule.comparator, rule.threshold):
                continue
            await trigger_alert_rule(
                session, rule, value, current, is_test=False, http_client=http_client
            )
            triggered += 1
        if triggered:
            await session.commit()
        return triggered

    if db is not None:
        return await _run(db)
    async with get_session_factory()() as session:
        return await _run(session)
