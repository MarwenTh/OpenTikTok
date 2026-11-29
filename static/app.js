const SECTION_META = {
  overview: ["SECTION 01 // OPERATIONS", "Overview & Live Telemetry"],
  discover: ["SECTION 02 // DISCOVERY", "Discover Viral Shorts"],
  queue: ["SECTION 03 // SCHEDULER", "Scheduled TikTok Queue"],
  uploaded: ["SECTION 04 // ARCHIVE", "Uploaded to TikTok"],
  vault: ["SECTION 05 // STORAGE", "Local Vault & Active Jobs"],
  schedule: ["SECTION 06 // TIMING", "Posting Schedule & Windows"],
  vod: ["SECTION 07 // VOD CLIPPER", "Full Stream & Podcast Heatmap Clipper"],
};

const sidebar = document.getElementById("sidebar");
const sidebarBackdrop = document.getElementById("sidebarBackdrop");
const navItems = document.querySelectorAll(".nav-item");
const viewSections = document.querySelectorAll(".view-section");
const tabs = document.querySelectorAll(".tab");
const searchForm = document.getElementById("searchForm");
const urlForm = document.getElementById("urlForm");
const statusBanner = document.getElementById("statusBanner");
const resultsSection = document.getElementById("resultsSection");
const resultsTitle = document.getElementById("resultsTitle");
const resultsMeta = document.getElementById("resultsMeta");
const resultsGrid = document.getElementById("resultsGrid");
const jobsList = document.getElementById("jobsList");
const downloadsList = document.getElementById("downloadsList");
const verticalToggle = document.getElementById("verticalToggle");

let pollTimer = null;
let logTimer = null;
let pipelineRunning = false;
let configuredSources = [];
let latestQueue = [];

const EVENT_PALETTE = ["#ccff00", "#38bdf8", "#ff4a1c", "#c084fc", "#34d399", "#fbbf24"];
let queueViewMode = "calendar";

function streamerColor(name) {
  let hash = 0;
  const s = (name || "default").toLowerCase();
  for (let i = 0; i < s.length; i += 1) {
    hash = (hash * 31 + s.charCodeAt(i)) >>> 0;
  }
  return EVENT_PALETTE[hash % EVENT_PALETTE.length];
}

function formatDayHeading(isoDate) {
  const d = new Date(`${isoDate}T00:00:00`);
  if (Number.isNaN(d.getTime())) return isoDate;
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }).toUpperCase();
}

let editingQueueClipId = null;

function openQueuePreviewModal(q) {
  editingQueueClipId = q.clip_id;
  const modal = document.getElementById("queuePreviewModal");
  const video = document.getElementById("qmVideo");
  const fileToPlay = q.edited_filename || q.filename || "";
  video.src = fileToPlay ? `/downloads/${encodeURIComponent(fileToPlay)}` : "";
  video.load();
  document.getElementById("qmMeta").textContent = `${(q.channel || "STREAMER").toUpperCase()} // ${(q.status || "SCHEDULED").toUpperCase()}`;
  document.getElementById("qmDescription").value = q.description || "";
  document.getElementById("qmHashtags").value = (q.hashtags || []).join(" ");
  document.getElementById("qmScheduledAt").value = (q.scheduled_at || "").slice(0, 16);
  document.getElementById("qmFilename").textContent = fileToPlay;
  modal.classList.remove("hidden");
}

function closeQueuePreviewModal() {
  editingQueueClipId = null;
  const modal = document.getElementById("queuePreviewModal");
  const video = document.getElementById("qmVideo");
  video.pause();
  video.removeAttribute("src");
  video.load();
  modal.classList.add("hidden");
}

document.getElementById("closeQueueModalBtn").addEventListener("click", closeQueuePreviewModal);
document.getElementById("cancelQueueModalBtn").addEventListener("click", closeQueuePreviewModal);
document.getElementById("queuePreviewModal").addEventListener("click", (e) => {
  if (e.target.id === "queuePreviewModal") closeQueuePreviewModal();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !document.getElementById("queuePreviewModal").classList.contains("hidden")) {
    closeQueuePreviewModal();
  }
});

