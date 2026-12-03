// -----------------------------------------------------------------------------
// YouTube Data v3 API & Settings Modal
// -----------------------------------------------------------------------------

async function checkInitialYouTubeAuth() {
  try {
    const res = await fetch("/api/settings/youtube-oauth/status");
    let isAuthorized = false;
    let secretExists = false;
    let hasRefresh = false;
    let oauthState = {};

    if (res.ok) {
      const data = await res.json();
      oauthState = data.oauth_state || {};
      secretExists = Boolean(
        data.client_secret_configured ?? data.client_secret_exists ?? data.has_client_secret
      );
      const tokenExists = Boolean(data.token_configured ?? data.authorized);
      hasRefresh = Boolean(data.has_refresh_token);
      isAuthorized = Boolean(
        (data.authorized !== undefined ? data.authorized : tokenExists) &&
          oauthState.status !== "error"
      );
    } else {
      // Fallback: check /api/settings
      const setRes = await fetch("/api/settings");
      if (setRes.ok) {
        const s = await setRes.json();
        const yt = s.youtube_oauth || s.youtube || {};
        isAuthorized = Boolean(yt.authorized ?? yt.token_configured ?? yt.oauth_authorized);
        secretExists = Boolean(yt.client_secret_configured ?? yt.client_secret_exists);
        hasRefresh = Boolean(yt.has_refresh_token);
        oauthState = yt.oauth_state || {};
      }
    }

    const badge = document.getElementById("yt-api-status-badge");
    const dot = document.getElementById("yt-api-status-dot");
    const label = document.getElementById("yt-api-status-label");
    const banner = document.getElementById("yt-oauth-alert-banner");
    const bannerTitle = document.getElementById("yt-oauth-alert-title");
    const bannerDesc = document.getElementById("yt-oauth-alert-desc");

    if (isAuthorized) {
      if (dot) dot.className = "dot green";
      if (label) label.textContent = "YouTube API: Ready";
      if (badge) {
        badge.style.borderColor = "var(--accent-green)";
        badge.title = hasRefresh
          ? "YouTube Data API v3 OAuth authorized (auto-refresh active)"
          : "YouTube Data API v3 OAuth token authorized";
      }
      if (banner) banner.style.display = "none";
    } else {
      const isErr = oauthState.status === "error";
      if (dot) dot.className = isErr ? "dot red" : "dot yellow";
      if (label) {
        label.textContent = !secretExists
          ? "YouTube API: Not Configured"
          : isErr
          ? "YouTube API: Re-Auth Required"
          : "YouTube API: Needs OAuth";
      }
      if (badge) {
        badge.style.borderColor = isErr ? "var(--accent-red, #ef4444)" : "var(--accent-yellow)";
        badge.title = oauthState.message || "Configure YouTube Data API v3 in Settings";
      }
      if (banner) {
        if (secretExists) {
          banner.style.display = "flex";
          if (bannerTitle) {
            bannerTitle.textContent = isErr
              ? "YouTube OAuth Token Expired or Revoked"
              : "YouTube OAuth Authorization Required";
          }
          if (bannerDesc) {
            bannerDesc.textContent =
              oauthState.message ||
              "Uploads cannot proceed until you re-authorize your Google account.";
          }
        } else {
          banner.style.display = "none";
        }
      }
    }

    // Update Badges inside Settings Modal
    const secretBadge = document.getElementById("badge-client-secret-status");
    const tokenBadge = document.getElementById("badge-oauth-token-status");
    if (secretBadge) {
      if (secretExists) {
        secretBadge.textContent = "✓ client_secret.json found";
        secretBadge.className = "badge status-COMPLETED";
      } else {
        secretBadge.textContent = "❌ client_secret.json missing";
        secretBadge.className = "badge status-FAILED";
      }
    }
    if (tokenBadge) {
      if (isAuthorized) {
        tokenBadge.textContent = hasRefresh
          ? "✓ Authorized (Refresh Active)"
          : "✓ token.json authorized";
        tokenBadge.className = "badge status-COMPLETED";
      } else if (oauthState.status === "running") {
        tokenBadge.textContent = "⏳ Waiting for Sign-In...";
        tokenBadge.className = "badge status-SCHEDULED";
      } else if (oauthState.status === "error") {
        tokenBadge.textContent = "❌ Expired / Revoked";
        tokenBadge.className = "badge status-FAILED";
      } else {
        tokenBadge.textContent = "⚠️ OAuth unauthorized";
        tokenBadge.className = "badge status-SCHEDULED";
      }
    }
  } catch (err) {
    console.debug("YouTube auth status check failed:", err);
  }
}

function openSettingsModal(targetTab) {
  const modal = document.getElementById("settings-modal");
  if (modal) modal.style.display = "flex";
  loadAllSettings();
  checkInitialYouTubeAuth();
  if (targetTab) {
    let tab = targetTab;
    if (tab === "tab-yt-api") tab = "youtube";
    if (tab === "tab-ai-keys") tab = "ai";
    switchSettingsTab(tab);
  }
}

function closeSettingsModal(e) {
  const modal = document.getElementById("settings-modal");
  if (modal) modal.style.display = "none";
}

