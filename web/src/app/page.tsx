"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Toaster } from "sileo";
import { ActiveFeed } from "@/components/ActiveFeed";
import { DiscoverSection } from "@/components/DiscoverSection";
import { QueueSection } from "@/components/QueueSection";
import { Sidebar } from "@/components/Sidebar";
import {
  OverviewSection,
  PipelineModal,
  ScheduleSection,
  UploadedSection,
  VaultSection,
} from "@/components/StudioSections";
import { VodClipperSection } from "@/components/VodClipperSection";
import { apiJson } from "@/lib/api";
import { notifyToast } from "@/lib/notify";
import type {
  DownloadedClip,
  DownloadJob,
  PipelineStatus,
  SectionId,
  TikTokStatus,
  VodFeedState,
} from "@/lib/types";

const SECTION_TITLES: Record<SectionId, string> = {
  overview: "Overview",
  discover: "Discover Shorts",
  queue: "Scheduled queue",
  uploaded: "Published clips",
  vault: "Local vault",
  schedule: "Posting schedule",
  vod: "VOD Clipper",
};

/** Main ClipsDigger Next.js workspace wired to the Python backend via /api/* rewrites. */
export default function StudioPage() {
  const [activeSection, setActiveSection] = useState<SectionId>("overview");
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [clock, setClock] = useState("--:--:--");
  const [statusMsg, setStatusMsg] = useState("");
  const [statusErr, setStatusErr] = useState(false);
  const [verticalCrop, setVerticalCrop] = useState(false);
  const [resultsCount, setResultsCount] = useState(0);

  const [pipelineStatus, setPipelineStatus] = useState<PipelineStatus | null>(null);
  const [clips, setClips] = useState<DownloadedClip[]>([]);
  const [jobs, setJobs] = useState<DownloadJob[]>([]);
  const [logs, setLogs] = useState<string[]>([]);
  const [vodFeed, setVodFeed] = useState<VodFeedState | null>(null);
  const lastEventIdRef = useRef<number | null>(null);
  const [tiktokStatus, setTiktokStatus] = useState<TikTokStatus>({
    connected: false,
    browser_logged_in: false,
  });
  const [showPipelineModal, setShowPipelineModal] = useState(false);

  const setBanner = useCallback((msg: string, isError = false) => {
    setStatusMsg(msg);
    setStatusErr(isError);
    if (msg) {
      notifyToast(isError ? "error" : "info", msg);
    }
  }, []);

  const refreshAll = useCallback(async () => {
    try {
      const [pipeData, dlData, jobsData, ttData] = await Promise.all([
        apiJson<PipelineStatus>("/api/pipeline/status"),
        apiJson<{ clips: DownloadedClip[] }>("/api/downloads"),
        apiJson<{ jobs: DownloadJob[] }>("/api/jobs"),
        apiJson<TikTokStatus>("/api/tiktok/status"),
      ]);
      setPipelineStatus(pipeData);
      setClips(dlData.clips || []);
      setJobs(jobsData.jobs || []);
      setTiktokStatus({
        connected: ttData.connected,
        browser_logged_in: Boolean(ttData.browser_logged_in || ttData.browser_connected),
      });
    } catch (err) {
      setStatusMsg(`Cannot reach Python backend on :8080 — run python server.py (${(err as Error).message})`);
      setStatusErr(true);
    }
  }, []);

  const refreshLogs = useCallback(async () => {
    try {
      const data = await apiJson<{
        logs: string[];
        running?: boolean;
        pipeline_mode?: "full" | "publish_only" | null;
        vod_feed?: VodFeedState;
      }>("/api/logs");
      setLogs(data.logs || []);
      if (typeof data.running === "boolean") {
        setPipelineStatus((prev) =>
          prev
            ? { ...prev, running: data.running!, pipeline_mode: data.pipeline_mode ?? prev.pipeline_mode }
            : prev
        );
      }
      if (data.vod_feed) {
        setVodFeed(data.vod_feed);
        const events = data.vod_feed.events || [];
        if (lastEventIdRef.current === null) {
          // Baseline on first load so historical events do not replay as new toasts.
          lastEventIdRef.current = events.length ? events[events.length - 1].id : 0;
        } else {
          const fresh = events.filter((ev) => ev.id > (lastEventIdRef.current ?? 0));
          if (fresh.length) {
            lastEventIdRef.current = fresh[fresh.length - 1].id;
            fresh.forEach((ev) => notifyToast(ev.kind, ev.title, ev.detail));
            if (fresh.some((ev) => ev.kind === "success")) {
              refreshAll();
            }
          }
        }
      }
    } catch {
      // Ignore transient poll errors while backend restarts.
    }
  }, [refreshAll]);

  useEffect(() => {
    const tick = () => setClock(new Date().toTimeString().slice(0, 8));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    refreshAll();
    refreshLogs();
    const logId = setInterval(refreshLogs, 2500);
    const dataId = setInterval(refreshAll, 8000);
    return () => {
      clearInterval(logId);
      clearInterval(dataId);
    };
  }, [refreshAll, refreshLogs]);

  const handleTogglePipeline = async () => {
    if (pipelineStatus?.running) {
      setActiveSection("overview");
      setBanner("Stopping pipeline...");
      try {
        await apiJson("/api/pipeline/stop", { method: "POST", body: JSON.stringify({}) });
        refreshLogs();
      } catch (err) {
        setBanner((err as Error).message, true);
      }
      return;
    }
    setShowPipelineModal(true);
  };

  const handleTogglePublishOnly = async () => {
    if (pipelineStatus?.running) {
      setBanner("Stopping publisher...");
      try {
        await apiJson("/api/pipeline/stop", { method: "POST", body: JSON.stringify({}) });
        refreshLogs();
      } catch (err) {
        setBanner((err as Error).message, true);
      }
      return;
    }
    setBanner("Started queue publishing — posting queued clips at their scheduled times.");
    try {
      await apiJson("/api/pipeline/run", {
        method: "POST",
        body: JSON.stringify({ publish_only: true }),
      });
      refreshAll();
      refreshLogs();
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  const handleStartPipeline = async (sources: string[] | null) => {
    setShowPipelineModal(false);
    setActiveSection("overview");
    setBanner("Pipeline started.");
    try {
      await apiJson("/api/pipeline/run", {
        method: "POST",
        body: JSON.stringify(sources ? { sources } : {}),
      });
      refreshAll();
      refreshLogs();
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  const handleBrowserLogin = async () => {
    setActiveSection("overview");
    setBanner("Opening Chrome to sign in to TikTok...");
    try {
      await apiJson("/api/tiktok/browser-login", { method: "POST", body: JSON.stringify({}) });
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  const handleTestUpload = async () => {
    setActiveSection("overview");
    setBanner("Starting test post in Chrome...");
    try {
      await apiJson("/api/tiktok/test-upload", { method: "POST", body: JSON.stringify({}) });
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  return (
    <div className="studio-shell">
      <Sidebar
        activeSection={activeSection}
        onSelectSection={setActiveSection}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        badges={{
          results: resultsCount,
          queue: pipelineStatus?.queue?.length ?? 0,
          uploaded: pipelineStatus?.uploaded?.length ?? 0,
          vault: clips.length,
        }}
        tiktokStatus={tiktokStatus}
        onBrowserLogin={handleBrowserLogin}
        onTestUpload={handleTestUpload}
        verticalCrop={verticalCrop}
        onToggleVertical={setVerticalCrop}
      />

      <div className="workspace">
        <header className="topbar">
          <div className="topbar-left">
            <button
              id="menuToggleBtn"
              type="button"
              className="btn-icon"
              aria-label="Open menu"
              onClick={() => setMobileMenuOpen(true)}
            >
              ☰
            </button>
            <h2 className="topbar-title">{SECTION_TITLES[activeSection]}</h2>
          </div>
          <div className="topbar-right">
            <span className="telemetry-pill">{clock}</span>
            <button
              type="button"
              className="btn-outline btn-sm"
              onClick={() => {
                refreshAll();
                refreshLogs();
              }}
            >
              Refresh
            </button>
            <button
              type="button"
              className={pipelineStatus?.running ? "btn-outline" : "btn-primary"}
              onClick={handleTogglePipeline}
            >
              {pipelineStatus?.running ? "Stop pipeline" : "Start pipeline"}
            </button>
          </div>
        </header>

        <main className="stage">
          <ActiveFeed feed={vodFeed} />
          {statusMsg && (
            <p className={`status-banner${statusErr ? " error" : ""}`}>{statusMsg}</p>
          )}

          {activeSection === "overview" && (
            <OverviewSection
              status={pipelineStatus}
              clips={clips}
              jobs={jobs}
              logs={logs}
              onClearLogs={() => setLogs([])}
            />
          )}

          {activeSection === "discover" && (
            <DiscoverSection
              verticalCrop={verticalCrop}
              onStatus={setBanner}
              onResultsCount={setResultsCount}
              onRefresh={refreshAll}
            />
          )}

          {activeSection === "queue" && (
            <QueueSection
              queue={pipelineStatus?.queue || []}
              isRunning={Boolean(pipelineStatus?.running)}
              pipelineMode={pipelineStatus?.pipeline_mode}
              onTogglePublishOnly={handleTogglePublishOnly}
              onRefresh={refreshAll}
              onStatus={setBanner}
              onJumpToOverview={() => setActiveSection("overview")}
            />
          )}

          {activeSection === "uploaded" && (
            <UploadedSection uploaded={pipelineStatus?.uploaded || []} />
          )}

          {activeSection === "vault" && (
            <VaultSection clips={clips} onRefresh={refreshAll} />
          )}

          {activeSection === "schedule" && (
            <ScheduleSection
              status={pipelineStatus}
              onRefresh={refreshAll}
              onStatus={setBanner}
            />
          )}

          {activeSection === "vod" && (
            <VodClipperSection
              onStatus={setBanner}
              onJumpToOverview={() => setActiveSection("overview")}
            />
          )}
        </main>
      </div>

      {showPipelineModal && (
        <PipelineModal
          sources={pipelineStatus?.config?.sources || []}
          onClose={() => setShowPipelineModal(false)}
          onStart={handleStartPipeline}
        />
      )}

      <Toaster position="bottom-right" theme="dark" />
    </div>
  );
}