document.getElementById("queueEditForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!editingQueueClipId) return;
  try {
    await apiJson(`/api/queue/${encodeURIComponent(editingQueueClipId)}/update`, {
      method: "POST",
      body: JSON.stringify({
        description: document.getElementById("qmDescription").value,
        hashtags: document.getElementById("qmHashtags").value,
        scheduled_at: document.getElementById("qmScheduledAt").value,
      }),
    });
    closeQueuePreviewModal();
    setStatus("Saved updated title, hashtags & schedule.");
    refreshJobsAndDownloads();
  } catch (err) {
    setStatus(err.message, true);
  }
});

function attachQueueActions(container, q) {
  container.style.cursor = "pointer";
  container.addEventListener("click", (e) => {
    if (e.target.closest("button, a, input, select, textarea")) return;
    openQueuePreviewModal(q);
  });
  container.querySelector(".upload-now-btn").addEventListener("click", async (e) => {
    e.stopPropagation();
    setActiveSection("overview");
    setStatus(`Uploading ${q.filename} immediately (skipping wait)...`);
    try {
      await apiJson(`/api/queue/${encodeURIComponent(q.clip_id)}/upload-now`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
      refreshLogs();
    } catch (err) {
      setStatus(err.message, true);
    }
  });
  container.querySelector(".del-queue-btn").addEventListener("click", async (e) => {
    e.stopPropagation();
    try {
      await apiJson(`/api/queue/${encodeURIComponent(q.clip_id)}`, { method: "DELETE" });
      setStatus(`Deleted scheduled clip ${q.filename}.`);
      refreshJobsAndDownloads();
    } catch (err) {
      setStatus(err.message, true);
    }
  });
}

function renderCalendarQueue(items) {
  const calGrid = document.getElementById("calendarGrid");
  const filterVal = (document.getElementById("queueStreamerFilter") || {}).value || "all";
  const filtered = items.filter((q) => filterVal === "all" || (q.channel || "Unknown") === filterVal);

  const byDate = new Map();
  filtered.forEach((q) => {
    const dateKey = (q.scheduled_at || "").slice(0, 10) || "Unscheduled";
    if (!byDate.has(dateKey)) byDate.set(dateKey, []);
    byDate.get(dateKey).push(q);
  });

  const sortedDates = [...byDate.keys()].sort();
  if (!sortedDates.length) {
    calGrid.innerHTML = '<p class="muted">No scheduled clips match this filter.</p>';
    return;
  }

  const todayIso = new Date().toISOString().slice(0, 10);
  calGrid.innerHTML = "";
  sortedDates.forEach((dateKey) => {
    const dayItems = byDate.get(dateKey).sort((a, b) => (a.scheduled_at || "").localeCompare(b.scheduled_at || ""));
    const col = document.createElement("div");
    col.className = `cal-day-col${dateKey === todayIso ? " today" : ""}`;
    col.innerHTML = `
      <div class="cal-day-head">
        <span class="cal-day-title">${formatDayHeading(dateKey)}${dateKey === todayIso ? " • TODAY" : ""}</span>
        <span class="mono-meta">${dayItems.length} clip(s)</span>
      </div>
      <div class="cal-events"></div>
    `;
    const eventsEl = col.querySelector(".cal-events");
    dayItems.forEach((q) => {
      const timeStr = (q.scheduled_at || "").slice(11, 16) || "--:--";
      const channel = q.channel || "Streamer";
      const ev = document.createElement("article");
      ev.className = "cal-event";
      ev.style.setProperty("--ev-color", streamerColor(channel));
      ev.innerHTML = `
        <div class="cal-event-top">
          <span class="cal-time">${timeStr}</span>
          <span class="cal-streamer" title="${channel}">${channel}</span>
        </div>
        <div class="cal-desc"></div>
        <div class="mono-meta">${(q.hashtags || []).slice(0, 4).join(" ")}</div>
        <div class="card-actions" style="padding-top:0.2rem">
          <button type="button" class="btn-lime btn-sm upload-now-btn">Upload Now</button>
          <button type="button" class="btn-outline btn-sm del-queue-btn">Delete</button>
        </div>
      `;
      ev.querySelector(".cal-desc").textContent = q.description || q.filename;
      attachQueueActions(ev, q);
      eventsEl.appendChild(ev);
    });
    calGrid.appendChild(col);
  });
}

function sortQueueItems(items) {
  return [...items].sort((a, b) => (a.scheduled_at || "").localeCompare(b.scheduled_at || ""));
}

function setActiveSection(name) {
  navItems.forEach((btn) => btn.classList.toggle("active", btn.dataset.section === name));
  viewSections.forEach((sec) => sec.classList.toggle("active", sec.dataset.view === name));
  const [kicker, heading] = SECTION_META[name] || SECTION_META.overview;
  document.getElementById("sectionKicker").textContent = kicker;
  document.getElementById("sectionHeading").textContent = heading;
  sidebar.classList.remove("open");
  sidebarBackdrop.classList.add("hidden");
}

navItems.forEach((btn) => {
  btn.addEventListener("click", () => setActiveSection(btn.dataset.section));
});

document.getElementById("menuToggleBtn").addEventListener("click", () => {
  sidebar.classList.toggle("open");
  sidebarBackdrop.classList.toggle("hidden");
});
sidebarBackdrop.addEventListener("click", () => {
  sidebar.classList.remove("open");
  sidebarBackdrop.classList.add("hidden");
});

function tickClock() {
  const now = new Date();
  document.getElementById("liveClock").textContent = now.toTimeString().slice(0, 8);
}
tickClock();
setInterval(tickClock, 1000);

function setStatus(message, isError = false) {
  if (!message) {
    statusBanner.classList.add("hidden");
    return;
  }
  statusBanner.textContent = message;
  statusBanner.classList.toggle("error", isError);
  statusBanner.classList.remove("hidden");
}

function formatViews(num) {
  if (!num) return "0 views";
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M views`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K views`;
  return `${num} views`;
}

function formatBytes(bytes) {
  if (!bytes) return "0 MB";
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

tabs.forEach((tab) => {
  tab.addEventListener("click", () => {
    tabs.forEach((t) => {
      t.classList.remove("active");
      t.setAttribute("aria-selected", "false");
    });
    tab.classList.add("active");
    tab.setAttribute("aria-selected", "true");
    const mode = tab.dataset.tab;
    searchForm.classList.toggle("hidden", mode !== "search");
    urlForm.classList.toggle("hidden", mode !== "url");
  });
});

document.querySelectorAll(".chip").forEach((chip) => {
  chip.addEventListener("click", () => {
    document.getElementById("searchQuery").value = chip.dataset.preset;
    searchForm.requestSubmit();
  });
});

searchForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = document.getElementById("searchQuery").value.trim();
  const category = document.getElementById("searchCategory").value;
  const maxDuration = document.getElementById("maxDuration").value;
  if (!q) return;

  setStatus(`Searching YouTube Shorts for "${q}"...`);
  try {
    const data = await apiJson(
      `/api/search?q=${encodeURIComponent(q)}&category=${encodeURIComponent(category)}&max_duration=${encodeURIComponent(maxDuration)}&limit=12`
    );
    renderSearchResults(q, data.results || []);
    setStatus("");
  } catch (err) {
    setStatus(err.message, true);
  }
});

urlForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = document.getElementById("vodUrl").value.trim();
  if (!url) return;

  setStatus("Analyzing video & extracting viral heatmap moments...");
  try {
    const data = await apiJson("/api/analyze", {
      method: "POST",
      body: JSON.stringify({ url, top_k: 6, clip_seconds: 45 }),
    });
    renderMoments(data);
    setStatus("");
  } catch (err) {
    setStatus(err.message, true);
  }
});

document.getElementById("downloadFullBtn").addEventListener("click", () => {
  const url = document.getElementById("vodUrl").value.trim();
  if (!url) return setStatus("Paste a YouTube or TikTok URL first.", true);
  queueDownload({ url, vertical: verticalToggle.checked });
});

document.getElementById("downloadRangeBtn").addEventListener("click", () => {
  const url = document.getElementById("vodUrl").value.trim();
  const start = Number(document.getElementById("customStart").value);
  const end = Number(document.getElementById("customEnd").value);
  if (!url) return setStatus("Paste a YouTube URL first.", true);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
    return setStatus("Enter valid start and end seconds (end > start).", true);
  }
  queueDownload({ url, start, end, vertical: verticalToggle.checked });
});

async function queueDownload(payload) {
  setStatus("Queuing clip download...");
  try {
    await apiJson("/api/download", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    setStatus("Download started — check Local Vault or Activity Terminal.");
    if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
    refreshJobsAndDownloads();
  } catch (err) {
    setStatus(err.message, true);
  }
}

function renderSearchResults(query, items) {
  resultsSection.classList.remove("hidden");
  resultsTitle.textContent = `Viral Shorts for "${query}"`;
  resultsMeta.textContent = `${items.length} clips sorted by views`;
  document.getElementById("badgeResults").textContent = String(items.length);
  resultsGrid.innerHTML = "";

  items.forEach((item) => {
    const card = document.createElement("article");
    card.className = "clip-card";
    card.innerHTML = `
      <div class="thumb-wrap">
        <img src="${item.thumbnail}" alt="" loading="lazy" />
        <span class="badge">${item.duration_string}</span>
      </div>
      <div class="card-body">
        <h3 class="card-title"></h3>
        <p class="mono-meta">${item.channel} • ${formatViews(item.view_count)}</p>
        <div class="card-actions">
          <button type="button" class="btn-lime btn-sm dl-btn">Download</button>
          <a class="btn-outline btn-sm" href="${item.url}" target="_blank" rel="noopener" style="text-decoration:none">Open</a>
        </div>
      </div>
    `;
    card.querySelector(".card-title").textContent = item.title;
    card.querySelector(".dl-btn").addEventListener("click", () => {
      queueDownload({ url: item.url, vertical: verticalToggle.checked });
    });
    resultsGrid.appendChild(card);
  });
}

function renderMoments(video) {
  resultsSection.classList.remove("hidden");
  resultsTitle.textContent = video.title;
  resultsMeta.textContent = video.has_heatmap
    ? "YouTube Most-Replayed Heatmap Peaks"
    : "Highlight Intervals";
  resultsGrid.innerHTML = "";

  (video.moments || []).forEach((m, idx) => {
    const card = document.createElement("article");
    card.className = "clip-card";
    card.innerHTML = `
      <div class="thumb-wrap">
        <img src="${video.thumbnail || ""}" alt="" loading="lazy" />
        <span class="badge">${m.start_label} – ${m.end_label}</span>
      </div>
      <div class="card-body">
        <h3 class="card-title">Moment #${idx + 1} (${m.score}% replay)</h3>
        <p class="mono-meta">${video.channel} • ${m.source}</p>
        <div class="card-actions">
          <button type="button" class="btn-lime btn-sm dl-moment-btn">Download Clip</button>
        </div>
      </div>
    `;
    card.querySelector(".dl-moment-btn").addEventListener("click", () => {
      queueDownload({
        url: video.url,
        start: m.start,
        end: m.end,
        vertical: verticalToggle.checked,
      });
    });
    resultsGrid.appendChild(card);
  });
}

async function refreshLogs() {
  try {
    const data = await apiJson("/api/logs");
    const pre = document.getElementById("liveLog");
    const lines = data.logs || [];
    if (lines.length) {
      pre.textContent = lines.join("\n");
      pre.scrollTop = pre.scrollHeight;
    }
    const pill = document.getElementById("pipelineStatePill");
    const dot = document.getElementById("tallyDot");
    const runBtn = document.getElementById("runPipelineBtn");
    pipelineRunning = Boolean(data.running);
    pill.textContent = pipelineRunning ? "RUNNING" : "IDLE";
    pill.classList.toggle("live", pipelineRunning);
    dot.classList.toggle("live", pipelineRunning);
    runBtn.textContent = pipelineRunning ? "■ Stop Pipeline" : "▶ Start Pipeline";
    runBtn.style.background = pipelineRunning ? "var(--orange)" : "";
    runBtn.style.color = pipelineRunning ? "#fff" : "";

    if (pipelineRunning && !logTimer) {
      logTimer = setInterval(refreshLogs, 2000);
    } else if (!pipelineRunning && logTimer) {
      clearInterval(logTimer);
      logTimer = null;
      refreshJobsAndDownloads();
      refreshTikTokStatus();
    }
  } catch {
    // Ignore transient poll errors.
  }
}

async function refreshTikTokStatus() {
  try {
    const data = await apiJson("/api/tiktok/status");
    const badge = document.getElementById("tiktokStatusBadge");
    badge.textContent = data.browser_connected
      ? "Chrome Session Active ✓"
      : "Not signed in — click Browser Login";
  } catch {
    // Ignore status errors.
  }
}

document.getElementById("browserLoginBtn").addEventListener("click", async () => {
  setActiveSection("overview");
  setStatus("Opening Chrome for one-time TikTok login...");
  try {
    await apiJson("/api/tiktok/browser-login", { method: "POST", body: JSON.stringify({}) });
    if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
  } catch (err) {
    setStatus(err.message, true);
  }
});

document.getElementById("testUploadBtn").addEventListener("click", async () => {
  setActiveSection("overview");
  setStatus("Starting human-paced browser upload of latest MP4...");
  try {
    const data = await apiJson("/api/tiktok/test-upload", { method: "POST", body: JSON.stringify({}) });
    setStatus(`Uploading ${data.filename} via Chrome — watch Activity Terminal.`);
    if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
  } catch (err) {
    setStatus(err.message, true);
  }
});

const pipelineModal = document.getElementById("pipelineModal");
const modalSourcesList = document.getElementById("modalSourcesList");
const modalCustomSource = document.getElementById("modalCustomSource");

function openPipelineModal() {
  modalCustomSource.value = "";
  modalSourcesList.innerHTML = configuredSources.length
    ? ""
    : '<p class="muted">No sources in schedule_config.json yet. Enter one below.</p>';
  configuredSources.forEach((src) => {
    const label = document.createElement("label");
    label.className = "source-option";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = src;
    cb.checked = true;
    const span = document.createElement("span");
    span.textContent = src;
    label.append(cb, span);
    modalSourcesList.appendChild(label);
  });
  pipelineModal.classList.remove("hidden");
}

function closePipelineModal() {
  pipelineModal.classList.add("hidden");
}

async function startPipelineWithSources(sources) {
  closePipelineModal();
  setActiveSection("overview");
  setStatus(
    sources
      ? `Continuous pipeline started for: ${sources.join(", ")}`
      : "Continuous pipeline started for ALL streamers (live config enabled)."
  );
  try {
    await apiJson("/api/pipeline/run", {
      method: "POST",
      body: JSON.stringify(sources ? { sources } : {}),
    });
    if (!logTimer) logTimer = setInterval(refreshLogs, 2000);
    refreshLogs();
  } catch (err) {
    setStatus(err.message, true);
  }
}

document.getElementById("closePipelineModalBtn").addEventListener("click", closePipelineModal);
document.getElementById("cancelPipelineModalBtn").addEventListener("click", closePipelineModal);
pipelineModal.addEventListener("click", (e) => {
  if (e.target === pipelineModal) closePipelineModal();
});

document.getElementById("startAllBtn").addEventListener("click", () => {
  startPipelineWithSources(null);
});

document.getElementById("startSelectedBtn").addEventListener("click", () => {
  const checked = [...modalSourcesList.querySelectorAll('input[type="checkbox"]:checked')].map((el) => el.value);
  const custom = modalCustomSource.value.trim();
  if (custom) checked.push(custom);
  if (!checked.length) return setStatus("Select at least one streamer or click Run All Streamers.", true);
  startPipelineWithSources(checked);
});

document.getElementById("runPipelineBtn").addEventListener("click", async () => {
  if (pipelineRunning) {
    setActiveSection("overview");
    setStatus("Stopping continuous pipeline...");
    try {
      await apiJson("/api/pipeline/stop", { method: "POST", body: JSON.stringify({}) });
      refreshLogs();
    } catch (err) {
      setStatus(err.message, true);
    }
    return;
  }
  openPipelineModal();
});

async function refreshJobsAndDownloads() {
  try {
    const [jobsData, dlData, pipeData] = await Promise.all([
      apiJson("/api/jobs"),
      apiJson("/api/downloads"),
      apiJson("/api/pipeline/status"),
    ]);
    const cfg = pipeData.config || {};
    configuredSources = Array.isArray(cfg.sources) ? cfg.sources : [];
    const pw = cfg.post_windows || {};
    const winLabel = Array.isArray(pw)
      ? pw.join(", ")
      : (pw.default || []).join(", ");
    document.getElementById("pipelineMeta").textContent =
      `SOURCES: ${(cfg.sources || []).join(" | ")}  //  WINDOWS: ${winLabel}`;

    const winDefaultEl = document.getElementById("winDefaultInput");
    if (document.activeElement !== winDefaultEl) {
      winDefaultEl.value = Array.isArray(pw) ? pw.join(", ") : (pw.default || []).join(", ");
      document.getElementById("winMidweekInput").value = Array.isArray(pw) ? "" : (pw.tue || []).join(", ");
      document.getElementById("winSunInput").value = Array.isArray(pw) ? "" : (pw.sun || []).join(", ");
      document.getElementById("cfgSourcesInput").value = (cfg.sources || []).join(", ");
      document.getElementById("cfgClipsPerRun").value = String(cfg.clips_per_run || 3);
    }

    const queue = sortQueueItems(pipeData.queue || []);
    latestQueue = queue;

    const filterSel = document.getElementById("queueStreamerFilter");
    const prevFilter = filterSel.value || "all";
    const channels = [...new Set(queue.map((q) => q.channel || "Unknown"))].sort();
    filterSel.innerHTML = '<option value="all">All Streamers</option>';
    channels.forEach((ch) => {
      const opt = document.createElement("option");
      opt.value = ch;
      opt.textContent = ch;
      filterSel.appendChild(opt);
    });
    filterSel.value = channels.includes(prevFilter) ? prevFilter : "all";

    renderCalendarQueue(queue);
    const uploaded = pipeData.uploaded || [];
    const history = pipeData.history || [];
    const clips = dlData.clips || [];

    document.getElementById("kpiScheduled").textContent = String(queue.length);
    document.getElementById("kpiUploaded").textContent = String(uploaded.length);
    document.getElementById("kpiHistory").textContent = String(history.length);
    document.getElementById("kpiVault").textContent = String(clips.length);

    document.getElementById("badgeQueue").textContent = String(queue.length);
    document.getElementById("badgeUploaded").textContent = String(uploaded.length);
    document.getElementById("badgeVault").textContent = String(clips.length);
    document.getElementById("historyBadge").textContent =
      `${uploaded.length} uploaded • ${history.length} deduped`;

    document.getElementById("uploadedList").innerHTML = uploaded.length
      ? uploaded
          .slice(0, 18)
          .map(
            (u) => `
        <article class="download-card">
          <div>
            <span class="mono-kicker accent-lime">POSTED // ${u.posted_at || ""}</span>
            <p style="margin:0.35rem 0 0.25rem;font-weight:600">${u.description || u.filename}</p>
            <p class="mono-meta" style="margin:0">${(u.hashtags || []).join(" ")}</p>
            <p class="mono-meta" style="margin:0.35rem 0 0">${u.filename}</p>
            ${u.source_url ? `<a class="mono-meta" href="${u.source_url}" target="_blank" rel="noopener">Source Short ↗</a>` : ""}
          </div>
        </article>`
          )
          .join("")
      : '<p class="muted">No videos uploaded to TikTok yet.</p>';

    const postQueueEl = document.getElementById("postQueueList");
    postQueueEl.innerHTML = queue.length ? "" : '<p class="muted">No scheduled clips yet. Click "▶ Run Pipeline" in the top bar.</p>';
    queue.slice(0, 24).forEach((q) => {
      const row = document.createElement("div");
      row.className = "job-item";
      row.innerHTML = `
        <div>
          <span class="mono-kicker">${(q.channel || "STREAMER").toUpperCase()} // ${q.status.toUpperCase()} // ${q.scheduled_at}</span>
          <div style="margin-top:0.2rem">${q.description || q.filename}</div>
          <div class="mono-meta">${(q.hashtags || []).join(" ")}</div>
          <div class="mono-meta">${q.filename}</div>
        </div>
        <div class="card-actions" style="margin-top:0;align-items:center">
          <button type="button" class="btn-lime btn-sm upload-now-btn">Upload Now</button>
          <button type="button" class="btn-outline btn-sm del-queue-btn">Delete</button>
        </div>
      `;
      attachQueueActions(row, q);
      postQueueEl.appendChild(row);
    });

    const schedListEl = document.getElementById("schedulePostsList");
    schedListEl.innerHTML = queue.length ? "" : '<p class="muted">No upcoming scheduled posts.</p>';
    queue.slice(0, 12).forEach((q) => {
      const row = document.createElement("div");
      row.className = "job-item";
      const dtVal = (q.scheduled_at || "").slice(0, 16);
      row.innerHTML = `
        <div>
          <span class="mono-kicker">${q.filename}</span>
          <div style="margin-top:0.2rem">${q.description || q.filename}</div>
        </div>
        <div class="card-actions" style="margin-top:0;align-items:center">
          <input type="datetime-local" class="sched-dt-input" value="${dtVal}" />
          <button type="button" class="btn-lime btn-sm save-time-btn">Save Time</button>
        </div>
      `;
      row.querySelector(".save-time-btn").addEventListener("click", async () => {
        const scheduled_at = row.querySelector(".sched-dt-input").value;
        if (!scheduled_at) return setStatus("Pick a valid date and time.", true);
        try {
          await apiJson(`/api/queue/${encodeURIComponent(q.clip_id)}/reschedule`, {
            method: "POST",
            body: JSON.stringify({ scheduled_at }),
          });
          setStatus(`Updated post time for ${q.filename} to ${scheduled_at}.`);
          refreshJobsAndDownloads();
        } catch (err) {
          setStatus(err.message, true);
        }
      });
      schedListEl.appendChild(row);
    });

    const jobs = jobsData.jobs || [];
    jobsList.innerHTML = jobs
      .slice(0, 6)
      .map(
        (j) => `
      <div class="job-item">
        <span><strong>${j.status.toUpperCase()}</strong> ${j.vertical ? "(9:16)" : ""} — ${j.filename || j.url}</span>
        <span class="mono-meta">${j.error || j.id}</span>
      </div>`
      )
      .join("");

    const active = jobs.some((j) => j.status === "queued" || j.status === "downloading" || j.status === "processing");
    if (active && !pollTimer) {
      pollTimer = setInterval(refreshJobsAndDownloads, 2000);
    } else if (!active && pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }

    downloadsList.innerHTML = clips.length ? "" : '<p class="muted">Vault is empty.</p>';
    clips.forEach((clip) => {
      const card = document.createElement("article");
      card.className = "download-card";
      card.innerHTML = `
        <video controls preload="metadata" src="${clip.url}"></video>
        <div class="mono-meta">${clip.filename} (${formatBytes(clip.size_bytes)})</div>
        <div class="card-actions">
          <a class="btn-outline btn-sm" href="${clip.url}" download="${clip.filename}" style="text-decoration:none">Save MP4</a>
          <button type="button" class="btn-outline btn-sm del-btn">Delete</button>
        </div>
      `;
      card.querySelector(".del-btn").addEventListener("click", async () => {
        await apiJson(`/api/downloads/${encodeURIComponent(clip.filename)}`, { method: "DELETE" });
        refreshJobsAndDownloads();
      });
      downloadsList.appendChild(card);
    });
  } catch (err) {
    setStatus(err.message, true);
  }
}

document.getElementById("scheduleConfigForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const splitCsv = (id) =>
    document
      .getElementById(id)
      .value.split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  const defWins = splitCsv("winDefaultInput");
  const midWins = splitCsv("winMidweekInput");
  const sunWins = splitCsv("winSunInput");
  const post_windows = { default: defWins };
  if (midWins.length) {
    post_windows.tue = midWins;
    post_windows.wed = midWins;
    post_windows.thu = midWins;
  }
  if (sunWins.length) post_windows.sun = sunWins;

  try {
    await apiJson("/api/schedule/config", {
      method: "POST",
      body: JSON.stringify({
        sources: splitCsv("cfgSourcesInput"),
        clips_per_run: Number(document.getElementById("cfgClipsPerRun").value || 3),
        post_windows,
      }),
    });
    setStatus("Saved posting schedule & windows to schedule_config.json!");
    refreshJobsAndDownloads();
  } catch (err) {
    setStatus(err.message, true);
  }
});

