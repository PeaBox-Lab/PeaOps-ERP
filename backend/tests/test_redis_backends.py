"""Redis-backed rate limiting + scheduler election.

Unit tests use a fake client implementing just the commands the production
code issues (eval for the sliding-window and compare-delete Lua scripts,
SET NX EX for the lease). A real-Redis integration test runs when
PEAOPS_TEST_REDIS_URL is set (docker compose / CI service).
"""
import os
import time

import pytest
from fastapi.testclient import TestClient

from app.core import rate_limit, redis_client
from app.core.config import settings
from app.main import app
from app.services import report_scheduler

client = TestClient(app)


class FakeRedis:
    """Minimal in-memory stand-in: sorted sets + string keys, no persistence."""

    def __init__(self):
        self.zsets: dict[str, dict[str, float]] = {}
        self.kv: dict[str, str] = {}
        self.expiry: dict[str, int | None] = {}
        self.fail = False

    # --- commands used by rate_limit / scheduler lease ---
    def eval(self, script, numkeys, *args):
        if self.fail:
            raise ConnectionError("fake redis down")
        keys = args[:numkeys]
        argv = args[numkeys:]
        if "ZADD" in script:  # sliding-window allow script
            key = keys[0]
            limit, now, window, member = int(argv[0]), float(argv[1]), float(argv[2]), argv[3]
            zset = self.zsets.setdefault(key, {})
            for m in [m for m, score in zset.items() if score <= now - window]:
                del zset[m]
            if len(zset) >= limit:
                return 0
            zset[member] = now
            return 1
        if "del" in script:  # compare-and-delete (lease release)
            if self.kv.get(keys[0]) == argv[0]:
                self.kv.pop(keys[0], None)
                return 1
            return 0
        raise AssertionError(f"unexpected script: {script[:40]}")

    def set(self, key, value, nx=False, ex=None):
        if self.fail:
            raise ConnectionError("fake redis down")
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        self.expiry[key] = ex
        return True

    def get(self, key):
        return self.kv.get(key)

    def delete(self, key):
        self.kv.pop(key, None)
        self.expiry.pop(key, None)
        self.zsets.pop(key, None)
        return 1


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(redis_client, "_client_cache", {redis_client.redis_url() or "redis://fake": fake})
    monkeypatch.setattr(settings, "redis_url", "redis://fake")
    yield fake
    rate_limit._buckets.clear()


def _login_attempts(n: int):
    return [client.post("/api/v1/auth/login", json={
        "company_id": 999999, "username": "nobody", "password": "whatever12345"}) for _ in range(n)]


def test_rate_limit_redis_backend_counts_across_clients(fake_redis):
    # 10 allowed (401 wrong creds), 11th blocked with 429 — counted in Redis.
    results = _login_attempts(11)
    assert [r.status_code for r in results[:10]] == [401] * 10
    assert results[10].status_code == 429
    assert results[10].headers.get("retry-after") == "60"
    assert any(k.startswith("peaops:rl:") for k in fake_redis.zsets)
    # Redis path taken: in-process buckets stay empty.
    assert not rate_limit._buckets


def test_rate_limit_falls_back_to_inprocess_when_redis_down(fake_redis):
    fake_redis.fail = True
    results = _login_attempts(11)
    assert results[10].status_code == 429
    assert rate_limit._buckets  # degraded to local counting, still protective


def test_scheduler_lease_excludes_other_replica(fake_redis):
    assert report_scheduler.acquire_scheduler_lease(fake_redis, "token-a", 60) is True
    assert fake_redis.expiry[report_scheduler.LOCK_KEY] == 60
    assert report_scheduler.acquire_scheduler_lease(fake_redis, "token-b", 60) is False
    # Wrong-token release is a no-op (compare-and-delete).
    report_scheduler.release_scheduler_lease(fake_redis, "token-b")
    assert report_scheduler.acquire_scheduler_lease(fake_redis, "token-b", 60) is False
    report_scheduler.release_scheduler_lease(fake_redis, "token-a")
    assert report_scheduler.acquire_scheduler_lease(fake_redis, "token-b", 60) is True


def test_scheduler_tick_skips_when_lease_held_elsewhere(fake_redis, monkeypatch):
    fake_redis.set(report_scheduler.LOCK_KEY, "other-replica", nx=True, ex=600)
    calls = []
    monkeypatch.setattr(report_scheduler, "run_due_reports", lambda _db, _now: calls.append(1) or [])

    class _Ctx:
        def __enter__(self):
            return object()

        def __exit__(self, *a):
            return False

    import app.core.db as dbmod
    monkeypatch.setattr(dbmod, "SessionLocal", lambda: _Ctx())
    assert report_scheduler._scheduler_tick() is False
    assert calls == []
    # Free the lease: tick runs the sweep and releases afterwards.
    fake_redis.delete(report_scheduler.LOCK_KEY)
    assert report_scheduler._scheduler_tick() is True
    assert calls == [1]
    assert fake_redis.get(report_scheduler.LOCK_KEY) is None


@pytest.mark.skipif(not os.environ.get("PEAOPS_TEST_REDIS_URL"), reason="needs PEAOPS_TEST_REDIS_URL")
def test_real_redis_roundtrip(monkeypatch):
    url = os.environ["PEAOPS_TEST_REDIS_URL"]
    monkeypatch.setattr(settings, "redis_url", url)
    redis_client._client_cache.clear()
    real = redis_client.get_client()
    real.flushall()
    try:
        assert report_scheduler.acquire_scheduler_lease(real, "t1", 30) is True
        assert report_scheduler.acquire_scheduler_lease(real, "t2", 30) is False
        report_scheduler.release_scheduler_lease(real, "t1")
        assert report_scheduler.acquire_scheduler_lease(real, "t2", 30) is True
        # Sliding window against the real server.
        assert rate_limit._redis_allow("test:real", 2, time.time()) is True
        assert rate_limit._redis_allow("test:real", 2, time.time()) is True
        assert rate_limit._redis_allow("test:real", 2, time.time()) is False
    finally:
        real.flushall()
