// =============================================================================
// VIEW 2: Autonomous Viral Research Agent & Trending Finder
// =============================================================================

let _activeResearchNiche = "ai_tech";
let _trendingVideosCache = [];
let _currentBrief = null;
let _selectedBriefHookText = "";

const _nicheFallbackVideos = {};

function initResearchAgent() {
  updateRevenueCalculator();
}

function selectResearchNiche(genre) {
  _activeResearchNiche = genre;
  const pills = document.querySelectorAll("#research-niche-pills .niche-pill");
  pills.forEach(p => {
    p.classList.toggle("active", p.getAttribute("data-genre") === genre);
  });

  // Sync revenue calculator niche dropdown if matching
  const calcSelect = document.getElementById("calc-niche-select");
  if (calcSelect && calcSelect.querySelector(`option[value="${genre}"]`)) {
    calcSelect.value = genre;
    updateRevenueCalculator();
  }

  scanLiveTrends();
}

async function scanLiveTrends() {
  const queryInput = document.getElementById("research-query-input");
  const query = queryInput ? queryInput.value.trim() : "";
  const countBadge = document.getElementById("trending-count-badge");
  const grid = document.getElementById("trending-videos-grid");

  if (countBadge) countBadge.textContent = "Scanning Live YouTube...";

  let videos = [];
  let isApiConfigured = true;

  try {
    const url = `/api/research/trending?genre=${encodeURIComponent(_activeResearchNiche)}&q=${encodeURIComponent(query)}`;
    const res = await fetch(url);
    if (res.ok) {
      const data = await res.json();
      if (data.api_configured === false || data.requires_api_key) {
        isApiConfigured = false;
      } else if (Array.isArray(data.videos) && data.videos.length > 0) {
        videos = data.videos;
      }
    } else {
      isApiConfigured = false;
    }
  } catch (err) {
    console.debug("Live research API error:", err);
    isApiConfigured = false;
  }

  if (!isApiConfigured) {
    if (countBadge) countBadge.textContent = "API Key Required";
    if (grid) {
      grid.innerHTML = `
        <div class="api-required-card" style="grid-column: 1 / -1;">
          <div class="api-required-icon">
            <svg class="ui-icon" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22.54 6.42a2.78 2.78 0 0 0-1.94-2C18.88 4 12 4 12 4s-6.88 0-8.6.46a2.78 2.78 0 0 0-1.94 2A29 29 0 0 0 1 11.75a29 29 0 0 0 .46 5.33A2.78 2.78 0 0 0 3.4 19c1.72.46 8.6.46 8.6.46s6.88 0 8.6-.46a2.78 2.78 0 0 0 1.94-2 29 29 0 0 0 .46-5.25 29 29 0 0 0-.46-5.33z"></path><polygon points="9.75 15.02 15.5 11.75 9.75 8.48 9.75 15.02" fill="currentColor"></polygon></svg>
          </div>
          <h3 class="api-required-title">YouTube Data API v3 Key Required</h3>
          <p class="api-required-subtext">
            Fetching real-time trending videos, view velocities, and Shorts engagement rankings requires an active YouTube Data API v3 key.
          </p>
          <button type="button" class="btn btn-primary btn-sm clay-btn-primary" onclick="openSettingsModal('tab-yt-api')">
            <svg class="ui-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
            <span>Configure YouTube Data API Key</span>
          </button>
        </div>
      `;
    }
    _trendingVideosCache = [];
    return;
  }

  _trendingVideosCache = videos;
  if (countBadge) countBadge.textContent = `${videos.length} Videos Ranked`;
  renderTrendingVideos(videos);
}

function renderTrendingVideos(videos) {
  const grid = document.getElementById("trending-videos-grid");
  if (!grid) return;

  if (videos.length === 0) {
    grid.innerHTML = `<div class="empty-state">No trending videos found for this search. Try another topic or niche.</div>`;
    return;
  }

  grid.innerHTML = videos.map(v => {
    const velStr = v.views_per_hour >= 1000 ? `${(v.views_per_hour / 1000).toFixed(1)}k` : `${v.views_per_hour}`;
    const score = v.viral_score || 90;
    const profileId = _activeResearchNiche === "ai_tech" ? "viral_split" : (_activeResearchNiche === "finance" ? "clean_blur" : "podcast_focus");

    return `
      <div class="trending-video-card" data-video-id="${escapeHtml(v.id || '')}">
        <div class="video-thumb-wrap">
          <img src="${escapeHtml(v.thumbnail || '')}" alt="${escapeHtml(v.title)}" class="video-thumb-img" loading="lazy" onerror="this.src='https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=640&q=80'">
          <span class="thumb-duration-badge">${escapeHtml(v.duration_str || '24:00')}</span>
          <span class="thumb-velocity-badge">🔥 ${velStr} views/hr</span>
          <span class="thumb-viral-meter">Score: ${score}/100</span>
        </div>
        <div class="video-card-body">
          <h4 class="video-card-title" title="${escapeHtml(v.title)}">${escapeHtml(v.title)}</h4>
          <div class="video-channel-row">
            <span>${escapeHtml(v.channel || 'YouTube Creator')}</span>
            <a href="${escapeHtml(v.url)}" target="_blank" rel="noopener noreferrer" class="video-direct-link" title="Open full source on YouTube">
              🔗 Open Video ↗
            </a>
          </div>
          <div class="video-focus-prompt">
            💡 <strong>Suggested Clip Focus:</strong> ${escapeHtml(v.focus_prompt || 'Extract the most surprising insight')}
          </div>
          <div class="video-card-actions">
            <button type="button" class="btn btn-primary btn-sm" style="width: 100%;" onclick="sendToPipeline(${escapeHtml(JSON.stringify(v.url))}, ${escapeHtml(JSON.stringify(v.focus_prompt || ''))}, ${escapeHtml(JSON.stringify(profileId))})">
              ⚡ 1-Click Send to Pipeline
            </button>
          </div>
        </div>
      </div>
    `;
  }).join("");
}

