"use client";

import { useEffect, useState } from "react";
import { apiJson, formatBytes } from "@/lib/api";
import type { DownloadedClip, DownloadJob, PipelineStatus, QueueItem } from "@/lib/types";

/** 01 Overview: KPIs, pipeline metadata, active jobs, and live terminal logs. */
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
          <span className="mono-kicker">SCHEDULED QUEUE</span>
          <strong className="kpi-value">{status?.queue?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="mono-kicker">UPLOADED TO TIKTOK</span>
          <strong className="kpi-value accent-lime">{status?.uploaded?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="mono-kicker">DEDUPED HISTORY</span>
          <strong className="kpi-value">{status?.history?.length ?? 0}</strong>
        </div>
        <div className="kpi-card">
          <span className="mono-kicker">LOCAL VAULT</span>
          <strong className="kpi-value">{clips.length}</strong>
        </div>
      </div>

      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <span className="mono-kicker">ACTIVE CONFIG // LIVE RELOAD</span>
            <h3>Pipeline Rules</h3>
          </div>
          <span className="mono-meta">
            {(status?.uploaded?.length ?? 0)} uploaded • {(status?.history?.length ?? 0)} deduped
          </span>
        </div>
        <p className="mono-meta" style={{ margin: 0 }}>
          SOURCES: {(cfg.sources || []).join(" | ")} // WINDOWS: {winLabel}
        </p>
        {jobs.length > 0 && (
          <div className="queue-list" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
            {jobs.slice(0, 5).map((j) => (
              <div key={j.id} className="job-item">
                <span>
                  <strong>{j.status.toUpperCase()}</strong> {j.vertical ? "(9:16)" : ""} —{" "}
                  {j.filename || j.url}
                </span>
                <span className="mono-meta">{j.error || j.id}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="hud-panel">
        <div className="panel-head">
          <div>
            <span className="mono-kicker">REAL-TIME STREAM // ACTIVITY.LOG</span>
            <h3>Activity Terminal</h3>
          </div>
          <button type="button" className="btn-outline btn-sm" onClick={onClearLogs}>
            Clear View
          </button>
        </div>
        <pre className="live-log">{logs.length ? logs.join("\n") : "Waiting for activity..."}</pre>
      </div>
    </>
  );
}

/** 04 Uploaded Archive: completed TikTok posts. */
export function UploadedSection({ uploaded }: { uploaded: QueueItem[] }) {
  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <span className="mono-kicker">ARCHIVE // PUBLISHED TO TIKTOK</span>
          <h3>Uploaded Archive</h3>
        </div>
        <span className="mono-meta">{uploaded.length} posted</span>
      </div>
      {uploaded.length === 0 ? (
        <p className="muted">No videos uploaded to TikTok yet.</p>
      ) : (
        <div className="archive-grid">
          {uploaded.slice(0, 24).map((u, idx) => (
            <article key={`${u.clip_id}-${idx}`} className="download-card">
              <div>
                <span className="mono-kicker accent-lime">POSTED // {u.posted_at || ""}</span>
                <p style={{ margin: "0.35rem 0 0.25rem", fontWeight: 600 }}>
                  {u.description || u.filename}
                </p>
                <p className="mono-meta" style={{ margin: 0 }}>
                  {(u.hashtags || []).join(" ")}
                </p>
                <p className="mono-meta" style={{ margin: "0.35rem 0 0" }}>
                  {u.filename}
                </p>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

/** 05 Local Vault: downloaded MP4 files with inline preview and delete. */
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
          <span className="mono-kicker">DISK STORAGE // DOWNLOADS/</span>
          <h3>Local MP4 Vault</h3>
        </div>
        <span className="mono-meta">{clips.length} file(s)</span>
      </div>
      {clips.length === 0 ? (
        <p className="muted">Vault is empty.</p>
      ) : (
        <div className="vault-grid">
          {clips.map((clip) => (
            <article key={clip.filename} className="download-card">
              <video controls preload="metadata" src={clip.url} />
              <div className="mono-meta">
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

/** 06 Posting Schedule: live editor for schedule_config.json windows & sources. */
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
      onStatus("Saved posting schedule & windows to schedule_config.json!");
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <span className="mono-kicker">LIVE CONFIG // SCHEDULE_CONFIG.JSON</span>
          <h3>Posting Schedule &amp; Streamers</h3>
        </div>
      </div>
      <form className="control-form" onSubmit={handleSave}>
        <label className="field-stack">
          <span className="mono-kicker">STREAMERS / CHANNELS (COMMA-SEPARATED)</span>
          <input value={sourcesStr} onChange={(e) => setSourcesStr(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="mono-kicker">CLIPS PER DAY TARGET</span>
          <input
            type="number"
            min={1}
            max={10}
            value={clipsPerRun}
            onChange={(e) => setClipsPerRun(Number(e.target.value))}
          />
        </label>
        <label className="field-stack">
          <span className="mono-kicker">DEFAULT PEAK WINDOWS (HH:MM-HH:MM)</span>
          <input value={winDefault} onChange={(e) => setWinDefault(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="mono-kicker">TUE–THU PEAK WINDOWS (OPTIONAL)</span>
          <input value={winMidweek} onChange={(e) => setWinMidweek(e.target.value)} />
        </label>
        <label className="field-stack">
          <span className="mono-kicker">SUNDAY PEAK WINDOWS (OPTIONAL)</span>
          <input value={winSun} onChange={(e) => setWinSun(e.target.value)} />
        </label>
        <div className="modal-actions">
          <button type="submit" className="btn-lime">
            Save Schedule Config
          </button>
        </div>
      </form>
    </div>
  );
}

/** Modal to choose streamers before launching the continuous pipeline. */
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
            <span className="mono-kicker">PIPELINE TARGETS // SELECT SOURCES</span>
            <h3>Choose Streamers to Run</h3>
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
          <span className="mono-meta">Add one-off streamer or YouTube channel URL (optional):</span>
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
            Run Selected
          </button>
          <button type="button" className="btn-lime" onClick={() => onStart(null)}>
            ▶ Run All Streamers
          </button>
        </div>
      </div>
    </div>
  );
}