function switchSettingsTab(tabName) {
  document.querySelectorAll(".settings-tab-btn").forEach(btn => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === tabName);
  });
  document.querySelectorAll(".settings-tab-pane").forEach(pane => {
    pane.classList.toggle("active", pane.id === `tab-pane-${tabName}`);
  });
}

async function loadAllSettings() {
  try {
    const res = await fetch("/api/settings");
    if (!res.ok) return;
    const cfg = await res.json();
    _settingsCache = cfg;

    // 1. YouTube & Upload Tab
    const up = cfg.upload || {};
    const yt = cfg.youtube || {};
    if (document.getElementById("channel-profile-select")) {
      document.getElementById("channel-profile-select").value = up.active_channel_profile || "default";
    }
    if (document.getElementById("setting-category-id")) {
      document.getElementById("setting-category-id").value = up.category_id || "24";
    }
    if (document.getElementById("setting-schedule-strategy")) {
      document.getElementById("setting-schedule-strategy").value = up.schedule_strategy || "local_scheduler";
    }
    if (document.getElementById("setting-playlist-id")) {
      document.getElementById("setting-playlist-id").value = up.playlist_id || "";
    }
    if (document.getElementById("setting-altered-content")) {
      document.getElementById("setting-altered-content").checked = !!up.altered_content;
    }
    if (document.getElementById("setting-link-related-video")) {
      document.getElementById("setting-link-related-video").checked = up.link_related_video !== false;
    }
    if (document.getElementById("setting-auto-pin-comment")) {
      document.getElementById("setting-auto-pin-comment").checked = !!up.auto_pin_comment;
    }
    if (document.getElementById("setting-pin-comment-template") && up.pin_comment_template) {
      document.getElementById("setting-pin-comment-template").value = up.pin_comment_template;
    }
    if (document.getElementById("setting-upload-mode")) {
      document.getElementById("setting-upload-mode").value = up.mode || "local";
    }
    if (document.getElementById("setting-privacy-status")) {
      document.getElementById("setting-privacy-status").value = up.default_privacy_status || "public";
    }
    if (document.getElementById("setting-quota-fallback")) {
      document.getElementById("setting-quota-fallback").value = up.quota_exhausted_fallback || "studio";
    }
    if (document.getElementById("setting-title-template") && up.title_template) {
      document.getElementById("setting-title-template").value = up.title_template;
    }
    if (document.getElementById("setting-desc-template") && up.description_template) {
      document.getElementById("setting-desc-template").value = up.description_template;
    }
    if (document.getElementById("setting-yt-api-key") && yt.api_key) {
      document.getElementById("setting-yt-api-key").placeholder = "•••••••••••••••••••• (Configured)";
    }

    // 2. AI Providers Tab
    const llm = cfg.llm || {};
    const ep = cfg.edit_planner || {};
    if (document.getElementById("setting-active-provider")) {
      document.getElementById("setting-active-provider").value = llm.provider || "local";
    }
    if (document.getElementById("setting-active-model")) {
      document.getElementById("setting-active-model").value = llm.model || "";
    }
    if (document.getElementById("setting-gemini-key") && cfg.gemini_api_key_masked) {
      document.getElementById("setting-gemini-key").placeholder = cfg.gemini_api_key_masked;
    }
    if (document.getElementById("setting-openrouter-key") && cfg.openrouter_api_key_masked) {
      document.getElementById("setting-openrouter-key").placeholder = cfg.openrouter_api_key_masked;
    }
    const sec = cfg.secrets || {};
    if (document.getElementById("setting-eachlabs-key") && (cfg.eachlabs_api_key_masked || sec.eachlabs_api_key_masked)) {
      document.getElementById("setting-eachlabs-key").placeholder = cfg.eachlabs_api_key_masked || sec.eachlabs_api_key_masked;
    }
    if (document.getElementById("setting-pexels-key") && (cfg.pexels_api_key_masked || sec.pexels_api_key_masked)) {
      document.getElementById("setting-pexels-key").placeholder = cfg.pexels_api_key_masked || sec.pexels_api_key_masked;
    }
    if (document.getElementById("setting-pixabay-key") && (cfg.pixabay_api_key_masked || sec.pixabay_api_key_masked)) {
      document.getElementById("setting-pixabay-key").placeholder = cfg.pixabay_api_key_masked || sec.pixabay_api_key_masked;
    }
    if (document.getElementById("setting-local-gguf-path")) {
      document.getElementById("setting-local-gguf-path").value = llm.local_gguf_path || "";
    }
    if (document.getElementById("setting-edit-planner-toggle")) {
      document.getElementById("setting-edit-planner-toggle").checked = ep.enabled !== false;
    }

    // 3. Subtitles & Pacing Tab
    const subs = cfg.subtitles || {};
    const brand = cfg.branding || {};
    const audio = cfg.audio_mastering || {};
    const jd = cfg.job_defaults || {};
    const sched = cfg.scheduler || {};

    if (document.getElementById("setting-style-preset")) {
      document.getElementById("setting-style-preset").value = subs.style_preset || "neon";
    }
    if (document.getElementById("setting-words-per-burst")) {
      document.getElementById("setting-words-per-burst").value = subs.words_per_burst || 3;
    }
    if (document.getElementById("setting-pop-scale")) {
      document.getElementById("setting-pop-scale").value = subs.karaoke_pop_scale || 1.15;
    }
    if (document.getElementById("setting-margin-v")) {
      document.getElementById("setting-margin-v").value = subs.margin_v || 180;
    }

    // Studio framing & branding
    if (document.getElementById("setting-layout-mode")) {
      document.getElementById("setting-layout-mode").value = brand.layout_mode || "split_50_50";
    }
    if (document.getElementById("setting-color-grading")) {
      document.getElementById("setting-color-grading").value = brand.color_grading || "none";
    }
    if (document.getElementById("setting-text-transform")) {
      document.getElementById("setting-text-transform").value = subs.text_transform || "uppercase";
    }
    if (document.getElementById("setting-hook-banner-style")) {
      document.getElementById("setting-hook-banner-style").value = subs.hook_banner_style || "neon_box";
    }
    if (document.getElementById("setting-watermark-text")) {
      document.getElementById("setting-watermark-text").value = brand.watermark_text || "@AutoShorts";
    }
    if (document.getElementById("setting-watermark-pos")) {
      document.getElementById("setting-watermark-pos").value = brand.watermark_position || "top_right";
    }
    if (document.getElementById("setting-watermark-opacity")) {
      document.getElementById("setting-watermark-opacity").value = brand.watermark_opacity !== undefined ? brand.watermark_opacity : 0.85;
    }

    // Audio mastering
    if (document.getElementById("setting-voice-boost")) {
      document.getElementById("setting-voice-boost").checked = audio.voice_boost !== false;
    }
    if (document.getElementById("setting-target-lufs")) {
      document.getElementById("setting-target-lufs").value = audio.target_lufs !== undefined ? audio.target_lufs : -14.0;
    }
    if (document.getElementById("setting-bg-music-volume")) {
      document.getElementById("setting-bg-music-volume").value = audio.bg_music_volume !== undefined ? audio.bg_music_volume : 0.18;
    }
    if (document.getElementById("setting-sfx-enabled")) {
      document.getElementById("setting-sfx-enabled").checked = audio.enable_sfx !== false;
    }

    if (document.getElementById("setting-min-duration")) {
      document.getElementById("setting-min-duration").value = jd.min_duration_seconds || 30;
    }
    if (document.getElementById("setting-max-duration")) {
      document.getElementById("setting-max-duration").value = jd.max_duration_seconds || 55;
    }
    if (document.getElementById("setting-clips-per-video")) {
      document.getElementById("setting-clips-per-video").value = jd.clips_per_video || 1;
    }
    if (document.getElementById("setting-daily-cap")) {
      document.getElementById("setting-daily-cap").value = sched.daily_upload_cap || 50;
    }
    if (document.getElementById("setting-hourly-cap")) {
      document.getElementById("setting-hourly-cap").value = sched.max_per_rolling_hour || 7;
    }
    if (document.getElementById("setting-gap-min")) {
      document.getElementById("setting-gap-min").value = sched.min_gap_minutes || 5;
    }
    if (document.getElementById("setting-gap-max")) {
      document.getElementById("setting-gap-max").value = sched.max_gap_minutes || 25;
    }
    if (document.getElementById("setting-active-start")) {
      document.getElementById("setting-active-start").value = sched.active_hours_start || "08:00";
    }
    if (document.getElementById("setting-active-end")) {
      document.getElementById("setting-active-end").value = sched.active_hours_end || "23:59";
    }
    if (document.getElementById("setting-prevent-sleep")) {
      document.getElementById("setting-prevent-sleep").checked = sched.prevent_sleep !== false;
    }

    // 4. Storage Tab
    const clean = cfg.cleanup || {};
    if (document.getElementById("setting-cleanup-enabled")) {
      document.getElementById("setting-cleanup-enabled").checked = clean.enabled !== false;
    }
    if (document.getElementById("setting-use-recycle-bin")) {
      document.getElementById("setting-use-recycle-bin").checked = clean.use_recycle_bin !== false;
    }
    if (document.getElementById("setting-keep-master-mp4")) {
      document.getElementById("setting-keep-master-mp4").checked = clean.keep_master_mp4 !== false;
    }
    if (document.getElementById("setting-retention-days")) {
      document.getElementById("setting-retention-days").value = clean.keep_final_days !== undefined ? clean.keep_final_days : 30;
    }

    syncPresetCardHighlight();
  } catch (err) {
    console.debug("Error loading settings:", err);
  }
}

