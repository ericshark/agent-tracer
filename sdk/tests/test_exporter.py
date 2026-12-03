import atexit
import threading
import time

import httpx
from agent_tracer.exporter import BatchExporter


class RecordingExporter(BatchExporter):
    """BatchExporter with the network layer replaced by an in-memory sink."""

    def __init__(self, **kwargs):
        self.batches = []
        self.lock = threading.Lock()
        super().__init__("http://collector.invalid", "at_test", **kwargs)

    def post_batch(self, body):
        with self.lock:
            self.batches.append(body)


def test_batches_and_flush():
    exporter = RecordingExporter(flush_interval=5.0)  # rely on flush, not timer
    for i in range(7):
        exporter.enqueue_span({"trace_id": "t" * 32, "span_id": f"{i:016d}", "status": "ok"})
    exporter.enqueue_trace({"trace_id": "t" * 32, "name": "run"})

    assert exporter.flush(timeout=5)
    all_spans = [s for b in exporter.batches for s in b["spans"]]
    all_traces = [t for b in exporter.batches for t in b["traces"]]
    assert len(all_spans) == 7
    assert len(all_traces) == 1
    exporter.shutdown()


def test_trace_updates_deduped_within_batch():
    exporter = RecordingExporter(flush_interval=5.0)
    exporter.enqueue_trace({"trace_id": "a" * 32, "name": "run"})
    exporter.enqueue_trace({"trace_id": "a" * 32, "status": "ok"})
    assert exporter.flush(timeout=5)
    all_traces = [t for b in exporter.batches for t in b["traces"]]
    assert len(all_traces) == 1
    assert all_traces[0] == {"trace_id": "a" * 32, "name": "run", "status": "ok"}
    exporter.shutdown()


def test_shutdown_flushes_pending():
    exporter = RecordingExporter(flush_interval=60.0)
    exporter.enqueue_span({"trace_id": "b" * 32, "span_id": "1" * 16, "status": "ok"})
    exporter.shutdown()
    all_spans = [s for b in exporter.batches for s in b["spans"]]
    assert len(all_spans) == 1


def test_enqueue_after_shutdown_is_noop():
    exporter = RecordingExporter(flush_interval=60.0)
    exporter.shutdown()
    exporter.enqueue_span({"trace_id": "c" * 32, "span_id": "2" * 16})
    assert exporter.flush() is True  # doesn't hang


def test_max_batch_size_splits_batches():
    exporter = RecordingExporter(flush_interval=5.0, max_batch_size=10)
    for i in range(25):
        exporter.enqueue_span({"trace_id": "d" * 32, "span_id": f"{i:016d}"})
    assert exporter.flush(timeout=5)
    assert len(exporter.batches) >= 3
    assert all(len(b["spans"]) <= 10 for b in exporter.batches)
    total = sum(len(b["spans"]) for b in exporter.batches)
    assert total == 25
    exporter.shutdown()


def test_flush_chunks_over_max_batch_size_and_caps_at_1000():
    # Even if caller passes max_batch_size > 1000, BatchExporter clamps to <= 1000.
    clamped = RecordingExporter(flush_interval=60.0, max_batch_size=5000)
    assert clamped._max_batch_size == 1000
    clamped.shutdown()

    # Large flush exceeding max_batch_size is split into <= max_batch_size requests.
    exporter = RecordingExporter(flush_interval=60.0, max_batch_size=4)
    exporter.enqueue_trace({"trace_id": "e" * 32, "name": "big-run"})
    for i in range(11):
        exporter.enqueue_span({"trace_id": "e" * 32, "span_id": f"{i:016d}"})
    assert exporter.flush(timeout=5)
    assert all(
        len(b["traces"]) + len(b["spans"]) + len(b.get("scores", [])) <= 4
        for b in exporter.batches
    )
    assert sum(len(b["spans"]) for b in exporter.batches) == 11
    assert sum(len(b["traces"]) for b in exporter.batches) == 1
    exporter.shutdown()


def test_post_batch_retries_429_and_honors_retry_after(monkeypatch):
    attempts = 0
    sleeps = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2.5"}, text="rate limited")
        if attempts == 2:
            return httpx.Response(429, headers={"Retry-After": "999"}, text="clamped")
        return httpx.Response(200, json={"accepted_traces": 0, "accepted_spans": 1})

    monkeypatch.setattr(time, "sleep", lambda s: sleeps.append(s))
    exporter = BatchExporter("http://collector.invalid", "at_test", max_retries=3)
    exporter._client.close()
    exporter._client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        exporter.post_batch({"traces": [], "spans": [{"span_id": "1" * 16}]})
        assert attempts == 3
        assert sleeps == [2.5, 10.0]
    finally:
        exporter.shutdown()


def test_concurrent_flushes_do_not_race():
    class SlowRecordingExporter(RecordingExporter):
        def post_batch(self, body):
            time.sleep(0.02)
            super().post_batch(body)

    exporter = SlowRecordingExporter(flush_interval=60.0, max_batch_size=50)
    results = []
    lock = threading.Lock()

    def worker(idx: int):
        exporter.enqueue_span({"trace_id": "f" * 32, "span_id": f"{idx:016d}"})
        ok = exporter.flush(timeout=5.0)
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results == [True] * 6
    assert sum(len(b["spans"]) for b in exporter.batches) == 6
    exporter.shutdown()


def test_full_queue_does_not_deadlock_flush_or_shutdown():
    gate = threading.Event()

    class BlockedExporter(RecordingExporter):
        def post_batch(self, body):
            gate.wait(timeout=2.0)
            super().post_batch(body)

    exporter = BlockedExporter(flush_interval=0.05, max_batch_size=1, max_queue_size=2)
    # Trigger one batch so the worker blocks inside post_batch, then saturate the queue.
    exporter.enqueue_span({"trace_id": "1" * 32, "span_id": "0" * 16})
    time.sleep(0.1)
    for i in range(10):
        exporter.enqueue_span({"trace_id": "1" * 32, "span_id": f"{i + 1:016d}"})

    # flush() with a tiny timeout returns False instead of deadlocking forever.
    started = time.monotonic()
    assert exporter.flush(timeout=0.1) is False
    assert time.monotonic() - started < 1.0

    # Release the worker and confirm shutdown finishes cleanly.
    gate.set()
    exporter.shutdown(timeout=2.0)


def test_shutdown_unregisters_atexit(monkeypatch):
    registered = []
    unregistered = []
    monkeypatch.setattr(atexit, "register", lambda fn, *a, **k: registered.append(fn))
    monkeypatch.setattr(atexit, "unregister", lambda fn: unregistered.append(fn))

    exporter = RecordingExporter(flush_interval=60.0)
    assert exporter.shutdown in registered
    exporter.shutdown()
    assert exporter.shutdown in unregistered
