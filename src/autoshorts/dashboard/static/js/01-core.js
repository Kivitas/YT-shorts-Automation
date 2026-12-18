// AutoShorts Dashboard Client (v1.0 Overhaul)

let _jobsCache = [];
let _jobsRequestId = 0;
let _jobsAppliedRequestId = 0;
let _jobsRequestsInFlight = 0;
let _ptSecondsRemaining = null;
let _eventSource = null;
let _lastQuota = null;
let _lastScheduler = null;
let _currentFilter = "all";
let _settingsCache = {};
let _oauthPollTimer = null;
let _timelineCollapsed = false;

document.addEventListener("DOMContentLoaded", () => {
  // Setup sync between #background-select and legacy #bg-select
  initBackgroundSelectSync();

  refreshHealth();
  refreshQuota();
  refreshScheduler();
  refreshJobs();
  refreshBackgrounds();
  refreshParallelStatus();
  initLogStream();
  checkInitialEdgeAuth();
  checkInitialYouTubeAuth();
  refreshSchedulerSlots();
  syncPresetCardHighlight();
  ensureSafariMediaCompatibility();

  // Initialize AutoShorts Studio Systems
  initStudioProfiles();
  syncLayoutCards();
  syncCaptionCards();
  updatePhoneCanvasPreview();
  initCaptionAnimationTicker();
  initKeyboardShortcuts();

  // Initialize Top-Level View Tabs & Autonomous Hubs
  initMainViewTabs();
  initResearchAgent();
  initMoneyPrinter();
  initAnalytics();

  // PT Countdown ticking every 1 second
  setInterval(() => {
    tickPtCountdown();
  }, 1000);

  // Auto-refresh metrics, jobs, scheduler, auth, and parallel status every 4 seconds
  setInterval(() => {
    refreshQuota();
    refreshScheduler();
    refreshJobs({ onlyIfIdle: true });
    refreshBackgrounds();
    refreshSchedulerSlots();
    refreshParallelStatus();
    checkInitialYouTubeAuth();
  }, 4000);
});

// -----------------------------------------------------------------------------
// Legacy & Compatibility Helpers (Safari / WebKit & Cross-Browser)
// -----------------------------------------------------------------------------

function parseSafariSafeDate(dateInput) {
  if (!dateInput) return new Date();
  if (dateInput instanceof Date) return dateInput;
  if (typeof dateInput === "number") return new Date(dateInput);
  if (typeof dateInput === "string") {
    let s = dateInput.trim();
    // Safari strict ISO-8601 parsing: replace space between date and time with 'T'
    if (/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}/.test(s)) {
      s = s.replace(/\s+/, "T");
    }
    const d = new Date(s);
    if (!isNaN(d.getTime())) return d;
    return new Date(dateInput);
  }
  return new Date(dateInput);
}

function ensureSafariMediaCompatibility() {
  document.querySelectorAll("video").forEach((v) => {
    v.setAttribute("playsinline", "");
    v.setAttribute("webkit-playsinline", "");
    v.muted = true;
  });
}

function initBackgroundSelectSync() {
  const bgMain = document.getElementById("background-select");
  const bgAlias = document.getElementById("bg-select");
  if (bgMain && bgAlias) {
    bgMain.addEventListener("change", () => {
      bgAlias.value = bgMain.value;
    });
    bgAlias.addEventListener("change", () => {
      bgMain.value = bgAlias.value;
    });
  }
}

// -----------------------------------------------------------------------------
// System Health & Telemetry
// -----------------------------------------------------------------------------

async function refreshHealth() {
  try {
    const res = await fetch("/api/health");
    if (!res.ok) return;
    const data = await res.json();
    if (data.cpu_mode) {
      const cpuEl = document.getElementById("cpu-label");
      if (cpuEl) cpuEl.textContent = data.cpu_mode;
    }
    if (data.llm_provider) {
      const provEl = document.getElementById("provider-label");
      if (provEl) provEl.textContent = `Provider: ${data.llm_provider}`;
    }
    if (data.ffmpeg_encoder) {
      const encEl = document.getElementById("encoder-label");
      if (encEl) encEl.textContent = data.ffmpeg_encoder;
    }
  } catch (err) {
    console.debug("Health check error:", err);
  }
}

// -----------------------------------------------------------------------------
// Quota & Rate Limit Gauges
// -----------------------------------------------------------------------------

async function refreshQuota() {
  try {
    const res = await fetch("/api/quota");
    if (!res.ok) return;
    const q = await res.json();
    _lastQuota = q;

    // 1. YouTube API Uploads
    const upSpend = q.upload_spent || 0;
    const upLimit = q.upload_limit || 100;
    const upPct = Math.min(100, (upSpend / upLimit) * 100);
    const upSpendEl = document.getElementById("upload-spend");
    if (upSpendEl) {
      upSpendEl.innerHTML = `${upSpend} <span class="metric-sub">/ ${upLimit} free uploads today</span>`;
    }
    const upBarEl = document.getElementById("upload-bar");
    if (upBarEl) upBarEl.style.width = `${upPct}%`;
    const upRemText = `${q.upload_remaining !== undefined ? q.upload_remaining : 100} free uploads remaining today`;
    const upRemEl = document.getElementById("upload-remaining");
    if (upRemEl) {
      upRemEl.textContent = upRemText;
    }
    const quotaUpTextEl = document.getElementById("quota-upload-text");
    if (quotaUpTextEl) quotaUpTextEl.textContent = upRemText;

    // 2. API Calls Pool
    const genSpend = q.general_spent || 0;
    const genLimit = q.general_limit || 10000;
    const genPct = Math.min(100, (genSpend / genLimit) * 100);
    const genSpendEl = document.getElementById("general-spend");
    if (genSpendEl) {
      genSpendEl.innerHTML = `${genSpend} <span class="metric-sub">/ ${genLimit} units</span>`;
    }
    const genBarEl = document.getElementById("general-bar");
    if (genBarEl) genBarEl.style.width = `${genPct}%`;
    const genRemText = `${q.general_remaining !== undefined ? q.general_remaining : 10000} units remaining`;
    const genRemEl = document.getElementById("general-remaining");
    if (genRemEl) {
      genRemEl.textContent = genRemText;
    }
    const quotaGenTextEl = document.getElementById("quota-general-text");
    if (quotaGenTextEl) quotaGenTextEl.textContent = genRemText;

    // 3. Hourly Anti-Spam Pacing
    const rateCount = q.rolling_hour_count !== undefined ? q.rolling_hour_count : 0;
    const rateLimit = q.rolling_hour_limit || 7;
    const ratePct = Math.min(100, (rateCount / rateLimit) * 100);
    const rateValEl = document.getElementById("rolling-rate-val");
    if (rateValEl) {
      rateValEl.innerHTML = `${rateCount} <span class="metric-sub">/ ${rateLimit} uploads this hour</span>`;
    }
    const rateBarEl = document.getElementById("rolling-rate-bar");
    if (rateBarEl) {
      rateBarEl.style.width = `${ratePct}%`;
      if (rateCount >= rateLimit) {
        rateBarEl.style.background = "var(--accent-red)";
      } else if (rateCount >= rateLimit - 1) {
        rateBarEl.style.background = "var(--accent-yellow)";
      } else {
        rateBarEl.style.background = "";
      }
    }
    const rateFooterText = `${rateCount} / ${rateLimit} uploads in rolling 60 min`;
    const rateFooterEl = document.getElementById("rolling-rate-footer");
    if (rateFooterEl) {
      rateFooterEl.textContent = rateFooterText;
    }
    const quotaHourlyTextEl = document.getElementById("quota-hourly-text");
    if (quotaHourlyTextEl) quotaHourlyTextEl.textContent = rateFooterText;

    // 4. Daily Cap & Pacific-Time Reset Countdown Sync
    if (q.seconds_until_reset !== undefined) {
      _ptSecondsRemaining = q.seconds_until_reset;
    }
    renderPacingStatus();
  } catch (err) {
    console.debug("Quota refresh error:", err);
  }
}

