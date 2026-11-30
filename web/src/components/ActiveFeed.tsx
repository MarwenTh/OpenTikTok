"use client";

import type { VodFeedState } from "@/lib/types";

const STAGE_LABELS: Record<string, string> = {
  starting: "Preparing",
  downloading: "Downloading segment",
  captions: "Extracting captions",
  ai_title: "Writing AI headline",
  face_tracking: "Tracking speaker",
  rendering: "Rendering 9:16 MP4",
  done: "Complete",
};

/** Live progress banner showing the currently generating VOD clip and remaining queue count. */
export function ActiveFeed({ feed }: { feed: VodFeedState | null }) {
  if (!feed || (!feed.active && feed.queued_count === 0)) {
    return null;
  }

  const active = feed.active;
  const pct = active ? Math.max(5, Math.min(100, active.percent || 5)) : 0;

  return (
    <div className="active-feed-bar" role="status" aria-live="polite">
      <div className="active-feed-top">
        <div className="active-feed-title">
          <span className="tally-dot" />
          <span>
            {active
              ? `Generating clip ${active.index} of ${active.total}: ${active.title}`
              : "Preparing next clip..."}
          </span>
        </div>
        <div className="topbar-right">
          {active && (
            <span className="active-feed-pill">
              {STAGE_LABELS[active.stage] || active.stage} ({pct}%)
            </span>
          )}
          <span className="active-feed-pill">{feed.queued_count} in queue</span>
        </div>
      </div>

      <div className="active-feed-track">
        <div className="active-feed-fill" style={{ width: `${pct}%` }} />
      </div>

      {active && (
        <div className="active-feed-top">
          <span className="meta-text">{active.detail}</span>
          <span className="mono-time">
            {active.start}s – {active.end}s
          </span>
        </div>
      )}
    </div>
  );
}
