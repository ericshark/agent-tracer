import json
import logging
import zlib

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_ingest_project
from app.api.scores import score_from_wire_ids
from app.config import get_settings
from app.core.ingest import ingest_batch
from app.core.otlp import (
    decode_otlp_protobuf,
    encode_otlp_protobuf_response,
    otlp_to_traces_and_spans,
)
from app.core.scores import publish_score
from app.db import get_db
from app.models import Project
from app.schemas.ingest import IngestRequest, IngestResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ingest"])

_PROTOBUF_MEDIA_TYPE = "application/x-protobuf"
_GZIP_CHUNK_SIZE = 64 * 1024


def _decompress_gzip_bounded(data: bytes, max_bytes: int) -> bytes:
    """Decompress gzip payload while strictly bounding expanded output size."""
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    pos = 0
    total = len(data)
    try:
        while pos < total:
            chunk = data[pos : pos + _GZIP_CHUNK_SIZE]
            pos += _GZIP_CHUNK_SIZE
            remaining = max_bytes - len(out)
            piece = decomp.decompress(chunk, remaining + 1)
            out.extend(piece)
            if len(out) > max_bytes:
                raise HTTPException(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    "Decompressed ingest payload too large",
                )
            while decomp.unconsumed_tail:
                remaining = max_bytes - len(out)
                piece = decomp.decompress(decomp.unconsumed_tail, remaining + 1)
                out.extend(piece)
                if len(out) > max_bytes:
                    raise HTTPException(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        "Decompressed ingest payload too large",
                    )
        remaining = max_bytes - len(out)
        tail = decomp.flush(remaining + 1)
        out.extend(tail)
        if len(out) > max_bytes:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                "Decompressed ingest payload too large",
            )
    except zlib.error as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid gzip body") from exc
    return bytes(out)


@router.post("/v1/ingest", response_model=IngestResponse)
async def ingest_native(
    payload: IngestRequest,
    project: Project = Depends(get_ingest_project),
    db: AsyncSession = Depends(get_db),
) -> IngestResponse:
    """Native ingest endpoint used by the Agent Tracer Python and TypeScript SDKs."""
    if len(payload.spans) > get_settings().max_spans_per_batch:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Batch exceeds {get_settings().max_spans_per_batch} spans",
        )
    traces, spans = await ingest_batch(db, project, payload.traces, payload.spans)
    accepted_scores = []
    for score_in in payload.scores:
        # Unknown targets are skipped rather than failing the telemetry batch.
        score = await score_from_wire_ids(db, project, score_in, source="sdk")
        if score is not None:
            accepted_scores.append(score)
    if accepted_scores:
        await db.commit()
        for score in accepted_scores:
            publish_score(score)
    return IngestResponse(
        accepted_traces=traces, accepted_spans=spans, accepted_scores=len(accepted_scores)
    )


@router.post("/v1/traces")
async def ingest_otlp(
    request: Request,
    project: Project = Depends(get_ingest_project),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """OTLP/HTTP JSON & Protobuf endpoint (default path for OTel OTLP HTTP exporters).

    Accepts ``application/json`` or ``application/x-protobuf`` (with optional
    ``Content-Encoding: gzip``) and maps OpenInference and OTel GenAI semantic
    conventions onto native traces and spans.
    """
    settings = get_settings()
    raw_body = await request.body()
    encoding = (request.headers.get("content-encoding") or "").strip().lower()
    if encoding in ("gzip", "x-gzip"):
        raw_body = _decompress_gzip_bounded(raw_body, settings.max_ingest_body_bytes)
    elif encoding and encoding != "identity":
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported Content-Encoding: {encoding}",
        )

    content_type = (
        (request.headers.get("content-type") or "application/json")
        .split(";")[0]
        .strip()
        .lower()
    )
    accept = (request.headers.get("accept") or "").lower()
    is_protobuf = content_type == _PROTOBUF_MEDIA_TYPE

    if is_protobuf:
        try:
            body = decode_otlp_protobuf(raw_body)
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Invalid OTLP protobuf body"
            ) from exc
    else:
        try:
            body = json.loads(raw_body)
        except Exception as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid OTLP JSON body") from exc
        if not isinstance(body, dict):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid OTLP JSON body")

    traces, spans = otlp_to_traces_and_spans(body)
    if len(spans) > settings.max_spans_per_batch:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Batch exceeds {settings.max_spans_per_batch} spans",
        )
    await ingest_batch(db, project, traces, spans)

    if is_protobuf or _PROTOBUF_MEDIA_TYPE in accept:
        return Response(
            content=encode_otlp_protobuf_response(),
            media_type=_PROTOBUF_MEDIA_TYPE,
        )
    return Response(
        content=json.dumps({"partialSuccess": {}}),
        media_type="application/json",
    )
