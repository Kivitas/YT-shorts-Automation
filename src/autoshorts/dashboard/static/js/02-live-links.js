// -----------------------------------------------------------------------------
// Live Links Preview Strip
// -----------------------------------------------------------------------------

async function previewLinks() {
  const linksText = document.getElementById("links-input").value.trim();
  const container = document.getElementById("links-preview-container");
  const btn = document.getElementById("preview-links-btn");

  if (!linksText) {
    showToast("Please enter YouTube URL(s) to preview.");
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = "🔍 Fetching...";
  }

  try {
    const res = await fetch("/api/links/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ links_text: linksText, links: linksText }),
    });

    let items = [];
    if (res.ok) {
      const data = await res.json();
      items = data.items || data.previews || [];
    } else {
      // Fallback: Client-side URL extraction and thumbnail resolution
      items = parseLinksClientSide(linksText);
    }

    renderLinksPreview(items);
  } catch (err) {
    console.debug("Preview endpoint failed, using fallback:", err);
    const items = parseLinksClientSide(linksText);
    renderLinksPreview(items);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔍 Preview Links";
    }
  }
}

function parseLinksClientSide(text) {
  const lines = text.split("\n").map(l => l.trim()).filter(Boolean);
  return lines.map((line, idx) => {
    let url = line;
    let instructions = "";
    if (line.includes(" : ")) {
      const parts = line.split(" : ");
      url = parts[0].trim();
      instructions = parts.slice(1).join(" : ").trim();
    } else if (line.includes(":")) {
      const firstColon = line.indexOf(":");
      const secondColon = line.indexOf(":", firstColon + 1);
      if (secondColon > 0) {
        url = line.substring(0, secondColon).trim();
        instructions = line.substring(secondColon + 1).trim();
      }
    }

    // Extract YouTube ID
    let ytId = "";
    const regExp = /^.*(youtu.be\/|v\/|u\/\w\/|embed\/|watch\?v=|&v=)([^#&?]*).*/;
    const match = url.match(regExp);
    if (match && match[2].length === 11) {
      ytId = match[2];
    }

    const thumb = ytId
      ? `https://img.youtube.com/vi/${ytId}/mqdefault.jpg`
      : "https://via.placeholder.com/160x90/161b22/8b949e?text=Video";

    return {
      url: url,
      title: ytId ? `YouTube Video [${ytId}]` : (url.length > 40 ? url.substring(0, 37) + "..." : url),
      channel: "YouTube Source",
      duration_str: "Clip candidate",
      thumbnail_url: thumb,
      instructions: instructions,
    };
  });
}

function renderLinksPreview(items) {
  const container = document.getElementById("links-preview-container");
  if (!container) return;

  if (!items || items.length === 0) {
    container.style.display = "none";
    return;
  }

  container.style.display = "flex";
  container.innerHTML = items.map(item => {
    const thumb = item.thumbnail_url || "https://via.placeholder.com/160x90/161b22/8b949e?text=No+Thumb";
    const title = item.title || item.url;
    const channel = item.channel || "Source Video";
    const duration = item.duration_str || (item.duration ? `${Math.round(item.duration)}s` : "");
    const instructionsTag = item.instructions
      ? `<span class="preview-instructions-tag" title="${escapeHtml(item.instructions)}">💡 ${escapeHtml(item.instructions)}</span>`
      : "";

    return `
      <div class="preview-link-card">
        <div class="preview-thumb-wrap">
          <img src="${escapeHtml(thumb)}" alt="Thumbnail" class="preview-thumb-img" onerror="this.src='https://via.placeholder.com/160x90/161b22/8b949e?text=Video'">
          ${duration ? `<span class="preview-duration-badge">${escapeHtml(duration)}</span>` : ""}
        </div>
        <div class="preview-info">
          <div class="preview-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
          <div class="preview-meta-row">
            <span>${escapeHtml(channel)}</span>
            ${instructionsTag}
          </div>
        </div>
      </div>
    `;
  }).join("");
}

// -----------------------------------------------------------------------------
// Clipboard & Toast Feedback
// -----------------------------------------------------------------------------

function copyJobField(jobId, field, btn) {
  const job = _jobsCache.find(j => j.id === jobId);
  if (!job) return;

  const textToCopy = job[field] || "";
  if (!textToCopy) {
    showToast("No content available to copy.");
    return;
  }

  const originalHtml = btn.innerHTML;
  copyToClipboard(textToCopy).then(() => {
    btn.innerHTML = "✓ Copied!";
    btn.classList.add("copied");
    showToast(`Copied ${field.replace('_', ' ')} to clipboard!`);
    setTimeout(() => {
      btn.innerHTML = originalHtml;
      btn.classList.remove("copied");
    }, 1600);
  }).catch(err => {
    showToast("Copy failed: " + err);
  });
}

function copyToClipboard(text) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text);
  } else {
    return new Promise((resolve, reject) => {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.style.position = "fixed";
      textarea.style.left = "-9999px";
      document.body.appendChild(textarea);
      textarea.focus();
      textarea.select();
      try {
        const successful = document.execCommand("copy");
        document.body.removeChild(textarea);
        if (successful) resolve();
        else reject(new Error("execCommand copy returned false"));
      } catch (err) {
        document.body.removeChild(textarea);
        reject(err);
      }
    });
  }
}

