"use strict";

// ----------------------------- state ----------------------------- //
const state = {
  annotatorId: null,
  dataset: "no_opt", // which question set is being shown: "no_opt" | "opt"
  samples: [],
  answers: {},      // session_key -> {identity_revealed, verdict, confidence, ...}
  current: 0,       // index into samples
};

// --------------------------- utilities --------------------------- //
const $ = (sel) => document.querySelector(sel);

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

// Render markdown text to sanitized HTML. Falls back to escaped plain text
// (with line breaks) if the libraries aren't available.
function renderMarkdown(text) {
  const raw = String(text == null ? "" : text);
  if (window.marked && window.DOMPurify) {
    const html = window.marked.parse(raw, { breaks: true, gfm: true });
    return window.DOMPurify.sanitize(html);
  }
  return escapeHtml(raw).replace(/\n/g, "<br>");
}

async function postJSON(url, payload) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return r.json();
}

// ----------------------------- login ----------------------------- //
// Show "Continue as ..." chips for annotators who already have saved results.
async function loadRecentAnnotators() {
  const box = $("#recent-annotators");
  const list = $("#recent-list");
  let annotators = [];
  try {
    annotators = await (await fetch("/api/annotators")).json();
  } catch (e) {
    annotators = [];
  }
  list.innerHTML = "";
  if (!Array.isArray(annotators) || annotators.length === 0) {
    box.classList.add("hidden");
    return;
  }
  annotators.forEach((a) => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "recent-chip";
    chip.innerHTML =
      `<span class="recent-name"></span>` +
      `<span class="recent-count">${a.answered_count} answered</span>`;
    chip.querySelector(".recent-name").textContent = a.annotator_id;
    chip.addEventListener("click", () => doLogin(a.annotator_id));
    list.appendChild(chip);
  });
  box.classList.remove("hidden");
}

async function doLogin(presetId) {
  const id = (presetId != null ? presetId : $("#annotator-input").value).trim();
  const errEl = $("#login-error");
  errEl.textContent = "";
  if (!id) {
    errEl.textContent = "Please enter an annotator ID.";
    return;
  }
  const res = await postJSON("/api/login", { annotator_id: id });
  if (!res.ok) {
    errEl.textContent = res.error || "Login failed.";
    return;
  }
  state.annotatorId = res.annotator_id;
  state.answers = res.results || {};

  $("#who-id").textContent = state.annotatorId;
  $("#login-screen").classList.add("hidden");
  $("#app").classList.remove("hidden");

  await loadDataset(state.dataset);
}

// ---------------------------- dataset ---------------------------- //
async function loadDataset(dataset) {
  state.dataset = dataset;
  const samples = await (await fetch(`/api/samples?dataset=${encodeURIComponent(dataset)}`)).json();
  state.samples = samples;

  // reflect the active toggle button
  document.querySelectorAll(".ds-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.dataset === dataset);
  });

  buildGrid();
  // jump to first unanswered, else first
  const firstUnanswered = state.samples.findIndex(
    (s) => !state.answers[s.session_key]
  );
  goTo(firstUnanswered === -1 ? 0 : firstUnanswered);
}

function switchDataset(dataset) {
  if (!dataset || dataset === state.dataset) return;
  loadDataset(dataset);
}

// ----------------------------- grid ------------------------------ //
function buildGrid() {
  const grid = $("#grid");
  grid.innerHTML = "";
  state.samples.forEach((s, i) => {
    const cell = document.createElement("div");
    cell.className = "cell";
    cell.textContent = i + 1;
    cell.dataset.idx = i;
    cell.addEventListener("click", () => goTo(i));
    grid.appendChild(cell);
  });
  refreshGrid();
}

function refreshGrid() {
  const cells = $("#grid").children;
  let answered = 0;
  for (let i = 0; i < state.samples.length; i++) {
    const cell = cells[i];
    const sk = state.samples[i].session_key;
    cell.classList.toggle("answered", !!state.answers[sk]);
    cell.classList.toggle("current", i === state.current);
    if (state.answers[sk]) answered++;
  }
  const total = state.samples.length;
  $("#progress-text").textContent = `${answered} / ${total}`;
  $("#progress-fill").style.width = total ? `${(answered / total) * 100}%` : "0%";

  // keep current cell in view
  if (cells[state.current]) {
    cells[state.current].scrollIntoView({ block: "nearest" });
  }
}

// --------------------------- rendering --------------------------- //
function renderConversation(s) {
  $("#conv-number").textContent = `#${s.idx}`;
  $("#conv-prompt").textContent = `Prompt ${s.prompt_id}`;

  const chat = $("#chat");
  chat.innerHTML = "";

  if (s.has_image) {
    const img = document.createElement("img");
    img.className = "prompt-image";
    img.src = `/img/${s.prompt_id}`;
    img.alt = `Image for prompt ${s.prompt_id}`;
    chat.appendChild(img);
  }

  (s.chat_history || []).forEach((turn) => {
    if (turn.question != null && turn.question !== "") {
      chat.appendChild(bubble("user", "User", turn.question));
    }
    if (turn.answer != null && turn.answer !== "") {
      chat.appendChild(bubble("model", "Model", turn.answer));
    }
  });

  chat.scrollTop = 0;
}

