const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const scripts = ["01-core.js", "02-live-links.js", "03-settings.js", "08-shorts-workflow.js"].map(name =>
  fs.readFileSync(path.join(__dirname, "../src/autoshorts/dashboard/static/js", name), "utf8"));

function dashboard() {
  const elements = {};
  const requests = [];
  const selectionButtons = [];
  const wordButtons = [];
  const context = vm.createContext({
    AbortController,
    FormData,
    console,
    document: {
      addEventListener() {},
      getElementById: id => elements[id] ||= { style: {}, value: "", innerHTML: "", textContent: "", focus() {} },
      querySelectorAll: selector => {
        if (selector === "[data-select-candidate]") return selectionButtons;
        if (selector === "#edit-transcript-word-list .transcript-word") return wordButtons;
        return [];
      },
    },
    fetch: (url, options) => new Promise(resolve => {
      requests.push({
        url,
        options,
        reply: (data, ok = true) => resolve({ ok, json: async () => data }),
      });
    }),
  });
  const run = source => vm.runInContext(source, context);
  scripts.forEach(run);
  const element = context.document.getElementById;
  const toasts = [];
  context.showToast = (...args) => toasts.push(args);
  return { context, run, element, requests, selectionButtons, wordButtons, toasts };
}

test("queued refreshes keep the latest job snapshot and skip overlapping interval polls", async () => {
  const { run, context, requests } = dashboard();
  const rendered = [];
  context.renderJobs = jobs => rendered.push(jobs[0].id);
  context.shortsSyncPublishJobs = () => {};
  context.shortsSyncReviewVideo = () => {};
  const older = run("refreshJobs()");
  await run("refreshJobs({ onlyIfIdle: true })");
  assert.equal(requests.length, 1);

  const newer = run("refreshJobs()");
  requests[1].reply({ jobs: [{ id: "newer" }] });
  await newer;
  requests[0].reply({ jobs: [{ id: "older" }] });
  await older;
  assert.deepEqual(rendered, ["newer"]);
  assert.equal(run("_jobsCache[0].id"), "newer");
});

test("a stale candidate response cannot replace the current job or its selected clip", async () => {
  const { run, element, requests } = dashboard();
  element("edit-job-id").value = "first";
  const first = run('loadJobCandidates("first")');
  element("edit-job-id").value = "second";
  run("editJobSession++");
  const second = run('loadJobCandidates("second")');
  requests[1].reply({
    candidates: [{ index: 0, reason: "Alternate clip" }, { index: 1, reason: "Correct clip" }],
    selected_clips: [{ clip_index: 1 }],
  });
  await second;
  requests[0].reply({ candidates: [{ reason: "Old job's clip" }] });
  await first;

  const html = element("edit-job-candidates-list").innerHTML;
  assert.match(html, /candidate-clip-card selected" data-candidate-idx="1"/);
  assert.doesNotMatch(html, /Old job's clip/);
});

test("a rejected candidate change preserves the saved range and blocks duplicate requests", async () => {
  const { run, element, requests, selectionButtons, toasts } = dashboard();
  element("edit-job-id").value = "current";
  element("edit-start-sec").value = "1";
  element("edit-end-sec").value = "20";
  selectionButtons.push({ disabled: false });

  const selection = run('selectJobCandidateClip("current", 1, 4, 15)');
  assert.equal(selectionButtons[0].disabled, true);
  await run('selectJobCandidateClip("current", 2, 3, 18)');
  assert.equal(requests.length, 1);

  requests[0].reply({ detail: "This clip can no longer be edited." }, false);
  await selection;
  assert.equal(element("edit-start-sec").value, "1");
  assert.equal(element("edit-end-sec").value, "20");
  assert.equal(selectionButtons[0].disabled, false);
  assert.match(toasts[0][0], /This clip can no longer be edited/);
});

test("transcript corrections use the current job's timestamps and preserve emphasis", async () => {
  const { run, context, element, requests, wordButtons, toasts } = dashboard();
  context.refreshJobs = () => {};
  element("edit-job-id").value = "first";
  const first = run('loadJobTranscript("first")');
  element("edit-job-id").value = "second";
  run("editJobSession++");
  const second = run('loadJobTranscript("second")');
  requests[1].reply({ words: [
    { word: "Helo", start: 0.1, end: 0.4, probability: 0.95 },
    { word: "world", start: 0.5, end: 0.9 },
  ] });
  await second;
  requests[0].reply({ words: [{ word: "Other", start: 7, end: 8 }] });
  await first;
  assert.equal(element("edit-transcript-raw").value, "Helo world");

  wordButtons.push({ classList: { contains: () => true } }, { classList: { contains: () => false } });
  element("edit-transcript-raw").value = "Hello my world";
  await run("saveJobTranscript()");
  assert.equal(requests.length, 2);
  assert.match(toasts.at(-1)[0], /same number of words/);

  element("edit-transcript-raw").value = "Hello world";
  const save = run("saveJobTranscript()");
  assert.equal(requests[2].url, "/api/jobs/second/transcript");
  assert.deepEqual(JSON.parse(requests[2].options.body), { words: [
    { word: "Hello", start: 0.1, end: 0.4, probability: 0.95, emphasis: true },
    { word: "world", start: 0.5, end: 0.9, emphasis: false },
  ] });
  requests[2].reply({ rerender_required: true });
  await save;
  assert.match(element("edit-transcript-word-list").innerHTML, /Hello/);
});

test("stage inspector discards the earlier job's response", async () => {
  const { run, element, requests } = dashboard();
  const first = run('inspectJobStages("first")');
  const second = run('inspectJobStages("second")');
  assert.equal(requests[0].options.signal.aborted, true);
  requests[1].reply({ job: { source_url: "second source", status: "COMPOSITING" } });
  await second;
  requests[0].reply({ job: { source_url: "first source", status: "QUEUED" } });
  await first;

  assert.match(element("stage-modal-title").textContent, /#second/);
  assert.match(element("stage-modal-body").innerHTML, /second source/);
  assert.doesNotMatch(element("stage-modal-body").innerHTML, /first source/);
});

test("native SSE reconnect cancels the scheduled fallback", () => {
  const { run, context, element } = dashboard();
  const streams = [];
  const timers = new Map();
  context.EventSource = class {
    static CONNECTING = 0;
    static CLOSED = 2;
    readyState = 0;

    constructor() { streams.push(this); }
    close() { this.readyState = 2; }
  };
  context.setTimeout = callback => {
    timers.set(1, callback);
    return 1;
  };
  context.clearTimeout = id => timers.delete(id);
  run("initLogStream()");
  streams[0].onerror();
  assert.equal(timers.size, 1);
  streams[0].readyState = 1;
  streams[0].onopen();
  assert.equal(timers.size, 0);
  assert.equal(streams.length, 1);
  assert.match(element("log-connection-badge").textContent, /Connected/);
});