function tickPtCountdown() {
  if (_ptSecondsRemaining !== null && _ptSecondsRemaining > 0) {
    _ptSecondsRemaining -= 1;
    renderPacingStatus();
  }
}

function renderPacingStatus() {
  const mainEl = document.getElementById("pacing-status-main");
  const subEl = document.getElementById("pacing-status-sub");
  const capEl = document.getElementById("daily-cap-val");

  // Determine status
  const isUploading = _jobsCache && _jobsCache.some(j => j.status === "UPLOADING");
  const pendingSlots = (_lastScheduler && _lastScheduler.pending_slots) || [];

  let statusMain = "Queue Idle";
  let statusSub = "No pending videos waiting to upload";

  if (isUploading) {
    statusMain = "Uploading Now";
    statusSub = "Active video being uploaded to YouTube...";
  } else if (pendingSlots.length > 0) {
    const nextSlot = pendingSlots[0];
    const targetTime = nextSlot.scheduled_time ? parseSafariSafeDate(nextSlot.scheduled_time).getTime() : 0;
    const now = Date.now();
    const diffMs = targetTime - now;
    if (diffMs <= 0) {
      statusMain = "Next Upload: Due now";
    } else {
      const diffMin = Math.max(1, Math.round(diffMs / 60000));
      const timeStr = diffMin >= 60 ? `${Math.floor(diffMin / 60)}h ${diffMin % 60}m` : `${diffMin}m`;
      statusMain = `Next Upload: in ${timeStr}`;
    }
    statusSub = `${pendingSlots.length} video(s) scheduled in queue`;
  }

  if (mainEl) mainEl.textContent = statusMain;
  if (subEl) subEl.textContent = statusSub;

  // Format secondary subtext: "Daily Uploads: 0 / 50 • Reset in 4h 06m (12:30 PM local)"
  const completed = (_lastQuota && _lastQuota.completed_today) !== undefined ? _lastQuota.completed_today : 0;
  const dailyCap = (_lastQuota && _lastQuota.daily_cap) || 50;

  let secondaryText = `Daily Uploads: ${completed} / ${dailyCap}`;
  if (_ptSecondsRemaining !== null && _ptSecondsRemaining >= 0) {
    const total = _ptSecondsRemaining;
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const seconds = total % 60;
    const resetDate = new Date(Date.now() + total * 1000);
    const localTimeStr = resetDate.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    secondaryText = `Daily Uploads: ${completed} / ${dailyCap} • Reset in ${hours}h ${String(minutes).padStart(2, "0")}m (${localTimeStr} local)`;

    const countdownTimerEl = document.getElementById("countdown-timer");
    if (countdownTimerEl) {
      countdownTimerEl.textContent = `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
    }
  }
  if (capEl) capEl.textContent = secondaryText;
}

// -----------------------------------------------------------------------------
// Scheduler Controls & Upcoming Timeline
// -----------------------------------------------------------------------------

async function refreshScheduler() {
  try {
    const res = await fetch("/api/scheduler/status");
    if (!res.ok) return;
    const s = await res.json();
    _lastScheduler = s;

    const tag = document.getElementById("scheduler-status-tag");
    const btn = document.getElementById("scheduler-toggle-btn");
    const label = document.getElementById("scheduler-toggle");
    const pending = document.getElementById("pending-slots-count");

    if (s.paused) {
      if (tag) {
        tag.textContent = "PAUSED";
        tag.style.color = "var(--accent-red)";
      }
      if (label) label.textContent = "Resume Scheduler";
      if (btn) {
        btn.className = "btn btn-primary btn-sm";
      }
    } else {
      if (tag) {
        tag.textContent = "ACTIVE";
        tag.style.color = "var(--accent-green)";
      }
      if (label) label.textContent = "Pause Scheduler";
      if (btn) {
        btn.className = "btn btn-secondary btn-sm";
      }
    }

    if (pending) pending.textContent = `${s.pending_count || 0} queued slots`;
    const uploadBtn = document.getElementById("scheduler-upload-now-btn");
    if (uploadBtn) {
      const count = s.pending_count || 0;
      uploadBtn.title = count > 0
        ? `Trigger immediate upload of next queued video (${count} waiting in queue)`
        : "Trigger immediate upload of next available video";
    }
    renderPacingStatus();
  } catch (err) {
    console.debug("Scheduler refresh error:", err);
  }
}

async function toggleScheduler() {
  try {
    const res = await fetch("/api/scheduler/toggle", { method: "POST" });
    if (res.ok) refreshScheduler();
  } catch (err) {
    alert("Failed to toggle scheduler: " + err);
  }
}

async function triggerImmediateUpload() {
  const uploadBtn = document.getElementById("scheduler-upload-now-btn");
  const uploadText = document.getElementById("scheduler-upload-now-text");
  const originalText = uploadText ? uploadText.textContent : "Upload Now";

  const pendingCount = (_lastScheduler && _lastScheduler.pending_count) || 0;
  const promptMsg = pendingCount > 0
    ? `Trigger immediate upload for the next queued video (${pendingCount} video(s) in queue)?`
    : "Trigger immediate upload of the next video in queue?";

  if (!confirm(promptMsg)) return;

  try {
    if (uploadBtn) {
      uploadBtn.disabled = true;
      uploadBtn.classList.add("loading");
    }
    if (uploadText) uploadText.textContent = "Uploading...";

    const res = await fetch("/api/scheduler/upload-now", {
      method: "POST",
      headers: { "Content-Type": "application/json" }
    });

    const data = await res.json();
    if (!res.ok) {
      const errMsg = data.detail || data.message || "Immediate upload failed.";
      alert("Immediate upload failed: " + errMsg);
      return;
    }

    const jobTitle = data.title || (data.job_id ? `Job #${data.job_id}` : "next video");
    showToast(`🚀 Dispatched immediate upload for ${jobTitle}!`, "success");

    await Promise.allSettled([
      refreshScheduler(),
      refreshSchedulerSlots(),
      refreshJobs(),
      refreshQuota(),
    ]);
  } catch (err) {
    alert("Network error while triggering immediate upload: " + err);
  } finally {
    if (uploadBtn) {
      uploadBtn.disabled = false;
      uploadBtn.classList.remove("loading");
    }
    if (uploadText) uploadText.textContent = originalText;
  }
}

async function refreshSchedulerSlots() {
  try {
    let slots = [];
    const res = await fetch("/api/scheduler/slots");
    if (res.ok) {
      const data = await res.json();
      slots = data.slots || data.pending_slots || [];
    } else if (_lastScheduler && _lastScheduler.pending_slots) {
      slots = _lastScheduler.pending_slots;
    }

    const countEl = document.getElementById("timeline-count");
    if (countEl) countEl.textContent = slots.length;

    const listEl = document.getElementById("timeline-slots-list");
    if (!listEl) return;

    if (slots.length === 0) {
      listEl.innerHTML = '<div class="timeline-empty">No upcoming scheduled slots.</div>';
      return;
    }

    listEl.innerHTML = slots.map(slot => {
      const timeStr = slot.scheduled_time
        ? parseSafariSafeDate(slot.scheduled_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", month: "short", day: "numeric" })
        : "Pending next available window";
      const title = slot.title || `Job #${slot.job_id || "clip"}`;
      const uploadAction = slot.job_id
        ? `<button class="btn btn-secondary btn-xs timeline-upload-btn" onclick="uploadNow('${escapeHtml(slot.job_id)}')" title="Upload this slot immediately">Upload Now</button>`
        : "";
      return `
        <div class="timeline-item">
          <span class="timeline-item-title" title="${escapeHtml(title)}">🎬 ${escapeHtml(title)}</span>
          <span class="timeline-item-time">⏰ ${escapeHtml(timeStr)}</span>
          ${uploadAction}
        </div>
      `;
    }).join("");
  } catch (err) {
    console.debug("Error refreshing scheduler slots:", err);
  }
}

function toggleTimelineCollapse() {
  _timelineCollapsed = !_timelineCollapsed;
  const listEl = document.getElementById("timeline-slots-list");
  const chevron = document.getElementById("timeline-chevron");
  if (listEl) {
    listEl.classList.toggle("collapsed", _timelineCollapsed);
  }
  if (chevron) {
    chevron.classList.toggle("collapsed", _timelineCollapsed);
  }
}

// -----------------------------------------------------------------------------
// 9-Stage Visual Progression Stepper
// -----------------------------------------------------------------------------

const STAGES = [
  { id: 1, key: "metadata_fetch", label: "Ingest", name: "1. Ingest" },
  { id: 2, key: "transcript_fetch", label: "Transcript", name: "2. Transcript" },
  { id: 3, key: "slicing", label: "Slicing", name: "3. Slicing" },
  { id: 4, key: "semif", label: "SemIf", name: "4. SemIf" },
  { id: 5, key: "download_cut", label: "Cut", name: "5. Cut" },
  { id: 6, key: "edl_planning", label: "EDL", name: "6. EDL" },
  { id: 7, key: "subtitles", label: "Subs", name: "7. Subs" },
  { id: 8, key: "compositing", label: "Composite", name: "8. Composite" },
  { id: 9, key: "review_upload", label: "Review", name: "9. Review" },
];

function getStageStates(job) {
  const status = job.status || "QUEUED";
  let currentIndex = 1;
  const isFailed = (status === "FAILED");
  const isComplete = (status === "COMPLETED" || status === "CLEANED");

  const statusStageMap = {
    "QUEUED": 1,
    "METADATA_FETCHED": 2,
    "TRANSCRIBED": 3,
    "WINDOWS_SLICED": 4,
    "SEMIF_EVALUATED": 5,
    "DOWNLOADING_SECTION": 6,
    "SUBTITLES_GENERATED": 8,
    "COMPOSITING": 8,
    "READY_FOR_REVIEW": 9,
    "SCHEDULED": 9,
    "UPLOADING": 9,
    "VERIFYING": 9,
    "COMPLETED": 9,
    "CLEANED": 9,
  };

  if (job.rendered_video_path || job.preview_video_path) {
    currentIndex = 9;
  } else if (statusStageMap[status]) {
    currentIndex = statusStageMap[status];
  }

  return STAGES.map(stage => {
    let state = "pending";
    if (isComplete) {
      state = "completed";
    } else if (stage.id < currentIndex) {
      state = "completed";
    } else if (stage.id === currentIndex) {
      state = isFailed ? "failed" : "active";
    } else {
      state = "pending";
    }
    return { ...stage, state };
  });
}

function buildStepperHtml(job) {
  const stageStates = getStageStates(job);
  const items = stageStates.map((st, i) => {
    const icon = st.state === "completed" ? "✓" : st.id;
    return `
      <span class="stepper-step ${st.state}" title="Stage ${st.name} (${st.state})">
        <span class="step-num">${icon}</span>
        <span>${st.label}</span>
      </span>
      ${i < stageStates.length - 1 ? '<span class="stepper-arrow" aria-hidden="true">→</span>' : ''}
    `;
  }).join("");

  return `<button type="button" class="stepper-container" onclick="inspectJobStages('${job.id}', this)"
    aria-label="Inspect pipeline stages for job #${job.id}. Current status ${job.status || "QUEUED"}">${items}</button>`;
}

// -----------------------------------------------------------------------------
// Job Queue, Filter Tabs & Rendering
// -----------------------------------------------------------------------------

async function refreshParallelStatus() {
  try {
    const res = await fetch("/api/jobs/parallel-status");
    if (!res.ok) return;
    const data = await res.json();
    const badge = document.getElementById("parallel-workers-badge");
    if (badge) {
      badge.textContent = `⚡ ${data.active_count ?? 0}/${data.max_workers ?? 3} Workers`;
    }
  } catch (err) {
    console.debug("Parallel status error:", err);
  }
}

async function refreshJobs({ onlyIfIdle = false } = {}) {
  if (onlyIfIdle && _jobsRequestsInFlight) return;
  const requestId = ++_jobsRequestId;
  _jobsRequestsInFlight++;
  try {
    const res = await fetch("/api/jobs?include_uploaded=true&limit=100");
    if (!res.ok) return;
    const data = await res.json();
    if (requestId < _jobsAppliedRequestId) return;
    _jobsAppliedRequestId = requestId;
    const jobs = data.jobs || [];
    if (JSON.stringify(jobs) !== JSON.stringify(_jobsCache)) renderJobs(jobs);
    _jobsCache = jobs;
    shortsSyncPublishJobs(_jobsCache);
    shortsSyncReviewVideo(_jobsCache);
  } catch (err) {
    console.debug("Jobs refresh error:", err);
  } finally {
    _jobsRequestsInFlight--;
  }
}

function setJobFilter(filter) {
  _currentFilter = filter;
  document.querySelectorAll(".filter-tab").forEach(tab => {
    if (tab.getAttribute("data-filter") === filter) {
      tab.classList.add("active");
    } else {
      tab.classList.remove("active");
    }
  });
  renderJobs(_jobsCache);
}

function renderJobs(jobs) {
  const container = document.getElementById("jobs-container");
  if (!container) return;

  // Filter out any jobs that have already been uploaded to YouTube
  jobs = (jobs || []).filter(j => !(j.youtube_video_id || (j.upload_result && j.upload_result.video_id)));

  // Compute category counts
  let countAll = jobs.length;
  let countActive = 0;
  let countScheduled = 0;
  let countCompleted = 0;
  let countFailed = 0;

  const activeStatuses = new Set([
    "QUEUED", "METADATA_FETCHED", "TRANSCRIBED", "WINDOWS_SLICED",
    "SEMIF_EVALUATED", "DOWNLOADING_SECTION", "SUBTITLES_GENERATED",
    "COMPOSITING", "UPLOADING", "VERIFYING"
  ]);

  jobs.forEach(j => {
    const st = j.status;
    if (activeStatuses.has(st)) countActive++;
    if (st === "SCHEDULED" || st === "READY_FOR_REVIEW") countScheduled++;
    if (st === "COMPLETED" || st === "CLEANED") countCompleted++;
    if (st === "FAILED") countFailed++;
  });

  const cAllEl = document.getElementById("count-all");
  const cActEl = document.getElementById("count-active");
  const cSchEl = document.getElementById("count-scheduled");
  const cComEl = document.getElementById("count-completed");
  const cFaiEl = document.getElementById("count-failed");

  if (cAllEl) cAllEl.textContent = countAll;
  if (cActEl) cActEl.textContent = countActive;
  if (cSchEl) cSchEl.textContent = countScheduled;
  if (cComEl) cComEl.textContent = countCompleted;
  if (cFaiEl) cFaiEl.textContent = countFailed;

  const queueTabBadge = document.getElementById("studio-queue-tab-badge");
  if (queueTabBadge) queueTabBadge.textContent = countActive > 0 ? countActive : countAll;

  // Filter jobs by current active tab
  let filteredJobs = jobs;
  if (_currentFilter === "active") {
    filteredJobs = jobs.filter(j => activeStatuses.has(j.status));
  } else if (_currentFilter === "scheduled") {
    filteredJobs = jobs.filter(j => j.status === "SCHEDULED" || j.status === "READY_FOR_REVIEW");
  } else if (_currentFilter === "completed") {
    filteredJobs = jobs.filter(j => j.status === "COMPLETED" || j.status === "CLEANED");
  } else if (_currentFilter === "failed") {
    filteredJobs = jobs.filter(j => j.status === "FAILED");
  }

  if (filteredJobs.length === 0) {
    container.innerHTML = `<div class="empty-state">No ${_currentFilter !== "all" ? _currentFilter : ""} jobs in queue.</div>`;
    return;
  }

  container.innerHTML = filteredJobs.map(job => {
    const title = shortsJobTitle(job);
    const channel = (job.video_metadata && job.video_metadata.channel) ? `by ${job.video_metadata.channel}` : "";
    const hasVideo = job.rendered_video_path || job.preview_video_path;
    const ytId = job.youtube_video_id || (job.upload_result && job.upload_result.video_id);

    // Actions Buttons
    let actions = "";
    actions += `<button class="btn btn-secondary btn-sm" onclick="openEditJobModal('${job.id}')">Edit clip</button>`;

    if (hasVideo) {
      actions += `<button class="btn btn-secondary btn-sm" onclick="reviewShort('${job.id}')">Preview</button>`;
    }
    if (ytId) {
      actions += `<a href="https://youtube.com/shorts/${ytId}" target="_blank" rel="noopener noreferrer" class="btn btn-yt btn-sm">▶ Open on YouTube ↗</a>`;
    }
    if (hasVideo && (job.status === "READY_FOR_REVIEW" || job.status === "SCHEDULED")) {
      actions += `<button class="btn btn-primary btn-sm" onclick="openShortsPublish('${job.id}')">Publish</button>`;
    }
    if (job.status === "FAILED") {
      actions += `<button class="btn btn-secondary btn-sm" onclick="retryJob('${job.id}')">🔄 Retry</button>`;
    }
    actions += `<button class="btn btn-danger btn-sm" onclick="cleanJobFiles('${job.id}')" title="Safely purge intermediate work files">🗑️ Clean Files</button>`;

    // Copy Toolbar
    let copyToolbar = "";
    if (job.seo_title || job.full_description) {
      copyToolbar = `
        <div class="copy-toolbar">
          <span class="copy-toolbar-label">📋 Quick Copy:</span>
          <button class="btn-copy" onclick="copyJobField('${job.id}', 'seo_title', this)" title="Copy YouTube SEO Title">
            🏷️ SEO Title
          </button>
          <button class="btn-copy" onclick="copyJobField('${job.id}', 'full_description', this)" title="Copy Description with Source Attribution &amp; Disclaimer">
            📝 Description
          </button>
          <button class="btn-copy" onclick="copyJobField('${job.id}', 'hashtags', this)" title="Copy Recommended Hashtags">
            #️⃣ Hashtags
          </button>
        </div>
      `;
    }

    const stepperHtml = buildStepperHtml(job);
    const errorHtml = (job.status === 'FAILED' && job.error_message)
      ? `<div style="color: var(--accent-red); font-size: 0.75rem; margin-top: 0.35rem;">⚠️ ${escapeHtml(job.error_message)}</div>`
      : "";

    // Provenance Pills: API Confirmed / Studio DOM / Local File
    let provenanceHtml = "";
    const vKind = job.verification_kind || (job.upload_result && job.upload_result.verification_kind);
    const originKind = job.origin_kind;
    if (vKind === "api_confirmed") {
      provenanceHtml = `<span class="provenance-pill pill-api" title="Verified via YouTube Data API v3">API Confirmed</span>`;
    } else if (vKind === "studio_dom") {
      provenanceHtml = `<span class="provenance-pill pill-studio" title="Verified via YouTube Studio Web DOM">Studio DOM</span>`;
    } else if (vKind === "local_export" || originKind === "local_file") {
      provenanceHtml = `<span class="provenance-pill pill-local" title="Local file clip / export">Local File</span>`;
    }

    // Delivery QC Badge: QC Passed / QC Issues
    let qcBadgeHtml = "";
    const delivery = (job.diagnostics && job.diagnostics.delivery) || job.delivery_qc;
    if (delivery && (job.rendered_video_path || job.status === "COMPLETED" || job.status === "READY_FOR_REVIEW" || job.status === "SCHEDULED" || job.status === "CLEANED")) {
      if (delivery.ok) {
        qcBadgeHtml = `<span class="qc-badge qc-passed" title="FFmpeg delivery quality check passed">QC Passed</span>`;
      } else {
        const issues = Array.isArray(delivery.issues) && delivery.issues.length ? delivery.issues.join(", ") : "Quality issues detected";
        qcBadgeHtml = `<span class="qc-badge qc-issues" title="${escapeHtml(issues)}">QC Issues</span>`;
      }
    }

    // Render method badge: which renderer actually produced the file
    let renderBadgeHtml = "";
    const renderInfo = (job.diagnostics && job.diagnostics.render) || {};
    if (renderInfo.method_used) {
      const attempts = Array.isArray(renderInfo.attempts)
        ? renderInfo.attempts.map(a => `${a.method}: ${a.error || "ok"}`).join(" | ")
        : "";
      const variants = (job.diagnostics && job.diagnostics.render_variants) || {};
      const variantTxt = Object.keys(variants).length ? ` (+${Object.keys(variants).join(", ")})` : "";
      renderBadgeHtml = `<span class="provenance-pill pill-local" title="${escapeHtml(attempts)}">Render: ${escapeHtml(renderInfo.method_used)}${escapeHtml(variantTxt)}</span>`;
    }

    return `
      <div class="job-card" id="job-${job.id}">
        <div class="job-header">
          <span class="job-id">#${job.id}</span>
          <div class="job-header-badges">
            ${qcBadgeHtml}
            ${renderBadgeHtml}
            ${provenanceHtml}
            <span class="status-badge status-${job.status}">${job.status}</span>
          </div>
        </div>
        <div class="job-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
        <div class="job-meta">
          <span>${escapeHtml(channel)}</span>
          <span>Updated: ${parseSafariSafeDate(job.updated_at || Date.now()).toLocaleTimeString()}</span>
        </div>
        ${stepperHtml}
        ${copyToolbar}
        ${errorHtml}
        <div class="job-actions">${actions}</div>
      </div>
    `;
  }).join("");

  renderPacingStatus();
}

// -----------------------------------------------------------------------------
// Batch Actions: Process Queue, Retry Failed & Clean Completed
// -----------------------------------------------------------------------------

async function processQueueNow() {
  const btn = document.getElementById("process-queue-btn");
  if (btn?.disabled) return;
  if (btn) btn.disabled = true;
  showToast("⚡ Processing queue with parallel workers...", "info");
  try {
    const res = await fetch("/api/jobs/process-queue", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      showToast(`⚡ Dispatched ${data.dispatched_count || 0} queued job(s)!`, "success");
      refreshJobs();
      refreshParallelStatus();
      return;
    }
    const err = await res.json();
    showToast("Process queue failed: " + (err.detail || "Server error"), "error");
  } catch (err) {
    showToast("Network error processing queue: " + err, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function batchRetryFailed() {
  const failedJobs = _jobsCache.filter(j => j.status === "FAILED");
  if (failedJobs.length === 0) {
    showToast("No failed jobs to retry.");
    return;
  }

  // Retrying failed uploads can publish to YouTube, so show the privacy mix before confirming.
  const privacyCounts = {};
  for (const j of failedJobs) {
    const p = j.privacy_status || "unknown";
    privacyCounts[p] = (privacyCounts[p] || 0) + 1;
  }
  const privacyMix = Object.entries(privacyCounts).map(([p, n]) => `${p}: ${n}`).join(", ");
  const publicWarning = privacyCounts.public
    ? `\n\nWARNING: ${privacyCounts.public} of these are set to PUBLIC and will be published publicly on YouTube.`
    : "";
  const confirmMsg =
    `Retry ${failedJobs.length} failed job(s)?\n\n` +
    `Privacy mix: ${privacyMix}.` +
    publicWarning +
    `\n\nFailed scheduled uploads will also be re-queued with their original privacy setting. ` +
    `Re-queued uploads are sent by the scheduler on its normal timing.`;
  if (!confirm(confirmMsg)) return;

  showToast(`Retrying ${failedJobs.length} failed job(s)...`);
  try {
    const res = await fetch("/api/jobs/batch-retry", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      showToast(data.message || `Retried ${data.count || failedJobs.length} job(s)!`);
      refreshJobs();
      return;
    }
  } catch (e) {
    console.debug("Batch retry endpoint fallback:", e);
  }

  // Graceful fallback to sequential retries
  for (const j of failedJobs) {
    try {
      await fetch(`/api/jobs/${j.id}/retry`, { method: "POST" });
    } catch (e) {}
  }
  refreshJobs();
  showToast(`Triggered retry for ${failedJobs.length} job(s)!`);
}

async function batchCleanCompleted() {
  const completedJobs = _jobsCache.filter(j => j.status === "COMPLETED" || j.status === "CLEANED");
  if (completedJobs.length === 0) {
    showToast("No completed jobs to clean.");
    return;
  }

  if (!confirm(`Purge intermediate files for ${completedJobs.length} completed job(s)? Final master MP4s will be kept.`)) return;

  showToast("Cleaning completed job files...");
  try {
    const res = await fetch("/api/jobs/batch-clean", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      showToast(data.message || `Cleaned files for ${data.count || completedJobs.length} job(s)!`);
      refreshJobs();
      return;
    }
  } catch (e) {
    console.debug("Batch clean endpoint fallback:", e);
  }

  // Graceful fallback to individual job cleanup
  let cleaned = 0;
  for (const j of completedJobs) {
    try {
      await fetch(`/api/jobs/${j.id}`, { method: "DELETE" });
      cleaned++;
    } catch (e) {}
  }
  refreshJobs();
  showToast(`Cleaned files for ${cleaned} job(s)!`);
}

// -----------------------------------------------------------------------------
// Interactive Video Editing, Transcript & Studio Re-Burn Modal
// -----------------------------------------------------------------------------

let editJobSession = 0;
let candidateLoadId = 0;
let transcriptLoadId = 0;
let loadedTranscriptWords = null;
const pendingClipSelections = new Set();

function isCurrentEditJob(jobId, session) {
  return session === editJobSession && document.getElementById("edit-job-id")?.value === jobId;
}

function switchEditorTab(tab) {
  ["trim", "transcript", "publish"].forEach(t => {
    const btn = document.getElementById(`editor-tab-btn-${t}`);
    const pane = document.getElementById(`editor-pane-${t}`);
    if (btn) btn.classList.toggle("active", t === tab);
    if (pane) pane.style.display = (t === tab) ? "block" : "none";
  });

  if (tab === "transcript" && loadedTranscriptWords === null) {
    const jobId = document.getElementById("edit-job-id").value;
    if (jobId) loadJobTranscript(jobId);
  }
}

function updateTrimmerDuration() {
  const start = parseFloat(document.getElementById("edit-start-sec").value) || 0;
  const end = parseFloat(document.getElementById("edit-end-sec").value) || 0;
  const dur = Math.max(0, end - start);
  const badge = document.getElementById("edit-duration-badge");
  if (!badge) return;

  if (dur <= 60 && dur >= 5) {
    badge.className = "badge badge-success";
    badge.textContent = `${dur.toFixed(1)}s (✓ Optimal <60s Shorts)`;
  } else if (dur > 60) {
    badge.className = "badge badge-danger";
    badge.textContent = `${dur.toFixed(1)}s (⚠️ Exceeds 60s limit!)`;
  } else {
    badge.className = "badge";
    badge.textContent = `${dur.toFixed(1)}s`;
  }
}

async function applyJobTrim() {
  const jobId = document.getElementById("edit-job-id").value;
  if (!jobId) return;
  const session = editJobSession;

  const start = document.getElementById("edit-start-sec").valueAsNumber;
  const end = document.getElementById("edit-end-sec").valueAsNumber;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start || end - start > 60) {
    showToast("Enter a valid start and end for a clip up to 60 seconds.", "error");
    return;
  }

  const btn = document.getElementById("apply-trim-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Trimming...";
  }

  try {
    const res = await fetch(`/api/jobs/${jobId}/trim`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ start_sec: start, end_sec: end }),
    });
    if (res.ok) {
      const result = await res.json();
      if (result.rerender_required && isCurrentEditJob(jobId, session)) resetJobTranscript();
      showToast(result.rerender_required ? "Trim saved. Render changes to update the preview." : "Trim saved.", "success");
      refreshJobs();
    } else {
      const err = await res.json();
      showToast("Trim failed: " + (err.detail || "Server error"));
    }
  } catch (err) {
    showToast("Trim API error: " + err);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Save trim range";
    }
  }
}

