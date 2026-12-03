// =============================================================================
// VIEW 4: YouTube Shorts Analytics & Performance Attribution
// =============================================================================

let _analyticsOverviewCache = null;

const _emptyAnalyticsOverview = {
  api_configured: false,
  total_views: 0,
  avg_retention_pct: 0,
  viewed_vs_swiped_pct: 0,
  estimated_revenue_usd: 0,
  rpm_usd: 0,
  top_short: null,
  winning_recipe: null,
  breakdowns: { presets: [], layouts: [], backgrounds: [] },
  videos: []
};

function initAnalytics() {
  refreshAnalytics();
}

async function refreshAnalytics() {
  let data = {
    api_configured: false,
    overview: null,
    winning_recipe: null,
    breakdowns: null,
    videos: []
  };

  try {
    const res = await fetch("/api/analytics/overview");
    if (res.ok) {
      const liveData = await res.json();
      data.api_configured = liveData.api_configured !== false;
      if (liveData.overview) data.overview = liveData.overview;
      if (liveData.winning_recipe) data.winning_recipe = liveData.winning_recipe;
    }
  } catch (err) {
    console.debug("Analytics overview fetch error:", err);
  }

  // Fetch breakdowns and videos if API configured
  if (data.api_configured) {
    try {
      const [bdRes, vidRes] = await Promise.all([
        fetch("/api/analytics/breakdown"),
        fetch("/api/analytics/videos")
      ]);
      if (bdRes.ok) {
        const bdData = await bdRes.json();
        if (bdData.breakdowns) data.breakdowns = bdData.breakdowns;
      }
      if (vidRes.ok) {
        const vidData = await vidRes.json();
        if (Array.isArray(vidData.videos)) data.videos = vidData.videos;
      }
    } catch (err) {
      console.debug("Secondary analytics fetch error:", err);
    }
  }

  _analyticsOverviewCache = data;
  renderAnalyticsOverview(data);
}

async function syncLiveAnalytics() {
  const syncBtn = document.getElementById("analytics-sync-btn");
  const lastSynced = document.getElementById("analytics-last-synced");
  if (syncBtn) {
    syncBtn.textContent = "🔄 Syncing YouTube Analytics...";
    syncBtn.disabled = true;
  }

  try {
    await fetch("/api/analytics/sync", { method: "POST" });
  } catch (err) {
    console.debug("Analytics sync API fallback:", err);
  }

  await refreshAnalytics();

  if (syncBtn) {
    syncBtn.textContent = "🔄 Sync Live YouTube Analytics";
    syncBtn.disabled = false;
  }
  if (lastSynced) lastSynced.textContent = `Last synced: ${new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })}`;

  showToast("✓ Live YouTube Data API v3 & Analytics v2 synced!", "success");
}

