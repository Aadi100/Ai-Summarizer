// Summarizer web app. Plain JavaScript, no build step. Talks to the JSON API under /api.
"use strict";

/* ============================== helpers ============================== */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const root = () => $("#root");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (n, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="icons.svg#i-${n}"/></svg>`;
const AR = /[\u0600-\u06ff]/g, LAT = /[A-Za-z]/g;
const isRtl = (s) => (String(s).match(AR) || []).length > (String(s).match(LAT) || []).length;
// Content direction follows the content, not the interface: Urdu text right to left, English left to right.
const dirAttr = (s) => (isRtl(s) ? 'dir="rtl"' : (String(s).match(LAT) || []).length ? 'dir="ltr"' : 'dir="auto"');
const clock = (s) => { s = Math.max(0, Math.round(s || 0)); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`; };
const dur = (s) => { if (!s) return ""; const m = Math.round(s / 60); return m < 60 ? t("{n} min", { n: Math.max(1, m) }) : t("{h} h {m} min", { h: Math.floor(m / 60), m: m % 60 }); };
const toSec = (ref) => { const p = String(ref).split(":").map(Number); return p.some(isNaN) ? null : p.reduce((a, b) => a * 60 + b, 0); };
const size = (b) => (b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);
const ago = (t0) => { const d = (Date.now() / 1000 - t0); if (d < 60) return t("Just now"); if (d < 3600) return t("{n} min ago", { n: Math.floor(d / 60) });
  if (d < 86400) return t("{n} h ago", { n: Math.floor(d / 3600) }); if (d < 86400 * 7) return t("{n} d ago", { n: Math.floor(d / 86400) });
  return new Date(t0 * 1000).toLocaleDateString(LOCALE_TAG[LANG.code], { day: "numeric", month: "short", year: "numeric" }); };

async function api(path, opts = {}) {
  const o = { credentials: "same-origin", ...opts, headers: { ...(opts.headers || {}) } };
  if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
  let r;
  try { r = await fetch(path, o); } catch { throw Object.assign(new Error(t("Can't reach Radixyn. Check your connection.")), { status: 0 }); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.blob();
  if (!r.ok) {
    const msg = (data && data.error) || (data && data.detail && (Array.isArray(data.detail) ? t("Please check the form") : data.detail)) || r.statusText;
    throw Object.assign(new Error(msg), { status: r.status });
  }
  return data;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = `${icon(kind === "error" ? "circle-alert" : "check")}<div>${esc(msg)}</div>`;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 6000 : 3200);
}

function dialog(html, onMount) {
  const d = $("#dialog");
  d.innerHTML = html;
  d.showModal();
  d.onclick = (e) => { if (e.target === d) d.close(); };
  $$("[data-close]", d).forEach((b) => (b.onclick = () => d.close()));
  if (onMount) onMount(d);
  return d;
}

function confirmDialog({ title, body, ok = t("Continue"), danger = false }) {
  return new Promise((resolve) => {
    const d = dialog(`<div class="dialog-body"><h2>${esc(title)}</h2><p class="muted">${esc(body)}</p></div>
      <div class="dialog-actions"><button class="btn btn-secondary" data-close>${t("Cancel")}</button>
      <button class="btn ${danger ? "btn-danger" : "btn-primary"}" id="dlgOk">${esc(ok)}</button></div>`);
    let done = false;
    $("#dlgOk", d).onclick = () => { done = true; d.close(); resolve(true); };
    d.addEventListener("close", () => { if (!done) resolve(false); }, { once: true });
  });
}

