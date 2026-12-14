// =============================================================================
// AutoShorts Studio Systems (1-Click Profiles, Live 9:16 Canvas & Shortcuts)
// =============================================================================

const STUDIO_PROFILES = {
  viral_split: {
    id: "viral_split",
    name: "Viral Split (Hormozi + Subway)",
    layout_mode: "split_50_50",
    style_preset: "hormozi",
    text_transform: "uppercase",
    subtitle_position: "center",
    progress_bar_position: "seam",
    color_grading: "vibrant",
    background: "subway",
    dopamine: "high",
  },
  podcast_focus: {
    id: "podcast_focus",
    name: "Podcast Focus (70/30 Minimal)",
    layout_mode: "split_70_30",
    style_preset: "minimal",
    text_transform: "none",
    subtitle_position: "bottom_safe",
    progress_bar_position: "top",
    color_grading: "warm",
    background: "auto",
    dopamine: "low",
  },
  gaming_max: {
    id: "gaming_max",
    name: "Gaming Max (MrBeast + Minecraft)",
    layout_mode: "split_50_50",
    style_preset: "mrbeast",
    text_transform: "uppercase",
    subtitle_position: "center",
    progress_bar_position: "top",
    color_grading: "vibrant",
    background: "minecraft",
    dopamine: "high",
  },
  clean_blur: {
    id: "clean_blur",
    name: "Clean Blurred 16:9 (No Gameplay)",
    layout_mode: "full_blur_bg",
    style_preset: "pill",
    text_transform: "uppercase",
    subtitle_position: "bottom_safe",
    progress_bar_position: "bottom",
    color_grading: "crisp",
    background: "auto",
    dopamine: "medium",
  },
  cinematic_full: {
    id: "cinematic_full",
    name: "Cinematic Full 9:16",
    layout_mode: "full_center_crop",
    style_preset: "cinematic",
    text_transform: "title",
    subtitle_position: "bottom_safe",
    progress_bar_position: "none",
    color_grading: "cinematic",
    background: "auto",
    dopamine: "medium",
  },
  pip_reaction: {
    id: "pip_reaction",
    name: "PiP Reaction Box",
    layout_mode: "pip_gameplay",
    style_preset: "neon",
    text_transform: "uppercase",
    subtitle_position: "bottom_safe",
    progress_bar_position: "top",
    color_grading: "vibrant",
    background: "minecraft",
    dopamine: "high",
  },
};

function initStudioProfiles() {
  loadStudioProfiles();

  // Attach auto-preview listeners to all quick customizer inputs
  const watchIds = [
    "subtitle-position-select",
    "text-transform-select",
    "color-grading-select",
    "progressbar-pos-select",
    "watermark-input",
    "category-id-select",
    "layout-mode-select",
    "style-preset-select",
    "background-select",
    "dopamine-select"
  ];

  watchIds.forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.addEventListener("input", () => updatePhoneCanvasPreview());
      el.addEventListener("change", () => updatePhoneCanvasPreview());
    }
  });
}

function applyStudioProfile(profileId) {
  let profile = STUDIO_PROFILES[profileId];
  if (!profile) {
    try {
      const customs = JSON.parse(localStorage.getItem("autoshorts_custom_profiles") || "{}");
      if (customs[profileId]) profile = customs[profileId];
    } catch (e) {}
  }
  if (!profile) return;

  const layoutSel = document.getElementById("layout-mode-select");
  if (layoutSel && profile.layout_mode) layoutSel.value = profile.layout_mode;

  const styleSel = document.getElementById("style-preset-select");
  if (styleSel && profile.style_preset) styleSel.value = profile.style_preset;

  const textTrans = document.getElementById("text-transform-select");
  if (textTrans && profile.text_transform) textTrans.value = profile.text_transform;

  const subPos = document.getElementById("subtitle-position-select");
  if (subPos && profile.subtitle_position) subPos.value = profile.subtitle_position;

  const progBar = document.getElementById("progressbar-pos-select");
  if (progBar && profile.progress_bar_position) progBar.value = profile.progress_bar_position;

  const lutSel = document.getElementById("color-grading-select");
  if (lutSel && profile.color_grading) lutSel.value = profile.color_grading;

  const bgMain = document.getElementById("background-select");
  const bgAlias = document.getElementById("bg-select");
  if (profile.background) {
    if (bgMain) bgMain.value = profile.background;
    if (bgAlias) bgAlias.value = profile.background;
  }

  const dopSel = document.getElementById("dopamine-select");
  if (dopSel && profile.dopamine) dopSel.value = profile.dopamine;

  // Update active pill UI
  const pills = document.querySelectorAll("#preset-pills-container .preset-pill");
  pills.forEach(p => {
    p.classList.toggle("active", p.getAttribute("data-profile-id") === profileId);
  });

  syncLayoutCards();
  syncCaptionCards();
  syncPresetCardHighlight();
  updatePhoneCanvasPreview();
  showToast(`⚡ Loaded "${profile.name}" Profile`);
}