async function saveAllSettings() {
  const btn = document.getElementById("save-settings-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Saving...";
  }

  const payload = {
    upload: {
      mode: document.getElementById("setting-upload-mode").value,
      default_privacy_status: document.getElementById("setting-privacy-status").value,
      quota_exhausted_fallback: document.getElementById("setting-quota-fallback").value,
      title_template: document.getElementById("setting-title-template").value,
      description_template: document.getElementById("setting-desc-template").value,
      active_channel_profile: document.getElementById("channel-profile-select") ? document.getElementById("channel-profile-select").value : "default",
      category_id: document.getElementById("setting-category-id") ? document.getElementById("setting-category-id").value : "24",
      schedule_strategy: document.getElementById("setting-schedule-strategy") ? document.getElementById("setting-schedule-strategy").value : "local_scheduler",
      playlist_id: document.getElementById("setting-playlist-id") ? (document.getElementById("setting-playlist-id").value.trim() || null) : null,
      altered_content: document.getElementById("setting-altered-content") ? document.getElementById("setting-altered-content").checked : false,
      link_related_video: document.getElementById("setting-link-related-video") ? document.getElementById("setting-link-related-video").checked : true,
      auto_pin_comment: document.getElementById("setting-auto-pin-comment") ? document.getElementById("setting-auto-pin-comment").checked : false,
      pin_comment_template: document.getElementById("setting-pin-comment-template") ? document.getElementById("setting-pin-comment-template").value : "📌 Watch the full video by {channel}: {video_url}",
    },
    llm: {
      provider: document.getElementById("setting-active-provider").value,
      model: document.getElementById("setting-active-model").value.trim() || null,
      local_gguf_path: document.getElementById("setting-local-gguf-path").value.trim() || null,
    },
    edit_planner: {
      enabled: document.getElementById("setting-edit-planner-toggle").checked,
      model: null,
    },
    subtitles: {
      style_preset: document.getElementById("setting-style-preset").value,
      words_per_burst: parseInt(document.getElementById("setting-words-per-burst").value, 10),
      karaoke_pop_scale: parseFloat(document.getElementById("setting-pop-scale").value),
      margin_v: parseInt(document.getElementById("setting-margin-v").value, 10),
      text_transform: document.getElementById("setting-text-transform") ? document.getElementById("setting-text-transform").value : "uppercase",
      hook_banner_style: document.getElementById("setting-hook-banner-style") ? document.getElementById("setting-hook-banner-style").value : "neon_box",
    },
    branding: {
      layout_mode: document.getElementById("setting-layout-mode") ? document.getElementById("setting-layout-mode").value : "split_50_50",
      color_grading: document.getElementById("setting-color-grading") ? document.getElementById("setting-color-grading").value : "none",
      watermark_text: document.getElementById("setting-watermark-text") ? (document.getElementById("setting-watermark-text").value.trim() || "@AutoShorts") : "@AutoShorts",
      watermark_position: document.getElementById("setting-watermark-pos") ? document.getElementById("setting-watermark-pos").value : "top_right",
      watermark_opacity: document.getElementById("setting-watermark-opacity") ? parseFloat(document.getElementById("setting-watermark-opacity").value) : 0.85,
    },
    audio_mastering: {
      voice_boost: document.getElementById("setting-voice-boost") ? document.getElementById("setting-voice-boost").checked : true,
      target_lufs: document.getElementById("setting-target-lufs") ? parseFloat(document.getElementById("setting-target-lufs").value) : -14.0,
      bg_music_volume: document.getElementById("setting-bg-music-volume") ? parseFloat(document.getElementById("setting-bg-music-volume").value) : 0.18,
      enable_sfx: document.getElementById("setting-sfx-enabled") ? document.getElementById("setting-sfx-enabled").checked : true,
    },
    job_defaults: {
      min_duration_seconds: parseInt(document.getElementById("setting-min-duration").value, 10),
      max_duration_seconds: parseInt(document.getElementById("setting-max-duration").value, 10),
      clips_per_video: parseInt(document.getElementById("setting-clips-per-video").value, 10),
    },
    scheduler: {
      daily_upload_cap: parseInt(document.getElementById("setting-daily-cap").value, 10),
      max_per_rolling_hour: parseInt(document.getElementById("setting-hourly-cap").value, 10),
      min_gap_minutes: parseInt(document.getElementById("setting-gap-min").value, 10),
      max_gap_minutes: parseInt(document.getElementById("setting-gap-max").value, 10),
      active_hours_start: document.getElementById("setting-active-start").value,
      active_hours_end: document.getElementById("setting-active-end").value,
      prevent_sleep: document.getElementById("setting-prevent-sleep").checked,
    },
    cleanup: {
      enabled: document.getElementById("setting-cleanup-enabled").checked,
      use_recycle_bin: document.getElementById("setting-use-recycle-bin").checked,
      keep_master_mp4: document.getElementById("setting-keep-master-mp4").checked,
      keep_final_days: parseInt(document.getElementById("setting-retention-days").value, 10),
    },
  };

  const ytKey = document.getElementById("setting-yt-api-key").value.trim();
  if (ytKey) {
    payload.youtube = { api_key: ytKey };
  }
  const geminiKey = document.getElementById("setting-gemini-key").value.trim();
  if (geminiKey) {
    payload.gemini_api_key = geminiKey;
  }
  const orKey = document.getElementById("setting-openrouter-key").value.trim();
  if (orKey) {
    payload.openrouter_api_key = orKey;
  }
  const eachlabsKey = document.getElementById("setting-eachlabs-key") ? document.getElementById("setting-eachlabs-key").value.trim() : "";
  if (eachlabsKey) {
    payload.eachlabs_api_key = eachlabsKey;
  }
  const pexelsKey = document.getElementById("setting-pexels-key") ? document.getElementById("setting-pexels-key").value.trim() : "";
  if (pexelsKey) {
    payload.pexels_api_key = pexelsKey;
  }
  const pixabayKey = document.getElementById("setting-pixabay-key") ? document.getElementById("setting-pixabay-key").value.trim() : "";
  if (pixabayKey) {
    payload.pixabay_api_key = pixabayKey;
  }

  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (res.ok) {
      showToast("✓ Settings successfully saved!");
      closeSettingsModal();
      refreshHealth();
      refreshQuota();
    } else {
      const err = await res.json();
      showToast("Failed to save settings: " + (err.detail || "Server error"));
    }
  } catch (err) {
    showToast("Network error saving settings: " + err);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "💾 Save All Settings";
    }
  }
}

