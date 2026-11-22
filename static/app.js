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

  setStatus("Searching YouTube Shorts clipped by users...");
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
  if (!url) return setStatus("Paste a YouTube URL first.", true);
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
    setStatus("Download started! Check queue below.");
    refreshJobsAndDownloads();
  } catch (err) {
    setStatus(err.message, true);
  }
}

function renderSearchResults(query, items) {
  resultsSection.classList.remove("hidden");
  resultsTitle.textContent = `Viral Shorts for "${query}"`;
  resultsMeta.textContent = `${items.length} Shorts sorted by views`;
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
        <p class="muted">${item.channel} • ${formatViews(item.view_count)}</p>
        <div class="card-actions">
          <button type="button" class="btn-primary dl-btn">Download Short</button>
          <a class="btn-secondary" href="${item.url}" target="_blank" rel="noopener" style="text-decoration:none">Open Short</a>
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
    : "Highlight Intervals (no heatmap on video)";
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
        <h3 class="card-title">Viral Moment #${idx + 1} (${m.score}% replay score)</h3>
        <p class="muted">${video.channel} • ${m.source}</p>
        <div class="card-actions">
          <button type="button" class="btn-primary dl-moment-btn">Download Clip</button>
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

let logTimer = null;

async function refreshLogs() {
  try {
    const data = await apiJson("/api/logs");
    const pre = document.getElementById("liveLog");
    const lines = data.logs || [];
    if (lines.length) {
      pre.textContent = lines.join("\n");
      pre.scrollTop = pre.scrollHeight;
    }
    if (!data.running && logTimer) {
      clearInterval(logTimer);
      logTimer = null;
      refreshJobsAndDownloads();
    }
  } catch {
    // Ignore transient poll errors.
  }
}

document.getElementById("runPipelineBtn").addEventListener("click", async () => {
  setStatus("Auto pipeline started — watch Live Activity Log below.");
  try {
    await apiJson("/api/pipeline/run", { method: "POST", body: JSON.stringify({}) });
    if (!logTimer) logTimer = setInterval(refreshLogs, 1500);
    refreshLogs();
  } catch (err) {
    setStatus(err.message, true);
  }
});

async function refreshJobsAndDownloads() {
  try {
    const [jobsData, dlData, pipeData] = await Promise.all([
      apiJson("/api/jobs"),
      apiJson("/api/downloads"),
      apiJson("/api/pipeline/status"),
    ]);
    const cfg = pipeData.config || {};
    const winLabel = Array.isArray(cfg.post_windows)
      ? cfg.post_windows.join(", ")
      : ((cfg.post_windows || {}).default || []).join(", ");
    document.getElementById("pipelineMeta").textContent =
      `Sources: ${(cfg.sources || []).join(", ")} • Windows: ${winLabel}`;
    const queue = pipeData.queue || [];
    document.getElementById("postQueueList").innerHTML = queue.length
      ? queue
          .slice(0, 8)
          .map(
            (q) => `
        <div class="job-item">
          <div>
            <strong>${q.status.toUpperCase()}</strong> • Post at <strong>${q.scheduled_at}</strong><br/>
            <span>${q.description}</span><br/>
            <span class="muted">${(q.hashtags || []).join(" ")}</span>
          </div>
          <span class="muted">${q.filename}</span>
        </div>`
          )
          .join("")
      : '<p class="muted">No scheduled clips yet. Click "Run Auto Pipeline Now" or run python auto_pipeline.py.</p>';

    const jobs = jobsData.jobs || [];
    jobsList.innerHTML = jobs
      .slice(0, 6)
      .map(
        (j) => `
      <div class="job-item">
        <span><strong>${j.status.toUpperCase()}</strong> ${j.vertical ? "(9:16)" : ""} — ${j.filename || j.url}</span>
        <span class="muted">${j.error || j.id}</span>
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

    downloadsList.innerHTML = "";
    (dlData.clips || []).forEach((clip) => {
      const card = document.createElement("article");
      card.className = "download-card";
      card.innerHTML = `
        <video controls preload="metadata" src="${clip.url}"></video>
        <div class="muted">${clip.filename} (${formatBytes(clip.size_bytes)})</div>
        <div class="card-actions">
          <a class="btn-secondary" href="${clip.url}" download="${clip.filename}" style="text-decoration:none">Save MP4</a>
          <button type="button" class="btn-ghost del-btn">Delete</button>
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

document.getElementById("refreshDownloadsBtn").addEventListener("click", refreshJobsAndDownloads);
refreshJobsAndDownloads();
refreshLogs();