async function promptSaveCurrentProfile() {
  const name = prompt("Enter a name for your custom Studio Profile:", "My Custom Preset");
  if (!name || !name.trim()) return;

  const profileId = "custom_" + Date.now();
  const profileConfig = {
    id: profileId,
    name: name.trim(),
    layout_mode: document.getElementById("layout-mode-select") ? document.getElementById("layout-mode-select").value : "split_50_50",
    style_preset: document.getElementById("style-preset-select") ? document.getElementById("style-preset-select").value : "neon",
    text_transform: document.getElementById("text-transform-select") ? document.getElementById("text-transform-select").value : "uppercase",
    subtitle_position: document.getElementById("subtitle-position-select") ? document.getElementById("subtitle-position-select").value : "bottom_safe",
    progress_bar_position: document.getElementById("progressbar-pos-select") ? document.getElementById("progressbar-pos-select").value : "none",
    color_grading: document.getElementById("color-grading-select") ? document.getElementById("color-grading-select").value : "none",
    background: document.getElementById("background-select") ? document.getElementById("background-select").value : "minecraft",
    dopamine: document.getElementById("dopamine-select") ? document.getElementById("dopamine-select").value : "medium",
  };

  // Try backend POST /api/studio/profiles
  try {
    await fetch("/api/studio/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(profileConfig),
    });
  } catch (err) {
    console.debug("Studio profile backend save fallback:", err);
  }

  // Save to localStorage
  try {
    const customs = JSON.parse(localStorage.getItem("autoshorts_custom_profiles") || "{}");
    customs[profileId] = profileConfig;
    localStorage.setItem("autoshorts_custom_profiles", JSON.stringify(customs));
  } catch (err) {}

  addCustomProfilePill(profileConfig);
  applyStudioProfile(profileId);
  showToast(`✓ Profile "${name.trim()}" saved!`);
}

async function loadStudioProfiles() {
  let backendProfiles = [];
  try {
    const res = await fetch("/api/studio/profiles");
    if (res.ok) {
      backendProfiles = await res.json();
    }
  } catch (e) {}

  let localProfiles = {};
  try {
    localProfiles = JSON.parse(localStorage.getItem("autoshorts_custom_profiles") || "{}");
  } catch (e) {}

  const merged = {};
  if (Array.isArray(backendProfiles)) {
    backendProfiles.forEach(p => { if (p && p.id) merged[p.id] = p; });
  }
  Object.values(localProfiles).forEach(p => { if (p && p.id) merged[p.id] = p; });

  Object.values(merged).forEach(p => {
    if (!STUDIO_PROFILES[p.id]) {
      addCustomProfilePill(p);
    }
  });
}

function addCustomProfilePill(profile) {
  const container = document.getElementById("preset-pills-container");
  if (!container) return;

  if (container.querySelector(`[data-profile-id="${profile.id}"]`)) return;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "preset-pill";
  btn.setAttribute("data-profile-id", profile.id);
  btn.onclick = () => applyStudioProfile(profile.id);
  btn.innerHTML = `
    <span class="pill-emoji">⭐</span>
    <span class="pill-label">${escapeHtml(profile.name)}</span>
    <span class="pill-meta">${escapeHtml(profile.style_preset)}</span>
  `;
  container.appendChild(btn);
}

