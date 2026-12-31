/* Shared Frontend State, REST API Helper, and Formatting Utilities */

import { FRIENDLY_APP_NAMES } from "./constants.js";

export const state = {
  activeTab: "mixer",
  eqChannel: "game",
  snapshot: null,
  presetsByChannel: {},
  editingPreset: null,
  eqDirty: false,
  eqFilter: "all",
  eqUseTag: "",
  eqAbMode: "B",
  eqSavedSnapshot: null,
  eqHoverNodeIdx: -1,
  selectedBandIdx: 0,
  draggingNodeIdx: -1,
  draggingFaderId: null,
  lastMasterEditTs: 0,
  isDraggingRange: false,
  isDraggingChip: false,
  mixerBuilt: false,
  lastChipsSignature: "",
  lastDevicesSignature: "",
  pendingMicEngine: null,
  pendingMicSince: 0,
  ws: null,
};

let toastTimer = null;
export function showToast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 2400);
}

export async function api(method, url, body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || res.statusText);
  }
  return res.json();
}

export function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function debounce(fn, ms) {
  let t = null;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

export function dbToPct(db) {
  const clamped = Math.max(-65, Math.min(0, Number(db ?? -96)));
  return ((clamped + 65) / 65) * 100;
}

export function deviceNameById(id) {
  if (!id || !state.snapshot) return "Directo / Sin bus";
  const found = (state.snapshot.devices || []).find((d) => d.id === id);
  if (found) return found.name;
  const remembered = state.snapshot.device_names?.[id];
  return remembered || "No conectado";
}

export function formatAppName(exeKey, fallbackDisplay) {
  const key = (exeKey || "").toLowerCase();
  if (FRIENDLY_APP_NAMES[key]) return FRIENDLY_APP_NAMES[key];
  const base = (fallbackDisplay || exeKey || "").replace(/\.exe$/i, "").trim();
  if (!base) return exeKey;
  if (base === base.toUpperCase() && base.length > 3) {
    return base
      .toLowerCase()
      .replace(/(^|[\s._-])([a-z])/g, (_, sep, ch) => `${sep}${ch.toUpperCase()}`);
  }
  return base;
}

export async function loadPresetsForChannel(ch, query = "") {
  const params = new URLSearchParams({ channel: ch });
  if (query) params.set("q", query);
  const res = await api("GET", `/api/presets?${params.toString()}`);
  state.presetsByChannel[ch] = res.presets || [];
  return state.presetsByChannel[ch];
}

export async function preloadAllChannelPresets() {
  await Promise.all(["game", "chat", "media", "aux", "mic"].map((c) => loadPresetsForChannel(c)));
}

export async function copyTextToClipboard(text) {
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {}
  }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.style.position = "fixed";
  ta.style.left = "-9999px";
  ta.style.top = "0";
  document.body.appendChild(ta);
  ta.focus();
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch (_) {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok;
}