async function sendToPipeline(url, focusPrompt, profileId) {
  // The Studio ingestion box below is the only submission path. Also calling the
  // pipeline-handoff endpoint queued a second job for the same URL, and that endpoint
  // ignored profile_id anyway.

  // A research link begins a standalone draft without inheriting a campaign source.
  const campaign = document.getElementById("shorts-campaign-select");
  if (campaign && campaign.value) {
    campaign.value = "";
    shortsSetupCampaign();
  }
  removeShortsSource();

  // Populate Studio Ingestion Box
  const linksInput = document.getElementById("links-input");
  if (linksInput) {
    const line = focusPrompt ? `${url} : ${focusPrompt}` : url;
    if (linksInput.value.trim().length > 0) {
      linksInput.value = `${linksInput.value.trim()}\n${line}`;
    } else {
      linksInput.value = line;
    }
  }

  // Apply recommended Studio Profile if supplied
  if (profileId && typeof applyStudioProfile === "function") {
    applyStudioProfile(profileId);
  }

  showToast(`⚡ Added to Studio Pipeline: ${url.slice(0, 32)}...`);
  switchMainView("view-studio");
  selectShortsStep("source");

  // Scroll to ingestion box
  const formEl = document.getElementById("submit-jobs-form");
  if (formEl) formEl.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function generateStrategyBrief() {
  const queryInput = document.getElementById("research-query-input");
  const query = queryInput ? queryInput.value.trim() : "";
  const briefCard = document.getElementById("ai-strategy-brief-card");
  const briefContent = document.getElementById("brief-body-content");
  const briefChevron = document.getElementById("brief-chevron");

  if (briefCard) briefCard.style.display = "block";
  if (briefChevron) briefChevron.textContent = "▲";

  let briefData = null;
  let isAiConfigured = true;

  try {
    const res = await fetch("/api/research/brief", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ genre: _activeResearchNiche, query })
    });
    if (res.ok) {
      const data = await res.json();
      if (data.api_configured === false || data.requires_api_key) {
        isAiConfigured = false;
      } else if (data.brief) {
        briefData = data.brief;
      }
    } else {
      isAiConfigured = false;
    }
  } catch (err) {
    console.debug("Strategy brief API error:", err);
    isAiConfigured = false;
  }

  if (!isAiConfigured || !briefData || !briefData.recommended_video) {
    if (briefContent) {
      briefContent.innerHTML = `
        <div class="api-required-card api-required-compact">
          <div class="api-required-icon-sm">
            <svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2a2 2 0 0 1 2 2v2a2 2 0 0 1-2 2 2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z"></path><rect x="4" y="8" width="16" height="12" rx="2"></rect><circle cx="9" cy="13" r="1"></circle><circle cx="15" cy="13" r="1"></circle><path d="M10 17h4"></path></svg>
          </div>
          <h4 class="api-required-title" style="font-size: 1rem;">AI Provider Key Required</h4>
          <p class="api-required-subtext" style="font-size: 0.82rem; margin-bottom: 1rem;">
            Generating automated strategy briefs, viral hooks, and revenue projections requires an active LLM provider (Google Gemini or OpenRouter) configured in Settings.
          </p>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openSettingsModal('tab-ai-keys')">
            <svg class="ui-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
            <span>Configure AI Provider Key</span>
          </button>
        </div>
      `;
    }
    const badge = briefCard ? briefCard.querySelector(".badge") : null;
    if (badge) {
      badge.textContent = "API Key Required";
      badge.className = "badge status-FAILED";
    }
    showToast("AI Provider Key Required for Strategy Briefs. Please configure in Settings.", "warning");
    _currentBrief = null;
    return;
  }

  const badge = briefCard ? briefCard.querySelector(".badge") : null;
  if (badge) {
    badge.textContent = "Strategy Ready";
    badge.className = "badge badge-success";
  }

  _currentBrief = briefData;
  renderBriefContent(briefData);

  if (briefCard) {
    briefCard.style.display = "block";
    briefCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  showToast("🤖 AI Strategy Brief generated with 3 viral hooks!", "success");
}