function renderAnalyticsOverview(data) {
  const bannerContainer = document.getElementById("analytics-api-banner-container");
  const isConfigured = data && data.api_configured !== false;
  const overview = data && data.overview;
  const hasTelemetry = isConfigured && overview && (overview.total_views > 0 || (data.videos && data.videos.length > 0));

  // 1. API Key Required Banner
  if (bannerContainer) {
    if (!isConfigured) {
      bannerContainer.innerHTML = `
        <div class="analytics-api-banner">
          <div class="analytics-api-banner-left">
            <div class="banner-icon">
              <svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22.54 6.42a2.78 2.78 0 0 0-1.94-2C18.88 4 12 4 12 4s-6.88 0-8.6.46a2.78 2.78 0 0 0-1.94 2A29 29 0 0 0 1 11.75a29 29 0 0 0 .46 5.33A2.78 2.78 0 0 0 3.4 19c1.72.46 8.6.46 8.6.46s6.88 0 8.6-.46a2.78 2.78 0 0 0 1.94-2 29 29 0 0 0 .46-5.25 29 29 0 0 0-.46-5.33z"></path><polygon points="9.75 15.02 15.5 11.75 9.75 8.48 9.75 15.02" fill="currentColor"></polygon></svg>
            </div>
            <div class="analytics-api-banner-text">
              <strong>YouTube Data API v3 Key Required</strong>
              <p>Live YouTube view metrics, real-time retention telemetry, and algorithmic A/B style attribution require an active YouTube Data API v3 key or authorized channel session.</p>
            </div>
          </div>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openSettingsModal('tab-yt-api')">
            <svg class="ui-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
            <span>Configure YouTube API Key</span>
          </button>
        </div>
      `;
    } else {
      bannerContainer.innerHTML = "";
    }
  }

  // 2. 5 KPI Summary Cards
  const kpiViews = document.getElementById("kpi-total-views");
  const kpiRet = document.getElementById("kpi-avg-retention");
  const kpiViewed = document.getElementById("kpi-viewed-rate");
  const kpiRev = document.getElementById("kpi-est-revenue");
  const kpiTop = document.getElementById("kpi-top-short");
  const kpiTopMeta = document.getElementById("kpi-top-short-meta");
  const kpiRetBadge = document.getElementById("kpi-retention-badge");
  const kpiViewedBadge = document.getElementById("kpi-viewed-badge");
  const kpiRpmBadge = document.getElementById("kpi-rpm-badge");

  if (!hasTelemetry) {
    if (kpiViews) kpiViews.textContent = "0";
    if (kpiRet) kpiRet.textContent = "--";
    if (kpiRetBadge) kpiRetBadge.textContent = "Awaiting Data";
    if (kpiViewed) kpiViewed.innerHTML = '-- <span class="kpi-sub">/ --</span>';
    if (kpiViewedBadge) kpiViewedBadge.textContent = "--";
    if (kpiRev) kpiRev.textContent = "$0.00";
    if (kpiRpmBadge) kpiRpmBadge.textContent = "-- RPM";
    if (kpiTop) kpiTop.textContent = "Awaiting Telemetry";
    if (kpiTopMeta) kpiTopMeta.textContent = "0 views • 0% retention";
  } else {
    if (kpiViews) kpiViews.textContent = Number(overview.total_views || 0).toLocaleString();
    if (kpiRet) kpiRet.textContent = `${Number(overview.avg_retention_pct || 0).toFixed(1)}%`;
    if (kpiRetBadge) kpiRetBadge.textContent = (overview.avg_retention_pct >= 75) ? "Optimal" : ((overview.avg_retention_pct > 0) ? "Growing" : "0%");
    if (kpiViewed) {
      const rate = Number(overview.avg_viewed_vs_swiped_pct ?? overview.viewed_vs_swiped_pct ?? overview.viewed_rate_pct ?? 0);
      kpiViewed.innerHTML = rate > 0 ? `${rate.toFixed(1)}% <span class="kpi-sub">/ ${(100 - rate).toFixed(1)}% swiped</span>` : `0.0% <span class="kpi-sub">/ 0.0% swiped</span>`;
    }
    if (kpiViewedBadge) kpiViewedBadge.textContent = `${Number(overview.avg_viewed_vs_swiped_pct ?? overview.viewed_vs_swiped_pct ?? 0).toFixed(0)}%`;
    if (kpiRev) {
      const rev = Number(overview.total_estimated_revenue_usd ?? overview.estimated_revenue_usd ?? 0);
      const rpm = Number(overview.channel_rpm_usd ?? overview.rpm_usd ?? 0);
      kpiRev.textContent = `$${rev.toFixed(2)}`;
      if (kpiRpmBadge) kpiRpmBadge.textContent = `$${rpm.toFixed(2)} RPM`;
    }
    if (kpiTop && (overview.top_video || overview.top_short)) {
      kpiTop.textContent = (overview.top_video || overview.top_short).title || "Top Short";
      if (kpiTopMeta) {
        kpiTopMeta.textContent = `${Number((overview.top_video || overview.top_short).views || 0).toLocaleString()} views • ${Number((overview.top_video || overview.top_short).avg_view_percentage ?? (overview.top_video || overview.top_short).retention_pct ?? 0).toFixed(1)}% retention`;
      }
    }
  }

  // 3. Winning Style Recipe Banner
  const recipe = data && data.winning_recipe;
  const recLayout = document.getElementById("recipe-layout");
  const recCaption = document.getElementById("recipe-caption");
  const recBg = document.getElementById("recipe-bg");
  const recStats = document.getElementById("recipe-stats");
  const recRationale = document.getElementById("recipe-rationale");

  const layoutNames = {
    split_50_50: "⚡ 50/50 Split",
    split_70_30: "🎙️ 70/30 Podcast",
    full_blur_bg: "🌫️ Blurred 16:9",
    full_center_crop: "🎬 Full 9:16",
    pip_gameplay: "📱 PiP Reaction"
  };
  const presetNames = {
    hormozi: "🎨 Hormozi Bold",
    neon: "🎨 Neon Pop",
    mrbeast: "🎨 MrBeast Pop",
    pill: "🎨 Pill Box",
    minimal: "🎨 Minimalist",
    cyberpunk: "🎨 Cyberpunk",
    cinematic: "🎨 Cinematic"
  };
  const bgNames = {
    subway: "🎮 Subway Surfers",
    minecraft: "🎮 Minecraft Parkour",
    gta: "🎮 GTA Car Stunts",
    none: "Clean (None)"
  };

  if (!recipe || !recipe.layout_mode || !hasTelemetry || Number(recipe.sample_size || 0) === 0) {
    if (recLayout) recLayout.textContent = "--";
    if (recCaption) recCaption.textContent = "--";
    if (recBg) recBg.textContent = "--";
    if (recStats) recStats.textContent = "-- / 100";
    if (recRationale) {
      recRationale.innerHTML = "Awaiting Real Uploaded Shorts Telemetry. Publish Shorts with YouTube Data API or Studio to generate empirical A/B retention attribution.";
    }
  } else {
    if (recLayout) recLayout.textContent = layoutNames[recipe.layout_mode] || recipe.layout_mode;
    if (recCaption) recCaption.textContent = presetNames[recipe.style_preset || recipe.caption_preset] || recipe.style_preset || recipe.caption_preset;
    if (recBg) recBg.textContent = bgNames[recipe.background_category] || recipe.background_category;
    if (recStats) recStats.textContent = recipe.uplift_summary || `SVS ${recipe.svs_score || 0} / 100`;
    if (recRationale) {
      recRationale.innerHTML = `💡 <strong>Algorithmic Attribution:</strong> ${escapeHtml(recipe.rationale || '')}`;
    }
  }

  // 4. A/B Style Breakdowns
  const breakdowns = data && data.breakdowns;
  const capBars = document.getElementById("breakdown-caption-bars");
  const layoutBars = document.getElementById("breakdown-layout-bars");
  const bgBars = document.getElementById("breakdown-bg-bars");

  if (!hasTelemetry || !breakdowns || !breakdowns.presets || breakdowns.presets.length === 0) {
    if (capBars) capBars.innerHTML = `<div class="empty-telemetry">Awaiting Real Uploaded Shorts Telemetry</div>`;
    if (layoutBars) layoutBars.innerHTML = `<div class="empty-telemetry">Awaiting Real Uploaded Shorts Telemetry</div>`;
    if (bgBars) bgBars.innerHTML = `<div class="empty-telemetry">Awaiting Real Uploaded Shorts Telemetry</div>`;
  } else {
    if (capBars && breakdowns.presets) {
      capBars.innerHTML = breakdowns.presets.map(p => `
        <div class="breakdown-bar-item">
          <div class="bar-label-row">
            <span>${escapeHtml(p.name || p.id)}</span>
            <span class="bar-val">${p.retention}% ret (SVS ${p.score})</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill ${p.score >= 90 ? 'bar-green' : (p.score >= 80 ? 'bar-yellow' : '')}" style="width: ${p.retention}%;"></div>
          </div>
        </div>
      `).join("");
    }
    if (layoutBars && breakdowns.layouts) {
      layoutBars.innerHTML = breakdowns.layouts.map(l => `
        <div class="breakdown-bar-item">
          <div class="bar-label-row">
            <span>${escapeHtml(l.name || l.id)}</span>
            <span class="bar-val">${l.retention}% ret (SVS ${l.score})</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill ${l.score >= 90 ? 'bar-green' : (l.score >= 80 ? 'bar-yellow' : '')}" style="width: ${l.retention}%;"></div>
          </div>
        </div>
      `).join("");
    }
    if (bgBars && breakdowns.backgrounds) {
      bgBars.innerHTML = breakdowns.backgrounds.map(b => `
        <div class="breakdown-bar-item">
          <div class="bar-label-row">
            <span>${escapeHtml(b.name || b.id)}</span>
            <span class="bar-val">${b.retention}% ret (SVS ${b.score})</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill ${b.score >= 90 ? 'bar-green' : (b.score >= 80 ? 'bar-yellow' : '')}" style="width: ${b.retention}%;"></div>
          </div>
        </div>
      `).join("");
    }
  }

  // 5. Video Telemetry Table
  renderAnalyticsTable(hasTelemetry && Array.isArray(data.videos) ? data.videos : []);
}