function showToast(msg, type = "info") {
  const container = document.getElementById("toast-container");
  if (!container) return;

  // Auto-detect semantic type if default
  let toastType = type;
  if (toastType === "info") {
    if (/fail|error|invalid|reject|denied/i.test(msg) && !/success/i.test(msg)) {
      toastType = "error";
    } else if (/success|saved|copied|downloaded|completed|scheduled/i.test(msg)) {
      toastType = "success";
    } else if (/warn|caution|required|missing/i.test(msg)) {
      toastType = "warning";
    }
  }

  const icons = {
    error: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>`,
    warning: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>`,
    success: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"></polyline></svg>`,
    info: `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="16" x2="12" y2="12"></line><line x1="12" y1="8" x2="12.01" y2="8"></line></svg>`
  };

  const toast = document.createElement("div");
  toast.className = `toast ${toastType}`;
  toast.innerHTML = `<span class="toast-icon">${icons[toastType] || icons.info}</span><span class="toast-text">${escapeHtml(msg)}</span>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.transition = "opacity 0.3s ease, transform 0.3s ease";
    toast.style.opacity = "0";
    toast.style.transform = "translateX(50px)";
    setTimeout(() => toast.remove(), 300);
  }, 2800);
}

// -----------------------------------------------------------------------------
// Real-Time Log Streaming (SSE with Safari / WebKit Backoff Reconnect)
// -----------------------------------------------------------------------------

let _sseReconnectTimer = null;
let _sseBackoffAttempt = 0;
const MAX_SSE_BACKOFF_MS = 10000;

function scheduleSseReconnect() {
  if (_sseReconnectTimer !== null) return;
  const delay = Math.min(1000 * Math.pow(1.5, _sseBackoffAttempt), MAX_SSE_BACKOFF_MS);
  _sseBackoffAttempt++;
  _sseReconnectTimer = setTimeout(() => {
    _sseReconnectTimer = null;
    initLogStream();
  }, delay);
}

function cancelSseReconnect() {
  if (_sseReconnectTimer !== null) {
    clearTimeout(_sseReconnectTimer);
    _sseReconnectTimer = null;
  }
}

function initLogStream() {
  const dot = document.getElementById("log-status-dot");
  const badge = document.getElementById("log-connection-badge");
  cancelSseReconnect();

  if (_eventSource) {
    _eventSource.onopen = null;
    _eventSource.onerror = null;
    _eventSource.onmessage = null;
    try {
      _eventSource.close();
    } catch (e) {}
    _eventSource = null;
  }

  if (typeof EventSource !== "function") {
    if (dot) dot.className = "log-dot";
    if (badge) badge.textContent = "Live logs unavailable";
    return;
  }

  let stream;
  try {
    stream = new EventSource("/api/logs/stream");
    _eventSource = stream;
  } catch (err) {
    console.debug("Failed to create EventSource:", err);
    scheduleSseReconnect();
    return;
  }

  stream.onopen = () => {
    if (stream !== _eventSource) return;
    cancelSseReconnect();
    _sseBackoffAttempt = 0;
    if (dot) dot.className = "log-dot live";
    if (badge) {
      badge.textContent = "● Live Stream Connected";
      badge.style.color = "var(--accent-green)";
    }
  };

  stream.onerror = () => {
    if (stream !== _eventSource) return;
    if (dot) dot.className = "log-dot";
    if (badge) {
      badge.textContent = "○ Reconnecting...";
      badge.style.color = "var(--accent-yellow)";
    }
    // Safari EventSource can enter CLOSED or error state during sleep or tab backgrounding.
    if (stream.readyState === EventSource.CLOSED || stream.readyState === EventSource.CONNECTING) {
      scheduleSseReconnect();
    }
  };

  stream.onmessage = (event) => {
    if (stream !== _eventSource) return;
    try {
      let rawMsg = event.data;
      try {
        const parsed = JSON.parse(event.data);
        if (parsed && parsed.message) rawMsg = parsed.message;
      } catch (e) {}

      appendLogMessage(rawMsg);
    } catch (err) {
      console.debug("Log parse error:", err);
    }
  };
}

function appendLogMessage(msg) {
  const terminal = document.getElementById("log-terminal");
  if (!terminal) return;

  const placeholder = terminal.querySelector(".log-placeholder");
  if (placeholder) placeholder.remove();

  let levelClass = "log-info";
  if (msg.includes("[ERROR]") || msg.includes("ERROR:")) {
    levelClass = "log-error";
  } else if (msg.includes("[WARNING]") || msg.includes("WARNING:")) {
    levelClass = "log-warning";
  }

  const lineEl = document.createElement("div");
  lineEl.className = `log-line ${levelClass}`;
  lineEl.textContent = msg;

  terminal.appendChild(lineEl);

  while (terminal.childNodes.length > 500) {
    terminal.removeChild(terminal.firstChild);
  }

  const autoscroll = document.getElementById("log-autoscroll");
  if (!autoscroll || autoscroll.checked) {
    terminal.scrollTop = terminal.scrollHeight;
  }
}

async function clearLogConsole() {
  const terminal = document.getElementById("log-terminal");
  if (terminal) {
    terminal.innerHTML = '<div class="log-placeholder">Log console cleared. Waiting for new logs...</div>';
  }
  try {
    await fetch("/api/logs/clear", { method: "POST" });
  } catch (err) {
    console.debug("Clear logs API error:", err);
  }
}

// -----------------------------------------------------------------------------
// Stage Inspector Modal
// -----------------------------------------------------------------------------

let stageLookup = null;
let stageTrigger = null;

async function inspectJobStages(jobId, trigger) {
  const modal = document.getElementById("stage-modal");
  const modalTitle = document.getElementById("stage-modal-title");
  const modalBody = document.getElementById("stage-modal-body");

  stageLookup?.abort();
  const lookup = new AbortController();
  stageLookup = lookup;
  stageTrigger = trigger;
  modalTitle.textContent = `Job #${jobId} Stage Progression`;
  modalBody.innerHTML = '<div class="stage-inspect-loading">Fetching execution stages...</div>';
  modal.style.display = "flex";
  document.getElementById("stage-modal-dismiss")?.focus();

  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { signal: lookup.signal });
    if (lookup.signal.aborted) return;
    if (!res.ok) {
      modalBody.textContent = `Failed to load job #${jobId}.`;
      return;
    }
    const data = await res.json();
    if (lookup.signal.aborted) return;
    const job = data.job;
    const stages = data.stages || [];

    let stagesTable = `
      <table class="stage-inspect-table">
        <thead>
          <tr>
            <th>Stage</th>
            <th>Status</th>
            <th>Duration</th>
            <th>Completed At</th>
          </tr>
        </thead>
        <tbody>
    `;

    if (stages.length === 0) {
      stagesTable += `<tr><td colspan="4" style="color: var(--text-muted); text-align: center;">No recorded execution stages yet. Current status: ${job.status}</td></tr>`;
    } else {
      stages.forEach(st => {
        const dur = st.duration_ms ? `${(st.duration_ms / 1000).toFixed(2)}s` : "-";
        const completed = st.completed_at ? parseSafariSafeDate(st.completed_at).toLocaleTimeString() : "-";
        stagesTable += `
          <tr>
            <td><strong>${escapeHtml(st.stage_name)}</strong></td>
            <td><span class="status-badge status-${st.status}">${st.status}</span></td>
            <td>${dur}</td>
            <td>${completed}</td>
          </tr>
        `;
      });
    }

    stagesTable += `</tbody></table>`;

    modalBody.innerHTML = `
      <div style="margin-bottom: 0.75rem;">
        <div style="font-size: 0.85rem; font-weight: 600; color: var(--accent-cyan);">${escapeHtml(job.source_url)}</div>
        <div style="font-size: 0.75rem; color: var(--text-muted);">Current State: <strong>${job.status}</strong></div>
      </div>
      ${stagesTable}
    `;
  } catch (err) {
    if (lookup.signal.aborted) return;
    modalBody.innerHTML = `<div style="color: var(--accent-red)">Error loading stages: ${escapeHtml(String(err))}</div>`;
  } finally {
    if (stageLookup === lookup) stageLookup = null;
  }
}

