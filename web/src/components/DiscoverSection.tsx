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

/** YouTube Data API Shorts discovery and direct clip download panel. */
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
    onStatus(`Searching YouTube Shorts for "${clean}"...`);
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
    onStatus("Queuing clip download...");
    try {
      await apiJson("/api/download", {
        method: "POST",
        body: JSON.stringify({ url, vertical: verticalCrop }),
      });
      onStatus("Download started — check Local Vault or Activity Terminal.");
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
            <span className="mono-kicker">YOUTUBE DATA API V3 // SHORTS DISCOVERY</span>
            <h3>Search Viral Clips</h3>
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
              placeholder="Search streamer, creator, or topic (e.g. ishowspeed, mrbeast)..."
            />
            <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
              <option value="all">All</option>
              <option value="streamer">Streamers</option>
              <option value="podcast">Podcasts</option>
            </select>
            <select
              value={maxDuration}
              onChange={(e) => setMaxDuration(Number(e.target.value))}
              aria-label="Max duration"
            >
              <option value={60}>≤ 60s</option>
              <option value={90}>≤ 90s</option>
              <option value={120}>≤ 2m</option>
            </select>
            <button type="submit" className="btn-lime">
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

          <div className="input-row" style={{ marginTop: "0.25rem" }}>
            <input
              type="url"
              value={directUrl}
              onChange={(e) => setDirectUrl(e.target.value)}
              placeholder="Or paste a direct YouTube Short / TikTok URL to download..."
            />
            <button
              type="button"
              className="btn-outline"
              onClick={() => directUrl.trim() && queueDownload(directUrl.trim())}
            >
              Download URL
            </button>
          </div>
        </form>
      </div>

      {results.length > 0 && (
        <div className="hud-panel">
          <div className="panel-head">
            <div>
              <span className="mono-kicker">RESULTS // SORTED BY VIEWS</span>
              <h3>Viral Shorts for &quot;{lastQuery}&quot;</h3>
            </div>
            <span className="mono-meta">{results.length} clips</span>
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
                  <p className="mono-meta">
                    {item.channel} • {formatViews(item.view_count)}
                  </p>
                  <div className="card-actions">
                    <button
                      type="button"
                      className="btn-lime btn-sm"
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
