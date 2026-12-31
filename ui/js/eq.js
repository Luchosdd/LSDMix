/* Tab 2: Redesigned 10-Band Parametric EQ Canvas, Profiles, AutoEq.app Import & Studio Controls */

import { CHANNEL_ICONS, CHANNEL_META } from "./constants.js";
import {
  api,
  copyTextToClipboard,
  debounce,
  esc,
  loadPresetsForChannel,
  showToast,
  state,
} from "./state.js";

const LOG_MIN = Math.log10(20);
const LOG_MAX = Math.log10(20000);
const DB_RANGE = 15;
const PAD = { left: 42, right: 18, top: 24, bottom: 24 };
const MAX_HISTORY = 40;
const QUICK_COLLAPSE_KEY = "lsdmix_eq_quick_collapsed";
const DEFAULT_FREQS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const NO_GAIN_TYPES = new Set(["high_pass", "low_pass", "notch"]);
const APO_EXPORT_TYPES = {
  peaking: "PK",
  low_shelf: "LSC",
  high_shelf: "HSC",
  low_pass: "LPQ",
  high_pass: "HPQ",
  notch: "NO",
};

const USE_TAG_LABELS = {
  gaming: "Gaming",
  movies: "Películas",
  music: "Música",
  voice: "Voz",
};

const FREQ_ZONES = [
  { label: "Sub", from: 20, to: 60 },
  { label: "Graves", from: 60, to: 200 },
  { label: "Medios-g", from: 200, to: 500 },
  { label: "Medios", from: 500, to: 2000 },
  { label: "Presencia", from: 2000, to: 6000 },
  { label: "Brillo", from: 6000, to: 20000 },
];

let undoStack = [];
let redoStack = [];
let dragHistoryPushed = false;
let sliderHistoryArmed = false;
let activeProfileModalMode = null; // "new" | "save-copy" | "rename" | "clone" | "delete"
let lastAutoeqParsed = null;

function isFactoryPreset(preset) {
  return !preset || !preset.is_custom;
}

function getDisplayPreset() {
  if (state.eqAbMode === "A" && state.eqSavedSnapshot) {
    return state.eqSavedSnapshot;
  }
  return state.editingPreset;
}

function normalizeLocalPreset(preset) {
  const p = structuredClone(preset || {});
  const bands = Array.isArray(p.bands) ? p.bands : [];
  while (bands.length < 10) {
    const idx = bands.length;
    bands.push({
      band: idx + 1,
      enabled: true,
      type: "peaking",
      frequency_hz: DEFAULT_FREQS[idx],
      gain_db: 0,
      q: 0.7071,
    });
  }
  p.bands = bands.slice(0, 10).map((b, i) => ({
    band: i + 1,
    enabled: b.enabled !== false,
    type: b.type || "peaking",
    frequency_hz: Number(b.frequency_hz || DEFAULT_FREQS[i]),
    gain_db: Number(b.gain_db || 0),
    q: Number(b.q || 0.7071),
  }));
  p.audio_enhancements = {
    bass_boost_db: Number(p.audio_enhancements?.bass_boost_db || 0),
    treble_boost_db: Number(p.audio_enhancements?.treble_boost_db || 0),
    voice_clarity: Number(p.audio_enhancements?.voice_clarity || 0),
  };
  const eqOn = p.eq_enabled !== false && p.global_enabled !== false;
  p.eq_enabled = eqOn;
  p.global_enabled = eqOn;
  p.preamp_db = Number(p.preamp_db || 0);
  return p;
}

function pushHistorySnapshot() {
  if (!state.editingPreset) return;
  undoStack.push(structuredClone(state.editingPreset));
  if (undoStack.length > MAX_HISTORY) undoStack.shift();
  redoStack = [];
  updateUndoRedoButtons();
}

function resetHistory() {
  undoStack = [];
  redoStack = [];
  updateUndoRedoButtons();
}

function updateUndoRedoButtons() {
  const btnU = document.getElementById("btn-eq-undo");
  const btnR = document.getElementById("btn-eq-redo");
  if (btnU) btnU.disabled = undoStack.length === 0;
  if (btnR) btnR.disabled = redoStack.length === 0;
}

function formatFreqShort(hz) {
  const f = Number(hz || 0);
  if (f >= 1000) return `${(f / 1000).toFixed(f >= 10000 ? 0 : 1)}k`;
  return `${Math.round(f)}`;
}

function freqToSliderPos(hz) {
  const clamped = Math.max(20, Math.min(20000, Number(hz || 1000)));
  return Math.round(((Math.log10(clamped) - LOG_MIN) / (LOG_MAX - LOG_MIN)) * 1000);
}

function sliderPosToFreq(pos) {
  const t = Math.max(0, Math.min(1, Number(pos || 0) / 1000));
  return Math.round(Math.pow(10, LOG_MIN + t * (LOG_MAX - LOG_MIN)));
}

function presetToApoLocal(preset) {
  const name = (preset.name || "LSDMix Preset").trim();
  const preamp = Number(preset.preamp_db || 0);
  const lines = [
    `# LSDMix Preset: ${name}`,
    `Preamp: ${preamp >= 0 ? "+" : ""}${preamp.toFixed(1)} dB`,
  ];
  (preset.bands || []).slice(0, 10).forEach((b, idx) => {
    const on = b.enabled ? "ON" : "OFF";
    const code = APO_EXPORT_TYPES[b.type] || "PK";
    const freq = Number(b.frequency_hz || 1000);
    const freqStr = Math.abs(freq - Math.round(freq)) < 0.05 ? String(Math.round(freq)) : freq.toFixed(1);
    const qStr = Number(b.q || 0.7071).toFixed(2);
    if (NO_GAIN_TYPES.has(b.type)) {
      lines.push(`Filter ${idx + 1}: ${on} ${code} Fc ${freqStr} Hz Q ${qStr}`);
    } else {
      const g = Number(b.gain_db || 0);
      lines.push(`Filter ${idx + 1}: ${on} ${code} Fc ${freqStr} Hz Gain ${g >= 0 ? "+" : ""}${g.toFixed(1)} dB Q ${qStr}`);
    }
  });
  const enh = preset.audio_enhancements || {};
  const b = Number(enh.bass_boost_db || 0);
  const c = Number(enh.voice_clarity || 0);
  const t = Number(enh.treble_boost_db || 0);
  if (Math.abs(b) > 1e-3 || Math.abs(c) > 1e-3 || Math.abs(t) > 1e-3) {
    const fmt = (v) => `${v >= 0 ? "+" : ""}${v.toFixed(1)} dB`;
    lines.push(`# LSDMix Ajuste Rapido: Bass ${fmt(b)} | Clarity ${fmt(c)} | Treble ${fmt(t)}`);
  }
  return lines.join("\n") + "\n";
}

function setAbMode(mode, previewEngine = true) {
  state.eqAbMode = mode === "A" && state.eqSavedSnapshot ? "A" : "B";
  const btn = document.getElementById("btn-eq-ab");
  if (btn) {
    const isA = state.eqAbMode === "A";
    btn.classList.toggle("mode-a", isA);
    btn.disabled = !state.eqDirty && !isA;
    btn.innerHTML = isA
      ? `<span class="ab-tag">A</span><span class="ab-label">Original</span>`
      : `<span class="ab-tag">B</span><span class="ab-label">Editado</span>`;
  }
  syncToolbarAndControlsFromPreset(getDisplayPreset());
  drawEqCanvas();
  if (previewEngine) {
    const target = getDisplayPreset();
    if (target) {
      api("POST", "/api/eq/preview", { channel: state.eqChannel, preset: target }).catch(() => {});
    }
  }
}

export function updateEqBusBadge() {
  const badge = document.getElementById("eq-bus-badge");
  if (!badge) return;
  const ch = state.eqChannel;
  if (ch === "mic") {
    badge.textContent = "DSP Micrófono Activo";
    badge.classList.remove("warn");
    return;
  }
  const vdev = state.snapshot?.device_bindings?.bus_devices?.[ch];
  if (vdev) {
    badge.textContent = "EQ Bus Virtual Activo";
    badge.classList.remove("warn");
  } else {
    badge.textContent = "Sin cable virtual (solo volumen)";
    badge.classList.add("warn");
  }
}