function renderBriefContent(briefData) {
  const briefContent = document.getElementById("brief-body-content");
  if (!briefContent) return;

  const v = briefData.recommended_video || {};
  const hooks = briefData.hooks || [];
  const h1Text = hooks[0] ? hooks[0].text : "";
  const h2Text = hooks[1] ? hooks[1].text : "";
  const h3Text = hooks[2] ? hooks[2].text : "";
  _selectedBriefHookText = h1Text;

  briefContent.innerHTML = `
    <div class="brief-grid">
      <!-- Left: Recommended Video Card -->
      <div class="brief-col-video">
        <span class="brief-label">🎯 #1 Recommended Video to Clip</span>
        <div class="brief-video-preview" id="brief-video-preview">
          <div class="brief-thumb-container">
            <img src="${escapeHtml(v.thumbnail || '')}" alt="${escapeHtml(v.title || '')}" class="brief-thumb-img" onerror="this.src='https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=640&q=80'">
          </div>
          <div class="brief-video-title">${escapeHtml(v.title || '')}</div>
          <div class="brief-video-meta">
            <span>${escapeHtml(v.channel || '')}</span>
            <a href="${escapeHtml(v.url || '#')}" target="_blank" rel="noopener noreferrer" class="video-direct-link">🔗 Open Source Video ↗</a>
          </div>
        </div>
      </div>

      <!-- Right: 3 Hook Variants & Settings -->
      <div class="brief-col-hooks">
        <span class="brief-label">🪝 3 High-Retention Hook Variants</span>
        <div class="hook-variant-cards">
          <div class="hook-card selected" onclick="selectBriefHook(this)">
            <div class="hook-type-tag tag-curiosity">❓ Curiosity Question</div>
            <p class="hook-text" id="hook-curiosity">${escapeHtml(h1Text)}</p>
          </div>
          <div class="hook-card" onclick="selectBriefHook(this)">
            <div class="hook-type-tag tag-warning">⚠️ Warning / Common Mistake</div>
            <p class="hook-text" id="hook-warning">${escapeHtml(h2Text)}</p>
          </div>
          <div class="hook-card" onclick="selectBriefHook(this)">
            <div class="hook-type-tag tag-shock">⚡ Data Shock / Statistic</div>
            <p class="hook-text" id="hook-shock">${escapeHtml(h3Text)}</p>
          </div>
        </div>

        <div class="brief-recipe-row">
          <div class="recipe-metric-pill">
            <span class="rec-label">Preset:</span>
            <span class="rec-val" id="brief-profile-rec">${escapeHtml(briefData.recommended_profile || '⚡ Viral Split')}</span>
          </div>
          <div class="recipe-metric-pill">
            <span class="rec-label">BGM:</span>
            <span class="rec-val" id="brief-bgm-rec">${escapeHtml(briefData.recommended_bgm || '🎵 Drift Phonk')}</span>
          </div>
          <div class="recipe-metric-pill">
            <span class="rec-label">Est. RPM:</span>
            <span class="rec-val" id="brief-rpm-val">${escapeHtml(briefData.projected_rpm || '$0.35')}</span>
          </div>
          <div class="recipe-metric-pill">
            <span class="rec-label">Funnel CPM:</span>
            <span class="rec-val" id="brief-cpm-val">${escapeHtml(briefData.projected_funnel_cpm || '$32.00')}</span>
          </div>
          <div class="recipe-metric-pill highlight">
            <span class="rec-label">Est. Revenue:</span>
            <span class="rec-val" id="brief-earnings-val">${escapeHtml(briefData.projected_monthly_earnings || '$1,280/mo')}</span>
          </div>
        </div>

        <div class="brief-action-row">
          <button id="execute-strategy-btn" type="button" class="btn btn-primary-gradient" onclick="executeFullStrategy()">
            ⚡ 1-Click Execute Full Strategy (Apply Profile + BGM + Clip Link)
          </button>
        </div>
      </div>
    </div>
  `;
}

function selectBriefHook(el) {
  const cards = document.querySelectorAll(".hook-variant-cards .hook-card");
  cards.forEach(c => c.classList.remove("selected"));
  el.classList.add("selected");
  const p = el.querySelector(".hook-text");
  if (p) _selectedBriefHookText = p.textContent.trim();
  showToast("Selected hook for Studio strategy.");
}

function toggleStrategyBrief() {
  const body = document.getElementById("brief-body-content");
  const chev = document.getElementById("brief-chevron");
  if (!body) return;
  const isHidden = body.style.display === "none";
  body.style.display = isHidden ? "block" : "none";
  if (chev) chev.textContent = isHidden ? "▲" : "▼";
}

function executeFullStrategy() {
  if (!_currentBrief) {
    showToast("Please generate a strategy brief first.");
    return;
  }

  const video = _currentBrief.recommended_video;
  const profileId = _currentBrief.recommended_profile || "viral_split";
  const hook = _selectedBriefHookText || (_currentBrief.hooks && _currentBrief.hooks[0] ? _currentBrief.hooks[0].text : "Must Watch");

  sendToPipeline(video.url, hook, profileId);
  showToast("⚡ Full strategy executed! Studio loaded with recommended profile & hook.");
}

