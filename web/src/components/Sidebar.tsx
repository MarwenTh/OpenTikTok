"use client";

import type { SectionId, TikTokStatus } from "@/lib/types";

interface SidebarProps {
  activeSection: SectionId;
  onSelectSection: (s: SectionId) => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  badges: { results: number; queue: number; uploaded: number; vault: number };
  tiktokStatus: TikTokStatus;
  onBrowserLogin: () => void;
  onTestUpload: () => void;
  verticalCrop: boolean;
  onToggleVertical: (v: boolean) => void;
}

const NAV_ITEMS: { id: SectionId; label: string; badgeKey?: keyof SidebarProps["badges"] }[] = [
  { id: "overview", label: "Overview" },
  { id: "discover", label: "Discover", badgeKey: "results" },
  { id: "queue", label: "Queue", badgeKey: "queue" },
  { id: "uploaded", label: "Published", badgeKey: "uploaded" },
  { id: "vault", label: "Vault", badgeKey: "vault" },
  { id: "schedule", label: "Schedule" },
  { id: "vod", label: "VOD Clipper" },
];

/** Quiet left navigation rail with live counts and TikTok session controls. */
export function Sidebar({
  activeSection,
  onSelectSection,
  mobileOpen,
  onCloseMobile,
  badges,
  tiktokStatus,
  onBrowserLogin,
  onTestUpload,
  verticalCrop,
  onToggleVertical,
}: SidebarProps) {
  return (
    <>
      <aside className={`sidebar${mobileOpen ? " open" : ""}`}>
        <div className="brand-block">
          <h1 className="brand-title">
            <span className="tally-dot" />
            ClipsDigger
          </h1>
          <p className="brand-sub">Short-form cutting desk</p>
        </div>

        <nav className="side-nav" aria-label="Workspace sections">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-item${activeSection === item.id ? " active" : ""}`}
              onClick={() => {
                onSelectSection(item.id);
                onCloseMobile();
              }}
            >
              <span>{item.label}</span>
              {item.badgeKey && <span className="nav-badge">{badges[item.badgeKey]}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="session-box">
            <span className="session-label">TikTok account</span>
            <p className={`session-status${tiktokStatus.browser_logged_in ? " ok" : ""}`}>
              {tiktokStatus.browser_logged_in
                ? "Chrome connected"
                : tiktokStatus.connected
                  ? "API connected"
                  : "Sign in needed"}
            </p>
            <div className="session-actions">
              <button type="button" className="btn-outline btn-sm" onClick={onBrowserLogin}>
                Sign in
              </button>
              <button type="button" className="btn-outline btn-sm" onClick={onTestUpload}>
                Test post
              </button>
            </div>
          </div>

          <label className="crop-switch">
            <input
              type="checkbox"
              checked={verticalCrop}
              onChange={(e) => onToggleVertical(e.target.checked)}
            />
            <span>Auto-crop 9:16</span>
          </label>
        </div>
      </aside>
      {mobileOpen && <div className="sidebar-backdrop" onClick={onCloseMobile} />}
    </>
  );
}