function updateToolbarHeaderState() {
  const p = state.editingPreset;
  if (!p) return;
  const factory = isFactoryPreset(p);

  const titleEl = document.getElementById("eq-preset-title-text");
  if (titleEl) titleEl.textContent = p.name || "Predeterminado";

  const originBadge = document.getElementById("eq-preset-origin-badge");
  if (originBadge) {
    originBadge.textContent = factory ? "Fábrica" : "Personalizado";
    originBadge.className = `preset-tag ${factory ? "" : "custom"}`;
  }

  const dirtyBadge = document.getElementById("eq-dirty-badge");
  if (dirtyBadge) dirtyBadge.classList.toggle("hidden", !state.eqDirty);

  const btnDiscard = document.getElementById("btn-eq-discard");
  if (btnDiscard) btnDiscard.classList.toggle("hidden", !state.eqDirty);

  const btnRename = document.getElementById("btn-eq-rename");
  if (btnRename) btnRename.classList.toggle("hidden", factory);

  const btnDelete = document.getElementById("btn-eq-delete");
  if (btnDelete) btnDelete.classList.toggle("hidden", factory);

  const btnSaveLbl = document.getElementById("btn-eq-save-label");
  if (btnSaveLbl) btnSaveLbl.textContent = factory ? "Guardar copia" : "Guardar";

  const btnAb = document.getElementById("btn-eq-ab");
  if (btnAb) {
    btnAb.disabled = !state.eqDirty && state.eqAbMode !== "A";
  }
}

function syncToolbarAndControlsFromPreset(preset) {
  if (!preset) return;
  const eqOn = preset.eq_enabled !== false && preset.global_enabled !== false;
  document.getElementById("eq-enabled-toggle").checked = eqOn;

  const preampVal = Number(preset.preamp_db || 0);
  document.getElementById("eq-preamp-slider").value = String(preampVal);
  document.getElementById("eq-preamp-val").textContent = `${preampVal >= 0 ? "+" : ""}${preampVal.toFixed(1)} dB`;

  const isVoice = state.eqChannel === "chat" || state.eqChannel === "mic";
  document.getElementById("eq-enhancements-section").classList.toggle("hidden", isVoice);

  const enh = preset.audio_enhancements || {};
  document.getElementById("enh-bass").value = String(enh.bass_boost_db || 0);
  document.getElementById("enh-bass-val").textContent = `${Number(enh.bass_boost_db || 0).toFixed(1)} dB`;
  document.getElementById("enh-clarity").value = String(enh.voice_clarity || 0);
  document.getElementById("enh-clarity-val").textContent = `${Number(enh.voice_clarity || 0).toFixed(1)} dB`;
  document.getElementById("enh-treble").value = String(enh.treble_boost_db || 0);
  document.getElementById("enh-treble-val").textContent = `${Number(enh.treble_boost_db || 0).toFixed(1)} dB`;

  const canvasCard = document.getElementById("eq-canvas-card");
  if (canvasCard) canvasCard.classList.toggle("bypassed", !eqOn);
  const bypassOv = document.getElementById("eq-bypass-overlay");
  if (bypassOv) bypassOv.classList.toggle("hidden", eqOn);

  renderBandPills();
  renderSelectedBandControls();
  updatePeakBadge(preset);
}

function markDirtyAndPreview() {
  if (!state.editingPreset) return;
  if (state.eqAbMode === "A") {
    state.eqAbMode = "B";
    const btn = document.getElementById("btn-eq-ab");
    if (btn) {
      btn.classList.remove("mode-a");
      btn.innerHTML = `<span class="ab-tag">B</span><span class="ab-label">Editado</span>`;
    }
  }
  state.eqDirty = true;
  updateToolbarHeaderState();
  updatePeakBadge(state.editingPreset);
  drawEqCanvas();
  pushLiveEqPreview();
}

export async function openEqForChannel(ch) {
  state.eqChannel = ch;
  state.eqDirty = false;
  state.eqUseTag = "";
  state.eqAbMode = "B";
  state.eqHoverNodeIdx = -1;
  resetHistory();

  document.getElementById("panel-mixer").classList.remove("active");
  document.getElementById("panel-mic").classList.remove("active");
  document.getElementById("panel-devices").classList.remove("active");
  document.getElementById("panel-settings").classList.remove("active");
  const gearBtn = document.getElementById("btn-open-settings");
  if (gearBtn) gearBtn.classList.remove("active");
  const eqPanel = document.getElementById("panel-eq");
  eqPanel.classList.add("active");

  const meta = CHANNEL_META.find((m) => m.id === ch);
  if (meta) eqPanel.style.setProperty("--eq-accent", meta.accent);
  document.getElementById("eq-channel-title").textContent = meta ? meta.label : ch;
  const iconEl = document.getElementById("eq-channel-icon");
  if (iconEl) iconEl.innerHTML = CHANNEL_ICONS[ch] || "";
  document.getElementById("eq-preset-search").value = "";

  applyQuickCollapseState();

  const list = await loadPresetsForChannel(ch);
  const activeId = state.snapshot?.mixer?.channels?.[ch]?.active_preset_id;
  const activePreset = list.find((p) => p.id === activeId) || list[0];

  if (activePreset) {
    setEditingPreset(activePreset, { resetSaved: true });
  }
  renderEqPresetList();
  updateEqBusBadge();
  resizeAndDrawEqCanvas();
}

export function setEditingPreset(preset, { resetSaved = false } = {}) {
  const norm = normalizeLocalPreset(preset);
  state.editingPreset = norm;
  if (resetSaved) {
    state.eqSavedSnapshot = structuredClone(norm);
    state.eqDirty = false;
    state.eqAbMode = "B";
    resetHistory();
  }
  if (state.selectedBandIdx < 0 || state.selectedBandIdx >= norm.bands.length) {
    state.selectedBandIdx = 0;
  }

  updateToolbarHeaderState();
  setAbMode(state.eqAbMode, false);
  resizeAndDrawEqCanvas();
}

function presetMatchesUseTag(preset, tag) {
  if (!tag) return true;
  const n = String(preset?.name || "").trim().toLowerCase();
  if (!n || n === "flat" || n === "predeterminado") return false;

  if (tag === "music") {
    if (n.startsWith("music:")) return true;
    return /\b(music|música|musica|afrobeats|bright|classical|deep bass|edm|electronic|hip-hop|hiphop|jazz|k-pop|kpop|lo-fi|lofi|metal|pop|punchy|reggae|rock|synthwave|trap|hi-fi|hifi)\b/i.test(n);
  }
  if (tag === "movies") {
    if (n.startsWith("movie:")) return true;
    return /\b(movie|película|pelicula|cine|cinema|film|dialog|diálogo|dialogo|theater|surround|immersion)\b/i.test(n);
  }
  if (tag === "gaming") {
    if (n.startsWith("movie:") || n.startsWith("music:")) return false;
    return /\b(compe|competitive|fps|footsteps|immersion|gaming|juego|valorant|cs2|csgo|warzone|apex|fortnite|lol|esports|shooter|tactical)\b/i.test(n);
  }
  if (tag === "voice") {
    if (n.startsWith("music:") || n.startsWith("movie:")) return false;
    return /\b(podcast|clarity|broadcast|deep voice|less nasal|walkie|balanced|alias|voz|voice|chat|discord|mic|stream|radio|narration)\b/i.test(n);
  }
  return true;
}

function getFilteredPresets() {
  const list = state.presetsByChannel[state.eqChannel] || [];
  const q = (document.getElementById("eq-preset-search")?.value || "").trim().toLowerCase();
  return list.filter((p) => {
    if (state.eqFilter === "custom" && !p.is_custom) return false;
    if (state.eqFilter === "favorites" && !p.is_favorite) return false;
    if (state.eqUseTag && !presetMatchesUseTag(p, state.eqUseTag)) return false;
    if (q && !String(p.name || "").toLowerCase().includes(q)) return false;
    return true;
  });
}

function updateUseTagButtons() {
  const list = state.presetsByChannel[state.eqChannel] || [];
  document.querySelectorAll(".eq-use-tag").forEach((btn) => {
    const tag = btn.dataset.use || "";
    const count = list.filter((p) => presetMatchesUseTag(p, tag)).length;
    const isActive = state.eqUseTag === tag;
    btn.classList.toggle("active", isActive);
    btn.disabled = count === 0 && !isActive;
    const label = USE_TAG_LABELS[tag] || tag;
    btn.title = count > 0 ? `${label} (${count})` : `Sin perfiles de ${label} en este canal`;
  });
}