// -----------------------------------------------------------------------------
// YouTube Client Secret & OAuth Flow
// -----------------------------------------------------------------------------

function handleClientSecretFileSelect(e) {
  const file = e.target.files[0];
  if (!file) return;

  const reader = new FileReader();
  reader.onload = (event) => {
    const content = event.target.result;
    document.getElementById("yt-secret-raw-textarea").value = content;
    saveClientSecretRaw();
  };
  reader.readAsText(file);
}

async function saveClientSecretRaw() {
  const raw = document.getElementById("yt-secret-raw-textarea").value.trim();
  const feedback = document.getElementById("yt-oauth-feedback");
  if (!raw) {
    if (feedback) feedback.textContent = "Paste raw client_secret.json or select file first.";
    return;
  }

  try {
    JSON.parse(raw); // validate JSON syntax
  } catch (err) {
    if (feedback) feedback.textContent = "Invalid JSON format: " + err;
    return;
  }

  if (feedback) feedback.textContent = "Saving client_secret.json...";

  try {
    const res = await fetch("/api/settings/youtube-client-secret", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: raw }),
    });

    if (res.ok) {
      const data = await res.json();
      if (feedback) feedback.textContent = "✓ Client secret saved successfully!";
      showToast("Saved client_secret.json to data/!");
      checkInitialYouTubeAuth();
    } else {
      const err = await res.json();
      if (feedback) feedback.textContent = "Error: " + (err.detail || "Save failed");
    }
  } catch (err) {
    if (feedback) feedback.textContent = "Network error: " + err;
  }
}