function renderAnalyticsTable(videos) {
  const tbody = document.getElementById("analytics-table-body");
  if (!tbody) return;

  if (!videos || videos.length === 0) {
    tbody.innerHTML = `<tr><td colspan="11" style="text-align: center; padding: 2rem; color: var(--text-muted); font-style: italic;">Awaiting Real Uploaded Shorts Telemetry. No published video analytics recorded yet.</td></tr>`;
    return;
  }

  tbody.innerHTML = videos.map(v => {
    const ytUrl = v.youtube_url || (v.youtube_id ? `https://www.youtube.com/shorts/${v.youtube_id}` : (v.video_id ? `https://www.youtube.com/shorts/${v.video_id}` : "#"));
    const revStr = `$${Number(v.estimated_revenue_usd ?? v.estimated_revenue ?? 0).toFixed(2)}`;
    const svs = Number(v.svs_score ?? 0).toFixed(1);
    const outlierMult = Number(v.outlier_multiplier || 0);
    const outlierBadgeHtml = outlierMult >= 1.5
      ? `<span class="badge outlier-badge" title="Outlier performance vs channel median">🔥 ${outlierMult.toFixed(1)}x Outlier</span>`
      : "";

    return `
      <tr data-title="${escapeHtml((v.title || '').toLowerCase())}">
        <td>
          <strong>${escapeHtml(v.title || 'Untitled Short')}</strong>
          ${outlierBadgeHtml}
        </td>
        <td>
          <a href="${escapeHtml(ytUrl)}" target="_blank" rel="noopener noreferrer" class="video-direct-link">
            🔗 Watch Short ↗
          </a>
        </td>
        <td><code>${escapeHtml(v.layout_mode || 'split_50_50')}</code></td>
        <td><span class="badge" style="font-size: 0.72rem;">${escapeHtml(v.style_preset || v.caption_preset || '--')}</span></td>
        <td class="table-metric-mono">${Number(v.views || 0).toLocaleString()}</td>
        <td class="table-metric-mono">${Number(v.likes || 0).toLocaleString()}</td>
        <td class="table-metric-mono" style="color: var(--accent-green); font-weight: 700;">${Number(v.avg_view_percentage ?? v.retention_pct ?? 0).toFixed(1)}%</td>
        <td class="table-metric-mono">${Number(v.viewed_vs_swiped_pct ?? v.viewed_rate_pct ?? 0).toFixed(1)}%</td>
        <td class="table-metric-mono" style="color: #ffd33d;">${revStr}</td>
        <td><strong style="color: var(--accent-cyan); font-family: var(--font-mono);">${svs}</strong></td>
        <td>
          <button type="button" class="btn btn-secondary btn-xs" onclick="cloneStyle('${escapeHtml(v.job_id || '')}', '${escapeHtml(v.layout_mode || 'split_50_50')}', '${escapeHtml(v.caption_preset || 'neon')}', '${escapeHtml(v.background_category || 'minecraft')}')">
            🎯 Clone Style
          </button>
        </td>
      </tr>
    `;
  }).join("");
}