/* ============================== markdown ============================== */
function refs(html) {
  return html.replace(/\[((?:\d+:)?\d+:\d\d|p\.\s?\d+)\]/g, (m, r) =>
    r.startsWith("p.") ? `<span class="ts">${esc(r)}</span>` : `<a class="ts" data-t="${toSec(r)}" title="${t("Play from here")}">${icon("play")}${r}</a>`);
}
const inline = (t) => refs(esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, "<code>$1</code>"));
function markdown(text) {
  let out = "", list = null;
  const close = () => { if (list) { out += `</${list}>`; list = null; } };
  for (const raw of String(text || "").split("\n")) {
    const line = raw.trimEnd(); let m;
    if (!line.trim()) { close(); continue; }
    if ((m = line.match(/^(#{1,6})\s+(.*)/))) { close(); const n = Math.min(4, m[1].length + 1); out += `<h${n} ${dirAttr(m[2])}>${inline(m[2])}</h${n}>`; }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); out += "<ul>"; list = "ul"; } out += `<li ${dirAttr(m[1])}>${inline(m[1])}</li>`; }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); out += "<ol>"; list = "ol"; } out += `<li ${dirAttr(m[1])}>${inline(m[1])}</li>`; }
    else { close(); out += `<p ${dirAttr(line)}>${inline(line)}</p>`; }
  }
  close();
  return out;
}

/* ============================== constants ============================== */
const FMT = {
  short: { icon: "file-text", desc: "A one-line takeaway and a short paragraph covering the main ideas." },
  notes: { icon: "notebook-pen", desc: "Structured study notes with headings, definitions, numbers and key terms." },
  key_points: { icon: "list-checks", desc: "The 8 to 15 most important points, each linked to where it was said." },
  chapters: { icon: "bookmark", desc: "The file split into sections with titles, so you can jump straight to a part." },
  flashcards: { icon: "square-stack", desc: "Revision cards you can flip, and export to Anki or Quizlet." },
  qa: { icon: "circle-help", desc: "Exam-style questions with model answers, like board and university papers." },
  quiz: { icon: "graduation-cap", desc: "Multiple-choice questions in MDCAT and entry-test style, with a score." },
  mindmap: { icon: "network", desc: "The topic broken into a tree of ideas, for a quick overview." },
};
let NOTE_LANGS = {}, SOURCE_NAMES = {};
const KIND_ICON = { video: "film", audio: "audio-lines", doc: "file-text" };
const TYPES = ".mp3,.wav,.m4a,.aac,.ogg,.opus,.flac,.amr,.wma,.mp4,.mkv,.mov,.webm,.avi,.m4v,.pdf,.docx,.pptx,.txt,.md,.srt,.vtt";

const state = { opts: null, me: null, file: null, tab: null, lang: null, poll: null, quiz: {}, shared: null, uploads: [] };
const stopPoll = () => { if (state.poll) clearInterval(state.poll); state.poll = null; };

/* ============================== router ============================== */
async function route() {
  stopPoll();
  const h = location.hash || "#/";
  if (h.startsWith("#/s/")) return viewShared(h.slice(4));
  if (!state.me) {
    try { state.me = await api("/api/me"); } catch { state.me = null; }
  }
  if (!state.me) return viewLanding(h === "#/signup" ? "signup" : "login");
  if (h.startsWith("#/f/")) return viewFile(h.slice(4));
  if (h === "#/account") return viewAccount();
  return viewLibrary();
}
window.addEventListener("hashchange", route);

async function refreshMe() { try { state.me = await api("/api/me"); } catch {} renderSidebarBits(); }

/* ============================== landing ============================== */
function plansHtml(current, withButtons) {
  const p = state.opts.plans;
  const items = (x) => [
    t("{n} minutes of audio and video a month", { n: x.media_minutes.toLocaleString() }),
    t("{n} document pages a month", { n: x.doc_pages.toLocaleString() }),
    t("{n} notes, quizzes and chat answers", { n: x.ai_actions.toLocaleString() }),
    t("Files up to {s}, {m} min each", { s: x.max_file_mb >= 1000 ? x.max_file_mb / 1000 + " GB" : x.max_file_mb + " MB", m: x.max_media_minutes }),
    x.watermark ? t("Radixyn footer on exported PDFs") : t("Clean exports, no footer"),
    x.pro_model ? t("Our most accurate AI model") : null,
  ].filter(Boolean);
  return `<div class="pricing">${Object.entries(p).map(([k, x]) => `
    <div class="price-card ${k === "pro" ? "featured" : ""}">
      <div class="row"><h3>${esc(t(x.title))}</h3>${k === "pro" ? `<span class="tag mark">${t("Most popular")}</span>` : ""}${current === k ? `<span class="tag">${t("Your plan")}</span>` : ""}</div>
      <div class="price">$${x.price_usd}<small> ${t("/ month")}</small></div>
      <ul>${items(x).map((t) => `<li>${esc(t)}</li>`).join("")}</ul>
      ${withButtons ? (current === k ? `<button class="btn btn-secondary btn-block" disabled>${t("Current plan")}</button>`
        : k === "free" ? "" : `<button class="btn ${k === "pro" ? "btn-primary" : "btn-secondary"} btn-block" data-upgrade="${k}">${t("Upgrade to {p}", { p: esc(t(x.title)) })}</button>`)
        : `<a class="btn ${k === "pro" ? "btn-primary" : "btn-secondary"} btn-block" href="#/signup">${k === "free" ? t("Start free") : t("Get {p}", { p: esc(t(x.title)) })}</a>`}
    </div>`).join("")}</div>`;
}

function viewLanding(mode) {
  document.title = "Summarizer · Summaries of lectures and PDFs, in Urdu or English";
  root().innerHTML = `
  <header class="site-nav">
    <a class="logo" href="#/"><span class="logo-mark">${icon("notebook-pen", "icon-sm")}</span>Summarizer</a>
    <nav><a href="#features" data-scroll>${t("Features")}</a><a href="#pricing" data-scroll>${t("Pricing")}</a>
      ${langSwitch()}<a class="btn btn-secondary btn-sm" href="#/" data-mode="login">${t("Sign in")}</a></nav>
  </header>
  <main>
    <section class="hero">
      <div>
                <h1>${t("Turn any lecture into")} <span class="accent">${t("notes you can study from")}</span>${{ ur: "۔", hi: "।", bn: "।", ar: "." }[LANG.code] || "."}</h1>
        <p class="lede">${t("Upload a class recording, a voice note, a video lecture or a PDF. Get clear notes, flashcards and practice quizzes in minutes, and ask questions about it.")}</p>
        <p class="hero-points"><span>${t("Free to start")}</span><span>${t("Works on your phone")}</span><span>${t("Notes link back to the moment")}</span></p>
        <p class="langline">English · اردو · हिन्दी · العربية · Español · +${Object.keys(NOTE_LANGS).length - 5}</p>
      </div>
      <div class="card auth-card">
        <h2 id="authTitle"></h2><p class="muted small" id="authSub"></p>
        <div class="auth-tabs" role="tablist">
          <button role="tab" data-mode="login">${t("Sign in")}</button><button role="tab" data-mode="signup">${t("Create account")}</button>
        </div>
        <form id="authForm" class="stack" novalidate>
          <div class="field"><label class="label" for="email">${t("Email")}</label><input class="input" id="email" type="email" autocomplete="email" required></div>
          <div class="field"><label class="label" for="pw">${t("Password")}</label><input class="input" id="pw" type="password" minlength="8" required></div>
          <p class="form-error" id="authErr"></p>
          <button class="btn btn-primary btn-lg btn-block" id="authBtn" type="submit"></button>
          <p class="xs subtle" style="text-align:center">${t("Only upload files you have the right to use.")}</p>
        </form>
      </div>
    </section>
    <section class="band" id="features"><div class="band-inner">
      <h2>${t("Everything you need to revise")}</h2>
      <p class="sub">${t("Eight kinds of notes from one upload, in the language you study in.")}</p>
      <div class="features">
        <div class="feature"><h3>${t("Any lecture, any length")}</h3><p>${t("Video, audio, PDF, Word, PowerPoint and subtitles. Long classes are handled in parts, so nothing is skipped.")}</p></div>
        <div class="feature"><h3>${t("Your language, done right")}</h3><p>${t("Notes in English, Urdu, Hindi, Arabic and more, with PDF and Word files that keep every script joined and in the right direction.")}</p></div>
        <div class="feature"><h3>${t("Every point has a source")}</h3><p>${t("Tap a timestamp to hear the exact moment, or see the page it came from. Check anything before the exam.")}</p></div>
        <div class="feature"><h3>${t("Practise, don't just read")}</h3><p>${t("MCQs in MDCAT style, exam questions with model answers and flip cards you can export to Anki.")}</p></div>
        <div class="feature"><h3>${t("Ask your lecture")}</h3><p>${t('"What did sir say about the exam?" Answers come from your file, with the time it was said.')}</p></div>
        <div class="feature"><h3>${t("Share with your class")}</h3><p>${t("Send a read-only link to your notes in the class WhatsApp group. Your file and chat stay private.")}</p></div>
      </div>
    </div></section>
    <section class="band"><div class="band-inner">
      <h2>${t("How it works")}</h2>
      <div class="steps">
        <div class="step"><h3>${t("Upload")}</h3><p>${t("Drop a recording or document from your phone or computer.")}</p></div>
        <div class="step"><h3>${t("We transcribe and read it")}</h3><p>${t("Speech becomes text with timestamps; documents are read page by page.")}</p></div>
        <div class="step"><h3>${t("Study")}</h3><p>${t("Read the notes, flip the cards, take the quiz, download a PDF.")}</p></div>
      </div>
    </div></section>
    <section class="band" id="pricing"><div class="band-inner">
      <h2>${t("Simple pricing")}</h2><p class="sub">${t("Start free. Upgrade when you need more.")}</p>
      ${plansHtml(null, false)}
    </div></section>
  </main>
  <footer class="site-footer"><span>© ${new Date().getFullYear()} Radixyn</span><span class="spacer"></span><a href="https://radixyn.com">radixyn.com</a></footer>`;

  const setMode = (m) => {
    mode = m;
    $$(".auth-tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.mode === m));
    $("#authTitle").textContent = m === "signup" ? t("Create your free account") : t("Welcome back");
    $("#authSub").textContent = m === "signup" ? t("60 minutes of lectures and 150 pages free every month.") : t("Sign in to see your notes.");
    $("#authBtn").textContent = m === "signup" ? t("Create account") : t("Sign in");
    $("#pw").autocomplete = m === "signup" ? "new-password" : "current-password";
    $("#authErr").textContent = "";
  };
  $$("[data-mode]").forEach((b) => (b.onclick = (e) => { e.preventDefault(); setMode(b.dataset.mode); $("#email").focus(); $(".auth-card").scrollIntoView({ behavior: "smooth", block: "center" }); }));
  $$("[data-scroll]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); $(a.getAttribute("href")).scrollIntoView({ behavior: "smooth" }); }));
  $$('a[href="#/signup"]').forEach((a) => (a.onclick = (e) => { e.preventDefault(); setMode("signup"); window.scrollTo({ top: 0, behavior: "smooth" }); $("#email").focus(); }));
  setMode(mode);
  $("#authForm").onsubmit = async (e) => {
    e.preventDefault();
    const email = $("#email").value.trim(), pw = $("#pw").value;
    if (!/^\S+@\S+\.\S+$/.test(email)) return ($("#authErr").textContent = t("Enter a valid email address."));
    if (pw.length < 8) return ($("#authErr").textContent = t("Use at least 8 characters for the password."));
    const btn = $("#authBtn"); btn.disabled = true; btn.innerHTML = `${icon("loader-circle", "spin")} ${t("Please wait")}`;
    try {
      await api(mode === "signup" ? "/api/auth/signup" : "/api/auth/login", { method: "POST", body: { email, password: pw } });
      state.me = null; location.hash = "#/"; route();
    } catch (err) { $("#authErr").textContent = err.message; setMode(mode); $("#authErr").textContent = err.message; }
    finally { btn.disabled = false; }
  };
}

function langSwitch(cls = "select-sm") {
  return `<label class="sr-only" for="uiLangSel">${t("Interface language")}</label><select class="select ${cls} lang-select" id="uiLangSel" data-lang-select title="${t("Interface language")}">
    ${UI_LANGS.map((l) => `<option value="${l.code}" ${l.code === LANG.code ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select>`;
}
document.addEventListener("change", async (e) => {
  if (!e.target.matches("[data-lang-select]")) return;
  await setLang(e.target.value); route();
});

// Which language to answer a chat question in: the question's own script, else the notes language.
function questionLang(q) {
  const has = (re) => (q.match(re) || []).length > 2;
  if (has(/[\u0900-\u097f]/g)) return "hi";
  if (has(/[\u0980-\u09ff]/g)) return "bn";
  if (has(/[\u0600-\u06ff]/g)) return /[ٹڈڑںےۓپچگکی]/.test(q) ? "ur" : "ar"; // Urdu letters vs Arabic ones (ك ي)
  if (/\b(kya|hai|ka|ki|ke|mein|aur|nahi|kaise|batao|samjhao)\b/i.test(q)) return "roman";
  return state.lang && state.lang !== "same" ? state.lang : LANG.code;
}

/* ============================== app shell ============================== */
function shell(active, content) {
  const u = state.me.user;
  root().innerHTML = `
  <div class="shell" id="shell">
    <aside class="sidebar" aria-label="Main">
      <a class="logo" href="#/"><span class="logo-mark">${icon("notebook-pen", "icon-sm")}</span>Summarizer</a>
      <button class="btn btn-primary btn-block" id="navUpload">${icon("upload")} ${t("Upload a file")}</button>
      <nav class="nav">
        <a href="#/" ${active === "library" ? 'aria-current="page"' : ""}>${icon("layers")} ${t("Library")} <span class="count" id="navCount"></span></a>
        <a href="#/account" ${active === "account" ? 'aria-current="page"' : ""}>${icon("settings")} ${t("Account and plan")}</a>
      </nav>
      <div class="sidebar-foot">
        <div class="field"><span class="label xs">${icon("languages", "icon-sm")} ${t("Interface language")}</span>${langSwitch()}</div>
        <div class="usage-mini" id="usageMini"></div>
        <div class="menu-wrap">
          <button class="me btn-ghost btn" style="height:auto;width:100%;justify-content:flex-start" id="meBtn" aria-haspopup="true">
            <span class="avatar">${esc((u.name || u.email)[0])}</span>
            <span class="who" style="text-align:start"><div>${esc(u.name || u.email.split("@")[0])}</div><div class="xs subtle" id="planLine"></div></span>
            ${icon("ellipsis", "icon-sm")}
          </button>
          <div class="menu" id="meMenu" hidden style="bottom:calc(100% + 6px);top:auto;inset-inline-start:0">
            <div class="menu-label">${esc(u.email)}</div>
            <button data-act="theme">${icon(document.documentElement.dataset.theme === "dark" ? "sun" : "moon")} ${document.documentElement.dataset.theme === "dark" ? t("Light mode") : t("Dark mode")}</button>
            <button data-act="account">${icon("settings")} ${t("Account and plan")}</button>
            <hr><button data-act="logout">${icon("log-out")} ${t("Sign out")}</button>
          </div>
        </div>
      </div>
    </aside>
    <div class="main">
      <div class="topbar">
        <button class="btn btn-ghost btn-icon" id="navToggle" aria-label="${t("Open menu")}">${icon("menu")}</button>
        <a class="logo" href="#/"><span class="logo-mark">${icon("notebook-pen", "icon-sm")}</span>Summarizer</a>
        <span class="spacer"></span>
        <button class="btn btn-primary btn-sm" id="topUpload">${icon("upload", "icon-sm")} ${t("Upload")}</button>
      </div>
      <main class="page" id="page">${content}</main>
    </div>
  </div>`;
  const sh = $("#shell");
  $("#navToggle").onclick = () => sh.classList.toggle("nav-open");
  sh.addEventListener("click", (e) => { if (sh.classList.contains("nav-open") && !e.target.closest(".sidebar") && !e.target.closest("#navToggle")) sh.classList.remove("nav-open"); });
  const goUpload = () => { sh.classList.remove("nav-open"); if ((location.hash || "#/") === "#/") $("#fileInput") && $("#fileInput").click(); else { location.hash = "#/"; setTimeout(() => $("#fileInput") && $("#fileInput").click(), 300); } };
  $("#navUpload").onclick = goUpload; $("#topUpload").onclick = goUpload;
  $("#meBtn").onclick = (e) => { e.stopPropagation(); $("#meMenu").hidden = !$("#meMenu").hidden; };
  document.addEventListener("click", () => $("#meMenu") && ($("#meMenu").hidden = true), { once: true });
  $$("#meMenu [data-act]").forEach((b) => (b.onclick = async () => {
    const a = b.dataset.act;
    if (a === "theme") { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; document.documentElement.dataset.theme = t; localStorage.setItem("theme", t); route(); }
    if (a === "account") location.hash = "#/account";
    if (a === "logout") { await api("/api/auth/logout", { method: "POST" }); state.me = null; location.hash = "#/"; route(); }
  }));
  renderSidebarBits();
}

function meterClass(used, limit) { const r = used / limit; return r >= 1 ? "full" : r > 0.8 ? "warn" : ""; }
function renderSidebarBits() {
  if (!state.me || !$("#usageMini")) return;
  const u = state.me.usage, names = { media_minutes: t("Lecture minutes"), doc_pages: t("Document pages"), ai_actions: t("AI notes and answers") };
  $("#usageMini").innerHTML = `<div class="row" style="justify-content:space-between"><span class="section-title" style="font-size:11px">${t("This month")}</span>
    ${state.me.user.effective_plan === "free" ? `<a href="#/account" class="xs" style="font-weight:600">${t("Upgrade")}</a>` : ""}</div>` +
    Object.entries(u).map(([k, v]) => `<div><div class="u-row"><span>${names[k]}</span><span class="u-val" dir="ltr"><b>${Math.round(v.used)}</b> / ${v.limit.toLocaleString()}</span></div>
    <div class="meter ${meterClass(v.used, v.limit)}"><span style="width:${Math.min(100, (100 * v.used) / v.limit)}%"></span></div></div>`).join("");
  $("#planLine").textContent = t("{p} plan", { p: t(state.me.plan.title) });
}

/* ============================== library ============================== */
async function viewLibrary() {
  document.title = "Library · Summarizer";
  const o = state.opts;
  const savedLang = localStorage.getItem("outLang") || "en";
  const savedFmts = JSON.parse(localStorage.getItem("formats") || '["short","notes"]');
  shell("library", `
    <div class="page-head"><div><h1>${t("Library")}</h1><p>${t("Your lectures, recordings and documents.")}</p></div></div>
    <section class="card upload" aria-label="Upload">
      <label class="dropzone" id="drop" for="fileInput">
        <input id="fileInput" type="file" accept="${TYPES}" class="sr-only">
        <div class="dz-icon">${icon("upload", "icon-lg")}</div>
        <strong>${t("Drop a file here, or choose one")}</strong>
        <div class="types">${t("Video, audio, PDF, Word, PowerPoint, text or subtitles · up to {n} MB on your plan", { n: state.me.plan.max_file_mb })}</div>
      </label>
      <div class="upload-opts">
        <div class="field"><label class="label" for="srcLang">${t("The file is in")}</label><select class="select" id="srcLang">
          ${Object.entries(o.source_languages).map(([k, v]) => `<option value="${k}">${k === "auto" ? t("Detect the language") : esc(v)}</option>`).join("")}</select></div>
        <div class="field"><label class="label" for="outLang">${t("Write my notes in")}</label><select class="select" id="outLang">
          ${Object.entries(o.languages).map(([k, v]) => `<option value="${k}" ${k === savedLang ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
      </div>
      <div class="field"><span class="label">${t("Make these right away")}</span><div class="chips" id="fmtChips">
        ${Object.entries(o.formats).map(([k, v]) => `<label class="chip"><input type="checkbox" value="${k}" ${savedFmts.includes(k) ? "checked" : ""}>${icon("check")}${esc(t(v))}</label>`).join("")}
      </div><span class="xs subtle">${t("Each one uses one AI note from your monthly allowance. You can make the others later.")}</span></div>
      <div id="uploads" class="stack"></div>
    </section>
    <div class="toolbar">
      <h2 style="font-size:var(--fs-lg)">${t("Files")}</h2><span class="spacer"></span>
      <div class="search">${icon("search")}<input class="input" id="q" placeholder="${t("Search files")}" aria-label="${t("Search files")}"></div>
      <select class="select select-sm" id="kindFilter" style="width:auto" aria-label="Filter by type"><option value="">${t("All types")}</option><option value="video">${t("Video")}</option><option value="audio">${t("Audio")}</option><option value="doc">${t("Documents")}</option></select>
    </div>
    <section class="card files" id="files"><div style="padding:var(--s-5)" class="stack"><div class="skeleton" style="width:60%"></div><div class="skeleton" style="width:40%"></div></div></section>`);

  const drop = $("#drop");
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (e) => { e.preventDefault(); [...e.dataTransfer.files].slice(0, 3).forEach(upload); });
  $("#fileInput").onchange = (e) => { [...e.target.files].slice(0, 3).forEach(upload); e.target.value = ""; };
  $("#outLang").onchange = (e) => localStorage.setItem("outLang", e.target.value);
  $("#fmtChips").onchange = () => localStorage.setItem("formats", JSON.stringify($$("#fmtChips input:checked").map((i) => i.value)));
  $("#q").oninput = renderFiles; $("#kindFilter").onchange = renderFiles;
  await loadFiles();
  renderUploads();
}

let filesCache = [];
async function loadFiles() {
  try { filesCache = await api("/api/files"); } catch (e) { toast(e.message, "error"); return; }
  renderFiles();
  const busy = filesCache.some((f) => !["ready", "failed"].includes(f.status));
  stopPoll();
  if (busy) state.poll = setInterval(async () => { if ((location.hash || "#/") !== "#/") return stopPoll(); await loadFiles(); refreshMe(); }, 3000);
}

function statusBadge(f) {
  if (f.status === "ready") return `<span class="badge badge-success"><span class="dot"></span>${t("Ready")}</span>`;
  if (f.status === "failed") return `<span class="badge badge-danger"><span class="dot"></span>${t("Failed")}</span>`;
  const j = f.job || {};
  if (j.status === "running") return `<span class="badge badge-info"><span class="dot pulse"></span>${f.kind === "doc" ? t("Reading") : t("Transcribing")} ${Math.round((j.progress || 0) * 100)}%</span>`;
  return `<span class="badge badge-warning"><span class="dot pulse"></span>${t("In line")}</span>`;
}
function fileMeta(f) {
  return [f.kind === "doc" ? (f.pages ? (LANG.code !== "en" ? t("{n} pages", { n: f.pages }) : `${f.pages} page${f.pages > 1 ? "s" : ""}`) : t("Document")) : dur(f.duration), f.size ? size(f.size) : ""].filter(Boolean).map((x) => `<bdi>${esc(x)}</bdi>`).join(" · ");
}
function renderFiles() {
  const el = $("#files"); if (!el) return;
  const q = ($("#q").value || "").toLowerCase(), k = $("#kindFilter").value;
  const list = filesCache.filter((f) => (!q || f.name.toLowerCase().includes(q)) && (!k || f.kind === k));
  $("#navCount").textContent = filesCache.length || "";
  if (!filesCache.length) {
    el.innerHTML = `<div class="empty"><div class="empty-icon">${icon("notebook-pen")}</div><h3>${t("No files yet")}</h3>
      <p>${t("Upload your first lecture, voice note or PDF above. Notes are usually ready in a few minutes.")}</p>
      <button class="btn btn-primary" onclick="document.getElementById('fileInput').click()">${icon("upload")} ${t("Upload a file")}</button></div>`;
    return;
  }
  if (!list.length) { el.innerHTML = `<div class="empty"><h3>${t("No matches")}</h3><p>${t("Try another search.")}</p></div>`; return; }
  el.innerHTML = list.map((f) => `
    <div class="file-row" data-id="${f.id}" tabindex="0" role="link" aria-label="${esc(f.name)}">
      <div class="kind-icon kind-${f.kind}">${icon(KIND_ICON[f.kind])}</div>
      <div style="min-width:0"><div class="file-name" ${dirAttr(f.name)}>${esc(f.name)}</div><div class="file-meta">${fileMeta(f)}</div></div>
      <div>${statusBadge(f)}</div>
      <div class="date">${ago(f.created)}</div>
      <div class="row-menu">${icon("chevron-right", "icon-sm subtle")}</div>
    </div>`).join("");
  $$(".file-row", el).forEach((r) => { r.onclick = () => (location.hash = "#/f/" + r.dataset.id); r.onkeydown = (e) => e.key === "Enter" && r.click(); });
}

function renderUploads() {
  const el = $("#uploads"); if (!el) return;
  el.innerHTML = state.uploads.map((u) => `<div class="uploading"><div class="kind-icon kind-${u.kind}" style="width:32px;height:32px">${icon(KIND_ICON[u.kind], "icon-sm")}</div>
    <div style="flex:1;min-width:0"><div class="small file-name">${esc(u.name)}</div><div class="meter" style="margin-top:6px"><span style="width:${u.pct}%"></span></div></div>
    <span class="xs subtle">${u.pct < 100 ? u.pct + "%" : t("Processing")}</span></div>`).join("");
}

function kindOf(name) {
  const ext = name.split(".").pop().toLowerCase();
  if (["mp4", "mkv", "mov", "webm", "avi", "m4v", "mpeg", "mpg", "wmv", "flv", "ts"].includes(ext)) return "video";
  if (["pdf", "docx", "pptx", "txt", "md", "srt", "vtt"].includes(ext)) return "doc";
  return "audio";
}

function upload(file) {
  const maxB = state.me.plan.max_file_mb * 1048576;
  if (file.size > maxB) { toast(t("{f} is bigger than your plan's {n} MB limit.", { f: file.name, n: state.me.plan.max_file_mb }), "error"); return; }
  const fd = new FormData();
  fd.append("file", file);
  fd.append("source_lang", $("#srcLang").value);
  fd.append("out_lang", $("#outLang").value);
  fd.append("formats", $$("#fmtChips input:checked").map((i) => i.value).join(","));
  const item = { name: file.name, kind: kindOf(file.name), pct: 0 };
  state.uploads.push(item); renderUploads();
  const xhr = new XMLHttpRequest();
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) { item.pct = Math.round((100 * e.loaded) / e.total); renderUploads(); } };
  xhr.onload = async () => {
    state.uploads = state.uploads.filter((x) => x !== item); renderUploads();
    let d = {}; try { d = JSON.parse(xhr.responseText); } catch {}
    if (xhr.status >= 300) { toast(d.error || t("The upload didn't work. Please try again."), "error"); return; }
    toast(t("{f} uploaded. We'll let you know here when the notes are ready.", { f: file.name }), "ok");
    await loadFiles(); refreshMe();
  };
  xhr.onerror = () => { state.uploads = state.uploads.filter((x) => x !== item); renderUploads(); toast(t("The upload stopped. Check your connection and try again."), "error"); };
  xhr.open("POST", "/api/files"); xhr.send(fd);
}

/* ============================== file view ============================== */
async function viewFile(id) {
  shell("library", `<nav class="crumbs"><a href="#/">${icon("chevron-left", "icon-sm flip-rtl")} ${t("Library")}</a></nav><div id="fileBody">
    <div class="stack"><div class="skeleton" style="width:50%;height:28px"></div><div class="skeleton" style="width:30%"></div></div></div>`);
  state.file = null; state.tab = null; state.lang = null; state.quiz = {}; state.shared = null;
  await loadFile(id, true);
}

async function loadFile(id, first) {
  if (location.hash !== "#/f/" + id) return stopPoll();
  let f;
  try { f = state.shared ? null : await api("/api/files/" + id); } catch (e) {
    $("#fileBody").innerHTML = `<div class="card empty"><div class="empty-icon">${icon("circle-alert")}</div><h3>${esc(e.message)}</h3><p>${t("It may have been deleted.")}</p><a class="btn btn-secondary" href="#/">${t("Back to library")}</a></div>`;
    return stopPoll();
  }
  const prev = state.file;
  state.file = f;
  document.title = `${f.name} · Summarizer`;
  const sig = (x) => x && JSON.stringify([x.status, x.job && x.job.progress, x.outputs.map((o) => o.fmt + o.lang), x.jobs.map((j) => j.id + j.status + j.progress)]);
  if (first || sig(prev) !== sig(f)) renderFile(first || (prev && prev.status) !== f.status);
  const busy = f.status !== "ready" && f.status !== "failed" || f.jobs.some((j) => j.status === "queued" || j.status === "running");
  if (busy && !state.poll) state.poll = setInterval(() => loadFile(id), 2000);
  if (!busy && state.poll) { stopPoll(); refreshMe(); }
}

function fileHeader(f, actions = true) {
  const tr = f.transcript;
  const langName = (tr && (NOTE_LANGS[tr.language] || SOURCE_NAMES[tr.language] || tr.language)) || "";
  return `<div class="file-head">
    <div class="kind-icon kind-${f.kind}" style="width:48px;height:48px">${icon(KIND_ICON[f.kind], "icon-lg")}</div>
    <div style="flex:1;min-width:240px">
      <h1 ${dirAttr(f.name)}>${esc(f.name.replace(/\.[^.]+$/, ""))}</h1>
      <div class="meta-line">
        ${f.duration ? `<span>${icon("clock")}${dur(f.duration)}</span>` : ""}
        ${f.pages ? `<span>${icon("file-text")}${t("{n} pages", { n: f.pages })}</span>` : ""}
        ${langName ? `<span>${icon("globe")}${esc(langName)}</span>` : ""}
        ${f.created ? `<span>${icon("upload")}${ago(f.created)}</span>` : ""}
        ${tr && tr.seconds > 1 ? `<span>${icon("gauge")}${t("Processed in {t}", { t: dur(tr.seconds) })}</span>` : ""}
      </div>
    </div>
    ${actions ? `<div class="row actions">
      <button class="btn btn-secondary" id="btnShare" ${f.status !== "ready" ? "disabled" : ""}>${icon("share-2")} ${t("Share")}</button>
      <div class="menu-wrap"><button class="btn btn-secondary btn-icon" id="btnMore" aria-label="${t("More actions")}" aria-haspopup="true">${icon("ellipsis")}</button>
        <div class="menu" id="moreMenu" hidden>
          <button data-act="rename">${icon("notebook-pen")} ${t("Rename")}</button>
          ${f.status === "ready" ? `<button data-act="pack">${icon("download")} ${t("Download study pack (PDF)")}</button><button data-act="print">${icon("file-text")} ${t("Print notes")}</button>` : ""}
          <hr><button data-act="delete" style="color:var(--danger-text)">${icon("trash-2")} ${t("Delete file")}</button>
        </div></div>
    </div>` : ""}
  </div>`;
}

function renderFile(full) {
  const f = state.file, body = $("#fileBody");
  if (!body) return;
  if (f.status !== "ready") {
    const j = f.job || {}, p = j.progress || 0, doc = f.kind === "doc";
    // 0 uploaded, 1 in line, 2 preparing / reading, 3 transcribing, 4 writing notes
    const stage = f.status === "failed" ? -1 : j.status !== "running" ? 1 : doc ? 2 : p < 0.03 ? 2 : 3;
    const st = (i, label) => `<div class="stage ${stage > i ? "done" : stage === i ? "on" : ""}">${icon(stage > i ? "check" : stage === i ? "loader-circle" : "clock", stage === i ? "spin" : "")}${label}</div>`;
    body.innerHTML = fileHeader(f) + (f.status === "failed"
      ? `<div class="card empty"><div class="empty-icon" style="background:var(--danger-soft);color:var(--danger-text)">${icon("circle-alert")}</div>
         <h3>${t("We couldn't process this file")}</h3><p>${esc(f.error || t("Something went wrong."))}</p>
         <div class="row" style="justify-content:center"><a class="btn btn-secondary" href="#/">${t("Back to library")}</a><button class="btn btn-danger" id="btnDel2">${icon("trash-2")} ${t("Delete it")}</button></div></div>`
      : `<div class="card processing">
          <div><h3 style="font-size:var(--fs-xl)">${doc ? t("Reading your document") : t("Transcribing your recording")}</h3>
          <p class="muted" style="margin-top:4px">${t("You can leave this page; we'll keep working.")}</p></div>
          <div class="meter ${j.status === "running" && p > 0.02 ? "" : "indeterminate"}"><span style="width:${Math.round(p * 100)}%"></span></div>
          ${st(0, t("Uploaded"))}${st(1, t("Waiting for a free slot") + (j.position ? ` (${j.position})` : ""))}${doc ? st(2, t("Reading the pages")) : st(2, t("Preparing the audio")) + st(3, t("Turning speech into text") + (stage === 3 ? ` · ${Math.round(p * 100)}%` : ""))}${st(4, t("Writing your notes"))}
        </div>`);
    bindHeader();
    const d2 = $("#btnDel2"); if (d2) d2.onclick = deleteFile;
    return;
  }
  if (full || !$("#outCard")) {
    const media = f.kind !== "doc";
    body.innerHTML = fileHeader(f, !state.shared) + `
      <div class="file-grid">
        <section class="card" id="outCard"><div class="tabs" role="tablist" id="tabs"></div><div id="outBar"></div><div id="outBody"></div></section>
        <aside class="aside">
          ${media ? `<div class="card media">${f.kind === "video" ? `<video id="media" controls playsinline preload="metadata" src="${state.shared ? "" : `/api/files/${f.id}/media`}"></video>`
            : `<div class="audio-wrap"><audio id="media" controls preload="metadata" src="/api/files/${f.id}/media"></audio></div>`}</div>` : ""}
          ${state.shared ? "" : `<section class="card chat" aria-label="Ask about this file">
            <div class="card-head">${icon("message-square")}<h3>${f.kind === "doc" ? t("Ask about this document") : t("Ask about this lecture")}</h3><span class="spacer"></span>
              <button class="btn btn-ghost btn-sm btn-icon" id="chatClear" title="${t("Clear the chat")}" aria-label="${t("Clear the chat")}">${icon("refresh-cw", "icon-sm")}</button></div>
            <div class="chat-log" id="chatLog"></div>
            <form class="chat-form" id="chatForm"><input class="input" id="chatInput" dir="auto" placeholder="${t("Ask in any language…")}" autocomplete="off" aria-label="${t("Your question")}">
              <button class="btn btn-primary btn-icon" aria-label="${t("Send")}">${icon("send-horizontal", "flip-rtl")}</button></form>
          </section>`}
        </aside>
      </div>`;
    bindHeader();
    if (!state.shared) { bindChat(); loadChat(); }
    bindMediaSync();
  }
  renderTabs();
}

function bindHeader() {
  const more = $("#btnMore");
  if (more) {
    more.onclick = (e) => { e.stopPropagation(); $("#moreMenu").hidden = !$("#moreMenu").hidden; };
    document.addEventListener("click", () => $("#moreMenu") && ($("#moreMenu").hidden = true));
    $$("#moreMenu [data-act]").forEach((b) => (b.onclick = () => {
      const a = b.dataset.act;
      if (a === "delete") deleteFile();
      if (a === "rename") renameFile();
      if (a === "pack") download("pack", "pdf");
      if (a === "print") window.print();
    }));
  }
  const share = $("#btnShare"); if (share) share.onclick = shareDialog;
}

async function deleteFile() {
  const ok = await confirmDialog({ title: t("Delete this file?"), body: t("The upload, transcript, notes and chat are removed for good, and any share link stops working."), ok: t("Delete"), danger: true });
  if (!ok) return;
  try { await api("/api/files/" + state.file.id, { method: "DELETE" }); toast(t("File deleted"), "ok"); location.hash = "#/"; refreshMe(); } catch (e) { toast(e.message, "error"); }
}

function renameFile() {
  const f = state.file;
  const d = dialog(`<form class="dialog-body" id="renForm"><h2>${t("Rename")}</h2><div class="field"><label class="label" for="newName">${t("Name")}</label>
    <input class="input" id="newName" dir="auto" value="${esc(f.name.replace(/\.[^.]+$/, ""))}" maxlength="110"></div></form>
    <div class="dialog-actions"><button class="btn btn-secondary" data-close>${t("Cancel")}</button><button class="btn btn-primary" form="renForm">${t("Save")}</button></div>`);
  const inp = $("#newName", d); inp.select();
  $("#renForm", d).onsubmit = async (e) => {
    e.preventDefault();
    const ext = (f.name.match(/\.[^.]+$/) || [""])[0];
    try { await api("/api/files/" + f.id, { method: "PATCH", body: { name: inp.value.trim() + ext } }); d.close(); loadFile(f.id, true); } catch (err) { toast(err.message, "error"); }
  };
}

async function shareDialog() {
  const f = state.file;
  let s;
  try { s = (await api(`/api/files/${f.id}/share`)).share || (await api(`/api/files/${f.id}/share`, { method: "POST", body: { with_transcript: false } })); }
  catch (e) { return toast(e.message, "error"); }
  s.url = `${location.origin}/#/s/${s.token}`;
  const d = dialog(`<div class="dialog-body"><h2>${t("Share notes")}</h2>
    <p class="muted small">${t("Anyone with this link can read the notes you've made. They can't see your file or your chat, and they don't need an account.")}</p>
    <div class="code-box"><span style="flex:1" id="shareUrl">${esc(s.url)}</span><button class="btn btn-secondary btn-sm" id="copyLink">${icon("copy", "icon-sm")} ${t("Copy")}</button></div>
    <label class="check"><input type="checkbox" id="shareTr" ${s.with_transcript ? "checked" : ""}> ${f.kind === "doc" ? t("Also show the full text") : t("Also show the full transcript")}</label>
    ${s.views ? `<p class="xs subtle">${t("Views so far: {n}", { n: s.views })}</p>` : ""}
    <a class="btn btn-secondary" target="_blank" rel="noopener" href="https://wa.me/?text=${encodeURIComponent(`Notes for ${f.name.replace(/\.[^.]+$/, "")}: ${s.url}`)}">${icon("send-horizontal", "flip-rtl")} ${t("Send on WhatsApp")}</a>
    </div><div class="dialog-actions"><button class="btn btn-ghost" id="stopShare" style="margin-inline-end:auto;color:var(--danger-text)">${t("Stop sharing")}</button><button class="btn btn-primary" data-close>${t("Done")}</button></div>`);
  $("#copyLink", d).onclick = async () => { try { await navigator.clipboard.writeText(s.url); toast(t("Link copied"), "ok"); } catch { toast(t("Select the link and copy it"), "error"); } };
  $("#shareTr", d).onchange = async (e) => { try { await api(`/api/files/${f.id}/share`, { method: "POST", body: { with_transcript: e.target.checked } }); } catch (err) { toast(err.message, "error"); } };
  $("#stopShare", d).onclick = async () => { await api(`/api/files/${f.id}/share`, { method: "DELETE" }); d.close(); toast(t("Sharing stopped. The link no longer works."), "ok"); };
}

/* ---------- tabs and outputs ---------- */
function availableLangs(f) { return [...new Set(f.outputs.map((o) => o.lang))]; }
function renderTabs() {
  const f = state.file, ro = !!state.shared;
  if (!state.lang) {
    // open in the language that has the most notes made
    const n = {}; f.outputs.forEach((o) => (n[o.lang] = (n[o.lang] || 0) + 1));
    state.lang = Object.keys(n).sort((a, b) => n[b] - n[a])[0] || localStorage.getItem("outLang") || "en";
  }
  if (ro && !availableLangs(f).includes(state.lang) && availableLangs(f).length) state.lang = availableLangs(f)[0];
  let tabs = Object.keys(FMT).filter((k) => !ro || f.outputs.some((o) => o.fmt === k && o.lang === state.lang));
  if (!ro || f.transcript) tabs.push("transcript");
  if (!ro) tabs.push("extract");
  if (!state.tab || !tabs.includes(state.tab)) {
    const firstMade = f.outputs.find((o) => o.lang === state.lang);
    state.tab = firstMade ? firstMade.fmt : tabs[0];
  }
  const title = (k) => (k === "extract" ? t("Extract") : k === "transcript" ? (f.kind === "doc" ? t("Full text") : t("Transcript")) : t(state.opts.formats[k]));
  const mark = (k) => (k === "transcript" || k === "extract" ? "" : f.outputs.some((o) => o.fmt === k && o.lang === state.lang) ? `<span class="ready" aria-label="made"></span>`
    : f.jobs.some((j) => j.params.fmt === k && j.params.lang === state.lang && ["queued", "running"].includes(j.status)) ? icon("loader-circle", "spin") : "");
  $("#tabs").innerHTML = tabs.map((k) => `<button class="tab" role="tab" aria-selected="${k === state.tab}" data-k="${k}">${icon(k === "extract" ? "search" : k === "transcript" ? (f.kind === "doc" ? "file-text" : "audio-lines") : FMT[k].icon)}${esc(title(k))}${mark(k)}</button>`).join("");
  $$("#tabs .tab").forEach((b) => (b.onclick = () => { state.tab = b.dataset.k; renderTabs(); }));
  const active = $("#tabs .tab[aria-selected=true]"); if (active) active.scrollIntoView({ block: "nearest", inline: "nearest" });
  renderOut();
}

function outBar(k, out) {
  const ro = !!state.shared, f = state.file;
  const langs = ro ? availableLangs(f) : Object.keys(state.opts.languages);
  const langSel = k === "transcript" ? "" : `<label class="sr-only" for="langSel">${t("Language")}</label><select class="select select-sm" id="langSel" style="width:auto">
    ${langs.map((l) => `<option value="${l}" ${l === state.lang ? "selected" : ""}>${esc(state.opts.languages[l])}</option>`).join("")}</select>`;
  if (ro) return `<div class="out-bar">${langSel}</div>`;
  let dl = [];
  if (k === "transcript") dl = [["pdf", "PDF"], ["docx", t("Word")], ["txt", t("Text")]].concat(f.kind === "doc" ? [] : [["srt", t("Subtitles (SRT)")], ["vtt", t("Subtitles (VTT)")]]);
  else if (out) dl = [["pdf", "PDF"], ["docx", t("Word") + " (.docx)"], ["md", "Markdown"], ["txt", t("Text")]].concat(k === "flashcards" ? [["csv", t("Anki / Quizlet cards")]] : []);
  return `<div class="out-bar">${langSel}<span class="spacer"></span>
    ${out || k === "transcript" ? `<button class="btn btn-ghost btn-sm" id="copyOut">${icon("copy", "icon-sm")} ${t("Copy")}</button>` : ""}
    ${dl.length ? `<div class="menu-wrap"><button class="btn btn-secondary btn-sm" id="dlBtn" aria-haspopup="true">${icon("download", "icon-sm")} ${t("Download")} ${icon("chevron-down", "icon-sm")}</button>
      <div class="menu" id="dlMenu" hidden>${dl.map(([v, l]) => `<button data-fmt="${v}">${esc(l)}</button>`).join("")}</div></div>` : ""}</div>`;
}

function renderOut() {
  const f = state.file, k = state.tab, ro = !!state.shared;
  const out = f.outputs.find((o) => o.fmt === k && o.lang === state.lang);
  const job = f.jobs.find((j) => j.params.fmt === k && j.params.lang === state.lang);
  $("#outBar").innerHTML = outBar(k, out);
  const ls = $("#langSel"); if (ls) ls.onchange = (e) => { state.lang = e.target.value; renderTabs(); };
  const dlb = $("#dlBtn");
  if (dlb) { dlb.onclick = (e) => { e.stopPropagation(); $("#dlMenu").hidden = !$("#dlMenu").hidden; };
    document.addEventListener("click", () => $("#dlMenu") && ($("#dlMenu").hidden = true));
    $$("#dlMenu [data-fmt]").forEach((b) => (b.onclick = () => download(k, b.dataset.fmt))); }
  const cp = $("#copyOut"); if (cp) cp.onclick = () => copyOut(k, out);
  const body = $("#outBody");
  if (k === "transcript") { body.innerHTML = transcriptHtml(f); return; }
  if (k === "extract") { renderExtract(body); return; }
  if (!out) {
    if (job && ["queued", "running"].includes(job.status)) {
      body.innerHTML = `<div class="generate"><div class="empty-icon" style="width:48px;height:48px;border-radius:14px;display:grid;place-items:center;margin:0 auto;background:var(--primary-soft);color:var(--primary-text)">${icon("loader-circle", "spin icon-lg")}</div>
        <h3>${t("Writing your {x}…", { x: esc(LANG.code === "en" ? state.opts.formats[k].toLowerCase() : t(state.opts.formats[k])) })}</h3><p>${job.status === "queued" && job.position ? t("{n} ahead of you.", { n: job.position }) + " " : ""}${t("This usually takes under a minute.")}</p>
        <div class="meter indeterminate" style="max-width:280px;margin:0 auto"><span></span></div></div>`;
      return;
    }
    const failed = job && job.status === "failed";
    body.innerHTML = `<div class="generate"><div style="width:48px;height:48px;border-radius:14px;display:grid;place-items:center;margin:0 auto;background:var(--primary-soft);color:var(--primary-text)">${icon(FMT[k].icon, "icon-lg")}</div>
      <h3>${esc(t(state.opts.formats[k]))}</h3><p>${esc(t(FMT[k].desc))}</p>
      ${failed ? `<p class="form-error" style="margin-bottom:var(--s-4)">${t("Last try didn't work: {m}", { m: esc(job.message) })}</p>` : ""}
      <button class="btn btn-primary btn-lg" id="makeBtn">${failed ? icon("refresh-cw") + " " + t("Try again") : t("Make it in {l}", { l: esc(state.opts.languages[state.lang]) })}</button>
      <p class="xs subtle" style="margin-top:var(--s-3)">${t("Uses 1 of your {n} AI notes left this month", { n: state.me.usage.ai_actions.limit - Math.round(state.me.usage.ai_actions.used) })}</p></div>`;
    $("#makeBtn").onclick = makeOutput;
    return;
  }
  const d = out.data;
  if (d.markdown) body.innerHTML = `<article class="doc">${markdown(d.markdown)}</article>`;
  else if (k === "flashcards") body.innerHTML = flashHtml(d);
  else if (k === "qa") body.innerHTML = `<div class="qa">${d.items.map((c, i) => `<details ${i === 0 ? "open" : ""} ${dirAttr(c.q)}><summary>${icon("chevron-right", "icon-sm")}<span>${inline(c.q)}</span></summary>
    <div class="ans">${inline(c.a)} ${c.ref ? refs(`[${esc(c.ref)}]`) : ""}</div></details>`).join("")}</div>`;
  else if (k === "quiz") { body.innerHTML = quizHtml(d); bindQuiz(d); }
  else if (k === "chapters") body.innerHTML = `<div class="chapters">${d.chapters.map((c) => `<div class="chapter" ${dirAttr(c.title + c.summary)}>
    <div>${c.ref ? refs(`[${esc(c.ref)}]`) : ""}</div><div><h4>${esc(c.title)}</h4><p>${esc(c.summary)}</p></div></div>`).join("")}</div>`;
  else if (k === "mindmap") {
    const walk = (nodes, lvl) => `<ul>${nodes.map((n) => `<li class="mm-l${lvl}"><span class="mm-node" ${dirAttr(n.label)}>${esc(n.label)}</span>${n.children && n.children.length ? walk(n.children, lvl + 1) : ""}</li>`).join("")}</ul>`;
    body.innerHTML = `<div class="mindmap"><ul class="mm-tree"><li><span class="mm-node mm-root" ${dirAttr(d.root)}>${esc(d.root || f.name)}</span>${walk(d.children || [], 1)}</li></ul></div>`;
  }
  $$(".flash", body).forEach((c) => (c.onclick = (e) => { if (!e.target.closest(".ts")) c.classList.toggle("flipped"); }));
}

/* ---------- extract: only the data you ask for ---------- */
function exCard(e) {
  const items = e.items || [];
  return `<section class="ex-card" data-id="${esc(e.id)}"><div class="ex-head"><div class="ex-q" ${dirAttr(e.query)}>${esc(e.query)}</div>
    <div class="row"><span class="xs subtle">${t("{n} found", { n: items.length })}</span><span class="spacer"></span>
      ${items.length ? `<button class="btn btn-ghost btn-sm" data-ex="copy">${icon("copy", "icon-sm")} ${t("Copy")}</button><button class="btn btn-ghost btn-sm" data-ex="csv">${icon("download", "icon-sm")} CSV</button>` : ""}
      <button class="btn btn-ghost btn-sm" data-ex="del">${icon("trash-2", "icon-sm")} ${t("Delete")}</button></div></div>
    ${items.length ? `<ol class="ex-items">${items.map((i) => `<li ${dirAttr(i.text)}><span>${inline(i.text)}</span>${i.ref ? " " + refs(`[${esc(i.ref)}]`) : ""}</li>`).join("")}</ol>`
      : `<p class="muted">${t("Nothing matching that was found in this file.")}</p>`}</section>`;
}
function renderExtract(body) {
  const f = state.file;
  f.extracts = f.extracts || [];
  body.innerHTML = `<div class="extract"><form id="exForm" class="stack">
      <label class="label" for="exQ">${t("Describe what you want from this file")}</label>
      <textarea class="input" id="exQ" rows="3" maxlength="500" placeholder="${esc(t("For example: all dates and deadlines, every definition, or only what was said about chapter 3."))}"></textarea>
      <div class="row"><button class="btn btn-primary" id="exGo" type="submit">${t("Extract")}</button><span class="xs subtle">${t("Searches the whole file and uses 1 AI note.")}</span></div></form>
    <div id="exList">${f.extracts.length ? `<h3 class="ex-title">${t("Earlier requests")}</h3>` : ""}${f.extracts.map(exCard).join("")}</div></div>`;
  $("#exForm").onsubmit = async (ev) => {
    ev.preventDefault();
    const q = $("#exQ").value.trim(); if (q.length < 3) return $("#exQ").focus();
    const btn = $("#exGo"); btn.disabled = true; btn.innerHTML = `${icon("loader-circle", "spin")} ${t("Extracting…")}`;
    try {
      const r = await api(`/api/files/${f.id}/extracts`, { method: "POST", body: { query: q, lang: state.lang || "en" } });
      f.extracts.unshift(r); refreshMe(); renderExtract(body);
    } catch (e) {
      btn.disabled = false; btn.textContent = t("Extract");
      if (e.status === 402) { if (await confirmDialog({ title: t("You've used this month's allowance"), body: e.message, ok: t("See plans") })) location.hash = "#/account"; }
      else toast(e.message, "error");
    }
  };
  $$(".ex-card", body).forEach((card) => {
    const e = f.extracts.find((x) => x.id === card.dataset.id), texts = (e.items || []).map((i) => i.text);
    $$("[data-ex]", card).forEach((b) => (b.onclick = async () => {
      if (b.dataset.ex === "copy") navigator.clipboard.writeText(texts.join("\n")).then(() => toast(t("Copied"), "ok"));
      else if (b.dataset.ex === "csv") {
        const q = (v) => '"' + String(v).replace(/"/g, '""') + '"';
        const csv = "\ufefftext,reference\n" + e.items.map((i) => q(i.text) + "," + q(i.ref || "")).join("\n");
        const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
        a.download = `${f.name.replace(/\.[^.]+$/, "")}-extract.csv`; document.body.appendChild(a); a.click(); a.remove();
      } else {
        try { await api(`/api/files/${f.id}/extracts/${e.id}`, { method: "DELETE" }); f.extracts = f.extracts.filter((x) => x.id !== e.id); renderExtract(body); }
        catch (err) { toast(err.message, "error"); }
      }
    }));
  });
}

function transcriptHtml(f) {
  const segs = (f.transcript && f.transcript.segments) || [];
  if (!segs.length) return `<div class="empty"><p>${t("No text.")}</p></div>`;
  return `<div class="transcript">${segs.map((s, i) => `<div class="tseg" data-i="${i}" ${s.start != null ? `data-s="${s.start}" data-e="${s.end}"` : ""}>
    ${s.start != null ? `<a class="ts" data-t="${s.start}">${clock(s.start)}</a>` : `<span class="ts">p.${s.page}</span>`}<div ${dirAttr(s.text)}>${esc(s.text)}</div></div>`).join("")}</div>`;
}

function flashHtml(d) {
  return `<div class="study-bar">${icon("square-stack", "icon-sm")} ${t("{n} cards · tap a card to flip it", { n: d.items.length })}</div>
    <div class="cards">${d.items.map((c, i) => `<button class="flash" aria-label="${t("Card {n}", { n: i + 1 })}">
      <div class="flash-inner"><div class="flash-face"><span class="side">${t("Card {n}", { n: i + 1 })}</span><div class="q" ${dirAttr(c.q)}>${inline(c.q)}</div></div>
      <div class="flash-face back"><span class="side">${t("Answer")}</span><div ${dirAttr(c.a)}>${inline(c.a)}</div>${c.ref ? `<div>${refs(`[${esc(c.ref)}]`)}</div>` : ""}</div></div></button>`).join("")}</div>`;
}

function quizHtml(d) {
  const ans = state.quiz[state.lang] || {};
  const done = Object.keys(ans).length, right = Object.entries(ans).filter(([i, a]) => d.questions[i] && d.questions[i].answer === a).length;
  return `<div class="quiz">
    ${done === d.questions.length ? `<div class="score">${icon("graduation-cap")} ${t("You got {r} of {n} right ({p}%).", { r: right, n: d.questions.length, p: Math.round((100 * right) / d.questions.length) })}
      <span class="spacer"></span><button class="btn btn-secondary btn-sm" id="quizReset">${icon("refresh-cw", "icon-sm")} ${t("Try again")}</button></div>`
      : `<p class="small subtle">${t("{d} of {n} answered · pick an answer to check it", { d: done, n: d.questions.length })}</p>`}
    ${d.questions.map((q, i) => {
      const picked = ans[i];
      return `<div class="qcard" data-i="${i}" ${dirAttr(q.q)}><div class="qn">${t("Question {n}", { n: i + 1 })}</div><div class="qq">${inline(q.q)}</div>
        ${q.options.map((o, j) => `<button class="opt ${picked != null && j === q.answer ? "right" : ""} ${picked === j && j !== q.answer ? "wrong" : ""}" data-j="${j}" ${picked != null ? "disabled" : ""}>
          <span class="letter">${"ABCDEF"[j]}</span><span>${inline(o)}</span></button>`).join("")}
        ${picked != null ? `<div class="explain">${picked === q.answer ? `<b>${t("Correct.")}</b> ` : `<b>${t("The answer is {a}.", { a: "ABCDEF"[q.answer] })}</b> `}${inline(q.explain || "")} ${q.ref ? refs(`[${esc(q.ref)}]`) : ""}</div>` : ""}
      </div>`;
    }).join("")}</div>`;
}
function bindQuiz(d) {
  $$(".qcard .opt").forEach((b) => (b.onclick = () => {
    const i = +b.closest(".qcard").dataset.i;
    state.quiz[state.lang] = { ...(state.quiz[state.lang] || {}), [i]: +b.dataset.j };
    const y = window.scrollY; renderOut(); window.scrollTo(0, y);
  }));
  const r = $("#quizReset"); if (r) r.onclick = () => { state.quiz[state.lang] = {}; renderOut(); };
}

async function makeOutput() {
  const btn = $("#makeBtn"); btn.disabled = true; btn.innerHTML = `${icon("loader-circle", "spin")} ${t("Starting")}`;
  try {
    await api(`/api/files/${state.file.id}/outputs`, { method: "POST", body: { fmt: state.tab, lang: state.lang } });
    await loadFile(state.file.id);
  } catch (e) {
    btn.disabled = false; btn.textContent = t("Try again");
    if (e.status === 402) {
      const go = await confirmDialog({ title: t("You've used this month's allowance"), body: e.message, ok: t("See plans") });
      if (go) location.hash = "#/account";
    } else toast(e.message, "error");
  }
}

async function download(what, fmt) {
  const f = state.file;
  try {
    toast(t("Preparing your download…"));
    const blob = await api(`/api/files/${f.id}/export?what=${what}&format=${fmt}&lang=${state.lang || "en"}`);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${f.name.replace(/\.[^.]+$/, "")}-${what}.${fmt === "csv" ? "txt" : fmt}`;
    document.body.appendChild(a); a.click(); a.remove();
  } catch (e) { toast(e.message, "error"); }
}

function copyOut(k, out) {
  const text = k === "transcript" ? $("#outBody").innerText : $("#outBody").innerText;
  navigator.clipboard.writeText(text).then(() => toast(t("Copied"), "ok"), () => toast(t("Couldn't copy here"), "error"));
}

/* ---------- media sync ---------- */
function bindMediaSync() {
  const m = $("#media");
  if (!m) return;
  let last = -1;
  m.addEventListener("timeupdate", () => {
    if (state.tab !== "transcript") return;
    const t = m.currentTime, segs = $$(".tseg[data-s]");
    const cur = segs.find((s) => t >= +s.dataset.s && t < +s.dataset.e);
    const i = cur ? +cur.dataset.i : -1;
    if (i === last) return; last = i;
    segs.forEach((s) => s.classList.toggle("active", s === cur));
    if (cur) cur.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("a.ts[data-t]"); if (!a) return;
  e.preventDefault();
  const m = $("#media"); if (!m) { toast(t("Open the file to play this part")); return; }
  m.currentTime = +a.dataset.t; m.play().catch(() => {});
  if (m.getBoundingClientRect().top < 0 || m.getBoundingClientRect().bottom > innerHeight) m.scrollIntoView({ behavior: "smooth", block: "center" });
});

/* ---------- chat ---------- */
function addBubble(role, text) {
  const div = document.createElement("div");
  div.className = `bubble ${role}`;
  if (isRtl(text)) div.dir = "rtl";
  div.innerHTML = role === "assistant" ? markdown(text) : esc(text);
  $("#chatLog").appendChild(div);
  $("#chatLog").scrollTop = 1e9;
  return div;
}
async function loadChat() {
  let h = [];
  try { h = await api(`/api/files/${state.file.id}/chat`); } catch {}
  const log = $("#chatLog"); if (!log) return;
  log.innerHTML = "";
  if (!h.length) {
    const doc = state.file.kind === "doc";
    const qs = (doc ? ["Explain the main idea simply", "What are the key definitions?"] : ["What did the teacher say about the exam?", "Explain the hardest part simply"]).map((q) => t(q))
      .concat(LANG.code === "en" ? [doc ? "اس کا خلاصہ اردو میں بتائیں" : "اہم نکات اردو میں بتائیں"] : []);
    log.innerHTML = `<div class="stack" style="margin:auto 0 0"><p class="small subtle">${doc ? t("Answers come from this document, with the page they came from.") : t("Answers come from this lecture, with the time they came from.")}</p>
      <div class="suggest">${qs.map((q) => `<button ${dirAttr(q)}>${esc(q)}</button>`).join("")}</div></div>`;
    $$(".suggest button", log).forEach((b) => (b.onclick = () => { $("#chatInput").value = b.textContent; $("#chatForm").requestSubmit(); }));
  }
  h.forEach((m) => addBubble(m.role, m.content));
}
function bindChat() {
  $("#chatForm").onsubmit = async (e) => {
    e.preventDefault();
    const inp = $("#chatInput"), q = inp.value.trim();
    if (!q) return;
    const sug = $("#chatLog .suggest"); if (sug) sug.parentElement.remove();
    inp.value = ""; addBubble("user", q);
    const wait = addBubble("assistant", ""); wait.innerHTML = `<span class="typing"><i></i><i></i><i></i></span>`;
    const lang = questionLang(q);
    try {
      const r = await api(`/api/files/${state.file.id}/chat`, { method: "POST", body: { message: q, lang } });
      wait.dir = isRtl(r.answer) ? "rtl" : "auto"; wait.innerHTML = markdown(r.answer); refreshMe();
    } catch (err) { wait.innerHTML = `<span style="color:var(--danger-text)">${esc(err.message)}</span>`; }
    $("#chatLog").scrollTop = 1e9;
  };
  $("#chatClear").onclick = async () => { await api(`/api/files/${state.file.id}/chat`, { method: "DELETE" }); loadChat(); };
}

/* ============================== account ============================== */
async function viewAccount() {
  document.title = "Account · Summarizer";
  await refreshMe();
  const me = state.me, u = me.user;
  shell("account", `<div class="page-head"><div><h1>${t("Account and plan")}</h1><p>${esc(u.email)}</p></div></div><div class="settings" id="settings"></div>`);
  const bill = await api("/api/billing").catch(() => ({}));
  const names = { media_minutes: [t("Lecture minutes"), t("min")], doc_pages: [t("Document pages"), t("pages")], ai_actions: [t("AI notes and answers"), ""] };
  const until = u.plan_until && u.effective_plan !== "free" ? new Date(u.plan_until * 1000).toLocaleDateString(LOCALE_TAG[LANG.code], { day: "numeric", month: "long", year: "numeric" }) : "";
  $("#settings").innerHTML = `
    <section class="card"><div class="card-head">${icon("gauge")}<h2>${t("Usage this month")}</h2><span class="spacer"></span><span class="badge">${t("Resets on the 1st")}</span></div>
      <div class="usage-grid">${Object.entries(me.usage).map(([k, v]) => `<div class="usage-item"><div class="small muted">${names[k][0]}</div>
        <div class="u-num">${Math.round(v.used).toLocaleString()} <small>${t("of {n} {u}", { n: v.limit.toLocaleString(), u: names[k][1] })}</small></div>
        <div class="meter ${meterClass(v.used, v.limit)}"><span style="width:${Math.min(100, (100 * v.used) / v.limit)}%"></span></div></div>`).join("")}</div></section>
    <section class="card"><div class="card-head">${icon("credit-card")}<h2>${t("Plan")}</h2><span class="spacer"></span>
      <span class="badge badge-success">${esc(t(me.plan.title))}${until ? " · " + t("paid until {d}", { d: until }) : ""}</span></div>
      <div style="padding:0 var(--s-5) var(--s-5)">${plansHtml(u.effective_plan, true)}</div></section>
    <section class="card"><div class="card-head">${icon("lock")}<h2>${t("Password")}</h2></div>
      <form id="pwForm" class="card-pad stack" style="max-width:420px">
        <div class="field"><label class="label" for="pwOld">${t("Current password")}</label><input class="input" type="password" id="pwOld" autocomplete="current-password" required></div>
        <div class="field"><label class="label" for="pwNew">${t("New password")}</label><input class="input" type="password" id="pwNew" minlength="8" autocomplete="new-password" required></div>
        <p class="form-error" id="pwErr"></p><div><button class="btn btn-primary">${t("Change password")}</button></div>
        <p class="xs subtle">${t("Changing it signs you out on your other devices.")}</p></form></section>
    ${u.is_admin ? `<section class="card"><div class="card-head">${icon("shield-check")}<h2>Admin</h2></div><div id="adminStats" class="stat-grid"><div class="skeleton"></div></div></section>` : ""}`;

  $$("[data-upgrade]").forEach((b) => (b.onclick = () => checkout(b.dataset.upgrade, bill)));
  $("#pwForm").onsubmit = async (e) => {
    e.preventDefault(); $("#pwErr").textContent = "";
    try { await api("/api/auth/password", { method: "POST", body: { old: $("#pwOld").value, new: $("#pwNew").value } }); e.target.reset(); toast(t("Password changed"), "ok"); }
    catch (err) { $("#pwErr").textContent = err.message; }
  };
  if (u.is_admin) api("/api/admin/stats").then((s) => {
    const l = s.last_30_days, users = Object.values(s.users).reduce((a, b) => a + b, 0);
    const stat = (v, k) => `<div class="stat"><div class="v">${esc(v)}</div><div class="k">${esc(k)}</div></div>`;
    $("#adminStats").innerHTML = stat(users, "users") + stat(s.users.pro || 0, "Pro") + stat(s.users.max || 0, "Max") + stat("$" + s.ai_spend_today_usd, `AI spend today${s.daily_budget_usd ? " of $" + s.daily_budget_usd : ""}`)
      + stat(l.summaries, "notes made, 30 days") + stat("$" + l.ai_cost_usd, "AI cost, 30 days") + stat(l.media_minutes, "lecture minutes, 30 days") + stat(l.speed ? "x" + l.speed : "–", "transcription speed");
  }).catch(() => {});
}

function checkout(plan, bill) {
  const me = state.me.user;
  if (bill.paddle && bill.paddle.prices && bill.paddle.prices[plan]) {
    const go = () => {
      Paddle.Environment.set(bill.paddle.env === "production" ? "production" : "sandbox");
      Paddle.Initialize({ token: bill.paddle.token });
      Paddle.Checkout.open({ items: [{ priceId: bill.paddle.prices[plan], quantity: 1 }], customer: { email: me.email }, customData: { user_id: me.id, email: me.email } });
    };
    if (window.Paddle) return go();
    const s = document.createElement("script"); s.src = "https://cdn.paddle.com/paddle/v2/paddle.js"; s.onload = go; document.head.appendChild(s);
    return;
  }
  if (bill.gumroad && bill.gumroad[plan]) {
    confirmDialog({ title: t("Pay on Gumroad"), body: `Use the same email as your Radixyn account (${me.email}) when you pay, so your plan switches on by itself.`, ok: t("Continue to Gumroad") })
      .then((ok) => ok && window.open(bill.gumroad[plan], "_blank", "noopener"));
    return;
  }
  toast(t("Payments aren't switched on yet. Please contact Radixyn."), "error");
}

/* ============================== shared page ============================== */
async function viewShared(token) {
  root().innerHTML = `<div class="shared-top"><header class="site-nav"><a class="logo" href="/"><span class="logo-mark">${icon("notebook-pen", "icon-sm")}</span>Summarizer</a>
    <nav>${langSwitch()}<a class="btn btn-primary btn-sm" href="/#/signup">${t("Try it free")}</a></nav></header></div><main class="page" id="page"><div id="fileBody"><div class="skeleton" style="width:40%;height:28px"></div></div></main>`;
  try {
    const d = await api("/api/shared/" + token);
    state.shared = token;
    state.file = { ...d, id: null, status: "ready", jobs: [] }; state.tab = null; state.lang = null; state.quiz = {};
    document.title = `${d.name} · notes on Radixyn`;
    $("#fileBody").innerHTML = fileHeader(state.file, false) + `<section class="card" id="outCard"><div class="tabs" role="tablist" id="tabs"></div><div id="outBar"></div><div id="outBody"></div></section>
      <div class="cta"><div><b>${t("Make notes like these from your own lectures")}</b><p>${t("Free to start · notes in {n} languages", { n: Object.keys(NOTE_LANGS).length })}</p></div><a class="btn btn-primary" href="/#/signup">${t("Try Summarizer")}</a></div>`;
    if (!d.outputs.length && !d.transcript) { $("#outBody").innerHTML = `<div class="empty"><h3>${t("Nothing to show yet")}</h3></div>`; return; }
    renderTabs();
  } catch (e) {
    $("#fileBody").innerHTML = `<div class="card empty"><div class="empty-icon">${icon("link")}</div><h3>${esc(e.message)}</h3><p>${t("Ask the person who sent it for a new link.")}</p><a class="btn btn-primary" href="/">${t("Go to Summarizer")}</a></div>`;
  }
}

/* ============================== boot ============================== */
(async function boot() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
  await loadLocale(LANG.code);
  applyLang();
  try { state.opts = await api("/api/options"); NOTE_LANGS = state.opts.languages; SOURCE_NAMES = state.opts.source_languages; }
  catch (e) { root().innerHTML = `<div class="page"><div class="card empty"><h3>${t("Radixyn is unreachable")}</h3><p>${esc(e.message)}</p></div></div>`; return; }
  route();
})();