async function triggerYouTubeOAuth() {
  const btn = document.getElementById("yt-oauth-authorize-btn");
  const feedback = document.getElementById("yt-oauth-feedback");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Starting OAuth...";
  }
  if (feedback) feedback.textContent = "Preparing Google OAuth 2.0 session...";

  try {
    const res = await fetch("/api/settings/youtube-oauth", { method: "POST" });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      if (feedback) feedback.textContent = "OAuth error: " + (err.detail || "Failed to start OAuth");
      return;
    }

    const data = await res.json();
    const authUrl = data.authorization_url;
    if (authUrl) {
      window.open(authUrl, "_blank", "noopener");
      if (feedback) {
        feedback.textContent = "";
        const msg = document.createElement("span");
        msg.textContent = "Waiting for Google sign-in... ";
        const link = document.createElement("a");
        link.href = authUrl;
        link.target = "_blank";
        link.rel = "noopener";
        link.textContent = "Click here to open Google Sign-In";
        link.style.color = "var(--accent-blue, #60a5fa)";
        link.style.textDecoration = "underline";
        feedback.append(msg, link);
      }
    } else if (feedback) {
      feedback.textContent = data.message || "Waiting for Google OAuth sign-in...";
    }

    checkInitialYouTubeAuth();
    startYouTubeOAuthPolling();
  } catch (err) {
    if (feedback) feedback.textContent = "Error: " + err;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔗 Authorize YouTube Account (OAuth 2.0)";
    }
  }
}

function startYouTubeOAuthPolling() {
  if (_oauthPollTimer) clearInterval(_oauthPollTimer);
  _oauthPollTimer = setInterval(async () => {
    try {
      const res = await fetch("/api/settings/youtube-oauth/status");
      if (!res.ok) return;
      const data = await res.json();
      const stateStatus = data.oauth_state && data.oauth_state.status;
      const isDoneAuthorized =
        stateStatus === "authorized" || (Boolean(data.authorized) && stateStatus !== "running");

      if (isDoneAuthorized) {
        clearInterval(_oauthPollTimer);
        _oauthPollTimer = null;
        const feedback = document.getElementById("yt-oauth-feedback");
        if (feedback) {
          feedback.textContent = "✓ YouTube Account Authorized Successfully!";
          feedback.style.color = "var(--accent-green, #4ade80)";
        }
        showToast("✓ YouTube Account Authorized!");
        checkInitialYouTubeAuth();
        if (typeof fetchSchedulerStatus === "function") fetchSchedulerStatus();
        if (typeof fetchJobs === "function") fetchJobs();
      } else if (stateStatus === "error") {
        clearInterval(_oauthPollTimer);
        _oauthPollTimer = null;
        const feedback = document.getElementById("yt-oauth-feedback");
        const errText =
          (data.oauth_state && (data.oauth_state.error || data.oauth_state.message)) ||
          "Authorization failed";
        if (feedback) {
          feedback.textContent = "❌ " + errText;
          feedback.style.color = "var(--accent-red, #f87171)";
        }
        checkInitialYouTubeAuth();
      }
    } catch (e) {}
  }, 1500);
}

// -----------------------------------------------------------------------------
// AI Provider Test & Model Resolution
// -----------------------------------------------------------------------------