async function autoTuneStudioFromWinners() {
  const btn = document.getElementById("btn-analytics-autotune");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Auto-Tuning...";
  }

  try {
    const res = await fetch("/api/analytics/auto-tune", { method: "POST" });
    if (res.ok) {
      const data = await res.json();
      const recipe = data.recipe || data.winning_recipe || data.applied_settings || (data.layout_mode ? data : null);
      if (data.success === false || !recipe || !recipe.layout_mode) {
        showToast(data.message || "No uploaded Shorts telemetry exists yet to auto-tune Studio.", "warning");
        return;
      }

      const layout = recipe.layout_mode || "split_50_50";
      const caption = recipe.caption_preset || recipe.style_preset || "hormozi";
      const bg = recipe.background_category || recipe.background || "subway";

      if (typeof selectLayoutMode === "function") selectLayoutMode(layout);
      if (typeof selectCaptionPreset === "function") selectCaptionPreset(caption);

      const bgSelect = document.getElementById("background-select");
      if (bgSelect) {
        bgSelect.value = bg;
        bgSelect.dispatchEvent(new Event("change"));
      }
      updatePhoneCanvasPreview();
      showToast(data.message || `⚡ Auto-Tuned Studio from Winners (${layout} + ${caption} + ${bg})!`, "success");
    } else {
      showToast("No uploaded Shorts telemetry exists yet to auto-tune Studio.", "warning");
    }
  } catch (err) {
    console.debug("Auto-tune endpoint fallback:", err);
    const fallbackRecipe = _analyticsOverviewCache && _analyticsOverviewCache.winning_recipe;
    if (fallbackRecipe && fallbackRecipe.layout_mode) {
      applyWinningRecipe();
    } else {
      showToast("No uploaded Shorts telemetry exists yet to auto-tune Studio.", "warning");
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "⚡ Auto-Tune Studio from Winners";
    }
  }
}

