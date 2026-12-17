from __future__ import annotations

import os
import sqlite3
from collections import OrderedDict
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import AsyncIterator, Iterator, Optional

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, HttpUrl, field_validator

BASE62_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
RESERVED_ALIASES = frozenset({"api", "docs", "redoc", "openapi.json", "health"})
DEFAULT_DB_PATH = os.getenv("DB_PATH", "links.db")
CACHE_MAX_SIZE = 100


def encode_base62(num: int) -> str:
    """Convert a non-negative integer ID into a Base62 alphanumeric string."""
    if num < 0:
        raise ValueError("num must be non-negative")
    if num == 0:
        return BASE62_ALPHABET[0]

    chars: list[str] = []
    base = len(BASE62_ALPHABET)
    while num > 0:
        num, rem = divmod(num, base)
        chars.append(BASE62_ALPHABET[rem])
    return "".join(reversed(chars))


@dataclass(frozen=True)
class CachedLink:
    long_url: str
    expires_at: Optional[str]


class LRUCache:
    """Thread-safe in-memory LRU cache backed by OrderedDict."""

    def __init__(self, max_size: int = CACHE_MAX_SIZE) -> None:
        if max_size <= 0:
            raise ValueError("max_size must be positive")
        self.max_size = max_size
        self._store: OrderedDict[str, CachedLink] = OrderedDict()
        self._lock = Lock()

    def get(self, key: str) -> Optional[CachedLink]:
        with self._lock:
            value = self._store.get(key)
            if value is not None:
                self._store.move_to_end(key)
            return value

    def put(self, key: str, value: CachedLink) -> None:
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = value
            if len(self._store) > self.max_size:
                self._store.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._store.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


class CreateLinkRequest(BaseModel):
    long_url: HttpUrl
    custom_alias: Optional[str] = Field(
        default=None,
        min_length=3,
        max_length=32,
        pattern=r"^[a-zA-Z0-9_-]+$",
        description="Optional custom short code (3-32 alphanumeric, _ or - characters).",
    )
    expires_at: Optional[datetime] = Field(
        default=None,
        description="Optional ISO-8601 expiration timestamp.",
    )

    @field_validator("custom_alias", mode="before")
    @classmethod
    def normalize_alias(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            if stripped.lower() in RESERVED_ALIASES:
                raise ValueError(f"Alias '{stripped}' is reserved")
            return stripped
        return value

    @field_validator("expires_at", mode="before")
    @classmethod
    def normalize_expires_at(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


    @field_validator("expires_at")
    @classmethod
    def validate_future_expires_at(cls, value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        normalized = (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
        if normalized <= datetime.now(timezone.utc):
            raise ValueError("expires_at must be in the future")
        return normalized


class CreateLinkResponse(BaseModel):
    short_code: str
    short_url: str
    long_url: str
    expires_at: Optional[str] = None


class LinkStatsResponse(BaseModel):
    short_code: str
    long_url: str
    clicks: int
    expires_at: Optional[str] = None


def _get_db_path() -> str:
    return getattr(app.state, "db_path", DEFAULT_DB_PATH)


@contextmanager
def get_db_connection(db_path: Optional[str] = None) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(
        db_path or _get_db_path(), timeout=30.0, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[str] = None) -> None:
    with get_db_connection(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                short_code TEXT,
                long_url TEXT NOT NULL,
                clicks INTEGER DEFAULT 0,
                expires_at TEXT
            )
            """
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_links_short_code ON links(short_code)"
        )


def _format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _is_expired(expires_at: Optional[str]) -> bool:
    if not expires_at:
        return False
    parsed = datetime.fromisoformat(expires_at)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= parsed


lru_cache = LRUCache(max_size=CACHE_MAX_SIZE)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    if not hasattr(application.state, "db_path"):
        application.state.db_path = DEFAULT_DB_PATH
    init_db(application.state.db_path)
    yield


app = FastAPI(
    title="Distributed URL Shortener & Real-Time Click Analytics Engine",
    version="1.0.0",
    lifespan=lifespan,
)
app.state.db_path = DEFAULT_DB_PATH

cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "*").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "Distributed URL Shortener & Real-Time Click Analytics Engine",
        "health": "/api/health",
        "docs": "/docs",
    }


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/api/links",
    response_model=CreateLinkResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_link(payload: CreateLinkRequest, request: Request) -> CreateLinkResponse:
    long_url = str(payload.long_url)
    expires_at_iso = _format_utc_iso(payload.expires_at)

    with get_db_connection() as conn:
        if payload.custom_alias:
            short_code = payload.custom_alias
            try:
                conn.execute(
                    "INSERT INTO links (short_code, long_url, expires_at) VALUES (?, ?, ?)",
                    (short_code, long_url, expires_at_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Alias '{short_code}' is already in use.",
                ) from exc
        else:
            cursor = conn.execute(
                "INSERT INTO links (short_code, long_url, expires_at) VALUES (NULL, ?, ?)",
                (long_url, expires_at_iso),
            )
            row_id = cursor.lastrowid
            if row_id is None:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to generate link ID.",
                )

            # Encode the auto-incremented row ID into Base62; offset if a custom alias already took it.
            candidate_id = row_id
            while True:
                short_code = encode_base62(candidate_id)
                try:
                    conn.execute(
                        "UPDATE links SET short_code = ? WHERE id = ?",
                        (short_code, row_id),
                    )
                    break
                except sqlite3.IntegrityError:
                    candidate_id += 1_000_000

    base_url = str(request.base_url).rstrip("/")
    return CreateLinkResponse(
        short_code=short_code,
        short_url=f"{base_url}/{short_code}",
        long_url=long_url,
        expires_at=expires_at_iso,
    )


@app.get("/api/links/{short_code}/stats", response_model=LinkStatsResponse)
def get_link_stats(short_code: str) -> LinkStatsResponse:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT short_code, long_url, clicks, expires_at FROM links WHERE short_code = ?",
            (short_code,),
        ).fetchone()

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Short link not found.",
        )

    return LinkStatsResponse(
        short_code=row["short_code"],
        long_url=row["long_url"],
        clicks=row["clicks"],
        expires_at=row["expires_at"],
    )


@app.get("/{short_code}")
def redirect_to_url(short_code: str) -> RedirectResponse:
    cached = lru_cache.get(short_code)

    if cached is None:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT long_url, expires_at FROM links WHERE short_code = ?",
                (short_code,),
            ).fetchone()
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Short link not found.",
                )
            cached = CachedLink(
                long_url=row["long_url"],
                expires_at=row["expires_at"],
            )
            lru_cache.put(short_code, cached)

    if _is_expired(cached.expires_at):
        lru_cache.delete(short_code)
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Short link has expired.",
        )

    with get_db_connection() as conn:
        conn.execute(
            "UPDATE links SET clicks = clicks + 1 WHERE short_code = ?",
            (short_code,),
        )

    return RedirectResponse(
        url=cached.long_url,
        status_code=status.HTTP_302_FOUND,
        headers={"Cache-Control": "no-store"},
    )