function closeStageModal() {
  stageLookup?.abort();
  const modal = document.getElementById("stage-modal");
  if (modal) modal.style.display = "none";
  if (stageTrigger?.isConnected) stageTrigger.focus();
  stageTrigger = null;
}

function handleStageModalKeydown(event) {
  if (event.key !== "Tab") return;
  const first = document.getElementById("stage-modal-dismiss");
  const last = document.getElementById("stage-modal-close");
  if (event.shiftKey ? event.target !== first : event.target !== last) return;
  event.preventDefault();
  (event.shiftKey ? last : first).focus();
}

// -----------------------------------------------------------------------------
// Job Submission & Actions
// -----------------------------------------------------------------------------

// Split the ingestion textarea into single link units.
// A line with " : " stays one unit (link + instructions); other lines split on commas/whitespace.
function splitLinkUnits(text) {
  const units = [];
  if (!text) return units;
  const lines = text.split("\n").map(l => l.trim()).filter(Boolean);
  const ytRegex = /(?:https?:\/\/)?(?:[a-zA-Z0-9-]+\.)?(?:youtube\.com\/(?:watch\?(?:[^&\s]+&)*v=|shorts\/|live\/|embed\/|v\/)|youtu\.be\/)([a-zA-Z0-9_-]{11})/g;

  lines.forEach(line => {
    const matches = [...line.matchAll(ytRegex)];
    if (matches.length === 0) return; // Skip non-URL lines (headers, instructions, hashtags)

    if (matches.length === 1 && line.includes(" : ")) {
      units.push(line);
    } else if (matches.length === 1 && line.includes("|")) {
      units.push(line);
    } else {
      const firstMatch = matches[0];
      const preLabel = line.substring(0, firstMatch.index).trim();
      matches.forEach(m => {
        const canonical = `https://www.youtube.com/watch?v=${m[1]}`;
        if (preLabel && !preLabel.startsWith("http")) {
          units.push(`${canonical} | focus: ${preLabel}`);
        } else {
          units.push(canonical);
        }
      });
    }
  });
  return units;
}

