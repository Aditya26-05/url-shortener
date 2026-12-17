from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Allow running `pytest` from either `url-shortener/` or `url-shortener/tests/`.
ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

import mymain  # noqa: E402


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_links.db"
    mymain.app.state.db_path = str(db_file)
    mymain.lru_cache.clear()
    with TestClient(mymain.app) as test_client:
        yield test_client
    mymain.lru_cache.clear()


def test_create_link_returns_201(client: TestClient) -> None:
    response = client.post("/api/links", json={"long_url": "https://example.com/docs"})
    assert response.status_code == 201

    data = response.json()
    assert data["short_code"] == mymain.encode_base62(1)
    assert data["short_url"].endswith(f"/{data['short_code']}")
    assert data["long_url"] == "https://example.com/docs"


def test_create_link_with_custom_alias(client: TestClient) -> None:
    response = client.post(
        "/api/links",
        json={"long_url": "https://fastapi.tiangolo.com", "custom_alias": "fastapi-docs"},
    )
    assert response.status_code == 201
    assert response.json()["short_code"] == "fastapi-docs"

    duplicate = client.post(
        "/api/links",
        json={"long_url": "https://example.org", "custom_alias": "fastapi-docs"},
    )
    assert duplicate.status_code == 409


def test_redirect_302_and_click_increment(client: TestClient) -> None:
    create_resp = client.post("/api/links", json={"long_url": "https://example.com/target"})
    short_code = create_resp.json()["short_code"]

    # First redirect: cache miss -> populates LRU cache -> increments clicks to 1
    first_redirect = client.get(f"/{short_code}", follow_redirects=False)
    assert first_redirect.status_code == 302
    assert first_redirect.headers["location"] == "https://example.com/target"
    assert first_redirect.headers["cache-control"] == "no-store"
    assert mymain.lru_cache.get(short_code) is not None

    # Second redirect: cache hit -> increments clicks to 2
    second_redirect = client.get(f"/{short_code}", follow_redirects=False)
    assert second_redirect.status_code == 302
    assert second_redirect.headers["location"] == "https://example.com/target"

    stats_resp = client.get(f"/api/links/{short_code}/stats")
    assert stats_resp.status_code == 200
    stats = stats_resp.json()
    assert stats["short_code"] == short_code
    assert stats["long_url"] == "https://example.com/target"
    assert stats["clicks"] == 2


def test_past_expires_at_returns_422(client: TestClient) -> None:
    past_time = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    resp = client.post(
        "/api/links",
        json={"long_url": "https://example.com/past", "expires_at": past_time},
    )
    assert resp.status_code == 422


def test_expired_link_returns_410(client: TestClient) -> None:
    future_time = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    create_resp = client.post(
        "/api/links",
        json={"long_url": "https://example.com/expired", "expires_at": future_time},
    )
    assert create_resp.status_code == 201
    short_code = create_resp.json()["short_code"]

    past_time = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with mymain.get_db_connection() as conn:
        conn.execute(
            "UPDATE links SET expires_at = ? WHERE short_code = ?",
            (past_time, short_code),
        )

    redirect_resp = client.get(f"/{short_code}", follow_redirects=False)
    assert redirect_resp.status_code == 410


def test_missing_link_returns_404(client: TestClient) -> None:
    redirect_resp = client.get("/nonexistent-code", follow_redirects=False)
    assert redirect_resp.status_code == 404

    stats_resp = client.get("/api/links/nonexistent-code/stats")
    assert stats_resp.status_code == 404


def test_lru_cache_eviction_limit() -> None:
    cache = mymain.LRUCache(max_size=2)
    cache.put("a", mymain.CachedLink(long_url="https://a.example", expires_at=None))
    cache.put("b", mymain.CachedLink(long_url="https://b.example", expires_at=None))
    # Access "a" so "b" becomes the least recently used entry
    assert cache.get("a") is not None
    cache.put("c", mymain.CachedLink(long_url="https://c.example", expires_at=None))

    assert cache.get("b") is None
    assert cache.get("a") is not None
    assert cache.get("c") is not None


def test_invalid_url_and_health_endpoint(client: TestClient) -> None:
    invalid_resp = client.post("/api/links", json={"long_url": "not-a-valid-url"})
    assert invalid_resp.status_code == 422

    health_resp = client.get("/api/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {"status": "ok"}

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert root_resp.json()["health"] == "/api/health"