function exportAnalyticsData(format = "csv") {
  const cleanFmt = format === "json" ? "json" : "csv";
  const url = `/api/analytics/export?format=${encodeURIComponent(cleanFmt)}`;
  const link = document.createElement("a");
  link.href = url;
  link.download = `autoshorts_analytics.${cleanFmt}`;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  showToast(`📥 Exporting Shorts analytics telemetry (${cleanFmt.toUpperCase()})...`, "info");
}

function filterAnalyticsTable() {
  const query = (document.getElementById("analytics-search-input") ? document.getElementById("analytics-search-input").value : "").toLowerCase().trim();
  const rows = document.querySelectorAll("#analytics-table-body tr");
  rows.forEach(r => {
    const title = r.getAttribute("data-title") || "";
    r.style.display = title.includes(query) ? "" : "none";
  });
}

function applyWinningRecipe() {
  const recipe = (_analyticsOverviewCache && _analyticsOverviewCache.winning_recipe);
  if (!recipe || !recipe.layout_mode) {
    showToast("Awaiting Real Uploaded Shorts Telemetry before applying winning recipe.", "warning");
    return;
  }

  const layout = recipe.layout_mode || "split_50_50";
  const caption = recipe.caption_preset || "hormozi";
  const bg = recipe.background_category || "subway";

  if (typeof selectLayoutMode === "function") selectLayoutMode(layout);
  if (typeof selectCaptionPreset === "function") selectCaptionPreset(caption);

  const bgSelect = document.getElementById("background-select");
  if (bgSelect) {
    bgSelect.value = bg;
    bgSelect.dispatchEvent(new Event("change"));
  }

  showToast(`👑 Winning Recipe Applied! (${layout} + ${caption} + ${bg})`, "success");
  switchMainView("view-studio");

  const canvas = document.querySelector(".studio-canvas-pane");
  if (canvas) canvas.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function cloneStyle(jobId, layout, caption, bg) {
  try {
    await fetch(`/api/analytics/clone-style/${encodeURIComponent(jobId)}`, { method: "POST" });
  } catch (err) {
    console.debug("Clone style API fallback:", err);
  }

  if (layout && typeof selectLayoutMode === "function") selectLayoutMode(layout);
  if (caption && typeof selectCaptionPreset === "function") selectCaptionPreset(caption);
  if (bg) {
    const bgSelect = document.getElementById("background-select");
    if (bgSelect) {
      bgSelect.value = bg;
      bgSelect.dispatchEvent(new Event("change"));
    }
  }

  showToast(`🎯 Cloned style (${layout} + ${caption}) to Studio!`, "success");
  switchMainView("view-studio");
}

document.addEventListener("DOMContentLoaded", refreshLongformQuota);


// =========================================================================
// MEME & TYPES OF... STUDIO FRONTEND CONTROLLER
// =========================================================================

let _memeCategoriesData = null;

async function initMemeStudio() {
  try {
    const res = await fetch("/api/meme/categories");
    if (res.ok) {
      _memeCategoriesData = await res.json();
      populateMemePresets();
    }
  } catch (err) {
    console.debug("Failed to load meme categories:", err);
  }
  refreshMemeQuota();
}

async function refreshMemeQuota() {
  try {
    const res = await fetch("/api/meme/quota");
    if (res.ok) {
      const data = await res.json();
      const infoEl = document.getElementById("meme-quota-info");
      const badgeEl = document.getElementById("meme-quota-badge");
      if (infoEl) {
        infoEl.textContent = `${data.used_today} / ${data.cap} uploads used today (${data.remaining_today} left)`;
      }
      if (badgeEl) {
        badgeEl.textContent = `${data.remaining_today} uploads left`;
      }
    }
  } catch (err) {
    console.debug("Failed to refresh meme quota:", err);
  }
}

function onMemeModeChange() {
  const mode = document.getElementById("meme-mode-select")?.value || "country_meme";
  const catSelect = document.getElementById("meme-category-select");
  if (catSelect) {
    if (mode === "country_meme") {
      catSelect.value = "countries";
    } else if (catSelect.value === "countries") {
      catSelect.value = "relatable";
    }
  }
  populateMemePresets();
}

function onMemeCategoryChange() {
  populateMemePresets();
}

function populateMemePresets() {
  const presetSelect = document.getElementById("meme-preset-select");
  if (!presetSelect || !_memeCategoriesData) return;

  const mode = document.getElementById("meme-mode-select")?.value || "country_meme";
  const category = document.getElementById("meme-category-select")?.value || "countries";

  presetSelect.innerHTML = '<option value="">-- Choose Curated Topic --</option>';

  const topics = mode === "country_meme" 
    ? (_memeCategoriesData.country_topics || [])
    : (_memeCategoriesData.types_of_topics || []);

  topics.forEach(t => {
    const opt = document.createElement("option");
    opt.value = t;
    opt.textContent = t;
    presetSelect.appendChild(opt);
  });
}

function onMemePresetChange() {
  const preset = document.getElementById("meme-preset-select")?.value;
  const customInput = document.getElementById("meme-custom-topic");
  if (preset && customInput) {
    customInput.value = preset;
  }
}

async function fetchMemeTopicIdea() {
  const mode = document.getElementById("meme-mode-select")?.value || "country_meme";
  const category = document.getElementById("meme-category-select")?.value || "countries";
  const customInput = document.getElementById("meme-custom-topic");
  const btn = document.getElementById("meme-surprise-btn");

  if (btn) btn.disabled = true;
  try {
    const res = await fetch(`/api/meme/idea?category=${encodeURIComponent(category)}&mode=${encodeURIComponent(mode)}`);
    if (res.ok) {
      const data = await res.json();
      if (customInput && data.topic) {
        customInput.value = data.topic;
        customInput.focus();
      }
    }
  } catch (err) {
    console.debug("Failed to fetch meme topic idea:", err);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function generateMemeVideo() {
  const mode = document.getElementById("meme-mode-select")?.value || "country_meme";
  const category = document.getElementById("meme-category-select")?.value || "countries";
  const customTopic = document.getElementById("meme-custom-topic")?.value?.trim();
  const presetTopic = document.getElementById("meme-preset-select")?.value;
  const topic = customTopic || presetTopic || "";

  const segments = parseInt(document.getElementById("meme-segments-select")?.value || "6", 10);
  const aspectRatio = document.getElementById("meme-aspect-select")?.value || "9:16";
  const visualStyle = document.getElementById("meme-style-select")?.value || "anime_color";
  const publish = document.getElementById("meme-publish-toggle")?.checked || false;

  const btn = document.getElementById("meme-generate-btn");
  const statusEl = document.getElementById("meme-status");
  const resultCard = document.getElementById("meme-result-card");

  if (btn) btn.disabled = true;
  if (statusEl) {
    statusEl.innerHTML = `<span style="color: #38bdf8;">⏳ Synthesizing script, anime visuals &amp; multi-stem audio for: <strong>${topic || "Auto-Topic"}</strong>...</span>`;
  }
  if (resultCard) resultCard.style.display = "none";

  try {
    const res = await fetch("/api/meme", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: mode,
        category: category,
        topic: topic,
        segment_count: segments,
        aspect_ratio: aspectRatio,
        visual_style: visualStyle,
        publish: publish,
      }),
    });

    const data = await res.json();
    if (res.ok) {
      if (statusEl) {
        statusEl.innerHTML = `<span style="color: #4ade80;">✅ Video successfully generated! QC Passed: ${data.qc_passed}</span>`;
      }
      if (resultCard) {
        resultCard.style.display = "block";
        const thumbEl = document.getElementById("meme-preview-thumb");
        const titleEl = document.getElementById("meme-result-title");
        const durEl = document.getElementById("meme-result-duration");
        const aspEl = document.getElementById("meme-result-aspect");
        const tagsEl = document.getElementById("meme-result-tags");
        const vLink = document.getElementById("meme-result-video-link");
        const ytLink = document.getElementById("meme-result-yt-link");

        if (titleEl) titleEl.textContent = data.title;
        if (durEl) durEl.textContent = `${Number(data.duration).toFixed(1)}s`;
        if (aspEl) aspEl.textContent = data.aspect_ratio;
        if (tagsEl && data.hashtags) tagsEl.textContent = data.hashtags.join(" ");

        if (vLink) {
          vLink.href = `/api/output/${encodeURIComponent(data.video_path.split(/[\\\\/]/).pop())}`;
        }
        if (ytLink) {
          if (data.youtube_url) {
            ytLink.href = data.youtube_url;
            ytLink.style.display = "inline-flex";
          } else {
            ytLink.style.display = "none";
          }
        }
      }
      refreshMemeQuota();
    } else {
      const err = data.detail || "Meme generation failed";
      if (statusEl) statusEl.innerHTML = `<span style="color: #f87171;">❌ Error: ${err}</span>`;
    }
  } catch (err) {
    if (statusEl) statusEl.innerHTML = `<span style="color: #f87171;">❌ Network error: ${err}</span>`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", initMemeStudio);


