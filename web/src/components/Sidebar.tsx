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

const NAV_ITEMS: { id: SectionId; num: string; label: string; badgeKey?: keyof SidebarProps["badges"] }[] = [
  { id: "overview", num: "01", label: "Overview & Logs" },
  { id: "discover", num: "02", label: "Discover Shorts", badgeKey: "results" },
  { id: "queue", num: "03", label: "Scheduled Queue", badgeKey: "queue" },
  { id: "uploaded", num: "04", label: "Uploaded Archive", badgeKey: "uploaded" },
  { id: "vault", num: "05", label: "Local Vault", badgeKey: "vault" },
  { id: "schedule", num: "06", label: "Posting Schedule" },
  { id: "vod", num: "07", label: "VOD Clipper" },
];

/** Responsive left navigation rail with live badges and TikTok session controls. */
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
          <div className="brand-mark">
            <span className="tally-dot" />
            <span className="mono-kicker">STUDIO // V2</span>
          </div>
          <h1 className="brand-title">
            CLIPS<span>DIGGER</span>
          </h1>
          <p className="brand-sub">Automated Shorts &amp; TikTok Ops</p>
        </div>

        <nav className="side-nav" aria-label="Studio Sections">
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
              <span className="nav-idx">{item.num}</span>
              <span className="nav-label">{item.label}</span>
              {item.badgeKey && <span className="nav-badge">{badges[item.badgeKey]}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="session-box">
            <span className="mono-kicker">TIKTOK SESSION</span>
            <p className={`session-status${tiktokStatus.browser_logged_in ? " ok" : ""}`}>
              {tiktokStatus.browser_logged_in
                ? "Chrome Session Active ✓"
                : tiktokStatus.connected
                  ? "API Token Active"
                  : "Not Logged In"}
            </p>
            <div className="session-actions">
              <button type="button" className="btn-outline btn-sm" onClick={onBrowserLogin}>
                Browser Login
              </button>
              <button type="button" className="btn-outline btn-sm" onClick={onTestUpload}>
                Test Upload
              </button>
            </div>
          </div>

          <label className="crop-switch">
            <input
              type="checkbox"
              checked={verticalCrop}
              onChange={(e) => onToggleVertical(e.target.checked)}
            />
            <span>FORCE 9:16 CROP</span>
          </label>
        </div>
      </aside>
      {mobileOpen && <div className="sidebar-backdrop" onClick={onCloseMobile} />}
    </>
  );
}