// De-duplication key: YouTube video id when present, otherwise the raw unit string.
function linkUnitKey(unit) {
  const urlPart = unit.split(" : ")[0].trim();
  const match = urlPart.match(/(?:v=|youtu\.be\/|shorts\/)([A-Za-z0-9_-]{11})/);
  return match ? `yt:${match[1]}` : `raw:${unit}`;
}

function renderLinkResult(container, unit, accepted, text) {
  const row = document.createElement("div");
  const linkSpan = document.createElement("span");
  linkSpan.textContent = unit;
  const statusSpan = document.createElement("span");
  statusSpan.style.color = accepted ? "#3fb950" : "#f85149";
  statusSpan.textContent = `  ${accepted ? "accepted" : "refused"}: ${text}`;
  row.appendChild(linkSpan);
  row.appendChild(statusSpan);
  container.appendChild(row);
}

async function submitJobs() {
  let workflow;
  try {
    workflow = shortsSubmitSettings();
  } catch (error) {
    showToast(error.message, "error");
    return;
  }
  const units = [];
  const seenKeys = new Set();
  const links = workflow.fromApprovedSource ? "" : document.getElementById("links-input").value;
  splitLinkUnits(links).forEach(unit => {
    const key = linkUnitKey(unit);
    if (!seenKeys.has(key)) {
      seenKeys.add(key);
      units.push(unit);
    }
  });
  if (units.length === 0 && !workflow.fromApprovedSource) {
    showToast("Paste an authorized YouTube link or choose an approved source.", "error");
    return;
  }

  const bgVal = document.getElementById("background-select")
    ? document.getElementById("background-select").value
    : (document.getElementById("bg-select") ? document.getElementById("bg-select").value : "minecraft");

  const stylePreset = document.getElementById("style-preset-select")
    ? document.getElementById("style-preset-select").value
    : "neon";

  const privacyStatus = document.getElementById("privacy-status-select")
    ? document.getElementById("privacy-status-select").value
    : "public";

  const layoutMode = document.getElementById("layout-mode-select")
    ? document.getElementById("layout-mode-select").value
    : "split_50_50";

  const subtitlePos = document.getElementById("subtitle-position-select")
    ? document.getElementById("subtitle-position-select").value
    : "bottom_safe";

  const textTransform = document.getElementById("text-transform-select")
    ? document.getElementById("text-transform-select").value
    : "uppercase";

  const colorGrading = document.getElementById("color-grading-select")
    ? document.getElementById("color-grading-select").value
    : "none";

  const progressBarPos = document.getElementById("progressbar-pos-select")
    ? document.getElementById("progressbar-pos-select").value
    : "none";

  const watermarkText = document.getElementById("watermark-input")
    ? document.getElementById("watermark-input").value.trim()
    : "@AutoShorts";

  const categoryId = document.getElementById("category-id-select")
    ? document.getElementById("category-id-select").value
    : "22";

  const cropFocus = document.getElementById("crop-focus-select")
    ? document.getElementById("crop-focus-select").value
    : "center";

  const skipSponsors = document.getElementById("skip-sponsors-toggle")
    ? document.getElementById("skip-sponsors-toggle").checked
    : true;

  const autoTrimSilence = document.getElementById("auto-trim-silence-toggle")
    ? document.getElementById("auto-trim-silence-toggle").checked
    : true;

  const payload = {
    links: "", // set per unit below
    provider: document.getElementById("provider-select").value,
    background: bgVal,
    dopamine: document.getElementById("dopamine-select").value,
    upload_mode: document.getElementById("upload-mode-select").value,
    auto_upload: document.getElementById("auto-upload-toggle").checked,
    style_preset: stylePreset,
    privacy_status: privacyStatus,
    layout_mode: layoutMode,
    subtitle_position: subtitlePos,
    text_transform: textTransform,
    color_grading: colorGrading,
    progress_bar_position: progressBarPos,
    watermark_text: watermarkText,
    category_id: categoryId,
    crop_focus: cropFocus,
    skip_sponsors: skipSponsors,
    auto_trim_silence: autoTrimSilence,
    ...workflow.payload,
  };
  const renderMethodEl = document.getElementById("render-method-select");
  const renderStrategyEl = document.getElementById("render-strategy-select");
  const renderMethodsEl = document.getElementById("render-methods-input");
  if (renderMethodEl && renderMethodEl.value) payload.render_method = renderMethodEl.value;
  if (renderStrategyEl && renderStrategyEl.value && renderStrategyEl.value !== "single") {
    payload.render_strategy = renderStrategyEl.value;
  }
  if (renderMethodsEl && renderMethodsEl.value.trim()) {
    payload.render_methods = renderMethodsEl.value.trim();
  }

  const btn = document.getElementById("submit-btn");
  const resultsBox = document.getElementById("links-results");
  btn.disabled = true;
  btn.textContent = "Submitting...";
  if (resultsBox) {
    resultsBox.innerHTML = "";
    resultsBox.style.display = "block";
  }

  try {
    // Send all parsed link units together in one single batch request
    const batchBody = JSON.stringify(Object.assign({}, payload, { links: units.join("\n") }));
    let res = await fetch("/api/jobs/submit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: batchBody,
    });
    if (res.status === 404) {
      res = await fetch("/api/jobs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: batchBody,
      });
    }

    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }

    const okFlag = data.ok !== undefined ? data.ok : (data.success !== undefined ? data.success : res.ok);
    const jobsList = Array.isArray(data.jobs) ? data.jobs : [];
    const count = Number(data.count) || jobsList.length;

    if (res.ok && (okFlag || count > 0)) {
      const acceptedCount = count || units.length || 1;
      if (resultsBox) {
        if (jobsList.length > 0) {
          jobsList.forEach(j => {
            renderLinkResult(resultsBox, workflow.fromApprovedSource ? workflow.sourceLabel : j.source_url || j.id, true, `Job #${(j.id || "").slice(0, 8)} enqueued`);
          });
        } else {
          units.forEach(u => {
            renderLinkResult(resultsBox, u, true, "Enqueued to pipeline");
          });
        }
      }
      document.getElementById("links-input").value = "";
      removeShortsSource();
      const previewContainer = document.getElementById("links-preview-container");
      if (previewContainer) previewContainer.style.display = "none";
      refreshJobs();
      selectShortsStep("review", true);
      showToast(`${acceptedCount} ${acceptedCount === 1 ? "source" : "sources"} queued for clipping.`, "success");
    } else {
      const errMsg = (data && (data.detail || data.error)) || "Batch submission failed";
      const displayMsg = typeof errMsg === "object" ? JSON.stringify(errMsg) : String(errMsg);
      if (resultsBox) {
        renderLinkResult(resultsBox, "Batch Submission", false, displayMsg);
      }
      showToast("Submission issue: " + displayMsg);
    }
  } catch (err) {
    console.error("Batch submit error:", err);
    if (resultsBox) {
      renderLinkResult(resultsBox, "Network Error", false, String(err));
    }
    showToast("Network error: " + err);
  } finally {
    btn.disabled = false;
    btn.textContent = "Generate Shorts";
  }
}