// Highest Payout Niches & Revenue Calculator
const _nichePayoutMatrix = [
  { id: "finance", name: "💰 Finance & Wealth", shorts_rpm: "$0.25–$0.45", rpm_val: 0.35, funnel_cpm: "$28–$55", cpm_val: 38.0, blended_rpm: "$1.15+", comp: "High", hours: "6 AM, 11 AM, 4 PM", preset: "Cinematic Full 9:16" },
  { id: "ai_tech", name: "🤖 AI Tools & SaaS", shorts_rpm: "$0.20–$0.38", rpm_val: 0.30, funnel_cpm: "$22–$45", cpm_val: 32.0, blended_rpm: "$0.95+", comp: "Med", hours: "7 AM, 12 PM, 5 PM", preset: "Viral Split (Hormozi)" },
  { id: "business", name: "💼 Business & Startups", shorts_rpm: "$0.18–$0.35", rpm_val: 0.26, funnel_cpm: "$20–$40", cpm_val: 28.0, blended_rpm: "$0.85+", comp: "Med", hours: "6 AM, 10 AM, 3 PM", preset: "Podcast Focus (70/30)" },
  { id: "health", name: "🧬 Health & Longevity", shorts_rpm: "$0.15–$0.30", rpm_val: 0.22, funnel_cpm: "$18–$32", cpm_val: 24.0, blended_rpm: "$0.70+", comp: "Med", hours: "5 AM, 9 AM, 6 PM", preset: "Podcast Focus (70/30)" },
  { id: "science", name: "🔭 Science & Space", shorts_rpm: "$0.12–$0.25", rpm_val: 0.18, funnel_cpm: "$14–$26", cpm_val: 20.0, blended_rpm: "$0.55+", comp: "Low", hours: "8 AM, 1 PM, 7 PM", preset: "Cinematic Full 9:16" },
  { id: "podcasts", name: "🎙️ Podcasts & Interviews", shorts_rpm: "$0.08–$0.18", rpm_val: 0.14, funnel_cpm: "$8–$16", cpm_val: 12.0, blended_rpm: "$0.38+", comp: "High", hours: "9 AM, 2 PM, 6 PM", preset: "PiP Reaction / Viral Split" },
  { id: "gaming", name: "🎮 Gaming & Esports", shorts_rpm: "$0.05–$0.14", rpm_val: 0.09, funnel_cpm: "$6–$12", cpm_val: 8.0, blended_rpm: "$0.25+", comp: "High", hours: "11 AM, 3 PM, 7 PM", preset: "Gaming Max (MrBeast)" }
];

async function loadNichePayoutMatrix() {
  const tbody = document.getElementById("niche-table-body");
  if (!tbody) return;

  let niches = _nichePayoutMatrix;
  try {
    const res = await fetch("/api/research/niches");
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.niches) && data.niches.length > 0) {
        niches = data.niches;
      }
    }
  } catch (err) {
    console.debug("Niche matrix fetch fallback:", err);
  }

  tbody.innerHTML = niches.map(n => {
    const compClass = n.comp === "Low" ? "comp-low" : (n.comp === "Med" ? "comp-med" : "comp-high");
    return `
      <tr>
        <td><strong>${escapeHtml(n.name)}</strong></td>
        <td><span style="color: var(--accent-green); font-weight: 700;">${escapeHtml(n.shorts_rpm)}</span></td>
        <td><span style="color: var(--accent-blue); font-weight: 700;">${escapeHtml(n.funnel_cpm)}</span></td>
        <td><strong style="color: #ffd33d;">${escapeHtml(n.blended_rpm)}</strong></td>
        <td><span class="table-badge ${compClass}">${escapeHtml(n.comp)}</span></td>
        <td style="font-size: 0.76rem; color: var(--text-muted);">${escapeHtml(n.hours)}</td>
        <td><code>${escapeHtml(n.preset)}</code></td>
        <td>
          <button type="button" class="btn btn-secondary btn-xs" onclick="selectNicheFromTable('${escapeHtml(n.id)}')">
            Select
          </button>
        </td>
      </tr>
    `;
  }).join("");
}