async function testProviderApi(provider) {
  const keyInput = provider === "gemini"
    ? document.getElementById("setting-gemini-key")
    : document.getElementById("setting-openrouter-key");

  const feedback = provider === "gemini"
    ? document.getElementById("gemini-test-feedback")
    : document.getElementById("openrouter-test-feedback");

  const dropdownWrap = provider === "gemini"
    ? document.getElementById("gemini-model-select-wrap")
    : document.getElementById("openrouter-model-select-wrap");

  const select = provider === "gemini"
    ? document.getElementById("gemini-model-select")
    : document.getElementById("openrouter-model-select");

  const apiKey = keyInput ? keyInput.value.trim() : "";
  if (feedback) feedback.textContent = `Testing ${provider} connection & fetching models...`;

  try {
    const res = await fetch("/api/settings/test-provider", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider: provider, api_key: apiKey || null }),
    });

    if (!res.ok) {
      const err = await res.json();
      if (feedback) feedback.textContent = "Connection test failed: " + (err.detail || "Server error");
      return;
    }

    const data = await res.json();
    const models = data.models || [];
    if (feedback) feedback.textContent = `✓ Connected! Found ${models.length} model(s).`;
    showToast(`✓ Fetched ${models.length} models for ${provider}`);

    if (models.length > 0 && select && dropdownWrap) {
      select.innerHTML = '<option value="">-- Choose Live Model --</option>' +
        models.map(m => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join("");
      dropdownWrap.style.display = "block";
    }
  } catch (err) {
    if (feedback) feedback.textContent = "Error testing provider: " + err;
  }
}

function applySelectedModel(provider) {
  const select = provider === "gemini"
    ? document.getElementById("gemini-model-select")
    : document.getElementById("openrouter-model-select");

  if (select && select.value) {
    const modelInput = document.getElementById("setting-active-model");
    if (modelInput) modelInput.value = select.value;
    const providerSelect = document.getElementById("setting-active-provider");
    if (providerSelect) providerSelect.value = provider;
    showToast(`Selected model: ${select.value}`);
  }
}

function handleActiveProviderChange() {
  const provider = document.getElementById("setting-active-provider").value;
  const modelInput = document.getElementById("setting-active-model");
  if (modelInput && !modelInput.value) {
    modelInput.placeholder = `${provider} default (Auto-Resolve)`;
  }
}

// -----------------------------------------------------------------------------
// Subtitle Style Presets UI
// -----------------------------------------------------------------------------

function selectPresetOption(preset) {
  const select = document.getElementById("setting-style-preset");
  if (select) {
    select.value = preset;
    syncPresetCardHighlight();
  }
}

function syncPresetCardHighlight() {
  const select = document.getElementById("setting-style-preset");
  if (!select) return;
  const val = select.value || "neon";

  ["neon", "hormozi", "mrbeast", "pill", "minimal", "cyberpunk", "cinematic", "rapid"].forEach(p => {
    const card = document.getElementById(`preset-card-${p}`);
    if (card) {
      card.classList.toggle("active", p === val);
    }
  });

  const mainPreset = document.getElementById("style-preset-select");
  if (mainPreset && mainPreset.value !== val) {
    mainPreset.value = val;
  }

  syncCaptionCards();
  updatePhoneCanvasPreview();
}

function togglePasswordInput(inputId, btn) {
  const input = document.getElementById(inputId);
  if (!input) return;
  if (input.type === "password") {
    input.type = "text";
    if (btn) btn.textContent = "🔒";
  } else {
    input.type = "password";
    if (btn) btn.textContent = "👁️";
  }
}

// -----------------------------------------------------------------------------
// Edge YouTube Studio Automation
// -----------------------------------------------------------------------------

let _edgeLoginPollTimer = null;

async function checkInitialEdgeAuth() {
  try {
    const res = await fetch("/api/auth/edge-login/status");
    if (!res.ok) return;
    const data = await res.json();
    if (data.signed_in || data.status === "signed_in") {
      updateEdgeButtonState(true, data.channel_name);
    }
  } catch (err) {
    console.debug("Initial edge auth check failed:", err);
  }
}

function updateEdgeButtonState(isSignedIn, channelName) {
  const btn = document.getElementById("edge-login-btn");
  if (!btn) return;
  if (isSignedIn) {
    btn.textContent = "✓ Edge Signed In";
    btn.title = `Authenticated with YouTube Studio${channelName ? ` (${channelName})` : ""}`;
    btn.classList.remove("btn-secondary");
    btn.classList.add("btn-success");
  } else {
    btn.textContent = "🔑 Edge Sign-In";
    btn.title = "Sign into YouTube Studio via Microsoft Edge";
    btn.classList.remove("btn-success");
    btn.classList.add("btn-secondary");
  }
}

function openEdgeLoginModal() {
  const modal = document.getElementById("edge-login-modal");
  const spinner = document.getElementById("edge-status-spinner");
  const badge = document.getElementById("edge-live-status-badge");
  const dot = document.getElementById("edge-status-dot");
  const statusText = document.getElementById("edge-status-text");
  const errorBox = document.getElementById("edge-login-error");
  const verifyBtn = document.getElementById("edge-check-status-btn");

  if (errorBox) errorBox.style.display = "none";
  if (spinner) spinner.textContent = "🌐";
  if (badge) {
    badge.style.display = "inline-flex";
    badge.style.backgroundColor = "";
    badge.style.borderColor = "";
    badge.style.color = "";
  }
  if (dot) dot.className = "dot yellow";
  if (statusText) statusText.textContent = "Opening Microsoft Edge... Please log in to your Google Account.";
  if (verifyBtn) {
    verifyBtn.disabled = false;
    verifyBtn.textContent = "🔍 Check Login Status";
  }

  if (modal) modal.style.display = "flex";
}

