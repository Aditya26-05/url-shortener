import { FormEvent, useCallback, useEffect, useState } from "react";

const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000"
).replace(/\/+$/, "");

interface CreateLinkResponse {
  short_code: string;
  short_url: string;
  long_url: string;
  expires_at: string | null;
}

interface LinkStats {
  short_code: string;
  long_url: string;
  clicks: number;
  expires_at: string | null;
}

function extractApiError(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (typeof first === "object" && first !== null && "msg" in first) {
        return String((first as { msg: unknown }).msg);
      }
    }
  }
  return fallback;
}

function normalizeShortCode(input: string): string {
  const trimmed = input.trim();
  if (!trimmed) {
    return "";
  }
  try {
    const parsed = new URL(trimmed);
    const segments = parsed.pathname.split("/").filter(Boolean);
    return segments[segments.length - 1] ?? "";
  } catch {
    return trimmed.replace(/^\/+/, "");
  }
}

export default function App() {
  const [longUrl, setLongUrl] = useState("");
  const [customAlias, setCustomAlias] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createdLink, setCreatedLink] = useState<CreateLinkResponse | null>(null);
  const [copied, setCopied] = useState(false);

  const [lookupCode, setLookupCode] = useState("");
  const [stats, setStats] = useState<LinkStats | null>(null);
  const [statsError, setStatsError] = useState<string | null>(null);
  const [loadingStats, setLoadingStats] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(false);

  const fetchStats = useCallback(async (rawCode: string) => {
    const code = normalizeShortCode(rawCode);
    if (!code) {
      setStatsError("Enter a short code or short URL.");
      return;
    }

    setLoadingStats(true);
    setStatsError(null);
    try {
      const response = await fetch(
        `${API_BASE_URL}/api/links/${encodeURIComponent(code)}/stats`
      );
      const data: unknown = await response.json();
      if (!response.ok) {
        setStats(null);
        setStatsError(extractApiError(data, "Link not found."));
        return;
      }
      setStats(data as LinkStats);
    } catch {
      setStats(null);
      setStatsError("Unable to reach the analytics API.");
    } finally {
      setLoadingStats(false);
    }
  }, []);

  useEffect(() => {
    if (!autoRefresh || !stats?.short_code) {
      return;
    }
    const timer = window.setInterval(() => {
      void fetchStats(stats.short_code);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [autoRefresh, fetchStats, stats?.short_code]);

  async function handleCreateSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCreateError(null);
    setCopied(false);
    setCreating(true);

    try {
      const body: Record<string, string> = {
        long_url: longUrl.trim(),
      };
      if (customAlias.trim()) {
        body.custom_alias = customAlias.trim();
      }
      if (expiresAt) {
        const parsedExpiry = new Date(expiresAt);
        if (Number.isNaN(parsedExpiry.getTime())) {
          setCreateError("Please enter a valid expiration date and time.");
          return;
        }
        body.expires_at = parsedExpiry.toISOString();
      }

      const response = await fetch(`${API_BASE_URL}/api/links`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data: unknown = await response.json();

      if (!response.ok) {
        setCreateError(extractApiError(data, "Failed to shorten URL."));
        return;
      }

      const created = data as CreateLinkResponse;
      setCreatedLink(created);
      setLookupCode(created.short_code);
      setLongUrl("");
      setCustomAlias("");
      setExpiresAt("");
      void fetchStats(created.short_code);
    } catch {
      setCreateError("Unable to reach the backend service.");
    } finally {
      setCreating(false);
    }
  }

  async function handleCopy() {
    if (!createdLink) {
      return;
    }
    try {
      await navigator.clipboard.writeText(createdLink.short_url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCreateError("Clipboard access denied. Copy the URL manually.");
    }
  }

  function handleStatsSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void fetchStats(lookupCode);
  }

  return (
    <main className="container">
      <header className="header">
        <span className="badge">FastAPI + SQLite + OrderedDict LRU</span>
        <h1>URL Shortener &amp; Click Analytics</h1>
        <p className="subtitle">
          Base62 short links with O(1) LRU redirect caching and live click tracking.
        </p>
      </header>

      <section className="card">
        <h2>Shorten a URL</h2>
        <form onSubmit={handleCreateSubmit} className="form">
          <label className="field">
            <span>Destination URL *</span>
            <input
              type="url"
              required
              placeholder="https://example.com/very/long/path"
              value={longUrl}
              onChange={(e) => setLongUrl(e.target.value)}
            />
          </label>

          <div className="row">
            <label className="field">
              <span>Custom Alias (optional)</span>
              <input
                type="text"
                minLength={3}
                maxLength={32}
                pattern="[A-Za-z0-9_\-]+"
                placeholder="my-alias"
                value={customAlias}
                onChange={(e) => setCustomAlias(e.target.value)}
              />
            </label>

            <label className="field">
              <span>Expires At (optional)</span>
              <input
                type="datetime-local"
                value={expiresAt}
                onChange={(e) => setExpiresAt(e.target.value)}
              />
            </label>
          </div>

          <button type="submit" disabled={creating} className="btn-primary">
            {creating ? "Creating..." : "Create Short Link"}
          </button>
        </form>

        {createError && <p className="alert error">{createError}</p>}

        {createdLink && (
          <div className="result-box">
            <div>
              <span className="label">Short URL</span>
              <a
                href={createdLink.short_url}
                target="_blank"
                rel="noopener noreferrer"
                className="short-link"
              >
                {createdLink.short_url}
              </a>
            </div>
            <button type="button" onClick={handleCopy} className="btn-secondary">
              {copied ? "Copied!" : "Copy"}
            </button>
          </div>
        )}
      </section>

      <section className="card">
        <div className="section-head">
          <h2>Live Click Analytics</h2>
          <label className="toggle">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            <span>Auto-refresh (3s)</span>
          </label>
        </div>

        <form onSubmit={handleStatsSubmit} className="lookup-form">
          <input
            type="text"
            placeholder="Enter short code or full short URL"
            value={lookupCode}
            onChange={(e) => setLookupCode(e.target.value)}
          />
          <button type="submit" disabled={loadingStats} className="btn-secondary">
            {loadingStats ? "Loading..." : "Check Stats"}
          </button>
        </form>

        {statsError && <p className="alert error">{statsError}</p>}

        {stats && (
          <dl className="stats-grid">
            <div className="stat-item">
              <dt>Short Code</dt>
              <dd className="mono">{stats.short_code}</dd>
            </div>
            <div className="stat-item">
              <dt>Total Clicks</dt>
              <dd className="clicks-count">{stats.clicks}</dd>
            </div>
            <div className="stat-item full">
              <dt>Destination URL</dt>
              <dd className="truncate">{stats.long_url}</dd>
            </div>
            <div className="stat-item full">
              <dt>Status &amp; Expiration</dt>
              <dd>
                {stats.expires_at ? (() => {
                  const parsed = new Date(stats.expires_at);
                  if (Number.isNaN(parsed.getTime())) {
                    return <span className="status">Invalid expiration date</span>;
                  }
                  return parsed.getTime() <= Date.now() ? (
                    <span className="status expired">
                      Expired ({parsed.toLocaleString()})
                    </span>
                  ) : (
                    <span className="status active">
                      Active until {parsed.toLocaleString()}
                    </span>
                  );
                })() : (
                  <span className="status active">Active (Never expires)</span>
                )}
              </dd>
            </div>
          </dl>
        )}
      </section>
    </main>
  );
}
