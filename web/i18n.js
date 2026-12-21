// Interface languages. English text is the key; each other language lives in locales/<code>.json and is
// loaded only when picked. A missing phrase falls back to English, so a half-done translation never breaks a page.
"use strict";
const UI_LANGS = [
  { code: "en", name: "English", dir: "ltr" },
  { code: "ur", name: "اردو", dir: "rtl" },
  { code: "hi", name: "हिन्दी", dir: "ltr" },
  { code: "bn", name: "বাংলা", dir: "ltr" },
  { code: "ar", name: "العربية", dir: "rtl" },
  { code: "es", name: "Español", dir: "ltr" },
  { code: "fr", name: "Français", dir: "ltr" },
  { code: "pt", name: "Português", dir: "ltr" },
  { code: "id", name: "Bahasa Indonesia", dir: "ltr" },
  { code: "tr", name: "Türkçe", dir: "ltr" },
];
const LOCALE_TAG = { en: undefined, ur: "ur-PK", hi: "hi-IN", bn: "bn-BD", ar: "ar", es: "es", fr: "fr", pt: "pt-BR", id: "id-ID", tr: "tr-TR" };

function pickStartLang() {
  const saved = localStorage.getItem("uiLang");
  if (saved && UI_LANGS.some((l) => l.code === saved)) return saved;
  for (const want of navigator.languages || [navigator.language || "en"]) {
    const base = String(want).toLowerCase().split("-")[0];
    if (UI_LANGS.some((l) => l.code === base)) return base;
  }
  return "en";
}

const LANG = { code: pickStartLang() };
let DICT = {};

async function loadLocale(code) {
  if (code === "en") { DICT = {}; return; }
  try {
    const r = await fetch(`locales/${code}.json`, { credentials: "same-origin" });
    DICT = r.ok ? await r.json() : {};
  } catch { DICT = {}; }
}

function t(s, vars) {
  let out = DICT[s] || s;
  if (vars) out = out.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
  return out;
}

function applyLang() {
  const l = UI_LANGS.find((x) => x.code === LANG.code) || UI_LANGS[0];
  document.documentElement.lang = l.code;
  document.documentElement.dir = l.dir;
}

async function setLang(code) {
  LANG.code = code;
  localStorage.setItem("uiLang", code);
  await loadLocale(code);
  applyLang();
}

applyLang();