async function loadJobTranscript(jobId) {
  const session = editJobSession;
  if (!isCurrentEditJob(jobId, session)) return;
  const requestId = ++transcriptLoadId;
  const listEl = document.getElementById("edit-transcript-word-list");
  const rawEl = document.getElementById("edit-transcript-raw");
  if (!listEl) return;

  loadedTranscriptWords = null;
  if (rawEl) rawEl.value = "";
  listEl.innerHTML = '<div class="transcript-placeholder">Loading word-level transcript from whisper alignment...</div>';

  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/transcript`);
    const data = await res.json();
    if (!isCurrentEditJob(jobId, session) || requestId !== transcriptLoadId) return;
    if (!res.ok) {
      listEl.innerHTML = `<div class="transcript-placeholder">${escapeHtml(data.detail || "Transcript unavailable.")}</div>`;
      return;
    }
    const words = data.words || [];
    loadedTranscriptWords = words;
    renderJobTranscript(listEl, words);
    if (rawEl && !rawEl.value) rawEl.value = words.length ? jobTranscriptText(words) : data.raw_text || "";
  } catch (err) {
    if (!isCurrentEditJob(jobId, session) || requestId !== transcriptLoadId) return;
    listEl.innerHTML = `<div class="transcript-placeholder">Could not load the transcript. ${escapeHtml(String(err))}</div>`;
  }
}

function jobTranscriptText(words) {
  return words.map(word => (word.word || word.text || "").trim()).join(" ");
}

function renderJobTranscript(listEl, words) {
  if (!words.length) {
    listEl.innerHTML = '<div class="transcript-placeholder">No aligned words stored yet for this job.</div>';
    return;
  }

  listEl.innerHTML = words.map(word => {
    const emphasis = Boolean(word.emphasis);
    const wordText = word.word || word.text || "";
    return `<button type="button" class="transcript-word ${emphasis ? 'word-emphasis' : ''}"
      aria-pressed="${emphasis}" onclick="toggleWordEmphasis(this)" title="Toggle emphasis">${escapeHtml(wordText)}</button>`;
  }).join(" ");
}

function resetJobTranscript() {
  transcriptLoadId++;
  loadedTranscriptWords = null;
  const rawEl = document.getElementById("edit-transcript-raw");
  const listEl = document.getElementById("edit-transcript-word-list");
  if (rawEl) rawEl.value = "";
  if (listEl) listEl.innerHTML = '<div class="transcript-placeholder">Open the transcript tab or reload to see aligned words.</div>';
}

function reloadJobTranscript() {
  const jobId = document.getElementById("edit-job-id").value;
  if (jobId) loadJobTranscript(jobId);
}

function toggleWordEmphasis(button) {
  button.setAttribute("aria-pressed", String(button.classList.toggle("word-emphasis")));
}

async function saveJobTranscript() {
  const jobId = document.getElementById("edit-job-id").value;
  if (!jobId) return;
  const session = editJobSession;
  const requestId = transcriptLoadId;

  const wordButtons = document.querySelectorAll("#edit-transcript-word-list .transcript-word");
  if (!loadedTranscriptWords?.length || wordButtons.length !== loadedTranscriptWords.length) {
    showToast("Load the aligned transcript before saving.");
    return;
  }

  const rawEl = document.getElementById("edit-transcript-raw");
  let corrections;
  if (rawEl) {
    const rawText = rawEl.value.trim().replace(/\s+/g, " ");
    if (rawText !== jobTranscriptText(loadedTranscriptWords).replace(/\s+/g, " ")) {
      corrections = rawText.match(/\S+/g) || [];
      if (corrections.length !== loadedTranscriptWords.length) {
        showToast("Keep the same number of words to preserve caption timings.", "error");
        return;
      }
    }
  }

  const words = loadedTranscriptWords.map((original, idx) => ({
    ...original,
    word: corrections ? corrections[idx] : original.word || original.text || "",
    emphasis: wordButtons[idx].classList.contains("word-emphasis"),
  }));
  const btn = document.getElementById("save-transcript-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Saving...";
  }

  try {
    const result = await shortsRequest(`/api/jobs/${encodeURIComponent(jobId)}/transcript`, "PUT", {
      words,
    });
    if (isCurrentEditJob(jobId, session) && requestId === transcriptLoadId) {
      loadedTranscriptWords = words;
      renderJobTranscript(document.getElementById("edit-transcript-word-list"), words);
    }
    showToast(result.rerender_required ? "Transcript saved. Render changes to update the captions." : "Transcript saved.", "success");
    refreshJobs();
  } catch (err) {
    showToast("Could not save the transcript. " + err.message, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "💾 Save Transcript Corrections";
    }
  }
}

async function rerenderJob() {
  const jobId = document.getElementById("edit-job-id").value;
  if (!jobId) return;
  const session = editJobSession;

  const btn = document.getElementById("rerender-job-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Rendering…";
  }

  const titleEl = document.getElementById("edit-clip-title") || document.getElementById("edit-job-title");
  const payload = {
    layout_mode: document.getElementById("edit-layout-mode") ? document.getElementById("edit-layout-mode").value : "split_50_50",
    crop_focus: document.getElementById("edit-job-crop-focus") ? document.getElementById("edit-job-crop-focus").value : "center",
    style_preset: document.getElementById("edit-style-preset") ? document.getElementById("edit-style-preset").value : "neon",
    color_grading: document.getElementById("edit-color-grading") ? document.getElementById("edit-color-grading").value : "none",
    watermark: document.getElementById("edit-watermark") ? document.getElementById("edit-watermark").value : "@AutoShorts",
    background: document.getElementById("edit-background-category") ? document.getElementById("edit-background-category").value : "minecraft",
    dopamine: document.getElementById("edit-dopamine-level") ? document.getElementById("edit-dopamine-level").value : "medium",
    clip_title: titleEl ? titleEl.value.trim() : "",
    hook_text: document.getElementById("edit-hook-text") ? document.getElementById("edit-hook-text").value.trim() : "",
  };

  try {
    const path = `/api/jobs/${encodeURIComponent(jobId)}`;
    await shortsRequest(path, "PATCH", shortsEditorPayload(_jobsCache.find(job => job.id === jobId)));
    await shortsRequest(`${path}/rerender`, "POST", payload);
    showToast("Clip changes rendered.", "success");
    if (isCurrentEditJob(jobId, session)) closeEditJobModal();
    refreshJobs();
  } catch (err) {
    showToast(`Rendering failed: ${err.message}`, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Render changes";
    }
  }
}

function openEditJobModal(jobId) {
  const job = _jobsCache.find(j => j.id === jobId);
  if (!job) return;
  editJobSession++;
  resetJobTranscript();

  const modal = document.getElementById("edit-job-modal");
  const modalId = document.getElementById("edit-job-modal-id");
  const idInput = document.getElementById("edit-job-id");
  const titleInput = document.getElementById("edit-clip-title");
  const jobTitleInput = document.getElementById("edit-job-title");
  const hookInput = document.getElementById("edit-hook-text");
  const bgSelect = document.getElementById("edit-background-category");
  const dopSelect = document.getElementById("edit-dopamine-level");

  // Tab 1: Layout & Style controls
  const layoutSelect = document.getElementById("edit-layout-mode");
  const cropFocusSelect = document.getElementById("edit-job-crop-focus");
  const styleSelect = document.getElementById("edit-style-preset");
  const gradeSelect = document.getElementById("edit-color-grading");
  const wmInput = document.getElementById("edit-watermark");
  const startInput = document.getElementById("edit-start-sec");
  const endInput = document.getElementById("edit-end-sec");

  // Tab 3: YouTube publish controls
  const privSelect = document.getElementById("edit-privacy-status");
  const catSelect = document.getElementById("edit-category-id");
  const alteredToggle = document.getElementById("edit-altered-content");
  const linkRelatedToggle = document.getElementById("edit-link-related");
  const tagsInput = document.getElementById("edit-tags");
  const publishAtInput = document.getElementById("edit-publish-at");

  // Reset to Tab 1
  switchEditorTab("trim");

  if (modalId) modalId.textContent = `#${job.id}`;
  if (idInput) idInput.value = job.id;
  const resolvedTitle = job.clip_title || (job.selected_clips && job.selected_clips[0] && job.selected_clips[0].title) || (job.video_metadata ? job.video_metadata.title : "");
  if (titleInput) titleInput.value = resolvedTitle;
  if (jobTitleInput) jobTitleInput.value = resolvedTitle;

  if (hookInput) {
    let hook = "";
    if (job.selected_clips && job.selected_clips.length > 0) {
      hook = job.selected_clips[0].hook_text || job.selected_clips[0].title || "";
    } else if (job.edl && job.edl.recommended_hook) {
      hook = job.edl.recommended_hook;
    }
    hookInput.value = hook;
  }
  if (bgSelect) bgSelect.value = job.background_category || "minecraft";
  if (dopSelect) dopSelect.value = job.dopamine_level || "medium";

  if (layoutSelect) layoutSelect.value = job.layout_mode || "split_50_50";
  if (cropFocusSelect) cropFocusSelect.value = job.crop_focus || "center";
  if (styleSelect) styleSelect.value = job.style_preset || "neon";
  if (gradeSelect) gradeSelect.value = job.color_grading || "none";
  if (wmInput) wmInput.value = job.watermark || job.watermark_text || "@AutoShorts";

  // Trimmer timestamps
  let startSec = 0.0;
  let endSec = 45.0;
  if (job.selected_clips && job.selected_clips.length > 0 && job.selected_clips[0].candidate) {
    startSec = job.selected_clips[0].candidate.start;
    endSec = job.selected_clips[0].candidate.end;
  } else if (job.edl && job.edl.hook_out_sec) {
    startSec = job.edl.hook_in_sec || 0.0;
    endSec = job.edl.hook_out_sec;
  }
  if (startInput) startInput.value = String(startSec);
  if (endInput) endInput.value = String(endSec);
  updateTrimmerDuration();

  // Load A/B Title Variants & Candidate Clips Inspector
  loadJobCandidates(job.id, job);

  // Tab 3 fields
  if (privSelect) privSelect.value = job.privacy_status || "public";
  if (catSelect) catSelect.value = job.category_id || "24";
  if (alteredToggle) alteredToggle.checked = !!job.altered_content;
  if (linkRelatedToggle) linkRelatedToggle.checked = job.link_related_video !== false;
  if (tagsInput) tagsInput.value = Array.isArray(job.custom_tags) ? job.custom_tags.join(", ") : (job.custom_tags || "");
  if (publishAtInput) publishAtInput.value = shortsLocalDateTime(job.publish_at);
  shortsPopulateEditor(job);

  // Tab 2: Render EDL Jump cuts and zoom punch-ins
  renderEdlJumpCuts(job.edl && job.edl.jump_cuts ? job.edl.jump_cuts : []);
  const edlZoomsEl = document.getElementById("edit-edl-zooms");
  if (edlZoomsEl) {
    if (job.edl && job.edl.zoom_punch_ins && job.edl.zoom_punch_ins.length > 0) {
      edlZoomsEl.innerHTML = job.edl.zoom_punch_ins.map(z => `
        <div class="edl-item">
          <span>Zoom @ ${z.timestamp.toFixed(1)}s (${z.scale}x)</span>
          <span>${escapeHtml(z.emphasis_word || '')}</span>
        </div>
      `).join("");
    } else {
      edlZoomsEl.innerHTML = '<div class="edl-empty">No camera zoom punch-ins generated.</div>';
    }
  }

  if (modal) modal.style.display = "flex";
}