function closeEdgeLoginModal(e) {
  stopEdgeLoginPolling();
  const modal = document.getElementById("edge-login-modal");
  if (modal) modal.style.display = "none";
}

function startEdgeLoginPolling() {
  stopEdgeLoginPolling();
  pollEdgeLoginStatus();
  _edgeLoginPollTimer = setInterval(pollEdgeLoginStatus, 2000);
}

function stopEdgeLoginPolling() {
  if (_edgeLoginPollTimer) {
    clearInterval(_edgeLoginPollTimer);
    _edgeLoginPollTimer = null;
  }
}

async function pollEdgeLoginStatus() {
  try {
    const res = await fetch("/api/auth/edge-login/status");
    if (!res.ok) return;
    const data = await res.json();
    handleEdgeStatusUpdate(data);
  } catch (err) {
    console.debug("Error polling edge login status:", err);
  }
}

function handleEdgeStatusUpdate(data) {
  const status = data.status;
  const spinner = document.getElementById("edge-status-spinner");
  const badge = document.getElementById("edge-live-status-badge");
  const dot = document.getElementById("edge-status-dot");
  const statusText = document.getElementById("edge-status-text");
  const errorBox = document.getElementById("edge-login-error");
  const errorMsg = document.getElementById("edge-error-message");

  if (status === "signed_in" || data.signed_in === true) {
    stopEdgeLoginPolling();
    const chName = data.channel_name || "Active Creator";
    if (spinner) spinner.textContent = "✅";
    if (dot) dot.className = "dot green";
    if (badge) {
      badge.style.display = "inline-flex";
      badge.style.backgroundColor = "rgba(63, 185, 80, 0.2)";
      badge.style.borderColor = "var(--accent-green)";
      badge.style.color = "var(--accent-green)";
    }
    if (statusText) {
      statusText.textContent = `✓ Successfully Authenticated as YouTube Studio Creator! (${chName})`;
    }
    updateEdgeButtonState(true, chName);
    showToast("✓ Successfully Authenticated as YouTube Studio Creator!");

    setTimeout(() => {
      closeEdgeLoginModal();
    }, 1800);
  } else if (status === "error") {
    stopEdgeLoginPolling();
    if (spinner) spinner.textContent = "❌";
    if (badge) badge.style.display = "none";
    if (errorBox) {
      errorBox.style.display = "block";
      if (errorMsg) errorMsg.textContent = data.error || data.message || "An error occurred during Edge sign-in session.";
    }
  } else if (status === "not_signed_in") {
    stopEdgeLoginPolling();
    if (spinner) spinner.textContent = "⚠️";
    if (dot) dot.className = "dot yellow";
    if (statusText) {
      statusText.textContent = data.message || "Edge closed before sign-in completed.";
    }
  } else if (status === "running") {
    if (spinner) spinner.textContent = "⏳";
    if (dot) dot.className = "dot yellow";
    if (statusText) {
      statusText.textContent = data.message || "Edge browser window opened on your screen. Waiting for sign-in...";
    }
  }
}

async function checkEdgeLoginNow() {
  const verifyBtn = document.getElementById("edge-check-status-btn");
  const statusText = document.getElementById("edge-status-text");
  if (verifyBtn) {
    verifyBtn.disabled = true;
    verifyBtn.textContent = "Checking...";
  }
  if (statusText) statusText.textContent = "Verifying YouTube Studio session...";
  try {
    const res = await fetch("/api/auth/edge-login/status");
    if (res.ok) {
      const data = await res.json();
      handleEdgeStatusUpdate(data);
      if (data.status !== "signed_in" && !data.signed_in) {
        showToast("Studio session not detected yet. Sign in completely in Edge.");
      }
    }
  } catch (err) {
    showToast("Verification check error: " + err);
  } finally {
    if (verifyBtn) {
      verifyBtn.disabled = false;
      verifyBtn.textContent = "🔍 Check Login Status";
    }
  }
}

