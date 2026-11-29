"use client";

import { useState } from "react";
import { apiJson } from "@/lib/api";
import type { VodAnalysis } from "@/lib/types";

interface VodClipperSectionProps {
  onStatus: (msg: string, isError?: boolean) => void;
  onJumpToOverview: () => void;
}

/** Multi-signal VOD Clipper: analyzes full streams/videos and cuts face-tracked captioned clips. */
export function VodClipperSection({ onStatus, onJumpToOverview }: VodClipperSectionProps) {
  const [url, setUrl] = useState("");
  const [clipSeconds, setClipSeconds] = useState(45);
  const [topK, setTopK] = useState(0);
  const [burnCaptions, setBurnCaptions] = useState(true);
  const [crop9x16, setCrop9x16] = useState(true);
  const [scheduleAfter, setScheduleAfter] = useState(true);
  const [globalHook, setGlobalHook] = useState("");
  const [analysis, setAnalysis] = useState<VodAnalysis | null>(null);
  const [edits, setEdits] = useState<Record<number, { start: number; end: number; hook: string }>>({});

  const handleAnalyze = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!url.trim()) return;
    onStatus("Analyzing VOD transcript & heatmap for viral moments...");
    try {
      const data = await apiJson<VodAnalysis>("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ url: url.trim(), top_k: topK, clip_seconds: clipSeconds }),
      });
      setAnalysis(data);
      const nextEdits: Record<number, { start: number; end: number; hook: string }> = {};
      (data.moments || []).forEach((m, idx) => {
        nextEdits[idx] = { start: Math.floor(m.start), end: Math.ceil(m.end), hook: m.hook || "" };
      });
      setEdits(nextEdits);
      onStatus("");
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const triggerCut = async (moments: { start: number; end: number }[], hookOverride?: string) => {
    if (!analysis || !moments.length) return;
    onJumpToOverview();
    onStatus(`VOD Clipper started for ${moments.length} moment(s) — watch Activity Terminal.`);
    try {
      await apiJson("/api/vod/cut", {
        method: "POST",
        body: JSON.stringify({
          url: analysis.url,
          title: analysis.title,
          channel: analysis.channel,
          moments,
          burn_captions: burnCaptions,
          crop_9x16: crop9x16,
          schedule_after: scheduleAfter,
          hook_text: hookOverride !== undefined ? hookOverride : globalHook.trim(),
        }),
      });
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const modeLabel =
    analysis?.analysis_mode === "transcript+heatmap"
      ? "VIRAL TRANSCRIPT + HEATMAP"
      : analysis?.analysis_mode === "transcript"
        ? "VIRAL TRANSCRIPT SCORING (HOOK + PACING + PAYOFF)"
        : analysis?.has_heatmap
          ? "MOST-REPLAYED HEATMAP"
          : "INTERVAL FALLBACK";

  return (
    <>
      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <span className="mono-kicker">ORIGINALITY ENGINE // FULL STREAM OR PODCAST TO TIKTOK</span>
            <h3>VOD Heatmap &amp; Viral Moment Clipper</h3>
          </div>
          <span className="mono-meta">Auto 9:16 Face-Track • Word Captions • Anti-Flag Edits</span>
        </div>

        <form className="control-form" onSubmit={handleAnalyze}>
          <div className="input-row">
            <input
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="Paste full YouTube stream VOD or podcast URL..."
            />
            <select
              aria-label="Clip duration"
              value={clipSeconds}
              onChange={(e) => setClipSeconds(Number(e.target.value))}
            >
              <option value={30}>30s clips</option>
              <option value={45}>45s clips</option>
              <option value={60}>60s clips</option>
            </select>
            <select
              aria-label="Number of peaks"
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value))}
            >
              <option value={0}>All possible clips</option>
              <option value={5}>Top 5 peaks</option>
              <option value={10}>Top 10 peaks</option>
              <option value={20}>Top 20 peaks</option>
            </select>
            <button type="submit" className="btn-lime">
              Analyze VOD
            </button>
          </div>

          <div className="vod-options-row">
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={burnCaptions}
                onChange={(e) => setBurnCaptions(e.target.checked)}
              />
              <span>BURN WORD-BY-WORD CAPTIONS</span>
            </label>
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={crop9x16}
                onChange={(e) => setCrop9x16(e.target.checked)}
              />
              <span>9:16 VERTICAL CROP</span>
            </label>
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={scheduleAfter}
                onChange={(e) => setScheduleAfter(e.target.checked)}
              />
              <span>AUTO-SCHEDULE TO QUEUE</span>
            </label>
          </div>

          <input
            type="text"
            maxLength={80}
            value={globalHook}
            onChange={(e) => setGlobalHook(e.target.value)}
            placeholder="Optional global on-screen top hook (leave blank to use per-card hook)"
          />
        </form>
      </div>

      {analysis && (
        <div className="hud-panel">
          <div className="panel-head">
            <div>
              <span className="mono-kicker">
                {analysis.channel} • {modeLabel} ({analysis.duration_string})
              </span>
              <h3>{analysis.title}</h3>
            </div>
            <button
              type="button"
              className="btn-lime btn-sm"
              onClick={() => triggerCut((analysis.moments || []).map((m) => ({ start: m.start, end: m.end })))}
            >
              Cut &amp; Caption All Peaks
            </button>
          </div>

          <div className="card-grid">
            {(analysis.moments || []).map((m, idx) => {
              const ed = edits[idx] || { start: Math.floor(m.start), end: Math.ceil(m.end), hook: m.hook || "" };
              return (
                <article key={`${m.start}-${m.end}-${idx}`} className="clip-card">
                  <div className="thumb-wrap">
                    {analysis.thumbnail && <img src={analysis.thumbnail} alt="" loading="lazy" />}
                    <span className="badge">
                      {m.start_label || `${m.start}s`} – {m.end_label || `${m.end}s`}
                    </span>
                  </div>
                  <div className="card-body">
                    <span className="mono-kicker accent-lime">
                      RANK #{idx + 1} // {m.score}% VIRAL SCORE
                    </span>
                    <div className="heat-bar">
                      <div className="heat-bar-fill" style={{ width: `${Math.min(100, m.score)}%` }} />
                    </div>
                    <span className="mono-meta">
                      {(m.source || "peak").toUpperCase()}
                      {(m.signals || []).length ? ` • ${(m.signals || []).join(" · ")}` : ""}
                    </span>
                    <input
                      type="text"
                      maxLength={70}
                      value={ed.hook}
                      onChange={(e) =>
                        setEdits((prev) => ({ ...prev, [idx]: { ...ed, hook: e.target.value } }))
                      }
                      placeholder="Optional on-screen top hook (leave blank for none)"
                    />
                    <div className="input-row" style={{ marginTop: "0.25rem" }}>
                      <input
                        type="number"
                        min={0}
                        value={ed.start}
                        onChange={(e) =>
                          setEdits((prev) => ({ ...prev, [idx]: { ...ed, start: Number(e.target.value) } }))
                        }
                        aria-label="Start seconds"
                        style={{ width: 88 }}
                      />
                      <span className="mono-meta">to</span>
                      <input
                        type="number"
                        min={1}
                        value={ed.end}
                        onChange={(e) =>
                          setEdits((prev) => ({ ...prev, [idx]: { ...ed, end: Number(e.target.value) } }))
                        }
                        aria-label="End seconds"
                        style={{ width: 88 }}
                      />
                    </div>
                    <div className="card-actions">
                      <button
                        type="button"
                        className="btn-lime btn-sm"
                        onClick={() => {
                          if (ed.end <= ed.start) {
                            return onStatus("End seconds must be greater than start seconds.", true);
                          }
                          triggerCut([{ start: ed.start, end: ed.end }], ed.hook.trim());
                        }}
                      >
                        Cut &amp; Caption
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      )}
    </>
  );
}