export function renderEqPresetList() {
  const container = document.getElementById("eq-preset-list");
  if (!container) return;

  document.querySelectorAll(".eq-filter-pill").forEach((pill) => {
    pill.classList.toggle("active", pill.dataset.filter === state.eqFilter);
  });
  updateUseTagButtons();

  const list = getFilteredPresets();
  const activeId = state.editingPreset?.id;
  container.innerHTML = "";

  if (list.length === 0) {
    const msg = state.eqUseTag
      ? `No hay perfiles de "${USE_TAG_LABELS[state.eqUseTag] || state.eqUseTag}" con este filtro. Tocá el tag para quitarlo.`
      : state.eqFilter === "custom"
      ? "Todavía no creaste perfiles en este canal. Usá \"Nuevo\" o \"AutoEq\" abajo."
      : state.eqFilter === "favorites"
      ? "No tenés favoritos marcados. Tocá la ★ en cualquier perfil."
      : "No se encontraron perfiles con esa búsqueda.";
    container.innerHTML = `<div class="preset-empty-msg">${esc(msg)}</div>`;
    return;
  }

  for (const p of list.slice(0, 140)) {
    const row = document.createElement("div");
    row.className = `preset-item ${p.id === activeId ? "active" : ""}`;
    row.setAttribute("role", "button");
    row.setAttribute("tabindex", "0");

    const nameSpan = document.createElement("span");
    nameSpan.className = "preset-item-name";
    nameSpan.textContent = p.name || "Sin nombre";
    nameSpan.title = p.name || "";

    const right = document.createElement("span");
    right.className = "preset-item-right";

    if (p.is_custom) {
      const tag = document.createElement("span");
      tag.className = "preset-tag custom";
      tag.textContent = "Custom";
      right.appendChild(tag);
    }

    const starBtn = document.createElement("button");
    starBtn.type = "button";
    starBtn.className = `preset-star-btn ${p.is_favorite ? "fav" : ""}`;
    starBtn.title = p.is_favorite ? "Quitar de favoritos" : "Agregar a favoritos";
    starBtn.textContent = p.is_favorite ? "★" : "☆";
    starBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      try {
        const res = await api("POST", `/api/presets/${encodeURIComponent(p.id)}/favorite`, {
          is_favorite: !p.is_favorite,
        });
        await loadPresetsForChannel(state.eqChannel);
        if (state.editingPreset?.id === p.id) {
          state.editingPreset.is_favorite = res.is_favorite;
        }
        renderEqPresetList();
      } catch (err) {
        showToast("No se pudo actualizar el favorito");
      }
    });
    right.appendChild(starBtn);

    row.appendChild(nameSpan);
    row.appendChild(right);

    const selectPreset = async () => {
      state.eqDirty = false;
      setEditingPreset(p, { resetSaved: true });
      renderEqPresetList();
      updateEqBusBadge();
      await api("POST", "/api/mixer/preset", { channel: state.eqChannel, preset_id: p.id });
    };
    row.addEventListener("click", selectPreset);
    row.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        selectPreset();
      }
    });
    container.appendChild(row);
  }
}

function renderBandPills() {
  const wrap = document.getElementById("eq-band-pills");
  if (!wrap) return;
  wrap.innerHTML = "";
  const preset = getDisplayPreset();
  const bands = preset?.bands || [];

  // Show pills ordered visually from low Hz to high Hz
  const ordered = bands
    .map((b, idx) => ({ b, idx }))
    .sort((a, b) => Number(a.b.frequency_hz) - Number(b.b.frequency_hz));

  ordered.forEach(({ b, idx }) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `band-pill ${idx === state.selectedBandIdx ? "active" : ""} ${!b.enabled ? "disabled-band" : ""}`;
    const fStr = formatFreqShort(b.frequency_hz);
    const valStr = NO_GAIN_TYPES.has(b.type)
      ? b.type === "high_pass"
        ? "HP"
        : b.type === "low_pass"
        ? "LP"
        : "NO"
      : `${b.gain_db > 0 ? "+" : ""}${Number(b.gain_db).toFixed(1)}`;
    btn.textContent = `${idx + 1}: ${fStr} (${valStr})`;
    btn.addEventListener("click", () => {
      state.selectedBandIdx = idx;
      renderBandPills();
      renderSelectedBandControls();
      drawEqCanvas();
    });
    wrap.appendChild(btn);
  });
}

function renderSelectedBandControls() {
  const preset = getDisplayPreset();
  const b = preset?.bands?.[state.selectedBandIdx];
  if (!b) return;
  const isNoGain = NO_GAIN_TYPES.has(b.type);

  document.getElementById("band-enabled").checked = Boolean(b.enabled);
  document.getElementById("band-type").value = b.type || "peaking";

  const freqVal = Math.round(b.frequency_hz);
  document.getElementById("band-freq").value = String(freqVal);
  document.getElementById("band-freq-slider").value = String(freqToSliderPos(freqVal));

  const gainNum = document.getElementById("band-gain");
  const gainSl = document.getElementById("band-gain-slider");
  gainNum.value = Number(b.gain_db).toFixed(1);
  gainSl.value = String(b.gain_db);
  gainNum.disabled = isNoGain;
  gainSl.disabled = isNoGain;

  const qVal = Number(b.q).toFixed(2);
  document.getElementById("band-q").value = qVal;
  document.getElementById("band-q-slider").value = String(b.q);
}

const pushLiveEqPreview = debounce(async () => {
  if (!state.editingPreset) return;
  await api("POST", "/api/eq/preview", {
    channel: state.eqChannel,
    preset: state.editingPreset,
  });
}, 40);

function biquadMagDb(band, freq, sr = 48000) {
  if (!band.enabled) return 0;
  const f0 = Math.max(15, Math.min(sr * 0.45, Number(band.frequency_hz || 1000)));
  const gain = Math.max(-24, Math.min(24, Number(band.gain_db || 0)));
  const q = Math.max(0.1, Math.min(18, Number(band.q || 0.7071)));
  if (["peaking", "low_shelf", "high_shelf"].includes(band.type) && Math.abs(gain) < 1e-3) return 0;

  const A = Math.pow(10, gain / 40);
  const w0 = (2 * Math.PI * f0) / sr;
  const cosW = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * q);
  const rootA = Math.sqrt(A);

  let b0 = 1, b1 = 0, b2 = 0, a0 = 1, a1 = 0, a2 = 0;
  switch (band.type) {
    case "peaking":
      b0 = 1 + alpha * A; b1 = -2 * cosW; b2 = 1 - alpha * A;
      a0 = 1 + alpha / A; a1 = -2 * cosW; a2 = 1 - alpha / A;
      break;
    case "low_shelf":
      b0 = A * ((A + 1) - (A - 1) * cosW + 2 * rootA * alpha);
      b1 = 2 * A * ((A - 1) - (A + 1) * cosW);
      b2 = A * ((A + 1) - (A - 1) * cosW - 2 * rootA * alpha);
      a0 = (A + 1) + (A - 1) * cosW + 2 * rootA * alpha;
      a1 = -2 * ((A - 1) + (A + 1) * cosW);
      a2 = (A + 1) + (A - 1) * cosW - 2 * rootA * alpha;
      break;
    case "high_shelf":
      b0 = A * ((A + 1) + (A - 1) * cosW + 2 * rootA * alpha);
      b1 = -2 * A * ((A - 1) + (A + 1) * cosW);
      b2 = A * ((A + 1) + (A - 1) * cosW - 2 * rootA * alpha);
      a0 = (A + 1) - (A - 1) * cosW + 2 * rootA * alpha;
      a1 = 2 * ((A - 1) - (A + 1) * cosW);
      a2 = (A + 1) - (A - 1) * cosW - 2 * rootA * alpha;
      break;
    case "low_pass":
      b0 = (1 - cosW) / 2; b1 = 1 - cosW; b2 = (1 - cosW) / 2;
      a0 = 1 + alpha; a1 = -2 * cosW; a2 = 1 - alpha;
      break;
    case "high_pass":
      b0 = (1 + cosW) / 2; b1 = -(1 + cosW); b2 = (1 + cosW) / 2;
      a0 = 1 + alpha; a1 = -2 * cosW; a2 = 1 - alpha;
      break;
    case "notch":
      b0 = 1; b1 = -2 * cosW; b2 = 1;
      a0 = 1 + alpha; a1 = -2 * cosW; a2 = 1 - alpha;
      break;
  }

  b0 /= a0; b1 /= a0; b2 /= a0; a1 /= a0; a2 /= a0;
  const w = (2 * Math.PI * freq) / sr;
  const c1 = Math.cos(w), s1 = Math.sin(w), c2 = Math.cos(2 * w), s2 = Math.sin(2 * w);
  const numRe = b0 + b1 * c1 + b2 * c2;
  const numIm = -b1 * s1 - b2 * s2;
  const denRe = 1 + a1 * c1 + a2 * c2;
  const denIm = -a1 * s1 - a2 * s2;
  return 20 * Math.log10(Math.max(Math.hypot(numRe, numIm), 1e-9) / Math.max(Math.hypot(denRe, denIm), 1e-9));
}