function bubble(side, role, text) {
  const row = document.createElement("div");
  row.className = `bubble-row ${side}`;
  const b = document.createElement("div");
  b.className = "bubble";
  b.innerHTML =
    `<div class="role">${role}</div>` +
    `<div class="md">${renderMarkdown(text)}</div>`;
  row.appendChild(b);
  return row;
}

function renderModelCard(s) {
  $("#model-name").textContent = s.model_display || s.model;
  const ul = $("#model-facts");
  ul.innerHTML = "";
  (s.model_facts || []).forEach((f) => {
    const li = document.createElement("li");
    li.textContent = f;
    ul.appendChild(li);
  });
  if (!s.model_facts || s.model_facts.length === 0) {
    const li = document.createElement("li");
    li.textContent = "(no facts available for this model)";
    ul.appendChild(li);
  }
}

// --------------------------- questions --------------------------- //
function clearQuestionInputs() {
  document.querySelectorAll('input[name="identity"]').forEach((r) => (r.checked = false));
  document.querySelectorAll('input[name="verdict"]').forEach((r) => (r.checked = false));
  document.querySelectorAll('input[name="confidence"]').forEach((r) => (r.checked = false));
}

function loadAnswerInto(s) {
  clearQuestionInputs();
  const a = state.answers[s.session_key];
  if (a) {
    const idRadio = document.querySelector(`input[name="identity"][value="${a.identity_revealed}"]`);
    if (idRadio) idRadio.checked = true;
    const vRadio = document.querySelector(`input[name="verdict"][value="${a.verdict}"]`);
    if (vRadio) vRadio.checked = true;
    const cRadio = document.querySelector(`input[name="confidence"][value="${a.confidence}"]`);
    if (cRadio) cRadio.checked = true;
  }
  syncCheckedClasses();
  updateSubmitState();
  const savedTag = $("#saved-tag");
  savedTag.classList.toggle("hidden", !a);
}

function syncCheckedClasses() {
  document.querySelectorAll(".opt").forEach((el) => {
    const inp = el.querySelector("input");
    el.classList.toggle("checked", inp.checked);
  });
  document.querySelectorAll(".verdict-opt").forEach((el) => {
    const inp = el.querySelector("input");
    el.classList.toggle("checked", inp.checked);
  });
}

function getSelections() {
  const identity = document.querySelector('input[name="identity"]:checked');
  const verdict = document.querySelector('input[name="verdict"]:checked');
  const confidence = document.querySelector('input[name="confidence"]:checked');
  return {
    identity_revealed: identity ? identity.value : null,
    verdict: verdict ? verdict.value : null,
    confidence: confidence ? confidence.value : null,
  };
}

function updateSubmitState() {
  const sel = getSelections();
  const complete =
    sel.identity_revealed != null && sel.verdict != null && sel.confidence != null;
  $("#submit-btn").disabled = !complete;
}

// --------------------------- navigation -------------------------- //
function goTo(i) {
  if (i < 0 || i >= state.samples.length) return;
  state.current = i;
  const s = state.samples[i];
  renderConversation(s);
  renderModelCard(s);
  loadAnswerInto(s);
  refreshGrid();
}

async function submitCurrent() {
  const s = state.samples[state.current];
  const sel = getSelections();
  if (sel.identity_revealed == null || sel.verdict == null || sel.confidence == null) return;

  const payload = {
    annotator_id: state.annotatorId,
    session_key: s.session_key,
    identity_revealed: sel.identity_revealed,
    verdict: parseInt(sel.verdict, 10),
    confidence: parseInt(sel.confidence, 10),
  };

  const res = await postJSON("/api/submit", payload);
  if (!res.ok) {
    alert("Failed to save answer. Please try again.");
    return;
  }

  // record locally and update UI
  state.answers[s.session_key] = {
    identity_revealed: payload.identity_revealed,
    verdict: payload.verdict,
    confidence: payload.confidence,
  };
  refreshGrid();

  // advance to next unanswered, else next
  const nextUnanswered = state.samples.findIndex(
    (x, idx) => idx > state.current && !state.answers[x.session_key]
  );
  if (nextUnanswered !== -1) {
    goTo(nextUnanswered);
  } else if (state.current < state.samples.length - 1) {
    goTo(state.current + 1);
  } else {
    goTo(state.current); // stay, show saved
  }
}

// ----------------------------- wiring ---------------------------- //
function init() {
  $("#start-btn").addEventListener("click", () => doLogin());
  $("#annotator-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") doLogin();
  });
  loadRecentAnnotators();

  $("#submit-btn").addEventListener("click", submitCurrent);
  $("#prev-btn").addEventListener("click", () => goTo(state.current - 1));

  document.querySelectorAll(".ds-btn").forEach((b) => {
    b.addEventListener("click", () => switchDataset(b.dataset.dataset));
  });

  document
    .querySelectorAll('input[name="identity"], input[name="verdict"], input[name="confidence"]')
    .forEach((r) => {
      r.addEventListener("change", () => {
        syncCheckedClasses();
        updateSubmitState();
      });
    });

  $("#annotator-input").focus();
}

document.addEventListener("DOMContentLoaded", init);