// Visual Layout Cards Sync
function selectLayoutMode(layout) {
  const sel = document.getElementById("layout-mode-select");
  if (sel) {
    sel.value = layout;
    syncLayoutCards();
    updatePhoneCanvasPreview();
  }
}

function syncLayoutCards() {
  const sel = document.getElementById("layout-mode-select");
  if (!sel) return;
  shortsConstrainLayout();
  const val = sel.value || "split_50_50";
  const cards = document.querySelectorAll("#layout-cards-grid .layout-card");
  cards.forEach(c => {
    c.classList.toggle("active", c.getAttribute("data-layout") === val);
  });
  updateVideoModeUi();
}

// Video Mode: "background" (Subway Surfers / Minecraft under the host) vs "streamer_cam"
// (facecam on top, the streamer's own gameplay below). It is a friendly front for layout_mode.
function onVideoModeChange() {
  const mode = document.getElementById("video-mode-select");
  const layout = document.getElementById("layout-mode-select");
  if (!mode || !layout) return;
  if (mode.value === "streamer_cam") layout.value = "cam_gameplay";
  else if (layout.value === "cam_gameplay") layout.value = "split_50_50";
  syncLayoutCards();
}

function updateVideoModeUi() {
  const layout = document.getElementById("layout-mode-select");
  const mode = document.getElementById("video-mode-select");
  const camMode = !!layout && layout.value === "cam_gameplay";
  if (mode) mode.value = camMode ? "streamer_cam" : "background";
  // no gameplay background is used in streamer-cam mode
  const bg = document.getElementById("background-select");
  const group = bg ? bg.closest(".control-group") : null;
  if (group) group.style.display = camMode ? "none" : "";
}

// Visual Caption Cards Sync
function selectCaptionPreset(preset) {
  const sel = document.getElementById("style-preset-select");
  if (sel) {
    sel.value = preset;
    syncCaptionCards();
    syncPresetCardHighlight();
    updatePhoneCanvasPreview();
  }
}

function syncCaptionCards() {
  const sel = document.getElementById("style-preset-select");
  if (!sel) return;
  const val = sel.value || "neon";
  const cards = document.querySelectorAll("#caption-cards-grid .caption-card");
  cards.forEach(c => {
    c.classList.toggle("active", c.getAttribute("data-preset") === val);
  });
}

// Interactive 9:16 Live Phone Mockup Previewer
let _captionAnimRunning = true;
let _captionAnimTimer = null;
let _captionWordIndex = 0;
const _samplePhrases = [
  ["THIS", "NEW", "AI", "TOOL"],
  ["CHANGES", "EVERYTHING", "FOREVER"],
  ["WAIT", "TILL", "THE", "END", "😱"],
  ["100%", "ON-DEVICE", "OFFLINE"],
  ["CREATE", "VIRAL", "SHORTS", "NOW"]
];
let _phraseIndex = 0;