function renderEdlJumpCuts(jumpCuts) {
  const edlCutsEl = document.getElementById("edit-edl-cuts");
  if (!edlCutsEl) return;
  if (Array.isArray(jumpCuts) && jumpCuts.length > 0) {
    edlCutsEl.innerHTML = jumpCuts.map(c => `
      <div class="edl-item">
        <span>Cut: ${Number(c.cut_start || 0).toFixed(2)}s – ${Number(c.cut_end || 0).toFixed(2)}s</span>
        <span>${escapeHtml(c.reason || 'silence')}</span>
      </div>
    `).join("");
  } else {
    edlCutsEl.innerHTML = '<div class="edl-empty">No excised silence cuts in this clip.</div>';
  }
}

async function loadJobCandidates(jobId, fallbackJob) {
  const session = editJobSession;
  if (!isCurrentEditJob(jobId, session)) return;
  const requestId = ++candidateLoadId;
  const variantsEl = document.getElementById("edit-job-title-variants");
  const candidatesEl = document.getElementById("edit-job-candidates-list");
  if (variantsEl) variantsEl.innerHTML = '<span class="variants-empty">Loading A/B title variants...</span>';
  if (candidatesEl) candidatesEl.innerHTML = '<div class="edl-empty">Loading candidate windows &amp; heatmap telemetry...</div>';

  let candidates = (fallbackJob && fallbackJob.candidate_windows) ? fallbackJob.candidate_windows : [];
  let titleVariants = (fallbackJob && fallbackJob.title_variants) ? fallbackJob.title_variants : [];
  let activeIndex = fallbackJob?.selected_clips?.[0]?.clip_index ?? null;

  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/candidates`);
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.candidates)) candidates = data.candidates;
      else if (Array.isArray(data.candidate_windows)) candidates = data.candidate_windows;
      if (Array.isArray(data.title_variants) && data.title_variants.length > 0) {
        titleVariants = data.title_variants;
      }
      if (typeof data.selected_index === "number") {
        activeIndex = data.selected_index;
      } else if (typeof data.active_clip_index === "number") {
        activeIndex = data.active_clip_index;
      } else if (Array.isArray(data.selected_clips)) {
        activeIndex = data.selected_clips[0]?.clip_index ?? null;
      }
    }
  } catch (err) {
    console.debug("Job candidates fetch fallback:", err);
  }

  if (!isCurrentEditJob(jobId, session) || requestId !== candidateLoadId) return;

  if ((!titleVariants || titleVariants.length === 0) && fallbackJob) {
    if (fallbackJob.selected_clips && fallbackJob.selected_clips[0] && Array.isArray(fallbackJob.selected_clips[0].title_variants)) {
      titleVariants = fallbackJob.selected_clips[0].title_variants;
    } else if (fallbackJob.edl && Array.isArray(fallbackJob.edl.title_variants)) {
      titleVariants = fallbackJob.edl.title_variants;
    }
  }

  const activeTitle = (document.getElementById("edit-clip-title") && document.getElementById("edit-clip-title").value) || "";
  renderTitleVariants(titleVariants, activeTitle);
  renderCandidateClipsList(jobId, candidates, activeIndex);
}

function renderTitleVariants(variants, activeTitle) {
  const variantsEl = document.getElementById("edit-job-title-variants");
  if (!variantsEl) return;

  if (!Array.isArray(variants) || variants.length === 0) {
    variantsEl.innerHTML = '<span class="variants-empty">No A/B title variants generated for this clip yet.</span>';
    return;
  }

  variantsEl.innerHTML = variants.slice(0, 3).map((v, idx) => {
    const text = typeof v === "string" ? v : (v.title || v.text || "");
    const isSelected = activeTitle && text === activeTitle;
    const labels = ["🅰️ Variant A", "🅱️ Variant B", "🔥 Variant C"];
    return `
      <button type="button" class="title-variant-pill ${isSelected ? 'active' : ''}" data-title="${escapeHtml(text)}" onclick="selectJobTitleVariant(this.getAttribute('data-title'), this)">
        <span>${labels[idx] || 'Variant'}:</span>
        <span>${escapeHtml(text)}</span>
      </button>
    `;
  }).join("");
}

function selectJobTitleVariant(titleText, btnEl) {
  const clipTitleInput = document.getElementById("edit-clip-title");
  const jobTitleInput = document.getElementById("edit-job-title");
  if (clipTitleInput) clipTitleInput.value = titleText;
  if (jobTitleInput) jobTitleInput.value = titleText;

  document.querySelectorAll("#edit-job-title-variants .title-variant-pill").forEach(btn => {
    btn.classList.toggle("active", btn === btnEl);
  });
  showToast(`✓ Applied A/B title variant: "${titleText.slice(0, 38)}..."`, "success");
}

function renderCandidateClipsList(jobId, candidates, activeIndex) {
  const candidatesEl = document.getElementById("edit-job-candidates-list");
  if (!candidatesEl) return;

  if (!Array.isArray(candidates) || candidates.length === 0) {
    candidatesEl.innerHTML = '<div class="edl-empty">No scored candidate windows available yet for this job.</div>';
    return;
  }

  candidatesEl.innerHTML = candidates.slice(0, 6).map((c, idx) => {
    const start = Number(c.start || 0);
    const end = Number(c.end || 45);
    const dur = Math.max(0, end - start);
    const semifPct = Math.round(Number(c.score || 0) * 100);
    const heatmapVal = c.heatmap_score !== undefined ? Number(c.heatmap_score) : (c.replay_intensity !== undefined ? Number(c.replay_intensity) : 0);
    const heatmapPct = Math.round(heatmapVal <= 1 ? heatmapVal * 100 : heatmapVal);
    const hookVal = c.hook_strength !== undefined ? Number(c.hook_strength) : (c.hook_score !== undefined ? Number(c.hook_score) : Number(c.score || 0));
    const hookPct = Math.round(hookVal <= 1 ? hookVal * 100 : hookVal);
    const index = c.index ?? idx;
    const isSelected = activeIndex === null ? Boolean(c.selected) : index === activeIndex;
    const snippet = c.reason || c.text || "Scored transcript window";

    return `
      <div class="candidate-clip-card ${isSelected ? 'selected' : ''}" data-candidate-idx="${index}">
        <div>
          <div class="candidate-clip-header">
            <span>#${index + 1} • ${start.toFixed(1)}s – ${end.toFixed(1)}s (${dur.toFixed(0)}s)</span>
            ${isSelected ? '<span class="badge badge-success" style="font-size:0.65rem;">Active</span>' : ''}
          </div>
          <div class="candidate-badges-row" style="margin-top: 0.35rem;">
            <span class="badge badge-semif" title="SemIf Semantic Retention Score">🧠 SemIf ${semifPct}%</span>
            <span class="badge badge-heatmap" title="YouTube Most Replayed Heatmap Intensity">🔥 Most Replayed ${heatmapPct}%</span>
            <span class="badge badge-hook-strength" title="Opening 3-Second Hook Strength">🪝 Hook ${hookPct}%</span>
          </div>
          <p class="candidate-snippet" style="margin-top: 0.4rem;" title="${escapeHtml(snippet)}">${escapeHtml(snippet)}</p>
        </div>
        <button type="button" class="btn ${isSelected ? 'btn-primary' : 'btn-secondary'} btn-xs"
          data-select-candidate aria-pressed="${isSelected}" ${pendingClipSelections.has(jobId) ? "disabled" : ""}
          onclick="selectJobCandidateClip('${escapeHtml(jobId)}', ${index}, ${start}, ${end})">
          ${isSelected ? '✓ Selected Clip' : '⚡ Switch to Clip'}
        </button>
      </div>
    `;
  }).join("");
}

async function selectJobCandidateClip(jobId, candidateIndex, startSec, endSec) {
  const session = editJobSession;
  if (!isCurrentEditJob(jobId, session) || pendingClipSelections.has(jobId)) return;
  pendingClipSelections.add(jobId);
  document.querySelectorAll("[data-select-candidate]").forEach(button => { button.disabled = true; });
  try {
    const data = await shortsRequest(`/api/jobs/${encodeURIComponent(jobId)}/select-clip`, "POST", {
      candidate_index: candidateIndex,
    });

    if (isCurrentEditJob(jobId, session)) {
      const startInput = document.getElementById("edit-start-sec");
      const endInput = document.getElementById("edit-end-sec");
      const candidate = data.selected_clip?.candidate;
      if (startInput) startInput.value = String(candidate?.start ?? startSec);
      if (endInput) endInput.value = String(candidate?.end ?? endSec);
      updateTrimmerDuration();

      const newTitle = data.title || data.selected_clip?.title;
      if (newTitle) {
        const ct = document.getElementById("edit-clip-title");
        const jt = document.getElementById("edit-job-title");
        if (ct) ct.value = newTitle;
        if (jt) jt.value = newTitle;
      }
      if (data.rerender_required) resetJobTranscript();
      showToast(data.rerender_required ? "Candidate selected. Render changes to update the preview." : "Candidate selected.", "success");
      loadJobCandidates(jobId, data.job || _jobsCache.find(j => j.id === jobId));
    }
    refreshJobs();
  } catch (err) {
    if (isCurrentEditJob(jobId, session)) showToast("Could not switch clips. " + err.message, "error");
  } finally {
    pendingClipSelections.delete(jobId);
    if (document.getElementById("edit-job-id")?.value === jobId) {
      document.querySelectorAll("[data-select-candidate]").forEach(button => { button.disabled = false; });
    }
  }
}

async function autoTrimJobSilence() {
  const jobId = document.getElementById("edit-job-id") ? document.getElementById("edit-job-id").value : "";
  if (!jobId) return;
  const session = editJobSession;

  const btn = document.getElementById("btn-auto-trim-silence");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Detecting Dead Air...";
  }

  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/auto-trim-silence`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ min_silence_sec: 0.48 }),
    });

    if (res.ok) {
      const data = await res.json();
      const jumpCuts = data.jump_cuts || (data.edl && data.edl.jump_cuts) || [];
      const addedCount = data.added_count !== undefined
        ? data.added_count
        : (data.count !== undefined ? data.count : jumpCuts.length);

      if (isCurrentEditJob(jobId, session)) renderEdlJumpCuts(jumpCuts);

      const cached = _jobsCache.find(j => j.id === jobId);
      if (cached) {
        if (!cached.edl) cached.edl = {};
        cached.edl.jump_cuts = jumpCuts;
      }

      showToast(`Added ${addedCount} frame-accurate silence jump cuts`, "success");
      refreshJobs();
    } else {
      const err = await res.json();
      showToast("Auto-trim silence failed: " + (err.detail || "Server error"), "error");
    }
  } catch (err) {
    showToast("Auto-trim silence error: " + err, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "✂️ Auto-Cut Dead Air Silences";
    }
  }
}