document.getElementById("queueStreamerFilter").addEventListener("change", () => {
  renderCalendarQueue(latestQueue);
});

document.getElementById("toggleQueueViewBtn").addEventListener("click", (e) => {
  queueViewMode = queueViewMode === "calendar" ? "list" : "calendar";
  document.getElementById("calendarGrid").classList.toggle("hidden", queueViewMode !== "calendar");
  document.getElementById("postQueueList").classList.toggle("hidden", queueViewMode !== "list");
  e.target.textContent = queueViewMode === "calendar" ? "List View" : "Calendar View";
});

let currentVodAnalysis = null;

async function triggerVodCut(moments, hookOverride = null) {
  if (!currentVodAnalysis || !moments.length) return;
  setActiveSection("overview");
  setStatus(`VOD Clipper started for ${moments.length} peak moment(s) — watch Activity Terminal.`);
  const resolvedHook = hookOverride !== null ? hookOverride : document.getElementById("vodHookInput").value.trim();
  try {
    await apiJson("/api/vod/cut", {
      method: "POST",
      body: JSON.stringify({
        url: currentVodAnalysis.url,
        title: currentVodAnalysis.title,
        channel: currentVodAnalysis.channel,
        moments,
        burn_captions: document.getElementById("vodCaptionsToggle").checked,
        crop_9x16: document.getElementById("vodCropToggle").checked,
        schedule_after: document.getElementById("vodScheduleToggle").checked,
        hook_text: resolvedHook,
      }),
    });
    if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
    refreshLogs();
  } catch (err) {
    setStatus(err.message, true);
  }
}