function updatePhoneCanvasPreview() {
  const screen = document.getElementById("phone-screen");
  if (!screen) return;

  const layoutMode = document.getElementById("layout-mode-select") ? document.getElementById("layout-mode-select").value : "split_50_50";
  const stylePreset = document.getElementById("style-preset-select") ? document.getElementById("style-preset-select").value : "neon";
  const subtitlePos = document.getElementById("subtitle-position-select") ? document.getElementById("subtitle-position-select").value : "bottom_safe";
  const colorGrading = document.getElementById("color-grading-select") ? document.getElementById("color-grading-select").value : "none";
  const progressBarPos = document.getElementById("progressbar-pos-select") ? document.getElementById("progressbar-pos-select").value : "none";
  const watermarkText = (document.getElementById("watermark-input") ? document.getElementById("watermark-input").value.trim() : "") || "@AutoShorts";
  const backgroundTheme = document.getElementById("background-select") ? document.getElementById("background-select").value : "minecraft";

  // Layer 1: Layout Mode
  ["layout-split_50_50", "layout-split_70_30", "layout-full_blur_bg", "layout-full_center_crop", "layout-pip_gameplay"].forEach(cls => {
    screen.classList.remove(cls);
  });
  screen.classList.add(`layout-${layoutMode}`);

  // Layer 2: Color LUT
  ["lut-none", "lut-vibrant", "lut-cinematic", "lut-warm", "lut-crisp"].forEach(cls => {
    screen.classList.remove(cls);
  });
  screen.classList.add(`lut-${colorGrading}`);

  // Layer 3: Progress Bar
  const progBar = document.getElementById("phone-progressbar");
  if (progBar) {
    if (progressBarPos === "none") {
      progBar.style.display = "none";
    } else {
      progBar.style.display = "block";
      progBar.className = `phone-progressbar pos-${progressBarPos}`;
    }
  }

  // Layer 5: Caption Preset & Position
  const captionsLayer = document.getElementById("phone-captions-layer");
  if (captionsLayer) {
    ["pos-bottom_safe", "pos-center", "pos-top_safe"].forEach(c => captionsLayer.classList.remove(c));
    captionsLayer.classList.add(`pos-${subtitlePos}`);

    ["preset-neon", "preset-hormozi", "preset-mrbeast", "preset-pill", "preset-minimal", "preset-cyberpunk", "preset-cinematic", "preset-rapid"].forEach(c => captionsLayer.classList.remove(c));
    captionsLayer.classList.add(`preset-${stylePreset}`);
  }

  // Layer 6: Watermark
  const wmTextEl = document.getElementById("canvas-watermark-text");
  if (wmTextEl) wmTextEl.textContent = watermarkText;

  // Layer 7: Safe-Zone Handle
  const shortsHandle = document.getElementById("canvas-shorts-handle");
  if (shortsHandle) shortsHandle.textContent = watermarkText;

  // Gameplay badge text
  const gameBadge = document.getElementById("canvas-gameplay-badge");
  if (gameBadge) {
    const bgNames = {
      minecraft: "Minecraft Parkour",
      subway: "Subway Surfers",
      gta: "GTA Car Stunts",
      auto: "Procedural Background",
    };
    gameBadge.textContent = bgNames[backgroundTheme] || "Gameplay Background";
  }

  // Legend badges
  const layoutBadge = document.getElementById("canvas-layout-badge");
  if (layoutBadge) {
    const layoutNames = {
      split_50_50: "📐 50/50 Split",
      split_70_30: "📐 70/30 Podcast",
      full_blur_bg: "📐 Blurred 16:9",
      full_center_crop: "📐 Full 9:16",
      pip_gameplay: "📐 PiP Reaction",
    };
    layoutBadge.textContent = layoutNames[layoutMode] || layoutMode;
  }

  const presetBadge = document.getElementById("canvas-preset-badge");
  if (presetBadge) {
    const presetNames = {
      neon: "🎨 Neon Pop",
      hormozi: "🎨 Alex Hormozi",
      mrbeast: "🎨 MrBeast Pop",
      pill: "🎨 Pill Box",
      minimal: "🎨 Minimalist",
      cyberpunk: "🎨 Cyberpunk",
      cinematic: "🎨 Cinematic",
      rapid: "⚡ Rapid",
    };
    presetBadge.textContent = presetNames[stylePreset] || stylePreset;
  }

  const lutBadge = document.getElementById("canvas-lut-badge");
  if (lutBadge) {
    lutBadge.textContent = `✨ LUT: ${colorGrading.charAt(0).toUpperCase() + colorGrading.slice(1)}`;
  }

  renderCaptionWords();
}

function renderCaptionWords() {
  const container = document.getElementById("canvas-caption-burst");
  if (!container) return;

  const textTransform = document.getElementById("text-transform-select") ? document.getElementById("text-transform-select").value : "uppercase";
  const words = _samplePhrases[_phraseIndex % _samplePhrases.length];

  container.innerHTML = words.map((w, idx) => {
    let wordText = w;
    if (textTransform === "uppercase") wordText = w.toUpperCase();
    else if (textTransform === "title") wordText = w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
    else if (textTransform === "none") wordText = w;

    const isActive = idx === (_captionWordIndex % words.length);
    return `<span class="word-item ${isActive ? 'word-active' : ''}">${escapeHtml(wordText)}</span>`;
  }).join(" ");
}

