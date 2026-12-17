# Distributed URL Shortener & Real-Time Click Analytics Engine

A modular, lightweight full-stack URL shortener built with **FastAPI**, **SQLite**, an in-memory **`OrderedDict` LRU Cache**, and a **Vite React + TypeScript** frontend.

## Live Demo

- **Frontend (Vercel):** https://url-shortener-nu-green.vercel.app/
- **Backend API & Docs (Render Docker):** https://url-shortener-api-b5vx.onrender.com/docs *(note: Render's free tier may take ~30–50s to wake on the first request after inactivity)*

### Demo Walkthrough

![URL Shortener & Click Analytics Demo](docs/demo.gif)

## Screenshots

![Live URL Shortener & Click Analytics UI](docs/app-live.png)

![Render Docker Deployment](docs/render-deploy.png)

---

## Project Structure

```text
url-shortener/
├── backend/
│   ├── mymain.py             # FastAPI app, Base62 encoder, SQLite storage, LRU cache
│   └── requirements.txt      # Backend & test dependencies
├── frontend/
│   ├── src/
│   │   ├── App.tsx           # URL shortener form, clipboard copy, live click stats
│   │   ├── index.css         # Minimal dark UI styling
│   │   └── main.tsx          # React entrypoint
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── tests/
│   └── test_main.py          # Pytest integration suite using FastAPI TestClient
├── docs/
│   ├── demo.gif              # Animated walkthrough of live URL shortening & click analytics
│   ├── app-live.png          # Live Vercel UI + Render click analytics screenshot
│   └── render-deploy.png     # Render Docker deployment screenshot
├── .github/workflows/
│   └── ci.yml                # CI pipeline running pytest and docker build
├── Dockerfile                # Slim Python image serving Uvicorn on port 8000
├── .gitignore
└── README.md
```

---

## Local Setup

### 1. Backend (FastAPI + SQLite)

```bash
cd url-shortener
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r backend/requirements.txt
uvicorn mymain:app --app-dir backend --reload --port 8000
```

API endpoints:
- `POST /api/links` — Validate `long_url` (and optional `custom_alias`, `expires_at`), store in `links.db`, return `201 Created` with `short_code` and `short_url`.
- `GET /{short_code}` — Look up via `LRUCache(max_size=100)` first; on cache miss, query SQLite and populate cache. Returns `404` if missing, `410 Gone` if expired, or increments `clicks` and responds with `302 Found`.
- `GET /api/links/{short_code}/stats` — Return `short_code`, `long_url`, `clicks`, and `expires_at`.
- `GET /api/health` — Health check endpoint.

### 2. Frontend (Vite + React + TypeScript)

```bash
cd url-shortener/frontend
npm install
npm run dev
```

By default, the frontend targets `http://localhost:8000`. Override it with `VITE_API_BASE_URL` if running the API on a different origin.

### 3. Run Tests

```bash
cd url-shortener
pytest -v
```

### 4. Run with Docker

```bash
cd url-shortener
docker build -t url-shortener .
docker run -p 8000:8000 url-shortener
```

### 5. Deployment (Render + Vercel)

- **Backend (Render / Docker):** Deploy the root `Dockerfile` as a Web Service on port `8000` (optionally set `CORS_ORIGINS=https://your-app.vercel.app` and `DB_PATH=/data/links.db` if mounting a persistent disk).
- **Frontend (Vercel):** Import the repository with **Root Directory** set to `frontend`, **Build Command** `npm run build`, **Output Directory** `dist`, and set `VITE_API_BASE_URL` to your deployed backend URL.

---

## Architectural Trade-Offs

### `302 Found` vs. `301 Moved Permanently`
- **`301` (Permanent Redirect)** instructs browsers and intermediate CDNs to cache the redirect aggressively and bypass the shortener on repeat visits. While that reduces origin load, **click analytics become blind** after the first visit and destination changes or link expirations (`410 Gone`) cannot take effect for clients with cached entries.
- **`302` (Temporary Redirect)** ensures every click hits the backend, preserving **real-time click counting** and immediate **expiration enforcement** at the cost of handling each redirect request at the server.

### In-Memory `OrderedDict` LRU Cache (`max_size=100`)
- Hot short codes are served in **O(1)** time without repeating `SELECT` queries against SQLite, using `OrderedDict.move_to_end()` on hits and `popitem(last=False)` on eviction.
- Trade-offs:
  - The cache is **per-process**, so horizontally scaling to multiple worker processes/replicas would yield independent caches unless replaced with a shared cache (e.g., Redis).
  - Click increments still execute a synchronous `UPDATE` in SQLite on every redirect to keep analytics real-time; extreme write throughput would benefit from batched or asynchronous click buffering.

### SQLite B-Tree `UNIQUE INDEX` on `short_code`
- Creating a `UNIQUE INDEX` (`idx_links_short_code`) organizes `short_code` values in a **B-tree**, turning cache-miss lookups and stats queries from an `O(N)` full table scan into `O(log N)` index seeks while enforcing uniqueness at the storage layer.
- Trade-offs:
  - Every `INSERT` pays a small index maintenance overhead (`O(log N)`), which is negligible compared to read-heavy redirect traffic (`100:1`+ read-to-write ratio).
  - Base62 encoding of auto-incrementing integer IDs guarantees compact, collision-free codes without random-generation retries.
