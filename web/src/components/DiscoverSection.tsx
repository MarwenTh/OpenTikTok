"use client";

import { useState } from "react";
import { apiJson, formatViews } from "@/lib/api";
import type { SearchResult } from "@/lib/types";

interface DiscoverSectionProps {
  verticalCrop: boolean;
  onStatus: (msg: string, isError?: boolean) => void;
  onResultsCount: (n: number) => void;
  onRefresh: () => void;
}

const PRESETS = ["ishowspeed", "kaicenat", "mrbeast", "shxtsngigs", "caseoh", "theo von"];

/** YouTube Shorts discovery and direct clip download panel. */
export function DiscoverSection({
  verticalCrop,
  onStatus,
  onResultsCount,
  onRefresh,
}: DiscoverSectionProps) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [maxDuration, setMaxDuration] = useState(90);
  const [directUrl, setDirectUrl] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [lastQuery, setLastQuery] = useState("");

  const runSearch = async (qStr: string) => {
    const clean = qStr.trim();
    if (!clean) return;
    onStatus(`Searching Shorts for "${clean}"...`);
    try {
      const data = await apiJson<{ results: SearchResult[] }>(
        `/api/search?q=${encodeURIComponent(clean)}&category=${encodeURIComponent(category)}&max_duration=${maxDuration}&limit=12`
      );
      setResults(data.results || []);
      setLastQuery(clean);
      onResultsCount((data.results || []).length);
      onStatus("");
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const queueDownload = async (url: string) => {
    onStatus("Starting clip download...");
    try {
      await apiJson("/api/download", {
        method: "POST",
        body: JSON.stringify({ url, vertical: verticalCrop }),
      });
      onStatus("Download started — check Vault or the console on Overview.");
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  return (
    <>
      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <h3>Search YouTube Shorts</h3>
            <p className="panel-sub">Find high-view clips or paste a direct link to download.</p>
          </div>
        </div>

        <form
          className="control-form"
          onSubmit={(e) => {
            e.preventDefault();
            runSearch(query);
          }}
        >
          <div className="input-row">
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search creator or topic (e.g. mrbeast, ishowspeed)..."
            />
            <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
              <option value="all">All categories</option>
              <option value="streamer">Streamers</option>
              <option value="podcast">Podcasts</option>
            </select>
            <select
              value={maxDuration}
              onChange={(e) => setMaxDuration(Number(e.target.value))}
              aria-label="Max duration"
            >
              <option value={60}>Under 60s</option>
              <option value={90}>Under 90s</option>
              <option value={120}>Under 2m</option>
            </select>
            <button type="submit" className="btn-primary">
              Search
            </button>
          </div>

          <div className="chips">
            {PRESETS.map((p) => (
              <button
                key={p}
                type="button"
                className="chip"
                onClick={() => {
                  setQuery(p);
                  runSearch(p);
                }}
              >
                {p}
              </button>
            ))}
          </div>

          <div className="input-row">
            <input
              type="url"
              value={directUrl}
              onChange={(e) => setDirectUrl(e.target.value)}
              placeholder="Or paste a YouTube Short / TikTok link..."
            />
            <button
              type="button"
              className="btn-outline"
              onClick={() => directUrl.trim() && queueDownload(directUrl.trim())}
            >
              Download link
            </button>
          </div>
        </form>
      </div>

      {results.length > 0 && (
        <div className="hud-panel">
          <div className="panel-head">
            <div>
              <h3>Results for &quot;{lastQuery}&quot;</h3>
              <p className="panel-sub">{results.length} clips sorted by views</p>
            </div>
          </div>
          <div className="card-grid">
            {results.map((item) => (
              <article key={item.id} className="clip-card">
                <div className="thumb-wrap">
                  <img src={item.thumbnail} alt="" loading="lazy" />
                  <span className="badge">{item.duration_string}</span>
                </div>
                <div className="card-body">
                  <h3 className="card-title">{item.title}</h3>
                  <p className="meta-text" style={{ margin: 0 }}>
                    {item.channel} — {formatViews(item.view_count)}
                  </p>
                  <div className="card-actions">
                    <button
                      type="button"
                      className="btn-primary btn-sm"
                      onClick={() => queueDownload(item.url)}
                    >
                      Download
                    </button>
                    <a
                      className="btn-outline btn-sm"
                      href={item.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ textDecoration: "none" }}
                    >
                      Open
                    </a>
                  </div>
                </div>
              </article>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
