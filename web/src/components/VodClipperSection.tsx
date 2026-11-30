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
  const [pendingCut, setPendingCut] = useState<{
    moments: { start: number; end: number }[];
    hookOverride?: string;
  } | null>(null);
  const [previewMoment, setPreviewMoment] = useState<{
    idx: number;
    start: number;
    end: number;
    hook: string;
    label: string;
  } | null>(null);

  const handleAnalyze = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!url.trim()) return;
    onStatus("Scanning video transcript and replay peaks...");
    try {
      const data = await apiJson<VodAnalysis>("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ url: url.trim(), top_k: topK, clip_seconds: clipSeconds }),
      });
      setAnalysis(data);
      const nextEdits: Record<number, { start: number; end: number; hook: string }> = {};
      (data.moments || []).forEach((m, idx) => {
        nextEdits[idx] = { start: Math.floor(m.start), end: Math.ceil(m.end), hook: "" };
      });
      setEdits(nextEdits);
      onStatus("");
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const executeCut = async (burnHeadline: boolean) => {
    if (!analysis || !pendingCut || !pendingCut.moments.length) return;
    const { moments, hookOverride } = pendingCut;
    setPendingCut(null);
    onJumpToOverview();
    onStatus(
      `Cutting ${moments.length} clip(s) (${burnHeadline ? "with on-screen headline" : "captions only"}) — follow progress in the console.`
    );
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
          burn_headline: burnHeadline,
          schedule_after: scheduleAfter,
          hook_text: hookOverride !== undefined ? hookOverride : globalHook.trim(),
        }),
      });
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  return (
    <>
      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <h3>Cut clips from a full video</h3>
            <p className="panel-sub">
              Paste a YouTube stream or podcast to find high-energy moments, track faces in 9:16, and burn captions.
            </p>
          </div>
        </div>

        <form className="control-form" onSubmit={handleAnalyze}>
          <div className="input-row">
            <input
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="Paste a YouTube video or livestream URL..."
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
              aria-label="Number of moments"
              value={topK}
              onChange={(e) => setTopK(Number(e.target.value))}
            >
              <option value={0}>All moments</option>
              <option value={5}>Top 5</option>
              <option value={10}>Top 10</option>
              <option value={20}>Top 20</option>
            </select>
            <button type="submit" className="btn-primary">
              Find moments
            </button>
          </div>

          <div className="vod-options-row">
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={burnCaptions}
                onChange={(e) => setBurnCaptions(e.target.checked)}
              />
              <span>Burn word-by-word captions</span>
            </label>
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={crop9x16}
                onChange={(e) => setCrop9x16(e.target.checked)}
              />
              <span>Face-tracked 9:16 crop</span>
            </label>
            <label className="crop-switch">
              <input
                type="checkbox"
                checked={scheduleAfter}
                onChange={(e) => setScheduleAfter(e.target.checked)}
              />
              <span>Add to posting queue</span>
            </label>
          </div>

          <input
            type="text"
            maxLength={80}
            value={globalHook}
            onChange={(e) => setGlobalHook(e.target.value)}
            placeholder="Optional top hook for all clips (leave blank to edit per clip)"
          />
        </form>
      </div>

      {analysis && (
        <div className="hud-panel">
          <div className="panel-head">
            <div>
              <h3>{analysis.title}</h3>
              <p className="panel-sub">
                {analysis.channel} ({analysis.duration_string}) — {(analysis.moments || []).length} moments found
              </p>
            </div>
            <button
              type="button"
              className="btn-primary btn-sm"
              onClick={() =>
                setPendingCut({
                  moments: (analysis.moments || []).map((m) => ({ start: m.start, end: m.end })),
                })
              }
            >
              Cut all moments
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
                    <div className="cal-event-top">
                      <span style={{ fontWeight: 600, fontSize: "0.86rem" }}>Moment #{idx + 1}</span>
                      <span className="mono-time">{m.score}% match</span>
                    </div>
                    <div className="heat-bar">
                      <div className="heat-bar-fill" style={{ width: `${Math.min(100, m.score)}%` }} />
                    </div>
                    {(m.signals || []).length > 0 && (
                      <span className="meta-text">{(m.signals || []).map((s) => s.toLowerCase()).join(", ")}</span>
                    )}
                    <input
                      type="text"
                      maxLength={70}
                      value={ed.hook}
                      onChange={(e) =>
                        setEdits((prev) => ({ ...prev, [idx]: { ...ed, hook: e.target.value } }))
                      }
                      placeholder="Leave blank for Gemini AI headline (or type custom)"
                    />
                    <div className="input-row">
                      <input
                        type="number"
                        min={0}
                        value={ed.start}
                        onChange={(e) =>
                          setEdits((prev) => ({ ...prev, [idx]: { ...ed, start: Number(e.target.value) } }))
                        }
                        aria-label="Start seconds"
                        style={{ width: 84 }}
                      />
                      <span className="meta-text">to</span>
                      <input
                        type="number"
                        min={1}
                        value={ed.end}
                        onChange={(e) =>
                          setEdits((prev) => ({ ...prev, [idx]: { ...ed, end: Number(e.target.value) } }))
                        }
                        aria-label="End seconds"
                        style={{ width: 84 }}
                      />
                    </div>
                    <div className="card-actions">
                      <button
                        type="button"
                        className="btn-outline btn-sm"
                        onClick={() =>
                          setPreviewMoment({
                            idx,
                            start: ed.start,
                            end: ed.end,
                            hook: ed.hook,
                            label: `${m.start_label || `${ed.start}s`} – ${m.end_label || `${ed.end}s`}`,
                          })
                        }
                      >
                        Preview
                      </button>
                      <button
                        type="button"
                        className="btn-primary btn-sm"
                        onClick={() => {
                          if (ed.end <= ed.start) {
                            return onStatus("End time must be after start time.", true);
                          }
                          setPendingCut({
                            moments: [{ start: ed.start, end: ed.end }],
                            hookOverride: ed.hook.trim(),
                          });
                        }}
                      >
                        Cut clip
                      </button>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        </div>
      )}

      {previewMoment && analysis?.id && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setPreviewMoment(null);
          }}
        >
          <div className="modal-card vod-preview-modal hud-panel">
            <div className="panel-head">
              <div>
                <h3>
                  Preview moment #{previewMoment.idx + 1} ({previewMoment.label})
                </h3>
                <p className="panel-sub">{analysis.title}</p>
              </div>
              <button
                type="button"
                className="btn-icon"
                aria-label="Close"
                onClick={() => setPreviewMoment(null)}
              >
                ✕
              </button>
            </div>
            <div className="vod-embed-wrap">
              <iframe
                key={`${analysis.id}-${previewMoment.start}-${previewMoment.end}`}
                src={`https://www.youtube.com/embed/${encodeURIComponent(analysis.id)}?start=${Math.max(0, Math.floor(previewMoment.start))}&end=${Math.max(1, Math.ceil(previewMoment.end))}&autoplay=1&rel=0`}
                title={`Preview moment ${previewMoment.idx + 1}`}
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                allowFullScreen
              />
            </div>
            <div className="modal-actions">
              <button type="button" className="btn-outline" onClick={() => setPreviewMoment(null)}>
                Close
              </button>
              <button
                type="button"
                className="btn-primary"
                onClick={() => {
                  const pm = previewMoment;
                  setPreviewMoment(null);
                  setPendingCut({
                    moments: [{ start: pm.start, end: pm.end }],
                    hookOverride: pm.hook.trim(),
                  });
                }}
              >
                Cut this clip
              </button>
            </div>
          </div>
        </div>
      )}

      {pendingCut && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setPendingCut(null);
          }}
        >
          <div className="modal-card hud-panel">
            <div className="panel-head">
              <div>
                <h3>Add headline on the video?</h3>
                <p className="panel-sub">
                  Cutting {pendingCut.moments.length} clip(s). Gemini AI will write a catchy TikTok posting title and
                  hashtags either way.
                </p>
              </div>
              <button
                type="button"
                className="btn-icon"
                aria-label="Close"
                onClick={() => setPendingCut(null)}
              >
                ✕
              </button>
            </div>
            {pendingCut.hookOverride ? (
              <p className="meta-text" style={{ margin: "0 0 0.5rem" }}>
                Custom headline: <strong>&quot;{pendingCut.hookOverride}&quot;</strong>
              </p>
            ) : (
              <p className="meta-text" style={{ margin: "0 0 0.5rem" }}>
                If enabled, Gemini AI will generate a 4–8 word curiosity headline and burn it onto the top of the video.
              </p>
            )}
            <div className="modal-actions">
              <button type="button" className="btn-outline" onClick={() => setPendingCut(null)}>
                Cancel
              </button>
              <button type="button" className="btn-outline" onClick={() => executeCut(false)}>
                No, captions only
              </button>
              <button type="button" className="btn-primary" onClick={() => executeCut(true)}>
                Yes, add headline
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