function totalResponseDb(preset, freq, { includePreamp = true } = {}) {
  const active = preset.eq_enabled !== false && preset.global_enabled !== false;
  if (!active) return 0;
  let db = includePreamp ? Number(preset.preamp_db || 0) : 0;
  for (const b of preset.bands || []) db += biquadMagDb(b, freq);
  const enh = preset.audio_enhancements || {};
  if (enh.bass_boost_db) {
    db += biquadMagDb({ enabled: true, type: "low_shelf", frequency_hz: 120, gain_db: enh.bass_boost_db, q: 0.7071 }, freq);
  }
  if (enh.voice_clarity) {
    db += biquadMagDb({ enabled: true, type: "peaking", frequency_hz: 2500, gain_db: enh.voice_clarity, q: 0.9 }, freq);
  }
  if (enh.treble_boost_db) {
    db += biquadMagDb({ enabled: true, type: "high_shelf", frequency_hz: 6000, gain_db: enh.treble_boost_db, q: 0.7071 }, freq);
  }
  return db;
}

function computePeakDb(preset, { includePreamp = true } = {}) {
  let maxDb = -999;
  const steps = 120;
  for (let i = 0; i <= steps; i++) {
    const f = Math.pow(10, LOG_MIN + (i / steps) * (LOG_MAX - LOG_MIN));
    const db = totalResponseDb(preset, f, { includePreamp });
    if (db > maxDb) maxDb = db;
  }
  return maxDb === -999 ? 0 : maxDb;
}

function updatePeakBadge(preset) {
  const badge = document.getElementById("eq-peak-badge");
  if (!badge || !preset) return;
  const peak = computePeakDb(preset, { includePreamp: true });
  badge.textContent = `Pico: ${peak >= 0 ? "+" : ""}${peak.toFixed(1)} dB`;
  badge.classList.toggle("hot", peak > 0.5);
}

function freqToX(f, w) {
  const usable = w - PAD.left - PAD.right;
  const t = (Math.log10(Math.max(20, Math.min(20000, f))) - LOG_MIN) / (LOG_MAX - LOG_MIN);
  return PAD.left + t * usable;
}
function xToFreq(x, w) {
  const usable = w - PAD.left - PAD.right;
  const t = Math.max(0, Math.min(1, (x - PAD.left) / usable));
  return Math.pow(10, LOG_MIN + t * (LOG_MAX - LOG_MIN));
}
function dbToY(db, h) {
  const usable = h - PAD.top - PAD.bottom;
  const t = (DB_RANGE - Math.max(-DB_RANGE, Math.min(DB_RANGE, db))) / (2 * DB_RANGE);
  return PAD.top + t * usable;
}
function yToDb(y, h) {
  const usable = h - PAD.top - PAD.bottom;
  const t = Math.max(0, Math.min(1, (y - PAD.top) / usable));
  return DB_RANGE - t * (2 * DB_RANGE);
}

export function resizeAndDrawEqCanvas() {
  const canvas = document.getElementById("eq-canvas");
  if (!canvas || !canvas.offsetParent) return;
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  canvas.width = Math.max(300, Math.floor(rect.width * dpr));
  canvas.height = Math.max(180, Math.floor(rect.height * dpr));
  drawEqCanvas();
}

