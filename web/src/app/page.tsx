"use client";

import { useCallback, useEffect, useState } from "react";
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
import type {
  DownloadedClip,
  DownloadJob,
  PipelineStatus,
  SectionId,
  TikTokStatus,
} from "@/lib/types";

const SECTION_META: Record<SectionId, [string, string]> = {
  overview: ["SECTION 01 // OPERATIONS", "Overview & Activity Stream"],
  discover: ["SECTION 02 // DISCOVERY", "Discover Viral Shorts"],
  queue: ["SECTION 03 // SCHEDULER", "Scheduled TikTok Queue"],
  uploaded: ["SECTION 04 // ARCHIVE", "Uploaded to TikTok"],
  vault: ["SECTION 05 // STORAGE", "Local MP4 Vault"],
  schedule: ["SECTION 06 // CONFIG", "Posting Schedule & Windows"],
  vod: ["SECTION 07 // ORIGINALITY", "VOD Heatmap & Viral Clipper"],
};

/** Main ClipsDigger Next.js studio shell wired to the Python backend via /api/* rewrites. */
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
  const [tiktokStatus, setTiktokStatus] = useState<TikTokStatus>({
    connected: false,
    browser_logged_in: false,
  });
  const [showPipelineModal, setShowPipelineModal] = useState(false);

  const setBanner = useCallback((msg: string, isError = false) => {
    setStatusMsg(msg);
    setStatusErr(isError);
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
      setTiktokStatus(ttData);
    } catch (err) {
      setBanner(`Backend offline? Start python server.py (${(err as Error).message})`, true);
    }
  }, [setBanner]);

  const refreshLogs = useCallback(async () => {
    try {
      const data = await apiJson<{ logs: string[]; running?: boolean }>("/api/logs");
      setLogs(data.logs || []);
      if (typeof data.running === "boolean") {
        setPipelineStatus((prev) => (prev ? { ...prev, running: data.running! } : prev));
      }
    } catch {
      // Quietly ignore transient poll errors while backend reloads.
    }
  }, []);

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
      setBanner("Stopping continuous pipeline...");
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

  const handleStartPipeline = async (sources: string[] | null) => {
    setShowPipelineModal(false);
    setActiveSection("overview");
    setBanner("Starting continuous pipeline...");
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
    setBanner("Opening Chrome for TikTok login...");
    try {
      await apiJson("/api/tiktok/browser-login", { method: "POST", body: JSON.stringify({}) });
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  const handleTestUpload = async () => {
    setActiveSection("overview");
    setBanner("Starting browser test upload...");
    try {
      await apiJson("/api/tiktok/test-upload", { method: "POST", body: JSON.stringify({}) });
    } catch (err) {
      setBanner((err as Error).message, true);
    }
  };

  const [kicker, heading] = SECTION_META[activeSection];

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
            <div>
              <span className="mono-kicker">{kicker}</span>
              <h2 className="topbar-title">{heading}</h2>
            </div>
          </div>
          <div className="topbar-right">
            <span className="telemetry-pill">{clock}</span>
            <button type="button" className="btn-outline btn-sm" onClick={() => { refreshAll(); refreshLogs(); }}>
              Sync
            </button>
            <button
              type="button"
              className={pipelineStatus?.running ? "btn-outline" : "btn-lime"}
              onClick={handleTogglePipeline}
            >
              {pipelineStatus?.running ? "■ Stop Pipeline" : "▶ Start Pipeline"}
            </button>
          </div>
        </header>

        <main className="stage">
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
    </div>
  );
}