function initCaptionAnimationTicker() {
  if (_captionAnimTimer) clearInterval(_captionAnimTimer);
  _captionAnimTimer = setInterval(() => {
    if (!_captionAnimRunning) return;
    _captionWordIndex++;
    const words = _samplePhrases[_phraseIndex % _samplePhrases.length];
    if (_captionWordIndex >= words.length) {
      _captionWordIndex = 0;
      _phraseIndex = (_phraseIndex + 1) % _samplePhrases.length;
    }
    renderCaptionWords();
  }, 750);
}

function toggleCaptionAnimation() {
  _captionAnimRunning = !_captionAnimRunning;
  const btn = document.getElementById("toggle-caption-anim-btn");
  if (btn) {
    btn.textContent = _captionAnimRunning ? "⏸ Pause" : "▶ Animate";
    btn.classList.toggle("active", _captionAnimRunning);
  }
}

function toggleSafeZoneOverlay() {
  const overlay = document.getElementById("phone-safezone-overlay");
  const btn = document.getElementById("toggle-safezone-btn");
  if (overlay) {
    overlay.classList.toggle("visible");
    if (btn) btn.classList.toggle("active", overlay.classList.contains("visible"));
  }
}

function initKeyboardShortcuts() {
  document.addEventListener("keydown", (e) => {
    const isInput = e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA";

    if (e.key === "Escape") {
      closeSettingsModal();
      closeEditJobModal();
      closePreviewModal();
      closeStageModal();
      closeEdgeLoginModal();
    } else if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      submitJobs();
    } else if ((e.ctrlKey || e.metaKey) && e.key === "," && !isInput) {
      e.preventDefault();
      openSettingsModal();
    }
  });
}

// =============================================================================
// Top-Level Navigation Mode Switcher Tabs
// =============================================================================

let _activeMainView = "view-studio";

function initMainViewTabs() {
  const tabs = document.querySelectorAll("#main-view-tabs .view-tab-btn");
  tabs.forEach(tab => {
    tab.addEventListener("click", () => {
      const targetView = tab.getAttribute("data-view");
      if (targetView) switchMainView(targetView);
    });
  });
  const params = new URLSearchParams(location.search);
  const linkedView = `view-${params.get("view")}`;
  if ([...tabs].some(tab => tab.dataset.view === linkedView)) switchMainView(linkedView);
  const settings = params.get("settings");
  if (["youtube", "ai", "style", "storage"].includes(settings)) openSettingsModal(settings);
}

function switchMainView(viewId) {
  _activeMainView = viewId;

  // 1. Update tab button states
  const tabs = document.querySelectorAll("#main-view-tabs .view-tab-btn");
  tabs.forEach(tab => {
    const isTarget = tab.getAttribute("data-view") === viewId;
    tab.classList.toggle("active", isTarget);
    tab.setAttribute("aria-selected", isTarget ? "true" : "false");
  });

  // 2. Toggle view containers
  const views = ["view-studio", "view-research", "view-moneyprinter", "view-analytics", "view-wojak"];
  views.forEach(v => {
    const el = document.getElementById(v);
    if (el) {
      const isTarget = v === viewId;
      el.classList.toggle("active", isTarget);
      el.style.display = isTarget ? "block" : "none";
    }
  });

  // 3. Lazy trigger data refresh based on active view
  if (viewId === "view-research") {
    if (!_trendingVideosCache || _trendingVideosCache.length === 0) {
      scanLiveTrends();
      loadNichePayoutMatrix();
      loadViralMusic();
    }
  } else if (viewId === "view-moneyprinter") {
    refreshMpVoices();
    loadMpTopics();
    updateMpScriptStats();
  } else if (viewId === "view-analytics") {
    refreshAnalytics();
  } else if (viewId === "view-wojak") {
    initWojakStudio();
  }
}