export function drawEqCanvas() {
  const canvas = document.getElementById("eq-canvas");
  const preset = getDisplayPreset();
  if (!canvas || !preset) return;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.width / dpr;
  const h = canvas.height / dpr;
  const isLight = document.documentElement.getAttribute("data-theme") === "light";

  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);

  const meta = CHANNEL_META.find((m) => m.id === state.eqChannel);
  const accent = meta ? meta.accent : "#38bdf8";
  const eqPanel = document.getElementById("panel-eq");
  if (eqPanel) eqPanel.style.setProperty("--eq-accent", accent);

  const gridColor = isLight ? "rgba(15,23,42,0.08)" : "rgba(255,255,255,0.05)";
  const zeroLineColor = isLight ? "rgba(15,23,42,0.28)" : "rgba(255,255,255,0.2)";
  const labelColor = isLight ? "#475569" : "#64748b";
  const zoneColor = isLight ? "rgba(71,85,105,0.72)" : "rgba(148,163,184,0.52)";

  // Subtle frequency zone header labels
  ctx.font = "600 9.5px system-ui, -apple-system, sans-serif";
  ctx.textAlign = "center";
  ctx.fillStyle = zoneColor;
  for (const z of FREQ_ZONES) {
    const midX = (freqToX(z.from, w) + freqToX(z.to, w)) / 2;
    ctx.fillText(z.label, midX, 13);
  }

  ctx.font = "10px Consolas, monospace";
  for (const db of [-12, -6, 0, 6, 12]) {
    const y = dbToY(db, h);
    ctx.strokeStyle = db === 0 ? zeroLineColor : gridColor;
    ctx.lineWidth = db === 0 ? 1.2 : 1;
    ctx.beginPath();
    ctx.moveTo(PAD.left, y);
    ctx.lineTo(w - PAD.right, y);
    ctx.stroke();
    ctx.fillStyle = labelColor;
    ctx.textAlign = "right";
    ctx.fillText(`${db > 0 ? "+" : ""}${db}`, PAD.left - 8, y + 3);
  }

  for (const f of [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]) {
    const x = freqToX(f, w);
    ctx.strokeStyle = gridColor;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, PAD.top);
    ctx.lineTo(x, h - PAD.bottom);
    ctx.stroke();
    ctx.fillStyle = labelColor;
    ctx.textAlign = "center";
    ctx.fillText(f >= 1000 ? `${f / 1000}k` : `${f}`, x, h - 6);
  }

  const eqActive = preset.eq_enabled !== false && preset.global_enabled !== false;
  const y0 = dbToY(0, h);
  const steps = 240;

  // Individual shaded curve for the currently selected band
  const selBand = preset.bands?.[state.selectedBandIdx];
  if (eqActive && selBand && selBand.enabled) {
    ctx.beginPath();
    for (let i = 0; i <= steps; i++) {
      const x = PAD.left + (i / steps) * (w - PAD.left - PAD.right);
      const y = dbToY(biquadMagDb(selBand, xToFreq(x, w)), h);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.strokeStyle = `${accent}aa`;
    ctx.lineWidth = 1.4;
    ctx.setLineDash([4, 3]);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.lineTo(w - PAD.right, y0);
    ctx.lineTo(PAD.left, y0);
    ctx.closePath();
    ctx.fillStyle = `${accent}1e`;
    ctx.fill();
  }

  // Combined EQ response curve
  ctx.beginPath();
  for (let i = 0; i <= steps; i++) {
    const x = PAD.left + (i / steps) * (w - PAD.left - PAD.right);
    const y = dbToY(totalResponseDb(preset, xToFreq(x, w)), h);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.strokeStyle = eqActive ? accent : labelColor;
  ctx.lineWidth = 2.4;
  ctx.stroke();

  if (eqActive) {
    ctx.lineTo(w - PAD.right, y0);
    ctx.lineTo(PAD.left, y0);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, PAD.top, 0, h - PAD.bottom);
    grad.addColorStop(0, `${accent}30`);
    grad.addColorStop(0.5, `${accent}12`);
    grad.addColorStop(1, `${accent}26`);
    ctx.fillStyle = grad;
    ctx.fill();
  }

  // Nodes
  (preset.bands || []).forEach((b, idx) => {
    const x = freqToX(b.frequency_hz, w);
    const y = dbToY(NO_GAIN_TYPES.has(b.type) ? 0 : b.gain_db, h);
    const selected = idx === state.selectedBandIdx;
    const hovered = idx === state.eqHoverNodeIdx;
    if ((selected || hovered) && b.enabled) {
      ctx.beginPath();
      ctx.arc(x, y, selected ? 13 : 11, 0, Math.PI * 2);
      ctx.fillStyle = `${accent}2a`;
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(x, y, selected ? 8.5 : hovered ? 7.5 : 6.5, 0, Math.PI * 2);
    ctx.fillStyle = !b.enabled ? (isLight ? "#cbd5e1" : "#334155") : selected ? "#ffffff" : accent;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = selected ? accent : isLight ? "#ffffff" : "#090b10";
    ctx.stroke();

    ctx.fillStyle = selected ? "#090b10" : !b.enabled && isLight ? "#334155" : "#ffffff";
    ctx.font = "bold 9px Consolas, monospace";
    ctx.textAlign = "center";
    ctx.fillText(String(idx + 1), x, y + 3);
  });

  // Floating readout pill on hovered or dragged node
  const tipIdx = state.draggingNodeIdx >= 0 ? state.draggingNodeIdx : state.eqHoverNodeIdx;
  if (tipIdx >= 0 && preset.bands?.[tipIdx]) {
    const nb = preset.bands[tipIdx];
    const nx = freqToX(nb.frequency_hz, w);
    const ny = dbToY(NO_GAIN_TYPES.has(nb.type) ? 0 : nb.gain_db, h);
    const gTxt = NO_GAIN_TYPES.has(nb.type)
      ? nb.type.replace("_", " ").toUpperCase()
      : `${nb.gain_db >= 0 ? "+" : ""}${Number(nb.gain_db).toFixed(1)} dB`;
    const txt = `#${tipIdx + 1} · ${Math.round(nb.frequency_hz)} Hz · ${gTxt} · Q ${Number(nb.q).toFixed(2)}`;
    ctx.font = "600 10.5px Consolas, monospace";
    const tw = ctx.measureText(txt).width + 16;
    const th = 22;
    let tx = nx - tw / 2;
    tx = Math.max(PAD.left + 2, Math.min(w - PAD.right - tw - 2, tx));
    let ty = ny - th - 14;
    if (ty < PAD.top + 2) ty = ny + 14;

    ctx.fillStyle = isLight ? "rgba(15,23,42,0.92)" : "rgba(11,15,24,0.92)";
    ctx.strokeStyle = `${accent}aa`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    if (ctx.roundRect) {
      ctx.roundRect(tx, ty, tw, th, 6);
    } else {
      ctx.rect(tx, ty, tw, th);
    }
    ctx.fill();
    ctx.stroke();

    ctx.fillStyle = "#f8fafc";
    ctx.textAlign = "left";
    ctx.fillText(txt, tx + 8, ty + 14.5);
  }

  ctx.restore();
}

function applyQuickCollapseState() {
  const sec = document.getElementById("eq-enhancements-section");
  const btn = document.getElementById("btn-enh-collapse");
  if (!sec || !btn) return;
  const collapsed = localStorage.getItem(QUICK_COLLAPSE_KEY) === "1";
  sec.classList.toggle("collapsed", collapsed);
  btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  resizeAndDrawEqCanvas();
}

/* ============ IN-APP PROFILE MODAL ============ */
function openProfileModal(mode) {
  activeProfileModalMode = mode;
  const overlay = document.getElementById("eq-profile-modal-overlay");
  const titleEl = document.getElementById("eq-prof-modal-title");
  const subEl = document.getElementById("eq-prof-modal-sub");
  const nameWrap = document.getElementById("eq-prof-modal-name-wrap");
  const nameInput = document.getElementById("eq-prof-name-input");
  const chWrap = document.getElementById("eq-prof-modal-channel-wrap");
  const chSel = document.getElementById("eq-prof-channel-select");
  const warnEl = document.getElementById("eq-prof-modal-warn");
  const confirmBtn = document.getElementById("eq-prof-modal-confirm");

  warnEl.classList.add("hidden");
  warnEl.textContent = "";
  nameWrap.classList.remove("hidden");
  chWrap.classList.add("hidden");
  confirmBtn.className = "btn-primary";
  chSel.value = state.eqChannel;

  const curName = state.editingPreset?.name || "Perfil";
  if (mode === "new") {
    titleEl.textContent = "Nuevo perfil de EQ";
    subEl.textContent = "Crea un perfil plano personalizado en este canal para empezar desde cero.";
    nameInput.value = "";
    nameInput.placeholder = "Ej: Mis Auris · Gaming";
    confirmBtn.textContent = "Crear perfil";
  } else if (mode === "save-copy") {
    titleEl.textContent = "Guardar como copia personalizada";
    subEl.textContent = "Los presets de fábrica se mantienen intactos. Tus cambios se guardarán en un perfil propio.";
    nameInput.value = `${curName} (Custom)`;
    confirmBtn.textContent = "Guardar copia";
  } else if (mode === "rename") {
    titleEl.textContent = "Renombrar perfil";
    subEl.textContent = "Elegí el nuevo nombre para tu perfil personalizado.";
    nameInput.value = curName;
    confirmBtn.textContent = "Renombrar";
  } else if (mode === "clone") {
    titleEl.textContent = "Copiar perfil a canal";
    subEl.textContent = "Duplicá esta curva en el mismo canal o en otro (por ejemplo de Medios a Aux).";
    nameInput.value = `${curName} (Copia)`;
    chWrap.classList.remove("hidden");
    confirmBtn.textContent = "Copiar perfil";
  } else if (mode === "delete") {
    titleEl.textContent = "Eliminar perfil personalizado";
    subEl.textContent = "Esta acción no se puede deshacer.";
    nameWrap.classList.add("hidden");
    warnEl.classList.remove("hidden");
    warnEl.textContent = `¿Seguro que querés eliminar "${curName}"? Si estaba activo en este canal, volverá automáticamente a Predeterminado / Flat.`;
    confirmBtn.className = "btn-danger";
    confirmBtn.textContent = "Eliminar";
  }

  overlay.classList.remove("hidden");
  if (!nameWrap.classList.contains("hidden")) {
    setTimeout(() => {
      nameInput.focus();
      nameInput.select();
    }, 30);
  }
}

function closeProfileModal() {
  activeProfileModalMode = null;
  document.getElementById("eq-profile-modal-overlay")?.classList.add("hidden");
}

async function submitProfileModal() {
  const mode = activeProfileModalMode;
  if (!mode) return;
  const nameInput = document.getElementById("eq-prof-name-input");
  const chSel = document.getElementById("eq-prof-channel-select");
  const name = nameInput.value.trim();

  try {
    if (mode === "new") {
      if (!name) return nameInput.focus();
      const blank = normalizeLocalPreset({
        name,
        channel: state.eqChannel,
        is_custom: true,
        is_favorite: true,
        preamp_db: 0,
        bands: DEFAULT_FREQS.map((f, idx) => ({
          band: idx + 1,
          enabled: true,
          type: "peaking",
          frequency_hz: f,
          gain_db: 0,
          q: 0.7071,
        })),
        audio_enhancements: { bass_boost_db: 0, treble_boost_db: 0, voice_clarity: 0 },
      });
      const res = await api("POST", "/api/presets/save", { preset: blank, activate: true });
      await loadPresetsForChannel(state.eqChannel);
      setEditingPreset(res.preset, { resetSaved: true });
      renderEqPresetList();
      showToast(`Perfil "${res.preset.name}" creado`);
    } else if (mode === "save-copy") {
      if (!name || !state.editingPreset) return nameInput.focus();
      const copy = structuredClone(state.editingPreset);
      delete copy.id;
      copy.name = name;
      copy.channel = state.eqChannel;
      copy.is_custom = true;
      copy.is_favorite = true;
      const res = await api("POST", "/api/presets/save", { preset: copy, activate: true });
      await loadPresetsForChannel(state.eqChannel);
      setEditingPreset(res.preset, { resetSaved: true });
      renderEqPresetList();
      showToast(`Copia "${res.preset.name}" guardada`);
    } else if (mode === "rename") {
      if (!name || !state.editingPreset?.id) return nameInput.focus();
      const res = await api("PATCH", `/api/presets/${encodeURIComponent(state.editingPreset.id)}`, { name });
      await loadPresetsForChannel(state.eqChannel);
      state.editingPreset.name = res.preset.name;
      if (state.eqSavedSnapshot) state.eqSavedSnapshot.name = res.preset.name;
      updateToolbarHeaderState();
      renderEqPresetList();
      showToast(`Perfil renombrado a "${res.preset.name}"`);
    } else if (mode === "clone") {
      if (!name || !state.editingPreset?.id) return nameInput.focus();
      const targetCh = chSel.value || state.eqChannel;
      const activate = targetCh === state.eqChannel;
      const res = await api("POST", `/api/presets/${encodeURIComponent(state.editingPreset.id)}/clone`, {
        target_channel: targetCh,
        name,
        activate,
      });
      await loadPresetsForChannel(targetCh);
      if (targetCh === state.eqChannel) {
        setEditingPreset(res.preset, { resetSaved: true });
        renderEqPresetList();
      }
      const targetLabel = CHANNEL_META.find((m) => m.id === targetCh)?.label || targetCh;
      showToast(`Copiado a ${targetLabel}: "${res.preset.name}"`);
    } else if (mode === "delete") {
      if (!state.editingPreset?.id) return;
      await api("DELETE", `/api/presets/${encodeURIComponent(state.editingPreset.id)}`);
      closeProfileModal();
      await openEqForChannel(state.eqChannel);
      showToast("Perfil eliminado");
      return;
    }
    closeProfileModal();
  } catch (err) {
    showToast(`Error: ${err.message || "Operación fallida"}`);
  }
}

/* ============ AUTOEQ.APP / EQUALIZERAPO IMPORT MODAL ============ */
function getSelectedAutoeqChannels() {
  return [...document.querySelectorAll('#autoeq-channels-picker input[type="checkbox"]:checked')].map(
    (el) => el.value
  );
}

function setSelectedAutoeqChannels(channelList) {
  const wanted = new Set(channelList || []);
  document.querySelectorAll('#autoeq-channels-picker input[type="checkbox"]').forEach((el) => {
    el.checked = wanted.has(el.value);
  });
  updateAutoeqConfirmState();
}

function updateAutoeqConfirmState() {
  const btn = document.getElementById("btn-autoeq-confirm");
  if (!btn) return;
  const sel = getSelectedAutoeqChannels();
  btn.disabled = !lastAutoeqParsed || sel.length === 0;
  btn.textContent =
    sel.length > 1 ? `Importar y activar (${sel.length} canales)` : "Importar y activar";
}

function openAutoeqModal() {
  lastAutoeqParsed = null;
  document.getElementById("autoeq-textarea").value = "";
  document.getElementById("autoeq-name-input").value = "";
  setSelectedAutoeqChannels([state.eqChannel]);
  const preview = document.getElementById("autoeq-preview-box");
  preview.classList.add("hidden");
  preview.classList.remove("error");
  preview.innerHTML = "";
  updateAutoeqConfirmState();
  document.getElementById("autoeq-modal-overlay").classList.remove("hidden");
  setTimeout(() => document.getElementById("autoeq-textarea").focus(), 40);
}

function closeAutoeqModal() {
  document.getElementById("autoeq-modal-overlay")?.classList.add("hidden");
}

const previewAutoeqDebounced = debounce(async () => {
  const txt = document.getElementById("autoeq-textarea").value;
  const sel = getSelectedAutoeqChannels();
  const ch = sel[0] || state.eqChannel;
  const name = document.getElementById("autoeq-name-input").value.trim() || "AutoEq Import";
  const preview = document.getElementById("autoeq-preview-box");

  if (!txt.trim()) {
    lastAutoeqParsed = null;
    preview.classList.add("hidden");
    preview.classList.remove("error");
    updateAutoeqConfirmState();
    return;
  }

  try {
    const res = await api("POST", "/api/presets/import-autoeq", {
      text: txt,
      channel: ch,
      name,
      save: false,
      activate: true,
    });
    lastAutoeqParsed = res;
    preview.classList.remove("hidden", "error");
    const st = res.stats || {};
    const fmtLabel = st.format === "graphic" ? "GraphicEQ (interpolado)" : "ParametricEQ";
    let html = `<div class="autoeq-preview-chips">
      <span class="badge gate-open">✓ ${esc(fmtLabel)}</span>
      <span class="badge mono-val">Preamp: ${st.preamp_db >= 0 ? "+" : ""}${Number(st.preamp_db || 0).toFixed(1)} dB</span>
      <span class="badge mono-val">${st.imported_filters} bandas activas</span>
    </div>`;
    if (res.warnings?.length) {
      for (const w of res.warnings) {
        html += `<div class="autoeq-preview-warn">⚠ ${esc(w)}</div>`;
      }
    }
    preview.innerHTML = html;
    updateAutoeqConfirmState();
  } catch (err) {
    lastAutoeqParsed = null;
    preview.classList.remove("hidden");
    preview.classList.add("error");
    let msg = err.message || "Texto no reconocido.";
    try {
      const parsedErr = JSON.parse(msg);
      if (parsedErr.detail) msg = parsedErr.detail;
    } catch (_) {}
    preview.textContent = msg;
    updateAutoeqConfirmState();
  }
}, 180);

export function bindEqEvents() {
  // Sidebar filter pills
  document.querySelectorAll(".eq-filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.eqFilter = pill.dataset.filter || "all";
      renderEqPresetList();
    });
  });

  // Sidebar quick usage tags (toggleable)
  document.querySelectorAll(".eq-use-tag").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tag = btn.dataset.use || "";
      state.eqUseTag = state.eqUseTag === tag ? "" : tag;
      renderEqPresetList();
    });
  });

  // Search box (local instant filter over loaded channel catalog + custom)
  document.getElementById("eq-preset-search").addEventListener("input", () => {
    renderEqPresetList();
  });

  // Sidebar footer actions
  document.getElementById("btn-eq-new").addEventListener("click", () => openProfileModal("new"));
  document.getElementById("btn-eq-import-autoeq").addEventListener("click", openAutoeqModal);

  // Toolbar profile actions
  document.getElementById("btn-eq-rename").addEventListener("click", () => openProfileModal("rename"));
  document.getElementById("btn-eq-clone").addEventListener("click", () => openProfileModal("clone"));
  document.getElementById("btn-eq-delete").addEventListener("click", () => openProfileModal("delete"));

  document.getElementById("btn-eq-save").addEventListener("click", async () => {
    if (!state.editingPreset) return;
    if (isFactoryPreset(state.editingPreset)) {
      openProfileModal("save-copy");
      return;
    }
    state.editingPreset.channel = state.eqChannel;
    const res = await api("POST", "/api/presets/save", { preset: state.editingPreset, activate: true });
    await loadPresetsForChannel(state.eqChannel);
    setEditingPreset(res.preset, { resetSaved: true });
    renderEqPresetList();
    showToast(`Perfil "${res.preset.name}" guardado`);
  });

  document.getElementById("btn-eq-discard").addEventListener("click", async () => {
    if (!state.eqSavedSnapshot) return;
    state.editingPreset = structuredClone(state.eqSavedSnapshot);
    state.eqDirty = false;
    state.eqAbMode = "B";
    resetHistory();
    updateToolbarHeaderState();
    setAbMode("B", true);
    showToast("Cambios descartados");
  });

  document.getElementById("btn-eq-export").addEventListener("click", async () => {
    const p = state.editingPreset;
    if (!p) return;
    let text = "";
    try {
      if (!state.eqDirty && p.id) {
        const res = await api(
          "GET",
          `/api/presets/${encodeURIComponent(p.id)}/export-apo?channel=${encodeURIComponent(state.eqChannel)}`
        );
        text = res.text || "";
      } else {
        text = presetToApoLocal(p);
      }
    } catch (_) {
      text = presetToApoLocal(p);
    }
    const ok = await copyTextToClipboard(text);
    showToast(ok ? "Perfil copiado en formato EqualizerAPO (.txt)" : "No se pudo copiar al portapapeles");
  });

  // EQ Activo (true bypass via global_enabled + eq_enabled)
  document.getElementById("eq-enabled-toggle").addEventListener("change", (ev) => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const on = ev.target.checked;
    state.editingPreset.eq_enabled = on;
    state.editingPreset.global_enabled = on;
    const canvasCard = document.getElementById("eq-canvas-card");
    if (canvasCard) canvasCard.classList.toggle("bypassed", !on);
    const bypassOv = document.getElementById("eq-bypass-overlay");
    if (bypassOv) bypassOv.classList.toggle("hidden", on);
    markDirtyAndPreview();
  });

  // A / B comparison toggle
  document.getElementById("btn-eq-ab").addEventListener("click", () => {
    if (!state.eqSavedSnapshot) return;
    setAbMode(state.eqAbMode === "A" ? "B" : "A", true);
  });

  // Preamp + Auto-Preamp
  const preampSlider = document.getElementById("eq-preamp-slider");
  preampSlider.addEventListener("pointerdown", () => { sliderHistoryArmed = true; });
  preampSlider.addEventListener("input", (ev) => {
    if (!state.editingPreset) return;
    if (sliderHistoryArmed) {
      pushHistorySnapshot();
      sliderHistoryArmed = false;
    }
    const v = Number(ev.target.value);
    state.editingPreset.preamp_db = v;
    document.getElementById("eq-preamp-val").textContent = `${v >= 0 ? "+" : ""}${v.toFixed(1)} dB`;
    markDirtyAndPreview();
  });

  document.getElementById("btn-eq-auto-preamp").addEventListener("click", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const rawPeak = computePeakDb(state.editingPreset, { includePreamp: false });
    const targetPreamp = rawPeak > 0 ? Math.max(-12, Math.min(0, -Math.ceil(rawPeak * 2) / 2)) : 0;
    state.editingPreset.preamp_db = targetPreamp;
    preampSlider.value = String(targetPreamp);
    document.getElementById("eq-preamp-val").textContent = `${targetPreamp >= 0 ? "+" : ""}${targetPreamp.toFixed(1)} dB`;
    markDirtyAndPreview();
    showToast(`Auto-Preamp ajustado a ${targetPreamp.toFixed(1)} dB`);
  });

  // Undo / Redo / Sort Hz / Flat
  function doUndo() {
    if (undoStack.length === 0 || !state.editingPreset) return;
    redoStack.push(structuredClone(state.editingPreset));
    state.editingPreset = undoStack.pop();
    state.eqAbMode = "B";
    state.eqDirty = true;
    updateUndoRedoButtons();
    updateToolbarHeaderState();
    syncToolbarAndControlsFromPreset(state.editingPreset);
    drawEqCanvas();
    pushLiveEqPreview();
  }
  function doRedo() {
    if (redoStack.length === 0 || !state.editingPreset) return;
    undoStack.push(structuredClone(state.editingPreset));
    state.editingPreset = redoStack.pop();
    state.eqAbMode = "B";
    state.eqDirty = true;
    updateUndoRedoButtons();
    updateToolbarHeaderState();
    syncToolbarAndControlsFromPreset(state.editingPreset);
    drawEqCanvas();
    pushLiveEqPreview();
  }
  document.getElementById("btn-eq-undo").addEventListener("click", doUndo);
  document.getElementById("btn-eq-redo").addEventListener("click", doRedo);

  document.getElementById("btn-eq-sort").addEventListener("click", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const selectedRef = state.editingPreset.bands[state.selectedBandIdx];
    state.editingPreset.bands.sort((a, b) => Number(a.frequency_hz) - Number(b.frequency_hz));
    state.editingPreset.bands.forEach((b, idx) => { b.band = idx + 1; });
    const newIdx = state.editingPreset.bands.indexOf(selectedRef);
    state.selectedBandIdx = newIdx >= 0 ? newIdx : 0;
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
    showToast("Bandas ordenadas de graves a agudos");
  });

  document.getElementById("btn-eq-flat").addEventListener("click", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    state.editingPreset.preamp_db = 0;
    state.editingPreset.eq_enabled = true;
    state.editingPreset.global_enabled = true;
    state.editingPreset.audio_enhancements = { bass_boost_db: 0, treble_boost_db: 0, voice_clarity: 0 };
    state.editingPreset.bands.forEach((b, idx) => {
      b.enabled = true;
      b.gain_db = 0;
      b.type = "peaking";
      b.q = 0.7071;
      b.frequency_hz = DEFAULT_FREQS[idx] || b.frequency_hz;
    });
    syncToolbarAndControlsFromPreset(state.editingPreset);
    markDirtyAndPreview();
  });

  // Quick Tone collapsible + double-click reset
  document.getElementById("btn-enh-collapse").addEventListener("click", () => {
    const sec = document.getElementById("eq-enhancements-section");
    const next = !sec.classList.contains("collapsed");
    localStorage.setItem(QUICK_COLLAPSE_KEY, next ? "1" : "0");
    applyQuickCollapseState();
  });

  document.getElementById("btn-enh-reset").addEventListener("click", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    state.editingPreset.audio_enhancements = { bass_boost_db: 0, treble_boost_db: 0, voice_clarity: 0 };
    syncToolbarAndControlsFromPreset(state.editingPreset);
    markDirtyAndPreview();
  });

  for (const [elId, valId, field] of [
    ["enh-bass", "enh-bass-val", "bass_boost_db"],
    ["enh-clarity", "enh-clarity-val", "voice_clarity"],
    ["enh-treble", "enh-treble-val", "treble_boost_db"],
  ]) {
    const sl = document.getElementById(elId);
    sl.addEventListener("pointerdown", () => { sliderHistoryArmed = true; });
    sl.addEventListener("input", (ev) => {
      if (!state.editingPreset) return;
      if (sliderHistoryArmed) {
        pushHistorySnapshot();
        sliderHistoryArmed = false;
      }
      const v = Number(ev.target.value);
      state.editingPreset.audio_enhancements[field] = v;
      document.getElementById(valId).textContent = `${v.toFixed(1)} dB`;
      markDirtyAndPreview();
    });
    sl.addEventListener("dblclick", () => {
      if (!state.editingPreset) return;
      pushHistorySnapshot();
      state.editingPreset.audio_enhancements[field] = 0;
      sl.value = "0";
      document.getElementById(valId).textContent = "0.0 dB";
      markDirtyAndPreview();
    });
  }

  // Band controls (dual slider + numeric)
  document.getElementById("band-enabled").addEventListener("change", (ev) => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    state.editingPreset.bands[state.selectedBandIdx].enabled = ev.target.checked;
    renderBandPills();
    markDirtyAndPreview();
  });

  document.getElementById("band-type").addEventListener("change", (ev) => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    state.editingPreset.bands[state.selectedBandIdx].type = ev.target.value;
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
  });

  const freqSl = document.getElementById("band-freq-slider");
  const freqNum = document.getElementById("band-freq");
  freqSl.addEventListener("pointerdown", () => { sliderHistoryArmed = true; });
  freqSl.addEventListener("input", () => {
    if (!state.editingPreset) return;
    if (sliderHistoryArmed) { pushHistorySnapshot(); sliderHistoryArmed = false; }
    const f = sliderPosToFreq(freqSl.value);
    state.editingPreset.bands[state.selectedBandIdx].frequency_hz = f;
    freqNum.value = String(f);
    renderBandPills();
    markDirtyAndPreview();
  });
  freqNum.addEventListener("change", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const f = Math.max(20, Math.min(20000, Number(freqNum.value) || 1000));
    state.editingPreset.bands[state.selectedBandIdx].frequency_hz = f;
    freqNum.value = String(Math.round(f));
    freqSl.value = String(freqToSliderPos(f));
    renderBandPills();
    markDirtyAndPreview();
  });

  const gainSl = document.getElementById("band-gain-slider");
  const gainNum = document.getElementById("band-gain");
  gainSl.addEventListener("pointerdown", () => { sliderHistoryArmed = true; });
  gainSl.addEventListener("input", () => {
    if (!state.editingPreset) return;
    if (sliderHistoryArmed) { pushHistorySnapshot(); sliderHistoryArmed = false; }
    const g = Number(gainSl.value);
    state.editingPreset.bands[state.selectedBandIdx].gain_db = g;
    gainNum.value = g.toFixed(1);
    renderBandPills();
    markDirtyAndPreview();
  });
  gainSl.addEventListener("dblclick", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    state.editingPreset.bands[state.selectedBandIdx].gain_db = 0;
    gainSl.value = "0";
    gainNum.value = "0.0";
    renderBandPills();
    markDirtyAndPreview();
  });
  gainNum.addEventListener("change", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const g = Math.max(-15, Math.min(15, Number(gainNum.value) || 0));
    state.editingPreset.bands[state.selectedBandIdx].gain_db = g;
    gainNum.value = g.toFixed(1);
    gainSl.value = String(g);
    renderBandPills();
    markDirtyAndPreview();
  });

  const qSl = document.getElementById("band-q-slider");
  const qNum = document.getElementById("band-q");
  qSl.addEventListener("pointerdown", () => { sliderHistoryArmed = true; });
  qSl.addEventListener("input", () => {
    if (!state.editingPreset) return;
    if (sliderHistoryArmed) { pushHistorySnapshot(); sliderHistoryArmed = false; }
    const q = Math.max(0.1, Math.min(12, Number(qSl.value) || 0.71));
    state.editingPreset.bands[state.selectedBandIdx].q = q;
    qNum.value = q.toFixed(2);
    markDirtyAndPreview();
  });
  qNum.addEventListener("change", () => {
    if (!state.editingPreset) return;
    pushHistorySnapshot();
    const q = Math.max(0.1, Math.min(12, Number(qNum.value) || 0.71));
    state.editingPreset.bands[state.selectedBandIdx].q = q;
    qNum.value = q.toFixed(2);
    qSl.value = String(q);
    markDirtyAndPreview();
  });

  // Canvas interactions
  const canvas = document.getElementById("eq-canvas");
  function getMousePos(ev) {
    const rect = canvas.getBoundingClientRect();
    return { x: ev.clientX - rect.left, y: ev.clientY - rect.top, w: rect.width, h: rect.height };
  }
  function findNodeAt(x, y, w, h, radius = 16) {
    const p = getDisplayPreset();
    if (!p) return -1;
    let bestIdx = -1;
    let bestDist = radius;
    (p.bands || []).forEach((b, idx) => {
      const bx = freqToX(b.frequency_hz, w);
      const by = dbToY(NO_GAIN_TYPES.has(b.type) ? 0 : b.gain_db, h);
      const d = Math.hypot(x - bx, y - by);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = idx;
      }
    });
    return bestIdx;
  }

  canvas.addEventListener("mousedown", (ev) => {
    if (ev.button !== 0 || !state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    const idx = findNodeAt(x, y, w, h, 18);
    if (idx >= 0) {
      state.selectedBandIdx = idx;
      state.draggingNodeIdx = idx;
      dragHistoryPushed = false;
      renderBandPills();
      renderSelectedBandControls();
      drawEqCanvas();
    }
  });

  canvas.addEventListener("dblclick", (ev) => {
    if (!state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    const idx = findNodeAt(x, y, w, h, 18);
    if (idx < 0) return;
    const b = state.editingPreset.bands[idx];
    if (NO_GAIN_TYPES.has(b.type)) return;
    pushHistorySnapshot();
    b.gain_db = 0;
    state.selectedBandIdx = idx;
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
  });

  canvas.addEventListener("contextmenu", (ev) => {
    if (!state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    const idx = findNodeAt(x, y, w, h, 18);
    if (idx < 0) return;
    ev.preventDefault();
    pushHistorySnapshot();
    state.editingPreset.bands[idx].enabled = !state.editingPreset.bands[idx].enabled;
    state.selectedBandIdx = idx;
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
  });

  canvas.addEventListener("mousemove", (ev) => {
    if (state.draggingNodeIdx >= 0) return;
    const { x, y, w, h } = getMousePos(ev);
    const hit = findNodeAt(x, y, w, h, 18);
    if (hit !== state.eqHoverNodeIdx) {
      state.eqHoverNodeIdx = hit;
      canvas.style.cursor = hit >= 0 ? "grab" : "crosshair";
      drawEqCanvas();
    }
  });

  canvas.addEventListener("mouseleave", () => {
    if (state.eqHoverNodeIdx !== -1 && state.draggingNodeIdx < 0) {
      state.eqHoverNodeIdx = -1;
      canvas.style.cursor = "crosshair";
      drawEqCanvas();
    }
  });

  window.addEventListener("mousemove", (ev) => {
    if (state.draggingNodeIdx < 0 || !state.editingPreset) return;
    if (!dragHistoryPushed) {
      pushHistorySnapshot();
      dragHistoryPushed = true;
    }
    const { x, y, w, h } = getMousePos(ev);
    const b = state.editingPreset.bands[state.draggingNodeIdx];
    b.frequency_hz = Math.round(xToFreq(x, w));
    if (!NO_GAIN_TYPES.has(b.type)) {
      b.gain_db = Math.round(Math.max(-15, Math.min(15, yToDb(y, h))) * 2) / 2;
    }
    b.enabled = true;
    canvas.style.cursor = "grabbing";
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
  });

  window.addEventListener("mouseup", () => {
    if (state.draggingNodeIdx >= 0) {
      state.draggingNodeIdx = -1;
      dragHistoryPushed = false;
      canvas.style.cursor = state.eqHoverNodeIdx >= 0 ? "grab" : "crosshair";
      drawEqCanvas();
    }
  });

  canvas.addEventListener("wheel", (ev) => {
    if (!state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    const hit = findNodeAt(x, y, w, h, 24);
    const targetIdx = hit >= 0 ? hit : ev.shiftKey ? state.selectedBandIdx : -1;
    if (targetIdx < 0) return;
    ev.preventDefault();
    pushHistorySnapshot();
    state.selectedBandIdx = targetIdx;
    const b = state.editingPreset.bands[targetIdx];
    const step = ev.deltaY < 0 ? 0.1 : -0.1;
    b.q = Math.max(0.1, Math.min(12, Math.round((Number(b.q) + step) * 100) / 100));
    renderBandPills();
    renderSelectedBandControls();
    markDirtyAndPreview();
  }, { passive: false });

  // Keyboard shortcuts (Ctrl+Z / Ctrl+Y / Escape)
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      if (!document.getElementById("eq-profile-modal-overlay").classList.contains("hidden")) {
        closeProfileModal();
        return;
      }
      if (!document.getElementById("autoeq-modal-overlay").classList.contains("hidden")) {
        closeAutoeqModal();
        return;
      }
    }
    if (!document.getElementById("panel-eq").classList.contains("active")) return;
    const tag = (document.activeElement?.tagName || "").toUpperCase();
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
      const k = ev.key.toLowerCase();
      if (k === "z" && !ev.shiftKey) {
        ev.preventDefault();
        doUndo();
      } else if (k === "y" || (k === "z" && ev.shiftKey)) {
        ev.preventDefault();
        doRedo();
      }
    }
  });

  // Profile modal bindings
  document.getElementById("eq-prof-modal-close").addEventListener("click", closeProfileModal);
  document.getElementById("eq-prof-modal-cancel").addEventListener("click", closeProfileModal);
  document.getElementById("eq-prof-modal-confirm").addEventListener("click", submitProfileModal);
  document.getElementById("eq-prof-name-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      submitProfileModal();
    }
  });
  document.getElementById("eq-profile-modal-overlay").addEventListener("click", (ev) => {
    if (ev.target.id === "eq-profile-modal-overlay") closeProfileModal();
  });

  // AutoEq modal bindings
  document.getElementById("autoeq-modal-close").addEventListener("click", closeAutoeqModal);
  document.getElementById("autoeq-modal-cancel").addEventListener("click", closeAutoeqModal);
  document.getElementById("autoeq-modal-overlay").addEventListener("click", (ev) => {
    if (ev.target.id === "autoeq-modal-overlay") closeAutoeqModal();
  });
  document.getElementById("btn-open-autoeq-site").addEventListener("click", async () => {
    try {
      await api("POST", "/api/open-url", { url: "https://autoeq.app/" });
    } catch (_) {
      showToast("No se pudo abrir el navegador");
    }
  });
  const fileInput = document.getElementById("autoeq-file-input");
  document.getElementById("btn-autoeq-file").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      document.getElementById("autoeq-textarea").value = String(reader.result || "");
      const nameInput = document.getElementById("autoeq-name-input");
      if (!nameInput.value.trim()) {
        nameInput.value = file.name.replace(/\.(txt|apo)$/i, "").replace(/[_]+/g, " ").trim();
      }
      previewAutoeqDebounced();
    };
    reader.readAsText(file, "utf-8");
    fileInput.value = "";
  });
  document.getElementById("autoeq-textarea").addEventListener("input", previewAutoeqDebounced);
  document.getElementById("btn-autoeq-all-out").addEventListener("click", () => {
    setSelectedAutoeqChannels(["game", "media", "aux"]);
  });
  document.querySelectorAll('#autoeq-channels-picker input[type="checkbox"]').forEach((chk) => {
    chk.addEventListener("change", updateAutoeqConfirmState);
  });
  document.getElementById("btn-autoeq-confirm").addEventListener("click", async () => {
    const txt = document.getElementById("autoeq-textarea").value;
    const selectedChannels = getSelectedAutoeqChannels();
    if (!txt.trim() || !lastAutoeqParsed || selectedChannels.length === 0) return;
    const name = document.getElementById("autoeq-name-input").value.trim() || "AutoEq Import";
    try {
      const res = await api("POST", "/api/presets/import-autoeq", {
        text: txt,
        channel: selectedChannels[0],
        channels: selectedChannels,
        name,
        save: true,
        activate: true,
      });
      await Promise.all(selectedChannels.map((c) => loadPresetsForChannel(c)));
      closeAutoeqModal();
      const matchingPreset = (res.presets || []).find((p) => p.channel === state.eqChannel);
      if (matchingPreset) {
        setEditingPreset(matchingPreset, { resetSaved: true });
        renderEqPresetList();
      }
      const labels = selectedChannels
        .map((c) => CHANNEL_META.find((m) => m.id === c)?.label || c)
        .join(", ");
      showToast(`AutoEq "${name}" activado en: ${labels}`);
    } catch (err) {
      showToast("Error al importar el perfil AutoEq");
    }
  });

  window.addEventListener("resize", () => {
    if (document.getElementById("panel-eq").classList.contains("active")) {
      resizeAndDrawEqCanvas();
    }
  });
}