function closeEditJobModal() {
  editJobSession++;
  const modal = document.getElementById("edit-job-modal");
  if (modal) modal.style.display = "none";
  const idInput = document.getElementById("edit-job-id");
  if (idInput) idInput.value = "";
}

async function saveJobMetadata() {
  const jobId = document.getElementById("edit-job-id").value;
  if (!jobId) return;
  const session = editJobSession;

  const btn = document.getElementById("save-job-edit-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Saving...";
  }

  const titleEl = document.getElementById("edit-clip-title") || document.getElementById("edit-job-title");
  const payload = {
    clip_title: titleEl ? titleEl.value.trim() : "",
    hook_text: document.getElementById("edit-hook-text").value.trim(),
    background_category: document.getElementById("edit-background-category").value,
    dopamine_level: document.getElementById("edit-dopamine-level").value,
    layout_mode: document.getElementById("edit-layout-mode") ? document.getElementById("edit-layout-mode").value : undefined,
    crop_focus: document.getElementById("edit-job-crop-focus") ? document.getElementById("edit-job-crop-focus").value : undefined,
    style_preset: document.getElementById("edit-style-preset") ? document.getElementById("edit-style-preset").value : undefined,
    color_grading: document.getElementById("edit-color-grading") ? document.getElementById("edit-color-grading").value : undefined,
    watermark_text: document.getElementById("edit-watermark") ? document.getElementById("edit-watermark").value : undefined,
    privacy_status: document.getElementById("edit-privacy-status") ? document.getElementById("edit-privacy-status").value : undefined,
    category_id: document.getElementById("edit-category-id") ? document.getElementById("edit-category-id").value : undefined,
  };

  try {
    Object.assign(payload, shortsEditorPayload(_jobsCache.find(job => job.id === jobId)));
    await shortsRequest(`/api/jobs/${encodeURIComponent(jobId)}`, "PATCH", payload);
    showToast("Clip settings saved.", "success");
    if (isCurrentEditJob(jobId, session)) closeEditJobModal();
    await refreshJobs();
    if (document.getElementById("view-studio").dataset.shortsStep === "publish") loadShortsPublish();
  } catch (err) {
    showToast(`Could not save clip settings: ${err.message}`, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Save clip settings";
    }
  }
}

