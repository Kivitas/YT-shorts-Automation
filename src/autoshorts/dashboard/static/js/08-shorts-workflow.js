// Source, campaign setup, and YouTube handoff for Shorts Studio.
let shortsCampaigns = [];
let shortsCampaignDraftId = null;
let shortsAttachedMedia = null;
let shortsReviewId = null;
let shortsReviewRevision = null;
let shortsPublishRequest = 0;
let shortsPublishSelection = "";
let shortsPublishListKey = "";
let shortsBatchRunning = false;
let shortsChatMessages = [];
let shortsLegacyLayout = "split_50_50";

const shortsElement = id => document.getElementById(id);
const shortsValue = id => shortsElement(id).value.trim();
const shortsSplit = value => [...new Set(value.split(/[,\s]+/).map(item => item.trim()).filter(Boolean))];
const shortsTagList = (value, prefix) => shortsSplit(value).map(item => prefix + item.replace(/^[@#]+/, ""));
const shortsSourceLayouts = ["full_center_crop", "full_blur_bg"];

function shortsStatus(id, message = "", error = false) {
  const target = shortsElement(id);
  target.textContent = message;
  target.dataset.error = String(error);
}

async function shortsRequest(path, method = "GET", payload) {
  const options = { method };
  if (payload instanceof FormData) {
    options.body = payload;
  } else if (payload !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const details = Array.isArray(data.detail) ? data.detail.map(item => item.msg).join("; ") : data.detail;
    throw new Error(details || data.error || `Request failed (${response.status})`);
  }
  return data;
}

function shortsNode(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function shortsButton(label, onClick, primary = false) {
  const button = shortsNode("button", label, primary ? "btn btn-primary" : "btn btn-secondary");
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

function shortsLink(label, url, hosts = []) {
  const link = shortsNode("a", label, "btn btn-secondary");
  let target;
  try {
    target = new URL(url, window.location.origin);
  } catch {
    return null;
  }
  if (hosts.length) {
    if (target.protocol !== "https:" || !hosts.includes(target.hostname)) return null;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
  } else if (target.origin !== window.location.origin || !url.startsWith("/api/")) {
    return null;
  }
  link.href = target.href;
  return link;
}

function selectShortsStep(step, focus = false) {
  shortsElement("view-studio").dataset.shortsStep = step;
  document.querySelectorAll("[data-studio-step]").forEach(button => {
    if (button.dataset.studioStep === step) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });
  if (step !== "review") shortsElement("shorts-review-video").pause();
  if (step === "publish") {
    shortsSyncPublishJobs(_jobsCache);
    loadShortsPublish();
    refreshShortsBatch();
  }
  if (focus) shortsElement({ source: "links-input", review: "shorts-review-title", publish: "shorts-publish-title" }[step]).focus();
}

function selectedShortsCampaign() {
  return shortsCampaigns.find(campaign => campaign.id === shortsValue("shorts-campaign-select"));
}

function selectedShortsSource() {
  return selectedShortsCampaign()?.sources?.find(source => source.id === shortsValue("shorts-approved-source"));
}

function shortsCampaignRules(campaign) {
  if (!campaign) return "";
  const rules = [campaign.name, "Regular YouTube Short"];
  if (campaign.required_mentions?.length) rules.push(`Mentions: ${campaign.required_mentions.join(" ")}`);
  if (campaign.required_hashtags?.length) rules.push(`Hashtags: ${campaign.required_hashtags.join(" ")}`);
  if (campaign.disclosure === "hashtag") rules.push(`Disclosure: ${campaign.disclosure_hashtag || "#ad"}`);
  if (campaign.disclosure === "paid_promotion") rules.push("YouTube paid-promotion label required");
  if (campaign.require_collaboration) rules.push("Creator invite required");
  if (campaign.allow_collaborators === false) rules.push("Creator invites disabled by campaign");
  if (campaign.brief) rules.push(campaign.brief);
  return rules.filter(Boolean).join(" · ");
}

function shortsIsFrameShare(url) {
  try {
    const host = new URL(url).hostname;
    return host === "f.io" || host === "frame.io" || host.endsWith(".frame.io");
  } catch {
    return false;
  }
}

function shortsSourceNeedsFile(source) {
  if (!source || source.media_id) return false;
  try {
    const host = new URL(source.url).hostname;
    return host !== "youtu.be" && host !== "youtube.com" && !host.endsWith(".youtube.com");
  } catch {
    return true;
  }
}

function shortsUpdateSource() {
  const source = selectedShortsSource();
  const selectedMedia = shortsAttachedMedia || source?.media_id;
  shortsElement("links-input").disabled = Boolean(source || selectedMedia);
  shortsElement("preview-links-btn").disabled = Boolean(source || selectedMedia);
  if (shortsSourceNeedsFile(source) && !shortsAttachedMedia) {
    shortsElement("shorts-local-source").open = true;
    shortsElement("shorts-source-message").textContent = shortsIsFrameShare(source.url)
      ? "Attach the video downloaded with permission from Frame.io."
      : "Attach the authorized video file for this source link.";
  } else if (source) {
    const range = source.allowed_start != null || source.allowed_end != null
      ? ` Allowed range: ${source.allowed_start ?? 0}s to ${source.allowed_end == null ? "end" : `${source.allowed_end}s`}.`
      : "";
    shortsElement("shorts-source-message").textContent = `Using the approved source.${range}`;
  } else {
    shortsElement("shorts-source-message").textContent = "You can also paste a YouTube link that matches an approved source.";
  }
  shortsElement("shorts-remove-source").hidden = !shortsAttachedMedia;
}

function shortsSetupCampaign() {
  const campaign = selectedShortsCampaign();
  const sourceSelect = shortsElement("shorts-approved-source");
  sourceSelect.replaceChildren(new Option("Choose an approved source", ""));
  for (const source of campaign?.sources || []) {
    const label = source.title || (shortsIsFrameShare(source.url) ? "Frame.io source" : source.media_id ? "Authorized video file" : "YouTube source");
    sourceSelect.add(new Option(label, source.id));
  }
  if (campaign?.sources?.length === 1) sourceSelect.value = campaign.sources[0].id;
  const rules = shortsElement("shorts-campaign-rules");
  rules.textContent = shortsCampaignRules(campaign);
  rules.hidden = !campaign;
  shortsElement("shorts-edit-campaign").hidden = !campaign;
  shortsElement("shorts-approved-source-row").hidden = !campaign;
  const collab = shortsElement("shorts-native-collab");
  collab.checked = Boolean(campaign?.require_collaboration);
  collab.disabled = Boolean(campaign?.require_collaboration || campaign?.allow_collaborators === false);
  shortsElement("shorts-override-collab").checked = false;
  shortsElement("shorts-collab-handles").value = "";
  shortsSyncSourceOptions();
  shortsUpdateSource();
}

async function loadShortsCampaigns(selectedId) {
  const select = shortsElement("shorts-campaign-select");
  const id = selectedId ?? select.value;
  const { campaigns } = await shortsRequest("/api/campaigns");
  shortsCampaigns = campaigns || [];
  select.replaceChildren(new Option("Standalone Short", ""));
  shortsCampaigns.forEach(campaign => select.add(new Option(campaign.name, campaign.id)));
  select.value = shortsCampaigns.some(campaign => campaign.id === id) ? id : "";
  shortsSetupCampaign();
}

function shortsSyncSoundFields(prefix) {
  const mode = shortsValue(`${prefix}-sound-mode`);
  shortsElement(`${prefix}-sound-region-row`).hidden = mode !== "recommend";
  shortsElement(`${prefix}-sound-track-row`).hidden = mode !== "manual";
}

function shortsSyncSourceOptions() {
  const campaign = selectedShortsCampaign();
  shortsElement("shorts-override-collab-row").hidden = !campaign || campaign.allow_collaborators === false;
  const override = shortsElement("shorts-override-collab").checked;
  shortsElement("shorts-collab-row").hidden = campaign ? !override : !shortsElement("shorts-native-collab").checked;
  shortsSyncSoundFields("shorts");
  shortsElement("shorts-sound-finish-note").hidden = shortsValue("shorts-sound-mode") === "off";
}

function shortsConstrainLayout() {
  const toggle = shortsElement("shorts-clip-only");
  if (!toggle) return;
  const layout = shortsElement("layout-mode-select");
  const framing = shortsElement("shorts-framing");
  if (shortsSourceLayouts.includes(layout.value)) framing.value = layout.value;
  else {
    shortsLegacyLayout = layout.value || shortsLegacyLayout;
    if (toggle.checked) layout.value = framing.value;
  }
}

function shortsToggleClipOnly() {
  const enabled = shortsElement("shorts-clip-only").checked;
  shortsElement("view-studio").classList.toggle("shorts-clip-only", enabled);
  shortsElement("shorts-framing-row").hidden = !enabled;
  shortsElement("layout-mode-select").value = enabled ? shortsValue("shorts-framing") : shortsLegacyLayout;
  syncLayoutCards();
  updatePhoneCanvasPreview();
}

function shortsCollaboratorToken(collaborator) {
  return collaborator.youtube_handle || collaborator.youtube_channel_id || `name:${collaborator.display_name}`;
}

function shortsCollaboratorList(raw, previous = []) {
  const stored = new Map(previous.map(person => [shortsCollaboratorToken(person).toLowerCase(), person]));
  return raw.split(/[,\n]+/).map(token => token.trim()).filter(Boolean).map(token => {
    if (stored.has(token.toLowerCase())) return stored.get(token.toLowerCase());
    if (/^UC[A-Za-z0-9_-]{22}$/.test(token)) return { display_name: token, youtube_channel_id: token };
    if (/^@[\p{L}\p{N}_.-]{3,30}$/u.test(token)) return { display_name: token, youtube_handle: token };
    throw new Error(`Enter a YouTube handle or channel ID for ${token}. Separate collaborators with commas.`);
  });
}

function shortsSoundPayload(prefix) {
  const mode = shortsValue(`${prefix}-sound-mode`);
  const trackInput = shortsElement(`${prefix}-sound-track`);
  const priorTrack = trackInput.dataset.savedTrack || null;
  const region = shortsValue(`${prefix}-sound-region`).toUpperCase();
  if (region && !/^[A-Z]{2}$/.test(region)) throw new Error("Use a two-letter chart market or leave it blank for global.");
  return {
    native_sound_mode: mode,
    native_sound_track: mode === "manual" ? trackInput.value.trim() || null : mode === "recommend" ? priorTrack : null,
    native_sound_region: mode === "recommend" ? region || null : null,
    native_collaboration: shortsElement(`${prefix}-native-collab`).checked,
  };
}

function shortsSubmitSettings() {
  const campaign = selectedShortsCampaign();
  const source = selectedShortsSource();
  const mediaId = shortsAttachedMedia?.id;
  if (shortsSourceNeedsFile(source) && !mediaId) {
    throw new Error("Attach the authorized video file for this source before generating clips.");
  }
  const clipsOnly = shortsElement("shorts-clip-only").checked;
  const payload = {
    ...shortsSoundPayload("shorts"),
    clips_only: clipsOnly,
    audio_cleanup: shortsValue("shorts-audio-cleanup"),
    clips_per_video: Number(shortsValue("shorts-clip-count") || 1),
  };
  if (campaign) payload.campaign_id = campaign.id;
  if (source) payload.campaign_source_id = source.id;
  if (mediaId) payload.media_id = mediaId;
  const override = shortsElement("shorts-override-collab").checked;
  if ((campaign && override) || (!campaign && payload.native_collaboration)) {
    payload.collaborators = shortsCollaboratorList(shortsValue("shorts-collab-handles"), campaign?.collaborators);
  }
  if (clipsOnly) payload.layout_mode = shortsValue("shorts-framing");
  return { payload, fromApprovedSource: Boolean(source || mediaId), sourceLabel: source?.title || shortsAttachedMedia?.title || "Approved source" };
}

async function shortsUploadMedia(file) {
  const form = new FormData();
  form.append("file", file);
  form.append("authorized", "true");
  return shortsRequest("/api/campaigns/media", "POST", form);
}

async function attachShortsSource() {
  const input = shortsElement("shorts-source-file");
  const file = input.files[0];
  if (!file) return shortsStatus("shorts-file-status", "Choose a source video file first.", true);
  if (!shortsElement("shorts-file-authorized").checked) return shortsStatus("shorts-file-status", "Confirm you have permission to use this source.", true);
  const button = shortsElement("shorts-attach-source");
  button.disabled = true;
  shortsStatus("shorts-file-status", "Importing video…");
  try {
    shortsAttachedMedia = await shortsUploadMedia(file);
    shortsStatus("shorts-file-status", `Attached ${shortsAttachedMedia.title || file.name}.`);
    shortsUpdateSource();
  } catch (error) {
    shortsStatus("shorts-file-status", error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function generateShortsAnimation() {
  const story = shortsValue("shorts-animation-story");
  const status = "shorts-animation-status";
  if (!story) return shortsStatus(status, "Enter a story or slash command and story.", true);
  const button = shortsElement("shorts-generate-animation");
  const preview = shortsElement("shorts-animation-preview");
  const sourceAtStart = shortsAttachedMedia;
  const campaignAtStart = selectedShortsCampaign();
  button.disabled = true;
  preview.hidden = true;
  shortsStatus(status, "Starting animation…");
  try {
    let job = await shortsRequest("/api/animations/story", "POST", {
      story,
      scenes: Number(shortsValue("shorts-animation-scenes")),
    });
    const url = `/api/animations/${encodeURIComponent(job.id)}`;
    while (job.status !== "ready" && job.status !== "failed") {
      shortsStatus(status, job.status === "rendering" ? "Rendering scenes…" : "Planning scenes with your model…");
      await new Promise(resolve => setTimeout(resolve, 1500));
      job = await shortsRequest(url);
    }
    if (job.status === "failed") throw new Error(job.error || "The animation could not be completed.");
    preview.href = `${url}/video`;
    preview.hidden = false;
    if (!campaignAtStart && !selectedShortsCampaign() && shortsAttachedMedia === sourceAtStart) {
      shortsAttachedMedia = job.media;
      shortsUpdateSource();
      shortsStatus(status, "Animation attached. Generate a Short to review and edit it.");
    } else {
      shortsStatus(status, "Animation ready. Open the preview to save it for your campaign or another edit.");
    }
  } catch (error) {
    shortsStatus(status, error.message, true);
  } finally {
    button.disabled = false;
  }
}

function removeShortsSource() {
  shortsAttachedMedia = null;
  shortsElement("shorts-source-file").value = "";
  shortsElement("shorts-file-authorized").checked = false;
  shortsStatus("shorts-file-status");
  shortsUpdateSource();
}

function addShortsCampaignRow(kind, value = {}, focus = false) {
  const template = shortsElement(`campaign-${kind}-template`);
  const row = template.content.firstElementChild.cloneNode(true);
  for (const field of row.querySelectorAll("input:not([type=file]):not([type=checkbox])")) field.value = value[field.name] ?? "";
  row.dataset.recordId = value.id || "";
  row.dataset.mediaId = value.media_id || "";
  const status = row.querySelector("[data-campaign-media-status]");
  if (status && value.media_id) status.textContent = "Authorized file attached.";
  row.querySelector("[data-remove-campaign-row]").addEventListener("click", () => {
    row.remove();
    shortsElement(`campaign-add-${kind}`).focus();
  });
  shortsElement(kind === "source" ? "campaign-sources" : "campaign-collaborators").append(row);
  if (focus) row.querySelector("input").focus();
}

function shortCampaignDisclosureChanged() {
  shortsElement("campaign-disclosure-hashtag-row").hidden = shortsValue("campaign-disclosure") !== "hashtag";
}

function shortCampaignCollaborationChanged() {
  const allowed = shortsElement("campaign-collab-allowed").checked;
  const required = shortsElement("campaign-collab-required");
  required.disabled = !allowed;
  if (!allowed) required.checked = false;
}

function openShortsCampaign(campaign = null) {
  shortsCampaignDraftId = campaign?.id || null;
  const fields = {
    name: campaign?.name,
    provider: campaign?.provider,
    reference: campaign?.external_reference,
    brief: campaign?.brief,
    mentions: campaign?.required_mentions?.join(", "),
    hashtags: campaign?.required_hashtags?.join(", "),
    disclosure: campaign?.disclosure || "none",
    "disclosure-hashtag": campaign?.disclosure_hashtag,
  };
  Object.entries(fields).forEach(([field, value]) => { shortsElement(`campaign-${field}`).value = value || ""; });
  shortsElement("shorts-campaign-dialog-title").textContent = campaign ? `Edit ${campaign.name}` : "New campaign";
  shortsElement("shorts-archive-campaign").hidden = !campaign;
  shortsElement("campaign-collab-allowed").checked = campaign?.allow_collaborators !== false;
  shortsElement("campaign-collab-required").checked = Boolean(campaign?.require_collaboration);
  shortCampaignDisclosureChanged();
  shortCampaignCollaborationChanged();
  shortsElement("campaign-collaborators").replaceChildren();
  shortsElement("campaign-sources").replaceChildren();
  for (const collaborator of campaign?.collaborators || []) addShortsCampaignRow("collaborator", collaborator);
  for (const source of campaign?.sources || []) addShortsCampaignRow("source", source);
  shortsStatus("shorts-campaign-status");
  shortsElement("shorts-campaign-dialog").showModal();
  shortsElement("campaign-name").focus();
}

async function shortsCampaignSources() {
  const sources = [];
  for (const row of shortsElement("campaign-sources").children) {
    const fileInput = row.querySelector("[name=media_file]");
    const file = fileInput.files[0];
    const url = row.querySelector("[name=url]").value.trim();
    if (file) {
      if (!row.querySelector("[name=media_authorized]").checked) throw new Error("Confirm permission for each attached source file.");
      const status = row.querySelector("[data-campaign-media-status]");
      status.textContent = `Importing ${file.name}…`;
      const media = await shortsUploadMedia(file);
      row.dataset.mediaId = media.id;
      fileInput.value = "";
      status.textContent = `Attached ${media.title || file.name}.`;
    }
    if (!url && !row.dataset.mediaId) throw new Error("Add a link or attach an authorized file for each source.");
    const start = row.querySelector("[name=allowed_start]").valueAsNumber;
    const end = row.querySelector("[name=allowed_end]").valueAsNumber;
    if (Number.isFinite(end) && end <= (Number.isFinite(start) ? start : 0)) throw new Error("Allowed end must be after the start.");
    const source = {
      url: url || null,
      title: row.querySelector("[name=title]").value.trim(),
      allowed_start: Number.isFinite(start) ? start : null,
      allowed_end: Number.isFinite(end) ? end : null,
      media_id: row.dataset.mediaId || null,
    };
    if (row.dataset.recordId) source.id = row.dataset.recordId;
    sources.push(source);
  }
  return sources;
}

async function saveShortsCampaign(event) {
  event.preventDefault();
  const button = shortsElement("shorts-save-campaign");
  if (button.disabled) return;
  button.disabled = true;
  shortsStatus("shorts-campaign-status", "Saving campaign…");
  try {
    const collaborators = Array.from(shortsElement("campaign-collaborators").children).map(row => {
      return Object.fromEntries(Array.from(row.querySelectorAll("input")).map(field => [field.name, field.value.trim() || null]));
    });
    const campaign = {
      name: shortsValue("campaign-name"),
      provider: shortsValue("campaign-provider") || "other",
      external_reference: shortsValue("campaign-reference") || null,
      brief: shortsValue("campaign-brief"),
      required_mentions: shortsTagList(shortsValue("campaign-mentions"), "@"),
      required_hashtags: shortsTagList(shortsValue("campaign-hashtags"), "#"),
      disclosure: shortsValue("campaign-disclosure"),
      disclosure_hashtag: shortsValue("campaign-disclosure-hashtag") || "#ad",
      allow_collaborators: shortsElement("campaign-collab-allowed").checked,
      require_collaboration: shortsElement("campaign-collab-required").checked,
      post_type: "short",
      collaborators,
      sources: await shortsCampaignSources(),
    };
    const id = shortsCampaignDraftId;
    const saved = await shortsRequest(id ? `/api/campaigns/${encodeURIComponent(id)}` : "/api/campaigns", id ? "PATCH" : "POST", campaign);
    shortsCampaignDraftId = saved.id;
    await loadShortsCampaigns(saved.id);
    shortsElement("shorts-campaign-dialog").close();
    showToast("Campaign saved.", "success");
  } catch (error) {
    shortsStatus("shorts-campaign-status", error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function archiveShortsCampaign() {
  if (!shortsCampaignDraftId || !window.confirm("Archive this campaign? Existing clips keep their saved campaign details.")) return;
  try {
    await shortsRequest(`/api/campaigns/${encodeURIComponent(shortsCampaignDraftId)}/archive`, "POST");
    await loadShortsCampaigns("");
    shortsElement("shorts-campaign-dialog").close();
    showToast("Campaign archived.", "success");
  } catch (error) {
    shortsStatus("shorts-campaign-status", error.message, true);
  }
}

function shortsJobTitle(job) {
  return job.publish_title || job.clip_title || job.seo_title || job.video_metadata?.title || "Untitled clip";
}

function reviewShort(jobId) {
  const job = _jobsCache.find(item => item.id === jobId);
  if (!job) return;
  shortsReviewId = jobId;
  selectShortsStep("review", true);
  shortsSyncReviewVideo([job]);
}

function shortsSyncReviewVideo(jobs) {
  const job = jobs.find(item => item.id === shortsReviewId);
  if (!shortsReviewId) return;
  const video = shortsElement("shorts-review-video");
  const empty = shortsElement("shorts-review-empty");
  const actions = shortsElement("shorts-review-actions");
  const stale = job?.diagnostics?.studio_review?.rerender_required || job?.diagnostics?.clip_window?.pending;
  if (!job || !(job.rendered_video_path || job.preview_video_path) || stale) {
    if (video.hasAttribute("src")) {
      video.pause();
      video.removeAttribute("src");
      video.load();
    }
    shortsReviewRevision = null;
    video.hidden = true;
    actions.hidden = true;
    empty.hidden = false;
    empty.textContent = "Render the latest changes to preview this clip.";
    return;
  }
  const revision = `${job.id}:${job.rendered_video_path || job.preview_video_path}:${job.updated_at || ""}`;
  if (shortsReviewRevision === revision) return;
  shortsReviewRevision = revision;
  video.muted = false;
  video.src = `/api/video/${encodeURIComponent(job.id)}/preview?rev=${encodeURIComponent(job.updated_at || "")}`;
  video.dataset.landscape = String(job.is_short === false);
  video.hidden = false;
  shortsElement("shorts-review-title").textContent = shortsJobTitle(job);
  shortsElement("shorts-review-edit").hidden = Boolean(job.diagnostics?.professional);
  shortsElement("professional-edit").hidden = !job.diagnostics?.professional;
  empty.hidden = true;
  actions.hidden = false;
}

function shortsSyncPublishJobs(jobs) {
  const list = shortsElement("shorts-publish-job");
  if (!list) return;
  const available = jobs.filter(job => job.rendered_video_path || job.youtube_video_id || job.upload_result?.video_id || job.id === shortsPublishSelection);
  if (!available.some(job => job.id === shortsPublishSelection)) shortsPublishSelection = "";
  const key = JSON.stringify([shortsPublishSelection, ...available.map(job => [job.id, shortsJobTitle(job), job.status])]);
  if (key === shortsPublishListKey) return;
  shortsPublishListKey = key;
  list.replaceChildren();
  for (const job of available) {
    const button = shortsButton(`${shortsJobTitle(job)} · ${job.status.replace(/_/g, " ").toLowerCase()}`, () => {
      shortsPublishSelection = job.id;
      for (const item of list.querySelectorAll("button")) item.setAttribute("aria-pressed", String(item === button));
      loadShortsPublish();
    });
    button.setAttribute("aria-pressed", String(job.id === shortsPublishSelection));
    list.append(button);
  }
  if (!available.length) list.append(shortsNode("p", "Rendered clips will appear here.", "shorts-inline-note"));
}

function openShortsPublish(jobId) {
  shortsPublishSelection = jobId;
  selectShortsStep("publish", true);
}

function shortsBatchScope() {
  return document.querySelector('input[name="shorts-batch-scope"]:checked')?.value || "all";
}

async function refreshShortsBatch() {
  const scope = shortsBatchScope();
  try {
    const data = await shortsRequest(`/api/scheduler/upload-batch?scope=${encodeURIComponent(scope)}`);
    if (scope !== shortsBatchScope()) return;
    shortsElement("shorts-batch-options").textContent = `${data.eligible} eligible · ${data.held} held for review, handoff, or an upload target`;
  } catch (error) {
    shortsElement("shorts-batch-options").textContent = "Queue availability could not be loaded.";
  }
}

async function pushShortsBatch(all) {
  if (shortsBatchRunning) return;
  const status = "shorts-batch-status";
  const scope = shortsBatchScope();
  const count = all ? null : shortsElement("shorts-batch-count").valueAsNumber;
  if (!all && (!Number.isInteger(count) || count < 1)) return shortsStatus(status, "Enter a whole number greater than zero.", true);
  if (!window.confirm(all ? "Push all eligible uploads in this group now?" : `Push up to ${count} eligible uploads now?`)) return;
  shortsBatchRunning = true;
  const buttons = [shortsElement("shorts-batch-push"), shortsElement("shorts-batch-all")];
  buttons.forEach(button => { button.disabled = true; });
  try {
    let batch = await shortsRequest("/api/scheduler/upload-batch", "POST", { scope, count });
    const url = `/api/scheduler/upload-batch/${encodeURIComponent(batch.id)}`;
    while (batch.status === "queued" || batch.status === "running") {
      shortsStatus(status, `${batch.results.length} of ${batch.requested} processed…`);
      await new Promise(resolve => setTimeout(resolve, 1500));
      batch = await shortsRequest(url);
    }
    const sent = batch.results.filter(item => item.status === "dispatched").length;
    const exports = batch.results.filter(item => item.status === "exported").length;
    const skipped = batch.results.filter(item => item.status === "skipped").length;
    const details = [`${sent} of ${batch.requested} dispatched.`];
    if (exports) details.push(`${exports} exported locally.`);
    if (skipped) details.push(`${skipped} skipped.`);
    if (batch.error) details.push(batch.error);
    shortsStatus(status, details.join(" "), Boolean(batch.error));
    await Promise.allSettled([refreshShortsBatch(), refreshJobs(), refreshSchedulerSlots()]);
  } catch (error) {
    shortsStatus(status, error.message, true);
  } finally {
    shortsBatchRunning = false;
    buttons.forEach(button => { button.disabled = false; });
  }
}

function renderShortsChat() {
  const history = shortsElement("shorts-chat-history");
  history.replaceChildren(...shortsChatMessages.map(turn => {
    const entry = shortsNode("article", undefined, `studio-chat-${turn.role}`);
    entry.append(shortsNode("strong", turn.role === "user" ? "You" : "Model"), shortsNode("p", turn.content));
    return entry;
  }));
  history.scrollTop = history.scrollHeight;
  shortsElement("shorts-chat-use-reply").disabled = !shortsChatMessages.some(turn => turn.role === "assistant");
}

async function sendShortsChat() {
  const content = shortsValue("shorts-chat-message");
  if (!content) return;
  const status = "shorts-chat-status";
  const send = shortsElement("shorts-chat-send");
  const clear = shortsElement("shorts-chat-clear");
  send.disabled = clear.disabled = true;
  shortsStatus(status, "Waiting for your model…");
  const turn = { role: "user", content };
  const messages = [...shortsChatMessages, turn].slice(-19);
  while (messages.length > 1 && messages.reduce((total, item) => total + item.content.length, 0) > 24000) messages.shift();
  try {
    const data = await shortsRequest("/api/studio/chat", "POST", { messages });
    shortsChatMessages.push(turn, { role: "assistant", content: data.reply });
    if (shortsValue("shorts-chat-message") === content) shortsElement("shorts-chat-message").value = "";
    renderShortsChat();
    shortsStatus(status);
  } catch (error) {
    shortsStatus(status, error.message, true);
  } finally {
    send.disabled = clear.disabled = false;
  }
}

function useShortsChatReply() {
  const reply = shortsChatMessages.slice().reverse().find(turn => turn.role === "assistant");
  if (!reply) return;
  shortsElement("shorts-chat-draft").value = reply.content;
  shortsElement("shorts-chat-draft").focus();
}

function animateShortsChatDraft() {
  const draft = shortsValue("shorts-chat-draft");
  if (!draft) return shortsStatus("shorts-chat-status", "Enter an animation brief first.", true);
  const story = shortsElement("shorts-animation-story");
  story.value = draft;
  story.closest("details").open = true;
  story.focus();
  if (!shortsElement("shorts-generate-animation").disabled) generateShortsAnimation();
}

async function narrateShortsChatDraft() {
  const script = shortsValue("shorts-chat-draft");
  const status = "shorts-chat-status";
  if (!script) return shortsStatus(status, "Enter a narration script first.", true);
  const button = shortsElement("shorts-chat-narrate");
  button.disabled = true;
  shortsStatus(status, "Rendering the supplied narration…");
  try {
    const data = await shortsRequest("/api/faceless/create", "POST", {
      script_body: script, style_preset: "minimal", layout_mode: "full_center_crop", background_category: "none",
    });
    if (!data.success || !data.job?.id) throw new Error(data.message || "The narrated Short could not be rendered.");
    await refreshJobs();
    shortsStatus(status, "Narrated Short rendered. Open Review to edit it.");
  } catch (error) {
    shortsStatus(status, error.message, true);
  } finally {
    button.disabled = false;
  }
}

let professionalJobId = "";
let professionalReviewId = "";

function shortsSyncProfessional(jobs) {
  const job = jobs.find(item => item.id === professionalJobId);
  if (!job) return;
  if (job.status === "FAILED") {
    shortsStatus("professional-status", job.error_message || "Generation failed.", true);
  } else if (job.rendered_video_path) {
    professionalReviewId = job.id;
    const renderer = job.diagnostics?.professional?.captions;
    shortsStatus("professional-status", renderer ? `Ready for review · ${renderer}` : "Ready for review");
    shortsElement("professional-review").hidden = false;
  } else {
    shortsStatus("professional-status", job.diagnostics?.professional?.stage || "Rendering…");
    return;
  }
  professionalJobId = "";
  shortsElement("professional-render").disabled = false;
}

async function generateProfessionalVideo() {
  const script = shortsValue("shorts-chat-draft");
  const status = "professional-status";
  if (!script) return shortsStatus(status, "Enter or review a script first.", true);
  const button = shortsElement("professional-render");
  button.disabled = true;
  shortsElement("professional-review").hidden = true;
  shortsStatus(status, "Starting Kinetic and voiceover…");
  try {
    const data = await shortsRequest("/api/studio/professional", "POST", {
      script, title: shortsValue("professional-title"), format: shortsValue("professional-format"),
      voice: shortsValue("professional-voice"), speech: shortsValue("professional-speech"),
      captions: shortsValue("professional-captions"),
    });
    professionalJobId = data.job_id;
    await refreshJobs();
  } catch (error) {
    shortsStatus(status, error.message, true);
    button.disabled = false;
  }
}

function editProfessionalScript(jobId = shortsReviewId) {
  const job = _jobsCache.find(item => item.id === jobId);
  const draft = job?.diagnostics?.professional?.draft;
  const text = draft?.script || job?.selected_clips?.[0]?.candidate?.text;
  if (!draft || !text) return;
  selectShortsStep("source");
  shortsElement("shorts-model-workspace").open = true;
  for (const key of ["title", "format", "voice", "speech", "captions"]) {
    shortsElement(`professional-${key}`).value = draft[key];
  }
  const script = shortsElement("shorts-chat-draft");
  script.value = text;
  script.focus();
}

function shortsConstrainEditor() {
  const only = shortsElement("edit-clip-only").checked;
  const layout = shortsElement("edit-layout-mode");
  for (const option of layout.options) {
    option.disabled = only && !shortsSourceLayouts.includes(option.value);
    option.hidden = option.disabled;
  }
  if (only && !shortsSourceLayouts.includes(layout.value)) layout.value = "full_center_crop";
  shortsElement("edit-gameplay-row").hidden = only;
}

function shortsPopulateEditor(job) {
  shortsElement("edit-clip-only").checked = job.clips_only === true;
  shortsElement("edit-audio-cleanup").value = job.audio_cleanup || "auto";
  shortsElement("edit-publish-title").value = job.publish_title || "";
  shortsElement("edit-publish-description").value = job.publish_description || "";
  shortsElement("edit-publish-hashtags").value = (job.publish_hashtags || []).join(" ");
  shortsElement("edit-sound-mode").value = job.native_sound_mode || "off";
  const track = shortsElement("edit-sound-track");
  track.value = job.native_sound_track || "";
  track.dataset.savedTrack = track.value;
  shortsElement("edit-sound-region").value = job.native_sound_region === "GLOBAL" ? "" : job.native_sound_region || "";
  const campaign = job.campaign;
  const collab = shortsElement("edit-native-collab");
  collab.checked = Boolean(job.native_collaboration);
  collab.disabled = Boolean(campaign?.require_collaboration || campaign?.allow_collaborators === false);
  shortsElement("edit-collaborator-row").hidden = campaign?.allow_collaborators === false;
  shortsElement("edit-collaborators").value = (job.collaborators || []).map(shortsCollaboratorToken).join(", ");
  const rules = shortsElement("edit-campaign-rules");
  rules.textContent = shortsCampaignRules(campaign);
  rules.hidden = !rules.textContent;
  shortsConstrainEditor();
  shortsSyncSoundFields("edit");
}

function shortsEditorPayload(job) {
  const publishAt = shortsValue("edit-publish-at");
  const rawTags = shortsValue("edit-publish-hashtags");
  const clipsOnly = shortsElement("edit-clip-only").checked;
  return {
    ...shortsSoundPayload("edit"),
    clips_only: clipsOnly || job?.clips_only != null ? clipsOnly : undefined,
    audio_cleanup: shortsValue("edit-audio-cleanup"),
    publish_title: shortsValue("edit-publish-title") || null,
    publish_description: shortsValue("edit-publish-description") || null,
    publish_hashtags: rawTags ? shortsTagList(rawTags, "#") : null,
    collaborators: shortsCollaboratorList(shortsValue("edit-collaborators"), job?.collaborators),
    custom_tags: shortsValue("edit-tags").split(",").map(tag => tag.trim()).filter(Boolean),
    publish_at: publishAt ? new Date(publishAt).toISOString() : null,
    altered_content: shortsElement("edit-altered-content").checked,
    link_related_video: shortsElement("edit-link-related").checked,
  };
}

const shortsYouTubeHosts = ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "studio.youtube.com"];

function shortsSection(label) {
  const section = shortsNode("section", undefined, "shorts-publish-section");
  section.append(shortsNode("h4", label));
  return section;
}

function shortsLabeledInput(labelText, value, type = "text") {
  const control = shortsNode("label", labelText, "control-group");
  const input = shortsNode("input");
  input.type = type;
  input.value = value || "";
  control.append(input);
  return { control, input };
}

async function loadShortsPublish() {
  const jobId = shortsPublishSelection;
  const content = shortsElement("shorts-publish-content");
  const requestId = ++shortsPublishRequest;
  content.replaceChildren();
  shortsStatus("shorts-publish-status", jobId ? "Loading the clip…" : "");
  if (!jobId) return;
  try {
    const handoff = await shortsRequest(`/api/jobs/${encodeURIComponent(jobId)}/publish-handoff`);
    if (requestId !== shortsPublishRequest) return;
    const job = _jobsCache.find(item => item.id === jobId);
    shortsStatus("shorts-publish-status");
    renderShortsPublish(content, job, handoff);
  } catch (error) {
    if (requestId === shortsPublishRequest) shortsStatus("shorts-publish-status", error.message, true);
  }
}

async function shortsPublishAction(button, path, method, body, success) {
  button.disabled = true;
  try {
    await shortsRequest(path, method, body);
    await refreshJobs();
    await loadShortsPublish();
    showToast(success, "success");
  } catch (error) {
    shortsStatus("shorts-publish-status", error.message, true);
  } finally {
    button.disabled = false;
  }
}

function appendShortsMetadata(content, job, handoff, path) {
  const section = shortsSection("Post details");
  section.append(shortsNode("strong", handoff.title || shortsJobTitle(job)));
  if (handoff.description) section.append(shortsNode("p", handoff.description, "shorts-publish-description"));
  const requirements = [];
  if (handoff.required_mentions?.length) requirements.push(`Required mentions: ${handoff.required_mentions.join(" ")}`);
  if (handoff.required_hashtags?.length) requirements.push(`Required hashtags: ${handoff.required_hashtags.join(" ")}`);
  if (handoff.disclosure === "paid_promotion") requirements.push("Mark paid promotion in YouTube.");
  if (requirements.length) section.append(shortsNode("p", requirements.join(" · "), "shorts-callout"));
  const actions = shortsNode("div", undefined, "shorts-action-row");
  actions.append(shortsButton("Copy title and description", () => copyToClipboard([handoff.title, handoff.description].filter(Boolean).join("\n\n"))));
  actions.append(shortsButton("Edit details", () => {
    openEditJobModal(job.id);
    switchEditorTab("publish");
  }));
  const download = handoff.video_path && shortsLink("Export MP4", handoff.video_path);
  if (download) {
    download.download = "";
    actions.append(download);
  }
  section.append(actions);
  if (handoff.variants?.length > 1 && !handoff.video_url) {
    const variants = shortsNode("select");
    for (const item of handoff.variants) variants.add(new Option(item.label || item.method, item.method, item.selected, item.selected));
    const variantLabel = shortsNode("label", "Rendered variant", "control-group");
    variantLabel.append(variants);
    const selectVariant = shortsButton("Use this variant", () => shortsPublishAction(
      selectVariant, `${path}/publish-handoff`, "PATCH", { variant: variants.value }, "Export variant selected."
    ));
    const row = shortsNode("div", undefined, "shorts-input-row");
    row.append(variantLabel, selectVariant);
    section.append(row);
  }
  content.append(section);
}

function shortsChartEditor(refresh) {
  const details = shortsNode("details", undefined, "shorts-disclosure");
  details.append(shortsNode("summary", "Add an observed YouTube chart entry"));
  const form = shortsNode("form", undefined, "shorts-field-grid");
  const track = shortsLabeledInput("Track", "");
  const artist = shortsLabeledInput("Artist or version", "");
  const region = shortsLabeledInput("Market (optional)", "");
  region.input.placeholder = "US or blank for global";
  region.input.maxLength = 2;
  const date = shortsLabeledInput("Chart date", "", "date");
  const rank = shortsLabeledInput("Chart rank", "", "number");
  rank.input.min = 1;
  rank.input.max = 50;
  const sound = shortsLabeledInput("YouTube sound URL (optional)", "", "url");
  for (const field of [track, artist, date, rank]) field.input.required = true;
  const save = shortsNode("button", "Save chart entry", "btn btn-secondary");
  save.type = "submit";
  form.append(track.control, artist.control, region.control, date.control, rank.control, sound.control, save);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    save.disabled = true;
    try {
      await shortsRequest("/api/shorts/sounds", "POST", {
        track: track.input.value.trim(), artist: artist.input.value.trim(),
        region: region.input.value.trim().toUpperCase() || "GLOBAL",
        chart_date: date.input.value, rank: Number(rank.input.value),
        sound_url: sound.input.value.trim() || null,
      });
      await refresh();
      showToast("Chart entry saved.", "success");
    } catch (error) {
      shortsStatus("shorts-publish-status", error.message, true);
    } finally {
      save.disabled = false;
    }
  });
  details.append(form);
  return details;
}

function appendShortsSounds(content, handoff, path) {
  if (!handoff.native_sound_mode || handoff.native_sound_mode === "off") return;
  const section = shortsSection("YouTube sound");
  if (handoff.native_sound_track) section.append(shortsNode("p", `Selected: ${handoff.native_sound_track}`));
  if (handoff.native_sound_mode === "recommend") {
    const candidates = handoff.candidates || [];
    if (!candidates.length) section.append(shortsNode("p", "No recent chart entries for this market. Choose a sound in YouTube or add a chart entry below."));
    for (const candidate of candidates) {
      const row = shortsNode("div", undefined, "shorts-input-row");
      const title = [candidate.track, candidate.artist].filter(Boolean).join(" — ");
      const sourceLabel = candidate.position ? `YouTube playlist position ${candidate.position}` : candidate.rank ? `Chart rank ${candidate.rank}` : null;
      const evidence = [candidate.region === "GLOBAL" ? "Global" : candidate.region, candidate.chart_date || candidate.freshness_date, sourceLabel].filter(Boolean).join(" · ");
      row.append(shortsNode("span", [title, evidence].filter(Boolean).join(" · ")));
      const soundLink = candidate.sound_url && shortsLink("Open sound", candidate.sound_url, shortsYouTubeHosts);
      if (soundLink) row.append(soundLink);
      const chartLink = candidate.source_url && shortsLink("Chart evidence", candidate.source_url, ["artists.youtube.com", "charts.youtube.com", ...shortsYouTubeHosts]);
      if (chartLink) row.append(chartLink);
      if (!handoff.video_url) {
        const choose = shortsButton("Use track", () => shortsPublishAction(choose, path, "PATCH", { native_sound_track: title }, "Track selected."));
        row.append(choose);
      }
      section.append(row);
    }
    if (!handoff.video_url) section.append(shortsChartEditor(loadShortsPublish));
  }
  content.append(section);
}

function appendShortsNativeHandoff(content, handoff, path) {
  const section = shortsSection("Finish in YouTube");
  const needsSound = handoff.native_sound_mode && handoff.native_sound_mode !== "off";
  if (needsSound && !handoff.video_url) {
    section.append(shortsNode("p", "Import the MP4 in the YouTube mobile Shorts editor. Choose Add sound, select the track, and preview the mix. Keep dialogue clear and set music near 1–2% if the slider allows it."));
  }
  if (handoff.native_collaboration) {
    const link = shortsLink("Open YouTube Studio", "https://studio.youtube.com/", shortsYouTubeHosts);
    section.append(shortsNode("p", "Invite the selected creators on the same Short. Record the invite and acceptance status as each creator responds."), link);
  }
  if (handoff.disclosure === "paid_promotion" && !handoff.video_url) {
    const link = shortsLink("Open YouTube Studio", "https://studio.youtube.com/", shortsYouTubeHosts);
    section.append(shortsNode("p", "Upload the clip in YouTube and mark it as paid promotion before confirming publication."));
    if (!handoff.native_collaboration) section.append(link);
  }
  const videoLink = handoff.video_url && shortsLink("Open published Short", handoff.video_url, shortsYouTubeHosts);
  if (videoLink) section.append(videoLink);
  const form = shortsNode("form", undefined, "shorts-handoff-form");
  const inviteControls = [];
  let soundStatus;
  if (needsSound) {
    const wrapper = shortsNode("label", "Native sound status", "control-group");
    soundStatus = shortsNode("select");
    for (const [key, label] of [["pending", "Pending"], ["applied", "Applied in YouTube"], ["skipped", "Skip sound"]]) {
      soundStatus.add(new Option(label, key));
    }
    soundStatus.value = handoff.sound_status || "pending";
    wrapper.append(soundStatus);
    form.append(wrapper);
  }
  if (handoff.native_collaboration) {
    for (const person of handoff.collaborators || []) {
      const channel = person.youtube_handle || person.youtube_channel_id;
      if (!channel || !person.key) continue;
      const wrapper = shortsNode("label", [person.display_name, channel === person.display_name ? null : channel].filter(Boolean).join(" · "), "control-group");
      const select = shortsNode("select");
      const states = [["pending", "Pending"], ["invited", "Invite sent"], ["accepted", "Accepted"]];
      if (!handoff.required_collaboration) states.push(["skipped", "Skip invite"]);
      for (const [key, label] of states) select.add(new Option(label, key));
      select.value = person.status || "pending";
      inviteControls.push([person.key, select]);
      wrapper.append(select);
      form.append(wrapper);
    }
  }
  const url = shortsLabeledInput("Published Short URL", handoff.video_url, "url");
  if (handoff.video_url) url.input.readOnly = true;
  else url.input.placeholder = "https://youtube.com/shorts/…";
  form.append(url.control);
  let paidPromotion;
  if (handoff.disclosure === "paid_promotion") {
    const check = shortsNode("label", undefined, "shorts-checkbox");
    paidPromotion = shortsNode("input");
    paidPromotion.type = "checkbox";
    paidPromotion.checked = Boolean(handoff.paid_promotion_confirmed);
    check.append(paidPromotion, " I marked paid promotion in YouTube.");
    form.append(check);
  }
  const save = shortsNode("button", "Save YouTube result", "btn btn-primary");
  save.type = "submit";
  form.append(save);
  form.addEventListener("submit", event => {
    event.preventDefault();
    const update = {};
    if (soundStatus) update.sound_status = soundStatus.value;
    if (inviteControls.length) update.invites = Object.fromEntries(inviteControls.map(([key, select]) => [key, select.value]));
    if (url.input.value.trim() && !handoff.video_url) update.video_url = url.input.value.trim();
    if (paidPromotion?.checked) update.paid_promotion_confirmed = true;
    shortsPublishAction(save, `${path}/publish-handoff`, "PATCH", update, "YouTube progress saved.");
  });
  section.append(form);
  content.append(section);
}

function appendShortsUploadActions(content, job, handoff, path) {
  if (!(handoff.video_path || job.rendered_video_path) || handoff.video_url || job.youtube_video_id || job.upload_result?.video_id) return;
  const section = shortsSection("Upload or schedule");
  if (handoff.blocker) {
    section.append(shortsNode("p", handoff.blocker, "shorts-callout"));
    if (handoff.delivery_unknown) {
      const confirmAbsent = shortsButton("Confirm no upload exists", () => {
        if (window.confirm("In YouTube Studio, did you confirm this clip was never uploaded?")) {
          shortsPublishAction(confirmAbsent, `${path}/publish-handoff`, "PATCH", { previous_upload_absent: true }, "Previous upload cleared.");
        }
      });
      section.append(confirmAbsent);
    }
    content.append(section);
    return;
  }
  if (handoff.ready === false || !["READY_FOR_REVIEW", "SCHEDULED"].includes(job.status)) return;
  const row = shortsNode("div", undefined, "shorts-input-row");
  const uploadTarget = shortsNode("label", "Destination", "control-group");
  const target = shortsNode("select");
  for (const [key, label] of [["local", "Local export"], ["api", "YouTube Data API"], ["studio", "YouTube Studio"]]) target.add(new Option(label, key));
  const mode = job.upload_mode || _settingsCache.upload?.mode || "local";
  target.value = mode === "youtube" ? "api" : mode;
  const scheduled = job.status === "SCHEDULED";
  target.disabled = scheduled;
  uploadTarget.append(target);
  const scheduleAt = shortsLabeledInput("Publish time (optional)", shortsLocalDateTime(job.publish_at), "datetime-local");
  const actions = shortsNode("div", undefined, "shorts-action-row");
  const saveMode = () => shortsRequest(path, "PATCH", {
    upload_mode: target.value,
    publish_at: scheduleAt.input.value ? new Date(scheduleAt.input.value).toISOString() : null,
  });
  async function send(button, action, label) {
    if (target.value !== "local" && !window.confirm(action === "schedule" ? "Schedule this Short for YouTube?" : "Send this clip to YouTube now?")) return;
    button.disabled = true;
    try {
      if (!scheduled) {
        await saveMode();
        const ready = await shortsRequest(`${path}/publish-handoff`);
        if (ready.blocker) {
          await refreshJobs();
          await loadShortsPublish();
          return;
        }
      }
      await shortsPublishAction(button, `${path}/${action}`, "POST", undefined, label);
    } catch (error) {
      shortsStatus("shorts-publish-status", error.message, true);
    } finally {
      button.disabled = false;
    }
  }
  const upload = shortsButton("Upload now", () => send(upload, "upload-now", "Upload completed."), true);
  const schedule = shortsButton("Schedule", () => send(schedule, "schedule", "Clip scheduled."));
  function syncUploadActions() {
    const local = target.value === "local";
    schedule.hidden = local || scheduled;
    scheduleAt.control.hidden = local || scheduled;
    upload.textContent = local ? "Export locally" : "Upload now";
  }
  target.addEventListener("change", syncUploadActions);
  syncUploadActions();
  row.append(uploadTarget, scheduleAt.control);
  actions.append(upload, schedule);
  section.append(row, actions);
  content.append(section);
}

function shortsLocalDateTime(iso) {
  if (!iso) return "";
  const date = parseSafariSafeDate(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

function renderShortsPublish(content, job, handoff) {
  if (!job) return;
  const path = `/api/jobs/${encodeURIComponent(job.id)}`;
  appendShortsMetadata(content, job, handoff, path);
  appendShortsSounds(content, handoff, path);
  const needNative = (handoff.native_sound_mode && handoff.native_sound_mode !== "off") || handoff.native_collaboration;
  if (needNative || handoff.video_url || handoff.action === "finish_in_youtube") appendShortsNativeHandoff(content, handoff, path);
  appendShortsUploadActions(content, job, handoff, path);
}

function initShortsWorkflow() {
  if (!shortsElement("view-studio")) return;
  const events = {
    "shorts-clip-only": ["change", shortsToggleClipOnly],
    "shorts-framing": ["change", shortsToggleClipOnly],
    "shorts-campaign-select": ["change", () => { removeShortsSource(); shortsSetupCampaign(); }],
    "shorts-approved-source": ["change", removeShortsSource],
    "shorts-new-campaign": ["click", () => openShortsCampaign()],
    "shorts-edit-campaign": ["click", () => openShortsCampaign(selectedShortsCampaign())],
    "shorts-campaign-close": ["click", () => shortsElement("shorts-campaign-dialog").close()],
    "shorts-archive-campaign": ["click", archiveShortsCampaign],
    "shorts-campaign-form": ["submit", saveShortsCampaign],
    "campaign-disclosure": ["change", shortCampaignDisclosureChanged],
    "campaign-collab-allowed": ["change", shortCampaignCollaborationChanged],
    "campaign-add-collaborator": ["click", () => addShortsCampaignRow("collaborator", {}, true)],
    "campaign-add-source": ["click", () => addShortsCampaignRow("source", {}, true)],
    "shorts-native-collab": ["change", shortsSyncSourceOptions],
    "shorts-override-collab": ["change", shortsSyncSourceOptions],
    "shorts-sound-mode": ["change", shortsSyncSourceOptions],
    "shorts-attach-source": ["click", attachShortsSource],
    "shorts-generate-animation": ["click", generateShortsAnimation],
    "shorts-remove-source": ["click", removeShortsSource],
    "shorts-review-edit": ["click", () => openEditJobModal(shortsReviewId)],
    "shorts-review-publish": ["click", () => openShortsPublish(shortsReviewId)],
    "shorts-batch-push": ["click", () => pushShortsBatch(false)],
    "shorts-batch-all": ["click", () => pushShortsBatch(true)],
    "shorts-chat-send": ["click", sendShortsChat],
    "shorts-chat-clear": ["click", () => { shortsChatMessages = []; renderShortsChat(); shortsStatus("shorts-chat-status"); }],
    "shorts-chat-use-reply": ["click", useShortsChatReply],
    "shorts-chat-animate": ["click", animateShortsChatDraft],
    "shorts-chat-narrate": ["click", narrateShortsChatDraft],
    "professional-render": ["click", generateProfessionalVideo],
    "professional-review": ["click", () => reviewShort(professionalReviewId)],
    "professional-edit": ["click", () => editProfessionalScript()],
    "edit-sound-mode": ["change", () => shortsSyncSoundFields("edit")],
    "edit-clip-only": ["change", shortsConstrainEditor],
  };
  Object.entries(events).forEach(([id, [event, callback]]) => shortsElement(id).addEventListener(event, callback));
  document.querySelectorAll('input[name="shorts-batch-scope"]').forEach(input => input.addEventListener("change", refreshShortsBatch));
  document.querySelectorAll("[data-studio-step]").forEach(button => {
    button.addEventListener("click", () => selectShortsStep(button.dataset.studioStep, true));
  });
  shortsElement("dopamine-select").value = "low";
  selectCaptionPreset("minimal");
  shortsToggleClipOnly();
  loadShortsCampaigns().catch(error => showToast(`Campaigns could not load: ${error.message}`, "error"));
  shortsRequest("/api/animations/commands").then(({ commands }) => {
    shortsElement("shorts-animation-commands").textContent = commands.join(" · ");
  }).catch(() => {
    shortsElement("shorts-animation-commands").textContent = "Use /low-poly, /vox, or another supported template command.";
  });
}

document.addEventListener("DOMContentLoaded", initShortsWorkflow);
