"use client";

import { useEffect, useMemo, useState } from "react";
import { apiJson, formatDayHeading, streamerColor } from "@/lib/api";
import type { QueueItem } from "@/lib/types";

interface QueueSectionProps {
  queue: QueueItem[];
  isRunning: boolean;
  pipelineMode?: "full" | "publish_only" | null;
  onTogglePublishOnly: () => void;
  onRefresh: () => void;
  onStatus: (msg: string, isError?: boolean) => void;
  onJumpToOverview: () => void;
}

/** Calendar and list views for upcoming TikTok posts with a 9:16 preview and edit modal. */
export function QueueSection({
  queue,
  isRunning,
  pipelineMode,
  onTogglePublishOnly,
  onRefresh,
  onStatus,
  onJumpToOverview,
}: QueueSectionProps) {
  const [viewMode, setViewMode] = useState<"calendar" | "list">("calendar");
  const [streamerFilter, setStreamerFilter] = useState("all");
  const [editing, setEditing] = useState<QueueItem | null>(null);
  const [descVal, setDescVal] = useState("");
  const [tagsVal, setTagsVal] = useState("");
  const [schedVal, setSchedVal] = useState("");

  const channels = useMemo(
    () => [...new Set(queue.map((q) => q.channel || "Unknown"))].sort(),
    [queue]
  );

  const filtered = useMemo(
    () =>
      queue
        .filter((q) => streamerFilter === "all" || (q.channel || "Unknown") === streamerFilter)
        .sort((a, b) => (a.scheduled_at || "").localeCompare(b.scheduled_at || "")),
    [queue, streamerFilter]
  );

  const groupedByDate = useMemo(() => {
    const map = new Map<string, QueueItem[]>();
    filtered.forEach((q) => {
      const key = (q.scheduled_at || "").slice(0, 10) || "Unscheduled";
      const list = map.get(key) || [];
      list.push(q);
      map.set(key, list);
    });
    return [...map.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [filtered]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setEditing(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const openModal = (q: QueueItem) => {
    setEditing(q);
    setDescVal(q.description || "");
    setTagsVal((q.hashtags || []).join(" "));
    setSchedVal((q.scheduled_at || "").slice(0, 16));
  };

  const handleUploadNow = async (q: QueueItem) => {
    onJumpToOverview();
    onStatus(`Posting ${q.filename} now...`);
    try {
      await apiJson(`/api/queue/${encodeURIComponent(q.clip_id)}/upload-now`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const handleDelete = async (q: QueueItem) => {
    try {
      await apiJson(`/api/queue/${encodeURIComponent(q.clip_id)}`, { method: "DELETE" });
      onStatus(`Removed ${q.filename} from queue.`);
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editing) return;
    try {
      await apiJson(`/api/queue/${encodeURIComponent(editing.clip_id)}/update`, {
        method: "POST",
        body: JSON.stringify({
          description: descVal,
          hashtags: tagsVal,
          scheduled_at: schedVal,
        }),
      });
      setEditing(null);
      onStatus("Saved changes.");
      onRefresh();
    } catch (err) {
      onStatus((err as Error).message, true);
    }
  };

  const todayIso = new Date().toISOString().slice(0, 10);
  const activeVideoFile = editing ? editing.edited_filename || editing.filename : "";

  return (
    <div className="hud-panel">
      <div className="panel-head">
        <div>
          <h3>Upcoming posts</h3>
          <p className="panel-sub">Click any clip to preview the video and edit its caption or time.</p>
        </div>
        <div className="card-actions" style={{ marginTop: 0 }}>
          <button
            type="button"
            className={isRunning ? "btn-outline btn-sm" : "btn-primary btn-sm"}
            onClick={onTogglePublishOnly}
            title="Publish only queued clips at their scheduled times (no new downloads)"
          >
            {isRunning
              ? pipelineMode === "publish_only"
                ? "Stop publishing"
                : "Stop pipeline"
              : "Start publishing"}
          </button>
          <select
            aria-label="Filter by creator"
            value={streamerFilter}
            onChange={(e) => setStreamerFilter(e.target.value)}
          >
            <option value="all">All creators</option>
            {channels.map((ch) => (
              <option key={ch} value={ch}>
                {ch}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="btn-outline btn-sm"
            onClick={() => setViewMode(viewMode === "calendar" ? "list" : "calendar")}
          >
            {viewMode === "calendar" ? "List view" : "Calendar view"}
          </button>
        </div>
      </div>

      {viewMode === "calendar" ? (
        groupedByDate.length === 0 ? (
          <p className="muted">No clips scheduled yet. Cut a VOD or start the pipeline to fill your week.</p>
        ) : (
          <div className="calendar-grid">
            {groupedByDate.map(([dateKey, items]) => (
              <div key={dateKey} className={`cal-day-col${dateKey === todayIso ? " today" : ""}`}>
                <div className="cal-day-head">
                  <span className="cal-day-title">
                    {formatDayHeading(dateKey)}
                    {dateKey === todayIso ? " (Today)" : ""}
                  </span>
                  <span className="meta-text">{items.length} clips</span>
                </div>
                <div className="cal-events">
                  {items.map((q) => {
                    const color = streamerColor(q.channel);
                    return (
                      <article
                        key={q.clip_id}
                        className="cal-event"
                        style={{ ["--ev-color" as string]: color }}
                        onClick={() => openModal(q)}
                      >
                        <div className="cal-event-top">
                          <span className="cal-time">{(q.scheduled_at || "").slice(11, 16) || "--:--"}</span>
                          <span className="cal-streamer" title={q.channel || "Creator"}>
                            {q.channel || "Creator"}
                          </span>
                        </div>
                        <div className="cal-desc">{q.description || q.filename}</div>
                        <div className="meta-text">{(q.hashtags || []).slice(0, 4).join(" ")}</div>
                        <div className="card-actions" style={{ paddingTop: "0.2rem" }}>
                          <button
                            type="button"
                            className="btn-primary btn-sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleUploadNow(q);
                            }}
                          >
                            Post now
                          </button>
                          <button
                            type="button"
                            className="btn-outline btn-sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleDelete(q);
                            }}
                          >
                            Remove
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        )
      ) : (
        <div className="queue-list">
          {filtered.length === 0 ? (
            <p className="muted">No clips scheduled yet.</p>
          ) : (
            filtered.map((q) => (
              <div
                key={q.clip_id}
                className="job-item"
                style={{ cursor: "pointer" }}
                onClick={() => openModal(q)}
              >
                <div>
                  <span className="mono-time">
                    {q.scheduled_at} — {q.channel || "Creator"}
                  </span>
                  <div style={{ marginTop: "0.2rem", fontWeight: 600 }}>{q.description || q.filename}</div>
                  <div className="meta-text">{(q.hashtags || []).join(" ")}</div>
                </div>
                <div className="card-actions" style={{ marginTop: 0, alignItems: "center" }}>
                  <button
                    type="button"
                    className="btn-primary btn-sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleUploadNow(q);
                    }}
                  >
                    Post now
                  </button>
                  <button
                    type="button"
                    className="btn-outline btn-sm"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDelete(q);
                    }}
                  >
                    Remove
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {editing && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          onClick={(e) => {
            if (e.target === e.currentTarget) setEditing(null);
          }}
        >
          <div className="modal-card queue-modal-card">
            <div className="panel-head">
              <div>
                <h3>Edit scheduled clip</h3>
                <p className="panel-sub">{editing.channel || "Creator"}</p>
              </div>
              <button type="button" className="btn-icon" aria-label="Close" onClick={() => setEditing(null)}>
                ✕
              </button>
            </div>
            <div className="queue-modal-body">
              <div className="queue-modal-video-wrap">
                {activeVideoFile && (
                  <video
                    key={activeVideoFile}
                    controls
                    playsInline
                    preload="metadata"
                    src={`/downloads/${encodeURIComponent(activeVideoFile)}`}
                  />
                )}
              </div>
              <form className="control-form" onSubmit={handleSaveEdit}>
                <label className="field-stack">
                  <span className="field-label">Caption</span>
                  <textarea
                    rows={3}
                    maxLength={300}
                    value={descVal}
                    onChange={(e) => setDescVal(e.target.value)}
                    placeholder="Write a caption for TikTok..."
                  />
                </label>
                <label className="field-stack">
                  <span className="field-label">Hashtags</span>
                  <input
                    type="text"
                    value={tagsVal}
                    onChange={(e) => setTagsVal(e.target.value)}
                    placeholder="#mrbeast #fyp #viral #clips"
                  />
                </label>
                <label className="field-stack">
                  <span className="field-label">Scheduled time</span>
                  <input
                    type="datetime-local"
                    value={schedVal}
                    onChange={(e) => setSchedVal(e.target.value)}
                  />
                </label>
                <p className="mono-time" style={{ margin: 0, wordBreak: "break-all" }}>
                  {activeVideoFile}
                </p>
                <div className="modal-actions">
                  <button type="button" className="btn-outline" onClick={() => setEditing(null)}>
                    Cancel
                  </button>
                  <button type="submit" className="btn-primary">
                    Save changes
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