async function triggerEdgeLogin() {
  openEdgeLoginModal();
  showToast("Launching Microsoft Edge sign-in session...");
  try {
    const res = await fetch("/api/auth/edge-login", { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      const msg = err.detail || "Failed to launch Edge login session.";
      const errorBox = document.getElementById("edge-login-error");
      const errorMsg = document.getElementById("edge-error-message");
      if (errorBox) errorBox.style.display = "block";
      if (errorMsg) errorMsg.textContent = msg;
      return;
    }
    const data = await res.json();
    showToast(data.message || "Edge sign-in session opened!");
  } catch (err) {
    const errorBox = document.getElementById("edge-login-error");
    const errorMsg = document.getElementById("edge-error-message");
    if (errorBox) errorBox.style.display = "block";
    if (errorMsg) errorMsg.textContent = "Network error: " + err;
    return;
  }

  startEdgeLoginPolling();
}

// -----------------------------------------------------------------------------
// Gameplay Backgrounds Management
// -----------------------------------------------------------------------------

async function refreshBackgrounds() {
  try {
    const res = await fetch("/api/backgrounds");
    if (!res.ok) return;
    const data = await res.json();
    const inv = data.inventory || {};
    const mc = inv.minecraft ? inv.minecraft.length : (data.minecraft || 0);
    const subway = inv.subway ? inv.subway.length : (data.subway || 0);
    const indicator = document.getElementById("bg-clips-indicator");
    if (indicator) {
      indicator.textContent = `Minecraft: ${mc} clips | Subway Surfers: ${subway} clips`;
    }
  } catch (err) {
    console.debug("Backgrounds refresh error:", err);
  }
}

async function downloadFreeGameplayClips() {
  const btn = document.getElementById("download-bg-btn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Downloading Clips...";
  }
  showToast("Downloading free gameplay background clips...");
  try {
    const res = await fetch("/api/backgrounds/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ categories: ["minecraft", "subway"] }),
    });
    if (!res.ok) {
      const err = await res.json();
      alert("Download error: " + (err.detail || "Server error"));
      return;
    }
    const data = await res.json();
    showToast(data.message || "Background clips downloaded!");
    setTimeout(refreshBackgrounds, 1500);
    setTimeout(refreshBackgrounds, 4000);
  } catch (err) {
    alert("Network error: " + err);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "📥 Auto-Download Free Gameplay Clips";
    }
  }
}

function handleBgDragOver(e) {
  e.preventDefault();
  e.stopPropagation();
  const dz = document.getElementById("bg-dropzone");
  if (dz) dz.classList.add("dragover");
}

function handleBgDragLeave(e) {
  e.preventDefault();
  e.stopPropagation();
  const dz = document.getElementById("bg-dropzone");
  if (dz) dz.classList.remove("dragover");
}

function handleBgDrop(e) {
  e.preventDefault();
  e.stopPropagation();
  const dz = document.getElementById("bg-dropzone");
  if (dz) dz.classList.remove("dragover");

  const files = e.dataTransfer.files;
  if (files && files.length > 0) {
    uploadBackgroundFiles(files);
  }
}

function handleBgFileSelect(e) {
  const files = e.target.files;
  if (files && files.length > 0) {
    uploadBackgroundFiles(files);
  }
}

async function uploadBackgroundFiles(files) {
  const catSelect = document.getElementById("bg-upload-category");
  const category = (catSelect && catSelect.value) ? catSelect.value : "minecraft";
  const feedback = document.getElementById("bg-upload-feedback");
  if (feedback) feedback.textContent = `Uploading ${files.length} file(s)...`;

  let uploadedCount = 0;
  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    const formData = new FormData();
    formData.append("file", file);
    formData.append("category", category);

    try {
      const res = await fetch(`/api/backgrounds/upload?category=${encodeURIComponent(category)}`, {
        method: "POST",
        body: formData,
      });
      if (res.ok) {
        uploadedCount++;
      } else {
        const err = await res.json();
        showToast(`Failed to upload ${file.name}: ${err.detail || 'Error'}`);
      }
    } catch (err) {
      showToast(`Upload error for ${file.name}: ${err}`);
    }
  }

  if (feedback) {
    feedback.textContent = `Uploaded ${uploadedCount}/${files.length} clip(s) to ${category}!`;
    setTimeout(() => { feedback.textContent = ""; }, 4000);
  }
  showToast(`Uploaded ${uploadedCount} clip(s) to ${category}`);
  refreshBackgrounds();
}

async function copySparkPrompt() {
  try {
    const res = await fetch("/api/spark/prompts");
    if (!res.ok) {
      showToast("Failed to fetch Spark prompt template");
      return;
    }
    const data = await res.json();
    await copyToClipboard(data.prompt);
    showToast("Copied Spark Skill prompt to clipboard!");
  } catch (err) {
    showToast("Error copying prompt: " + err);
  }
}

function openPreview(jobId, title) {
  const modal = document.getElementById("preview-modal");
  const video = document.getElementById("modal-video");
  const modalTitle = document.getElementById("modal-title");
  const dlBtn = document.getElementById("modal-download");

  if (modalTitle) modalTitle.textContent = decodeURIComponent(title);
  if (video) {
    video.pause();
    video.src = `/api/video/${jobId}/preview`;
    video.load();
    video.setAttribute("playsinline", "");
    video.setAttribute("webkit-playsinline", "");
    video.muted = true; // Required by Safari for autoplay
    const playPromise = video.play();
    if (playPromise !== undefined) {
      playPromise.catch((err) => {
        console.debug("Video autoplay prevented by browser policy:", err);
      });
    }
  }
  if (dlBtn) dlBtn.href = `/api/video/${jobId}/master`;

  if (modal) modal.style.display = "flex";
}

function closePreviewModal(e) {
  const modal = document.getElementById("preview-modal");
  const video = document.getElementById("modal-video");
  if (video) {
    video.pause();
    video.src = "";
  }
  if (modal) modal.style.display = "none";
}

function refreshDashboard() {
  refreshHealth();
  refreshQuota();
  refreshScheduler();
  refreshJobs();
  refreshBackgrounds();
  refreshSchedulerSlots();
  checkInitialYouTubeAuth();
}

function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

