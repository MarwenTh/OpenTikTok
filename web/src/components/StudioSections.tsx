"use client";

import { useEffect, useState } from "react";
import { apiJson, formatBytes } from "@/lib/api";
import type { DownloadedClip, DownloadJob, PipelineStatus, QueueItem } from "@/lib/types";

/** Overview: live counts, active sources, jobs, and scrollable console. */
export function OverviewSection({
  status,
  clips,
  jobs,
  logs,
  onClearLogs,
}: {
  status: PipelineStatus | null;
  clips: DownloadedClip[];
  jobs: DownloadJob[];
  logs: string[];
  onClearLogs: () => void;
}) {
  const cfg = status?.config || {};
  const pw = cfg.post_windows;
  const winLabel = Array.isArray(pw) ? pw.join(", ") : (pw?.default || []).join(", ");

  return (
    <>
      <div className="kpi-grid">
        <div className="kpi-card">
          <span className="kpi-label">Scheduled</span>
          <strong className="kpi-value">{status?.queue?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Published</span>
          <strong className="kpi-value accent">{status?.uploaded?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Tracked history</span>
          <strong className="kpi-value">{status?.history?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Saved in vault</span>
          <strong className="kpi-value">{clips.length}</strong>
        </div>
      </div>

      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <h3>Active pipeline</h3>
            <p className="panel-sub">
              Sources: {(cfg.sources || []).join(", ") || "None"} | Windows: {winLabel || "Default"}
            </p>
          </div>
        </div>
        {jobs.length > 0 && (
          <div className="queue-list">
            {jobs.slice(0, 5).map((j) => (
              <div key={j.id} className="job-item">
                <span>
                  <strong>{j.status}</strong> {j.vertical ? "(9:16)" : ""} — {j.filename || j.url}
                </span>
                <span className="mono-time">{j.error || j.id}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <h3>Live console</h3>
            <p className="panel-sub">Downloads, ffmpeg renders, and upload status.</p>
          </div>
          <button type="button" className="btn-outline btn-sm" onClick={onClearLogs}>
            Clear view
          </button>
        </div>
        <pre className="live-log">{logs.length ? logs.join("\n") : "Waiting for activity..."}</pre>
      </div>
    </>
  );
}

/** Published clips archive. */
export function UploadedSection({ uploaded }: { uploaded: QueueItem[] }) {
  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <h3>Published clips</h3>
          <p className="panel-sub">{uploaded.length} posted to TikTok</p>
        </div>
      </div>
      {uploaded.length === 0 ? (
        <p className="muted">No videos published yet.</p>
      ) : (
        <div className="archive-grid">
          {uploaded.slice(0, 24).map((u, idx) => (
            <article key={`${u.clip_id}-${idx}`} className="download-card">
              <span className="mono-time">{u.posted_at || "Posted"}</span>
              <p style={{ margin: 0, fontWeight: 600 }}>{u.description || u.filename}</p>
              <p className="meta-text" style={{ margin: 0 }}>
                {(u.hashtags || []).join(" ")}
              </p>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

/** Local MP4 vault with inline playback and download/delete actions. */
export function VaultSection({
  clips,
  onRefresh,
}: {
  clips: DownloadedClip[];
  onRefresh: () => void;
}) {
  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <h3>Local vault</h3>
          <p className="panel-sub">{clips.length} video file(s) ready on disk</p>
        </div>
      </div>
      {clips.length === 0 ? (
        <p className="muted">Your vault is empty. Cut a clip from VOD Clipper or Discover Shorts.</p>
      ) : (
        <div className="vault-grid">
          {clips.map((clip) => (
            <article key={clip.filename} className="download-card">
              <video controls preload="metadata" src={clip.url} />
              <div className="mono-time" style={{ wordBreak: "break-all" }}>
                {clip.filename} ({formatBytes(clip.size_bytes)})
              </div>
              <div className="card-actions">
                <a
                  className="btn-outline btn-sm"
                  href={clip.url}
                  download={clip.filename}
                  style={{ textDecoration: "none" }}
                >
                  Save MP4
                </a>
                <button
                  type="button"
                  className="btn-outline btn-sm"
                  onClick={async () => {
                    await apiJson(`/api/downloads/${encodeURIComponent(clip.filename)}`, {
                      method: "DELETE",
                    });
                    onRefresh();
                  }}
                >
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

/** Posting schedule & sources editor. */
export function ScheduleSection({
  status,
  onRefresh,
  onStatus,
}: {
  status: PipelineStatus | null;
  onRefresh: () => void;
  onStatus: (msg: string, isError?: boolean) => void;
}) {
  const [sourcesStr, setSourcesStr] = useState("");
  const [clipsPerRun, setClipsPerRun] = useState(2);
  const [winDefault, setWinDefault] = useState("");
  const [winMidweek, setWinMidweek] = useState("");
  const [winSun, setWinSun] = useState("");

  useEffect(() => {
    if (!status?.config) return;
    const cfg = status.config;
    const pw = cfg.post_windows;
    setSourcesStr((cfg.sources || []).join(", "));
    setClipsPerRun(cfg.clips_per_run || 2);
    setWinDefault(Array.isArray(pw) ? pw.join(", ") : (pw?.default || []).join(", "));
    setWinMidweek(Array.isArray(pw) ? "" : (pw?.tue || []).join(", "));
    setWinSun(Array.isArray(pw) ? "" : (pw?.sun || []).join(", "));
  }, [status?.config]);

  const splitCsv = (s: string) =>
    s
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const post_windows: Record<string, string[]> = { default: splitCsv(winDefault) };
    const mid = splitCsv(winMidweek);
    if (mid.length) {
      post_windows.tue = mid;
      post_windows.wed = mid;
      post_windows.thu = mid;
    }
    const sun = splitCsv(winSun);
    if (sun.length) post_windows.sun = sun;

    try {
      await apiJson("/api/schedule/config", {
        method: "POST",
        body: JSON.stringify({
          sources: splitCsv(sourcesStr),
          clips_per_run: clipsPerRun,
          post_windows,
        }),
      });
      onStatus("Saved schedule settings.");
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <h3>Posting schedule</h3>
          <p className="panel-sub">Changes apply immediately to the running pipeline.</p>
        </div>
      </div>
      <form className="control-form" onSubmit={handleSave}>
        <label className="field-stack">
          <span className="field-label">Creators and channels (comma-separated)</span>
          <input value={sourcesStr} onChange={(e) => setSourcesStr(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="field-label">Clips per day</span>
          <input
            type="number"
            min={1}
            max={10}
            value={clipsPerRun}
            onChange={(e) => setClipsPerRun(Number(e.target.value))}
          />
        </label>
        <label className="field-stack">
          <span className="field-label">Default posting windows (HH:MM-HH:MM)</span>
          <input value={winDefault} onChange={(e) => setWinDefault(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="field-label">Tue–Thu windows (optional)</span>
          <input value={winMidweek} onChange={(e) => setWinMidweek(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="field-label">Sunday windows (optional)</span>
          <input value={winSun} onChange={(e) => setWinSun(e.target.value)} />
        </label>
        <div className="modal-actions">
          <button type="submit" className="btn-primary">
            Save schedule
          </button>
        </div>
      </form>
    </div>
  );
}

/** Source selector modal shown before launching the continuous pipeline. */
export function PipelineModal({
  sources,
  onClose,
  onStart,
}: {
  sources: string[];
  onClose: () => void;
  onStart: (selected: string[] | null) => void;
}) {
  const [checked, setChecked] = useState<string[]>(sources);
  const [custom, setCustom] = useState("");

  const toggle = (src: string) =>
    setChecked((prev) => (prev.includes(src) ? prev.filter((x) => x !== src) : [...prev, src]));

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card hud-panel">
        <div className="panel-head">
          <div>
            <h3>Choose creators to run</h3>
            <p className="panel-sub">Pick specific channels or run everything in your schedule.</p>
          </div>
          <button type="button" className="btn-icon" aria-label="Close" onClick={onClose}>
            ✕
          </button>
        </div>
        <div className="modal-sources">
          {sources.map((src) => (
            <label key={src} className="crop-switch">
              <input
                type="checkbox"
                checked={checked.includes(src)}
                onChange={() => toggle(src)}
              />
              <span>{src}</span>
            </label>
          ))}
        </div>
        <label className="field-stack" style={{ marginTop: "0.75rem" }}>
          <span className="field-label">One-off creator or YouTube channel URL (optional)</span>
          <input
            type="text"
            value={custom}
            onChange={(e) => setCustom(e.target.value)}
            placeholder="e.g. CaseOh or https://www.youtube.com/@Channel"
          />
        </label>
        <div className="modal-actions">
          <button type="button" className="btn-outline" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="btn-outline"
            onClick={() => {
              const list = [...checked];
              if (custom.trim()) list.push(custom.trim());
              if (list.length) onStart(list);
            }}
          >
            Run selected
          </button>
          <button type="button" className="btn-primary" onClick={() => onStart(null)}>
            Run all creators
          </button>
        </div>
      </div>
    </div>
  );
}