document.getElementById("vodClipperForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const url = document.getElementById("vodClipperUrl").value.trim();
  const clip_seconds = Number(document.getElementById("vodClipLength").value || 45);
  const top_k = Number(document.getElementById("vodTopK").value);
  if (!url) return;

  setStatus("Fetching YouTube Most-Replayed heatmap from full VOD...");
  try {
    const data = await apiJson("/api/analyze", {
      method: "POST",
      body: JSON.stringify({ url, top_k, clip_seconds }),
    });
    currentVodAnalysis = data;
    const panel = document.getElementById("vodMomentsPanel");
    const grid = document.getElementById("vodMomentsGrid");
    panel.classList.remove("hidden");
    document.getElementById("vodVideoTitle").textContent = data.title || "VOD Moments";
    const modeLabel =
      data.analysis_mode === "transcript+heatmap"
        ? "VIRAL TRANSCRIPT + HEATMAP"
        : data.analysis_mode === "transcript"
          ? "VIRAL TRANSCRIPT SCORING (HOOK + PACING + PAYOFF)"
          : data.has_heatmap
            ? "MOST-REPLAYED HEATMAP"
            : "INTERVAL FALLBACK";
    document.getElementById("vodVideoMeta").textContent =
      `${data.channel} • ${modeLabel} (${data.duration_string})`;

    grid.innerHTML = "";
    (data.moments || []).forEach((m, idx) => {
      const card = document.createElement("article");
      card.className = "clip-card";
      const sigLabel = (m.signals || []).length ? ` • ${(m.signals || []).join(" · ")}` : "";
      card.innerHTML = `
        <div class="thumb-wrap">
          <img src="${data.thumbnail || ""}" alt="" loading="lazy" />
          <span class="badge">${m.start_label || ""} – ${m.end_label || ""}</span>
        </div>
        <div class="card-body">
          <span class="mono-kicker accent-lime">RANK #${idx + 1} // ${m.score}% VIRAL SCORE</span>
          <div class="heat-bar"><div class="heat-bar-fill" style="width:${Math.min(100, m.score)}%"></div></div>
          <span class="mono-meta">${(m.source || "peak").toUpperCase()}${sigLabel}</span>
          <input type="text" class="vod-card-hook" maxlength="70" placeholder="Optional on-screen top hook (leave blank for none)" />
          <div class="input-row" style="margin-top:0.25rem">
            <input type="number" class="vod-start" value="${Math.floor(m.start)}" min="0" step="1" aria-label="Start seconds" style="width:88px" />
            <span class="mono-meta">to</span>
            <input type="number" class="vod-end" value="${Math.ceil(m.end)}" min="1" step="1" aria-label="End seconds" style="width:88px" />
          </div>
          <div class="card-actions">
            <button type="button" class="btn-lime btn-sm cut-one-btn">Cut &amp; Caption</button>
          </div>
        </div>
      `;
      const hookInput = card.querySelector(".vod-card-hook");
      hookInput.value = m.hook || "";
      card.querySelector(".cut-one-btn").addEventListener("click", () => {
        const s = Number(card.querySelector(".vod-start").value);
        const en = Number(card.querySelector(".vod-end").value);
        if (!Number.isFinite(s) || !Number.isFinite(en) || en <= s) {
          return setStatus("End seconds must be greater than start seconds.", true);
        }
        triggerVodCut([{ start: s, end: en }], hookInput.value.trim());
      });
      grid.appendChild(card);
    });
    setStatus("");
  } catch (err) {
    setStatus(err.message, true);
  }
});

document.getElementById("vodCutAllBtn").addEventListener("click", () => {
  if (!currentVodAnalysis || !(currentVodAnalysis.moments || []).length) return;
  triggerVodCut(currentVodAnalysis.moments.map((m) => ({ start: m.start, end: m.end })));
});

document.getElementById("refreshDownloadsBtn").addEventListener("click", () => {
  refreshJobsAndDownloads();
  refreshTikTokStatus();
  refreshLogs();
});

refreshTikTokStatus();
refreshJobsAndDownloads();
refreshLogs();