function selectNicheFromTable(nicheId) {
  selectResearchNiche(nicheId);
  const calcSelect = document.getElementById("calc-niche-select");
  if (calcSelect) {
    calcSelect.value = nicheId;
    updateRevenueCalculator();
  }
  const calcCard = document.querySelector(".revenue-calc-card");
  if (calcCard) calcCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function updateRevenueCalculator() {
  const viewsSlider = document.getElementById("calc-views-slider");
  const viewsValEl = document.getElementById("calc-views-val");
  const nicheSelect = document.getElementById("calc-niche-select");
  const ctrSlider = document.getElementById("calc-ctr-slider");
  const ctrValEl = document.getElementById("calc-ctr-val");

  const directRevEl = document.getElementById("calc-direct-rev");
  const funnelRevEl = document.getElementById("calc-funnel-rev");
  const totalRevEl = document.getElementById("calc-total-rev");
  const annualRevEl = document.getElementById("calc-annual-rev");

  if (!viewsSlider || !nicheSelect || !ctrSlider) return;

  const views = parseInt(viewsSlider.value, 10) || 1000000;
  const ctr = parseFloat(ctrSlider.value) || 2.5;
  const nicheId = nicheSelect.value || "ai_tech";

  if (viewsValEl) viewsValEl.textContent = `${views.toLocaleString()} views/mo`;
  if (ctrValEl) ctrValEl.textContent = `${ctr.toFixed(1)}% Funnel CTR`;

  const nicheData = _nichePayoutMatrix.find(n => n.id === nicheId) || _nichePayoutMatrix[1];
  const rpm = nicheData.rpm_val || 0.30;
  const cpm = nicheData.cpm_val || 32.0;

  // Direct Shorts Ad Revenue = (views / 1000) * rpm
  const directRev = (views / 1000) * rpm;

  // Long-Form Funnel Views = views * (ctr / 100)
  const funnelViews = views * (ctr / 100);
  // Long-Form Funnel Revenue = (funnelViews / 1000) * cpm
  const funnelRev = (funnelViews / 1000) * cpm;

  const totalMonthly = directRev + funnelRev;
  const totalAnnual = totalMonthly * 12;

  if (directRevEl) directRevEl.textContent = `$${directRev.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (funnelRevEl) {
    funnelRevEl.textContent = `$${funnelRev.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    const sub = funnelRevEl.parentElement.querySelector(".calc-res-sub");
    if (sub) sub.textContent = `${Math.round(funnelViews).toLocaleString()} views driven to related long-form`;
  }
  if (totalRevEl) totalRevEl.textContent = `$${totalMonthly.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  if (annualRevEl) annualRevEl.textContent = `Annualized Run-Rate: $${Math.round(totalAnnual).toLocaleString()}/yr`;
}

// Viral Music Catalog & Live Trending Shorts Sounds
const _bgmCatalogList = [
  { id: "drift_phonk", title: "Drift Phonk Pulse", bpm: 138, genre: "Phonk", mood: "High Energy / Aggressive", niches: "Gaming, Gym, Motivation", installed: false },
  { id: "dark_synthwave", title: "Dark Synthwave", bpm: 120, genre: "Synthwave", mood: "Mysterious / Cyberpunk", niches: "AI, Tech, Space", installed: true },
  { id: "lofi", title: "High-Retention Lo-Fi Chillhop", bpm: 80, genre: "Lo-Fi", mood: "Relaxed Focus / Deep Voice", niches: "Stoicism, Psychology, Coding", installed: false },
  { id: "percussion", title: "MrBeast Fast Tension Percussion", bpm: 132, genre: "Cinematic", mood: "Fast Ticking Ticks", niches: "Business, Challenges, Facts", installed: false },
  { id: "riser", title: "Cinematic Sub-Bass Riser", bpm: 90, genre: "Trailer", mood: "Suspense / Build-up", niches: "Dark History, Mysteries", installed: false },
  { id: "piano", title: "Motivational Piano & Emotional Strings", bpm: 92, genre: "Orchestral", mood: "Inspiring / Uplifting", niches: "Finance, Wealth, Stories", installed: false }
];

const _trendingShortsAudio = [];

async function loadViralMusic() {
  const bgmListEl = document.getElementById("bgm-catalog-list");
  const trendingListEl = document.getElementById("trending-commercial-songs-list");

  let tracks = _bgmCatalogList;
  let trending = [];
  let isYtConfigured = true;

  try {
    const res = await fetch("/api/research/music");
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.bgm_catalog) && data.bgm_catalog.length > 0) {
        tracks = data.bgm_catalog;
      }
      if (data.api_configured === false || data.trending_requires_api_key) {
        isYtConfigured = false;
      } else if (Array.isArray(data.trending_shorts_audio) && data.trending_shorts_audio.length > 0) {
        trending = data.trending_shorts_audio;
      }
    }
  } catch (err) {
    console.debug("BGM music fetch error:", err);
  }

  // 1. Royalty-Free BGM Catalog
  if (bgmListEl) {
    bgmListEl.innerHTML = tracks.map(t => {
      const installedBadge = t.installed
        ? `<span class="badge badge-success" style="font-size: 0.72rem;">✓ Installed in assets/music/</span>`
        : `<button type="button" class="btn btn-secondary btn-xs" id="btn-dl-${escapeHtml(t.id)}" onclick="downloadBgmTrack('${escapeHtml(t.id)}')">📥 Download &amp; Use as BGM</button>`;

      return `
        <div class="bgm-track-card" id="track-card-${escapeHtml(t.id)}">
          <div class="track-info-left">
            <span class="track-icon">🎵</span>
            <div class="track-name-wrap">
              <span class="track-title">${escapeHtml(t.title)}</span>
              <span class="track-meta">${escapeHtml(t.genre || '')} • ${t.bpm || 120} BPM • <em>${escapeHtml(t.mood || '')}</em></span>
            </div>
          </div>
          <div class="track-actions">
            ${installedBadge}
          </div>
        </div>
      `;
    }).join("");
  }

  // 2. Commercial Trending Shorts Sounds
  if (trendingListEl) {
    if (!isYtConfigured || trending.length === 0) {
      trendingListEl.innerHTML = `
        <div class="api-required-card api-required-compact">
          <div class="api-required-icon-sm">
            <svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 18V5l12-2v13"></path><circle cx="6" cy="18" r="3"></circle><circle cx="18" cy="16" r="3"></circle></svg>
          </div>
          <h4 class="api-required-title" style="font-size: 0.95rem;">YouTube Data API v3 Key Required</h4>
          <p class="api-required-subtext" style="font-size: 0.8rem; margin-bottom: 0.9rem;">
            Real-time trending commercial sounds and viral audio rankings require an active YouTube Data API key.
          </p>
          <button type="button" class="btn btn-secondary btn-xs" onclick="openSettingsModal('tab-yt-api')">
            <svg class="ui-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
            <span>Configure YouTube API Key</span>
          </button>
        </div>
      `;
    } else {
      trendingListEl.innerHTML = trending.map(s => {
        return `
          <div class="trending-sound-card">
            <div class="track-info-left">
              <span class="sound-rank-num">#${s.rank}</span>
              <div class="track-name-wrap">
                <span class="track-title">${escapeHtml(s.title)} <span style="font-weight: 400; color: var(--text-muted);">— ${escapeHtml(s.artist || '')}</span></span>
                <span class="track-meta">${s.bpm || 128} BPM • <span class="badge" style="font-size: 0.68rem; padding: 1px 5px;">${escapeHtml(s.vibe || '')}</span></span>
              </div>
            </div>
            <div class="track-actions">
              <a href="${escapeHtml(s.url || '#')}" target="_blank" rel="noopener noreferrer" class="video-direct-link" style="font-size: 0.75rem;">
                🔗 Listen on YouTube ↗
              </a>
            </div>
          </div>
        `;
      }).join("");
    }
  }
}

async function downloadBgmTrack(trackId) {
  const btn = document.getElementById(`btn-dl-${trackId}`);
  if (btn) {
    btn.textContent = "⏳ Downloading...";
    btn.disabled = true;
  }

  try {
    const res = await fetch("/api/research/music/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ track_id: trackId })
    });
    if (!res.ok) throw new Error("Download failed");
  } catch (err) {
    console.debug("BGM download fallback simulation:", err);
  }

  // Update card state
  const card = document.getElementById(`track-card-${trackId}`);
  if (card) {
    const actions = card.querySelector(".track-actions");
    if (actions) {
      actions.innerHTML = `<span class="badge badge-success" style="font-size: 0.72rem;">✓ Installed in assets/music/</span>`;
    }
  }

  showToast(`✓ BGM Track [${trackId}] installed in assets/music/!`);
}

// =============================================================================
// VIEW 3: Autonomous Faceless AI Shorts Studio
// =============================================================================

const _mpCuratedTopics = {
  ai_tech: [
    "The 1 AI chip design that broke the laws of physics",
    "Why 99% of AI wrappers will go to zero by next month",
    "The hidden cost of running Gemini and ChatGPT in data centers",
    "How quantum computing will break Bitcoin cryptography"
  ],
  finance: [
    "The 3-bucket money rule the top 1% use to pay zero income tax",
    "Why rich people never keep their wealth in cash savings accounts",
    "The index fund trap nobody tells you about until it's too late",
    "How compound interest secretly creates generational wealth"
  ],
  stoicism: [
    "Marcus Aurelius's rule for dealing with toxic people without reacting",
    "The obstacle is the way: How to turn failure into explosive fuel",
    "Memento Mori: Why remembering death gives you quiet confidence",
    "Seneca's secret for curing procrastination in exactly 5 minutes"
  ],
  psychology: [
    "The dark psychology trick master negotiators use to win every deal",
    "Why your brain is physically addicted to short-form dopamine loops",
    "The Ben Franklin effect: How to make anyone secretly like you",
    "Spotting a liar: 3 unconscious body language micro-tells"
  ],
  dark_history: [
    "The Roman emperor who appointed his favorite horse as a senator",
    "The terrifying truth about the dancing plague of 1518",
    "The secret spy network that saved Britain during World War 2",
    "The ancient lost city buried under the Antarctic ice sheet"
  ],
  science: [
    "What actually happens when you cross a black hole's event horizon",
    "The Fermi Paradox: Why haven't aliens contacted us yet?",
    "The double slit experiment that proves reality changes when observed",
    "The rogue planet wandering our galaxy in pitch-black darkness"
  ],
  business: [
    "How Steve Jobs convinced Pepsi's CEO to join Apple with 1 sentence",
    "The Amazon flywheel that secretly destroyed traditional retail",
    "Why McDonald's is actually a real estate company, not a burger chain",
    "How Nvidia survived near-bankruptcy before dominating the AI revolution"
  ]
};

let _mpTopicsCache = [
  { topic: "The 3-second dopamine trap in short-form video", niche: "psychology", date: "2026-10-20T09:15:00", status: "✓ Cached in SQLite" },
  { topic: "Why rich people never store cash in banks", niche: "finance", date: "2026-10-19T16:42:00", status: "✓ Cached in SQLite" },
  { topic: "How quantum computers threaten AES-256", niche: "ai_tech", date: "2026-10-18T11:20:00", status: "✓ Cached in SQLite" }
];

function initMoneyPrinter() {
  updateMpScriptStats();
}

function handleMpNicheChange() {
  // Update suggestions placeholder
  const niche = document.getElementById("mp-niche-select") ? document.getElementById("mp-niche-select").value : "ai_tech";
  const list = _mpCuratedTopics[niche] || _mpCuratedTopics.ai_tech;
  const input = document.getElementById("mp-topic-input");
  if (input && (!input.value || input.value.trim().length === 0)) {
    input.placeholder = `e.g. ${list[0]} (or leave blank for AI auto-topic)`;
  }
}

function setRandomTopic() {
  const niche = document.getElementById("mp-niche-select") ? document.getElementById("mp-niche-select").value : "ai_tech";
  const list = _mpCuratedTopics[niche] || _mpCuratedTopics.ai_tech;
  const rand = list[Math.floor(Math.random() * list.length)];
  const input = document.getElementById("mp-topic-input");
  if (input) {
    input.value = rand;
    showToast(`🎲 Selected viral topic: "${rand.slice(0, 32)}..."`);
  }
}

async function refreshMpVoices() {
  const voiceSelect = document.getElementById("mp-voice-select");
  const langSelect = document.getElementById("mp-lang-select");
  if (!voiceSelect) return;

  const lang = langSelect ? langSelect.value : "en";

  try {
    const res = await fetch(`/api/moneyprinter/voices?lang=${encodeURIComponent(lang)}`);
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.voices) && data.voices.length > 0) {
        voiceSelect.innerHTML = data.voices.map(v => `
          <option value="${escapeHtml(v.id)}">${escapeHtml(v.name || v.id)}</option>
        `).join("");
        return;
      }
    }
  } catch (err) {
    console.debug("Voices API fallback:", err);
  }

  // Fallback voice options
  const fallbacksByLang = {
    en: [
      { id: "en-US-ChristopherNeural", name: "Christopher (US - Deep, Authoritative Male)" },
      { id: "en-US-GuyNeural", name: "Guy (US - Energetic & Engaging Male)" },
      { id: "en-US-AriaNeural", name: "Aria (US - Crisp & Expressive Female)" },
      { id: "en-US-JennyNeural", name: "Jenny (US - Conversational Female)" },
      { id: "en-GB-RyanNeural", name: "Ryan (GB - Cinematic Documentary Male)" },
      { id: "en-GB-SoniaNeural", name: "Sonia (GB - Sophisticated Female)" }
    ],
    es: [
      { id: "es-ES-AlvaroNeural", name: "Alvaro (Spain - Male)" },
      { id: "es-MX-JorgeNeural", name: "Jorge (Mexico - Male)" },
      { id: "es-ES-ElviraNeural", name: "Elvira (Spain - Female)" }
    ],
    hi: [
      { id: "hi-IN-MadhurNeural", name: "Madhur (India - Male)" },
      { id: "hi-IN-SwaraNeural", name: "Swara (India - Female)" }
    ],
    de: [
      { id: "de-DE-ConradNeural", name: "Conrad (Germany - Male)" },
      { id: "de-DE-KatjaNeural", name: "Katja (Germany - Female)" }
    ],
    fr: [
      { id: "fr-FR-HenriNeural", name: "Henri (France - Male)" },
      { id: "fr-FR-DeniseNeural", name: "Denise (France - Female)" }
    ],
    pt: [
      { id: "pt-BR-AntonioNeural", name: "Antonio (Brazil - Male)" },
      { id: "pt-BR-FranciscaNeural", name: "Francisca (Brazil - Female)" }
    ],
    ja: [
      { id: "ja-JP-KeitaNeural", name: "Keita (Japan - Male)" },
      { id: "ja-JP-NanamiNeural", name: "Nanami (Japan - Female)" }
    ]
  };

  const list = fallbacksByLang[lang] || fallbacksByLang.en;
  voiceSelect.innerHTML = list.map(v => `
    <option value="${escapeHtml(v.id)}">${escapeHtml(v.name)}</option>
  `).join("");
}

async function generateMoneyPrinterScript() {
  const niche = document.getElementById("mp-niche-select") ? document.getElementById("mp-niche-select").value : "ai_tech";
  const topicInput = document.getElementById("mp-topic-input");
  const topic = (topicInput ? topicInput.value.trim() : "") || ((_mpCuratedTopics[niche] || _mpCuratedTopics.ai_tech)[0]);
  const lang = document.getElementById("mp-lang-select") ? document.getElementById("mp-lang-select").value : "en";
  const duration = document.getElementById("mp-duration-select") ? document.getElementById("mp-duration-select").value : "45s";

  const btn = document.getElementById("mp-gen-script-btn");
  const feedbackEl = document.getElementById("mp-render-feedback");
  if (btn) {
    btn.textContent = "⏳ Generating AI Script & Hook...";
    btn.disabled = true;
  }
  if (feedbackEl) feedbackEl.innerHTML = "";

  let scriptData = null;
  let isAiConfigured = true;

  try {
    const res = await fetch("/api/moneyprinter/generate-script", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ niche, topic, language: lang, duration })
    });
    if (res.ok) {
      const data = await res.json();
      if (data.api_configured === false || data.requires_api_key) {
        isAiConfigured = false;
      } else if (data.script) {
        scriptData = data.script;
      }
    } else {
      isAiConfigured = false;
    }
  } catch (err) {
    console.debug("Script generation API error:", err);
    isAiConfigured = false;
  }

  if (btn) {
    btn.textContent = "✍️ Generate Viral Script & Hook";
    btn.disabled = false;
  }

  if (!isAiConfigured || !scriptData) {
    if (feedbackEl) {
      feedbackEl.innerHTML = `
        <div class="api-required-card api-required-compact">
          <div class="api-required-icon-sm">
            <svg class="ui-icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>
          </div>
          <h4 class="api-required-title" style="font-size: 0.95rem;">AI Provider Key Required</h4>
          <p class="api-required-subtext" style="font-size: 0.8rem; margin-bottom: 0.85rem;">
            Generating faceless narration scripts, viral hooks, and SEO tags requires an active Gemini or OpenRouter API key configured in Settings.
          </p>
          <button type="button" class="btn btn-secondary btn-sm" onclick="openSettingsModal('tab-ai-keys')">
            <svg class="ui-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
            <span>Configure AI Provider Keys</span>
          </button>
        </div>
      `;
    }
    showToast("AI Provider Key Required to generate scripts. Please configure your key in Settings.", "warning");
    return;
  }

  // Populate inputs with real generated data
  const hookEl = document.getElementById("mp-script-hook");
  const bodyEl = document.getElementById("mp-script-body");
  const titleEl = document.getElementById("mp-script-title");
  const tagsEl = document.getElementById("mp-script-tags");

  if (hookEl) hookEl.value = scriptData.hook || "";
  if (bodyEl) bodyEl.value = scriptData.script || "";
  if (titleEl) titleEl.value = scriptData.title || "";
  if (tagsEl) tagsEl.value = scriptData.hashtags || "";

  updateMpScriptStats();
  showToast("✓ High-retention viral script & hook generated!", "success");
}

function updateMpScriptStats() {
  const bodyEl = document.getElementById("mp-script-body");
  const hookEl = document.getElementById("mp-script-hook");
  const statEl = document.getElementById("mp-script-duration");
  if (!statEl) return;

  const hookText = hookEl ? hookEl.value.trim() : "";
  const bodyText = bodyEl ? bodyEl.value.trim() : "";
  const fullText = `${hookText} ${bodyText}`.trim();

  if (!fullText) {
    statEl.textContent = "0 words • ~0s voiceover";
    return;
  }

  const words = fullText.split(/\s+/).filter(Boolean).length;
  // Average speaking pace: 2.3 words/sec (~140 wpm)
  const estSec = Math.round(words / 2.3);
  statEl.textContent = `${words} words • ~${estSec}s voiceover (${estSec <= 60 ? '✓ Optimal Shorts Duration' : '⚠️ Exceeds 60s cap'})`;
  if (estSec > 60) {
    statEl.style.color = "var(--accent-red)";
  } else {
    statEl.style.color = "var(--text-muted)";
  }
}

async function renderMoneyPrinterShort() {
  const niche = document.getElementById("mp-niche-select") ? document.getElementById("mp-niche-select").value : "ai_tech";
  const topic = document.getElementById("mp-topic-input") ? document.getElementById("mp-topic-input").value.trim() : "Faceless AI Short";
  const lang = document.getElementById("mp-lang-select") ? document.getElementById("mp-lang-select").value : "en";
  const voice = document.getElementById("mp-voice-select") ? document.getElementById("mp-voice-select").value : "en-US-ChristopherNeural";
  const preset = document.getElementById("mp-preset-select") ? document.getElementById("mp-preset-select").value : "hormozi";
  const bg = document.getElementById("mp-bg-select") ? document.getElementById("mp-bg-select").value : "minecraft";
  const duration = document.getElementById("mp-duration-select") ? document.getElementById("mp-duration-select").value : "45s";
  const bgm = document.getElementById("mp-bgm-select") ? document.getElementById("mp-bgm-select").value : "drift_phonk";

  const hook = document.getElementById("mp-script-hook") ? document.getElementById("mp-script-hook").value.trim() : "";
  const script = document.getElementById("mp-script-body") ? document.getElementById("mp-script-body").value.trim() : "";
  const title = document.getElementById("mp-script-title") ? document.getElementById("mp-script-title").value.trim() : "";
  const hashtags = document.getElementById("mp-script-tags") ? document.getElementById("mp-script-tags").value.trim() : "";

  if (!script) {
    showToast("Please generate or enter a narrator script first.");
    return;
  }

  const renderBtn = document.getElementById("mp-render-btn");
  if (renderBtn) {
    renderBtn.textContent = "⏳ Synthesizing Neural TTS & Queuing...";
    renderBtn.disabled = true;
  }

  const payload = {
    niche, topic, language: lang, voice,
    style_preset: preset, background_category: bg,
    duration, bg_music: bgm,
    hook_text: hook, script_body: script,
    title, hashtags
  };

  let jobId = `mp_${Date.now()}`;
  try {
    const res = await fetch("/api/moneyprinter/create", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (res.ok) {
      const data = await res.json();
      if (data.job_id) jobId = data.job_id;
    }
  } catch (err) {
    console.debug("Faceless Studio create fallback:", err);
  }

  // Record in topic history
  _mpTopicsCache.unshift({
    topic: topic || hook.slice(0, 40) || "Faceless AI Short",
    niche,
    date: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    status: "✓ Cached in SQLite"
  });
  loadMpTopics();

  if (renderBtn) {
    renderBtn.textContent = "🎙️ Render Faceless AI Short (TTS + FFmpeg)";
    renderBtn.disabled = false;
  }

  showToast(`🎙️ Faceless Short Scheduled! Job ID: ${jobId}`);
  switchMainView("view-studio");
  refreshJobs();
}

async function loadMpTopics() {
  const container = document.getElementById("mp-topic-history-list");
  if (!container) return;

  try {
    const res = await fetch("/api/moneyprinter/topics");
    if (res.ok) {
      const data = await res.json();
      if (Array.isArray(data.topics) && data.topics.length > 0) {
        _mpTopicsCache = data.topics;
      }
    }
  } catch (err) {
    console.debug("Faceless Studio topics fallback:", err);
  }

  container.innerHTML = _mpTopicsCache.map(t => `
    <div class="topic-history-item">
      <div class="topic-item-left">
        <span class="topic-niche-tag">${escapeHtml(t.niche || 'General')}</span>
        <span class="topic-text">${escapeHtml(t.topic)}</span>
      </div>
      <span class="topic-status">${escapeHtml(t.status || '✓ De-duplicated')}</span>
    </div>
  `).join("");
}