const submitJobsForm = submitJobs;

async function generateStoryDraft() {
  const moodVal = document.getElementById("story-mood-select").value;
  const topicVal = document.getElementById("story-topic-input").value.trim();
  const provider = document.getElementById("story-provider-select").value;
  const statusEl = document.getElementById("story-status");
  const btn = document.getElementById("story-generate-btn");

  const payload = {
    mood: moodVal === "random" ? null : moodVal,
    topic: topicVal || null,
    provider: provider,
  };

  if (btn) btn.disabled = true;
  if (statusEl) statusEl.textContent = "Generating story draft...";

  try {
    const res = await fetch("/api/stories", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }

    if (res.ok && data.job_id) {
      if (statusEl) statusEl.textContent = `draft job ${data.job_id}: ${data.title || "(untitled)"}`;
      refreshJobs();
      showToast("Story draft created!", "success");
    } else {
      const detail = typeof data.detail === "string" ? data.detail : (data.detail ? JSON.stringify(data.detail) : "Story draft failed");
      if (statusEl) statusEl.textContent = detail;
      refreshJobs();
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = "Network error: " + err;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshLongformQuota() {
  const el = document.getElementById("longform-quota");
  if (!el) return;
  try {
    const res = await fetch("/api/longform/quota");
    if (!res.ok) return;
    const q = await res.json();
    el.textContent = `${q.remaining_today} of ${q.cap} long-form uploads left today`;
  } catch (e) {
    // Quota text is informational only.
  }
}

function onLongformGenreChange() {
  const genre = document.getElementById("longform-genre-select")?.value;
  const customInput = document.getElementById("longform-custom-topic");
  if (!customInput) return;
  const suggestions = {
    parody: "Tech Startup Pitch Gone Wrong",
    history: "Rome vs Mongols",
    science: "How Black Holes Bend Time",
    comparison: "Spartans vs Samurai: Battle Analysis",
    finance: "The $100/Day Compounding Rule",
    self_improvement: "The 2-Minute Rule to Stop Procrastination",
  };
  if (suggestions[genre] && !customInput.value) {
    customInput.placeholder = `e.g. '${suggestions[genre]}'`;
  }
}

function onLongformPresetSelect() {
  const sel = document.getElementById("longform-topic-select");
  const customInput = document.getElementById("longform-custom-topic");
  if (sel && customInput && sel.value) {
    customInput.value = sel.options[sel.selectedIndex]?.text || sel.value;
  }
}

async function generateLongform() {
  const sourceUrl = document.getElementById("longform-source-url")?.value?.trim() || "";
  const customTopic = document.getElementById("longform-custom-topic")?.value?.trim();
  const presetTopic = document.getElementById("longform-topic-select")?.value;
  const topic = sourceUrl || customTopic || presetTopic || "science";
  const genre = document.getElementById("longform-genre-select")?.value || "auto";
  const minutesVal = parseFloat(document.getElementById("longform-minutes-input").value);
  const provider = document.getElementById("longform-provider-select").value;
  const statusEl = document.getElementById("longform-status");
  const btn = document.getElementById("longform-generate-btn");

  const publishToggle = document.getElementById("longform-publish-toggle");
  const payload = {
    topic: topic,
    source_url: sourceUrl || null,
    genre: genre,
    minutes: Number.isFinite(minutesVal) ? minutesVal : 3.0,
    provider: provider,
    visual_style: "kinetic_dark",
    publish: publishToggle ? publishToggle.checked : false,
  };

  if (btn) btn.disabled = true;
  if (statusEl) statusEl.textContent = "Rendering long-form video... this can take several minutes.";

  try {
    const res = await fetch("/api/longform", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }

    if (res.ok && data.success) {
      const duration = Number(data.duration || 0).toFixed(1);
      const link = data.youtube_url ? ` | uploaded: ${data.youtube_url}` : "";
      if (statusEl) statusEl.textContent = `video ready: ${data.title || "(untitled)"} (${duration}s)${link}`;
      showToast("Long-form video ready!", "success");
      refreshLongformQuota();
    } else {
      const detail = typeof data.detail === "string" ? data.detail : (data.detail ? JSON.stringify(data.detail) : "Long-form render failed");
      if (statusEl) statusEl.textContent = detail;
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = "Network error: " + err;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function importSpark() {
  const text = document.getElementById("spark-input").value.trim();
  const feedback = document.getElementById("spark-feedback");
  if (!text) {
    feedback.textContent = "Paste Spark markdown or prompt response first.";
    return;
  }

  try {
    const res = await fetch("/api/spark/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });

    if (!res.ok) {
      feedback.textContent = "Spark parse failed.";
      return;
    }

    const data = await res.json();
    const hints = data.hints || [];
    feedback.textContent = `Successfully parsed ${hints.length} clip hint(s)! Added to links box.`;

    const current = document.getElementById("links-input").value;
    const added = hints.map(h => `${h.url} : ${h.topic || h.hook_text || "Spark clip"}`).join("\n");
    document.getElementById("links-input").value = current ? `${current}\n${added}` : added;
    document.getElementById("spark-input").value = "";
    showToast(`Added ${hints.length} Spark clip(s)`);
  } catch (err) {
    feedback.textContent = "Spark error: " + err;
  }
}

async function uploadNow(jobId) {
  if (!confirm(`Trigger immediate upload for job #${jobId}?`)) return;

  try {
    const res = await fetch(`/api/jobs/${jobId}/upload-now`, { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      alert("Upload failed: " + (err.detail || "Server error"));
      return;
    }
    refreshJobs();
    refreshQuota();
    showToast(`Dispatched upload for #${jobId}!`);
  } catch (err) {
    alert("Network error: " + err);
  }
}

async function retryJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/retry`, { method: "POST" });
    if (res.ok) {
      refreshJobs();
      showToast(`Retrying job #${jobId}...`);
    }
  } catch (err) {
    alert("Failed to retry job: " + err);
  }
}

async function cleanJobFiles(jobId) {
  if (!confirm(`Safely purge intermediate work files for job #${jobId}?`)) return;
  try {
    const res = await fetch(`/api/jobs/${jobId}`, { method: "DELETE" });
    if (!res.ok) {
      const err = await res.json();
      alert("Cleanup failed: " + (err.detail || "Server error"));
      return;
    }
    const data = await res.json();
    refreshJobs();
    showToast(`Cleaned ${data.count || 0} file(s) for #${jobId}!`);
  } catch (err) {
    alert("Network error: " + err);
  }
}

