/* Tab 2: Interactive 10-Band Parametric EQ Canvas + Zero-Disk Live Preview */

import { CHANNEL_ICONS, CHANNEL_META } from "./constants.js";
import { api, debounce, esc, loadPresetsForChannel, showToast, state } from "./state.js";

const LOG_MIN = Math.log10(20);
const LOG_MAX = Math.log10(20000);
const DB_RANGE = 15;
const PAD = { left: 42, right: 18, top: 14, bottom: 24 };

export function updateEqBusBadge() {
  const badge = document.getElementById("eq-bus-badge");
  if (!badge) return;
  const ch = state.eqChannel;
  if (ch === "mic") {
    badge.textContent = state.eqDirty ? "DSP Mic · Sin guardar *" : "DSP Micrófono Activo";
    badge.classList.toggle("warn", state.eqDirty);
    return;
  }
  const vdev = state.snapshot?.device_bindings?.bus_devices?.[ch];
  if (vdev) {
    badge.textContent = state.eqDirty ? "Preview en vivo · Sin guardar *" : "EQ Bus Virtual Activo";
    badge.classList.toggle("warn", state.eqDirty);
  } else {
    badge.textContent = "Sin cable virtual (asigná uno en Dispositivos)";
    badge.classList.add("warn");
  }
}

export async function openEqForChannel(ch) {
  state.eqChannel = ch;
  state.eqDirty = false;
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

  const list = await loadPresetsForChannel(ch);
  const activeId = state.snapshot?.mixer?.channels?.[ch]?.active_preset_id;
  const activePreset = list.find((p) => p.id === activeId) || list[0];

  if (activePreset) {
    setEditingPreset(structuredClone(activePreset));
  }
  renderEqPresetList();
  updateEqBusBadge();
  resizeAndDrawEqCanvas();
}

export function setEditingPreset(preset) {
  const bands = preset.bands || [];
  const defaultFreqs = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
  while (bands.length < 10) {
    const idx = bands.length;
    bands.push({
      band: idx + 1,
      enabled: true,
      type: "peaking",
      frequency_hz: defaultFreqs[idx],
      gain_db: 0,
      q: 0.7071,
    });
  }
  preset.bands = bands.slice(0, 10);
  preset.audio_enhancements = preset.audio_enhancements || {
    bass_boost_db: 0,
    treble_boost_db: 0,
    voice_clarity: 0,
  };
  state.editingPreset = preset;
  state.selectedBandIdx = 0;

  document.getElementById("eq-preset-name").value = preset.name || "Predeterminado";
  document.getElementById("eq-enabled-toggle").checked = preset.eq_enabled !== false;
  document.getElementById("eq-preamp-slider").value = String(preset.preamp_db || 0);
  document.getElementById("eq-preamp-val").textContent = `${Number(preset.preamp_db || 0).toFixed(1)} dB`;

  const isVoice = state.eqChannel === "chat" || state.eqChannel === "mic";
  document.getElementById("eq-enhancements-row").classList.toggle("hidden", isVoice);

  const enh = preset.audio_enhancements;
  document.getElementById("enh-bass").value = String(enh.bass_boost_db || 0);
  document.getElementById("enh-bass-val").textContent = `${Number(enh.bass_boost_db || 0).toFixed(1)} dB`;
  document.getElementById("enh-clarity").value = String(enh.voice_clarity || 0);
  document.getElementById("enh-clarity-val").textContent = `${Number(enh.voice_clarity || 0).toFixed(1)} dB`;
  document.getElementById("enh-treble").value = String(enh.treble_boost_db || 0);
  document.getElementById("enh-treble-val").textContent = `${Number(enh.treble_boost_db || 0).toFixed(1)} dB`;

  document.getElementById("btn-eq-delete").classList.toggle("hidden", !preset.is_custom);

  renderBandPills();
  renderSelectedBandControls();
  resizeAndDrawEqCanvas();
}

export function renderEqPresetList() {
  const container = document.getElementById("eq-preset-list");
  const list = state.presetsByChannel[state.eqChannel] || [];
  const activeId = state.editingPreset?.id;
  container.innerHTML = "";

  for (const p of list.slice(0, 120)) {
    const btn = document.createElement("button");
    btn.className = `preset-item ${p.id === activeId ? "active" : ""}`;
    btn.innerHTML = `
      <span>${esc(p.name)}</span>
      ${p.is_custom ? `<span class="preset-tag custom">Custom</span>` : p.is_favorite ? `<span class="preset-tag">Fav</span>` : ""}
    `;
    btn.addEventListener("click", async () => {
      state.eqDirty = false;
      setEditingPreset(structuredClone(p));
      renderEqPresetList();
      updateEqBusBadge();
      await api("POST", "/api/mixer/preset", { channel: state.eqChannel, preset_id: p.id });
    });
    container.appendChild(btn);
  }
}

function renderBandPills() {
  const wrap = document.getElementById("eq-band-pills");
  wrap.innerHTML = "";
  const bands = state.editingPreset?.bands || [];
  bands.forEach((b, idx) => {
    const btn = document.createElement("button");
    btn.className = `band-pill ${idx === state.selectedBandIdx ? "active" : ""} ${!b.enabled ? "disabled-band" : ""}`;
    const fStr = b.frequency_hz >= 1000 ? `${(b.frequency_hz / 1000).toFixed(1)}k` : `${Math.round(b.frequency_hz)}`;
    const gStr = b.gain_db > 0 ? `+${b.gain_db.toFixed(1)}` : b.gain_db.toFixed(1);
    btn.textContent = `${idx + 1}: ${fStr} (${gStr})`;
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
  const b = state.editingPreset?.bands?.[state.selectedBandIdx];
  if (!b) return;
  document.getElementById("band-enabled").checked = Boolean(b.enabled);
  document.getElementById("band-type").value = b.type || "peaking";
  document.getElementById("band-freq").value = Math.round(b.frequency_hz);
  document.getElementById("band-gain").value = Number(b.gain_db).toFixed(1);
  document.getElementById("band-q").value = Number(b.q).toFixed(2);
}

const pushLiveEqPreview = debounce(async () => {
  if (!state.editingPreset) return;
  state.eqDirty = true;
  updateEqBusBadge();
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

function totalResponseDb(preset, freq) {
  let db = Number(preset.preamp_db || 0);
  if (preset.eq_enabled !== false) {
    for (const b of preset.bands || []) db += biquadMagDb(b, freq);
  }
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
  if (!canvas || !state.editingPreset) return;
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.width / dpr;
  const h = canvas.height / dpr;

  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, w, h);

  const meta = CHANNEL_META.find((m) => m.id === state.eqChannel);
  const accent = meta ? meta.accent : "#38bdf8";
  const eqPanel = document.getElementById("panel-eq");
  if (eqPanel) eqPanel.style.setProperty("--eq-accent", accent);

  ctx.font = "10px Consolas, monospace";
  for (const db of [-12, -6, 0, 6, 12]) {
    const y = dbToY(db, h);
    ctx.strokeStyle = db === 0 ? "rgba(255,255,255,0.18)" : "rgba(255,255,255,0.05)";
    ctx.lineWidth = db === 0 ? 1.2 : 1;
    ctx.beginPath();
    ctx.moveTo(PAD.left, y);
    ctx.lineTo(w - PAD.right, y);
    ctx.stroke();
    ctx.fillStyle = "#64748b";
    ctx.textAlign = "right";
    ctx.fillText(`${db > 0 ? "+" : ""}${db}`, PAD.left - 8, y + 3);
  }

  for (const f of [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]) {
    const x = freqToX(f, w);
    ctx.strokeStyle = "rgba(255,255,255,0.045)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, PAD.top);
    ctx.lineTo(x, h - PAD.bottom);
    ctx.stroke();
    ctx.fillStyle = "#64748b";
    ctx.textAlign = "center";
    ctx.fillText(f >= 1000 ? `${f / 1000}k` : `${f}`, x, h - 6);
  }

  const steps = 220;
  ctx.beginPath();
  for (let i = 0; i <= steps; i++) {
    const x = PAD.left + (i / steps) * (w - PAD.left - PAD.right);
    const y = dbToY(totalResponseDb(state.editingPreset, xToFreq(x, w)), h);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.strokeStyle = accent;
  ctx.lineWidth = 2.4;
  ctx.stroke();

  const y0 = dbToY(0, h);
  ctx.lineTo(w - PAD.right, y0);
  ctx.lineTo(PAD.left, y0);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, PAD.top, 0, h - PAD.bottom);
  grad.addColorStop(0, `${accent}30`);
  grad.addColorStop(0.5, `${accent}14`);
  grad.addColorStop(1, `${accent}26`);
  ctx.fillStyle = grad;
  ctx.fill();

  (state.editingPreset.bands || []).forEach((b, idx) => {
    const x = freqToX(b.frequency_hz, w);
    const y = dbToY(["high_pass", "low_pass", "notch"].includes(b.type) ? 0 : b.gain_db, h);
    const selected = idx === state.selectedBandIdx;
    if (selected && b.enabled) {
      ctx.beginPath();
      ctx.arc(x, y, 13, 0, Math.PI * 2);
      ctx.fillStyle = `${accent}26`;
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(x, y, selected ? 8.5 : 6.5, 0, Math.PI * 2);
    ctx.fillStyle = !b.enabled ? "#334155" : selected ? "#ffffff" : accent;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = selected ? accent : "#090b10";
    ctx.stroke();

    ctx.fillStyle = selected ? "#090b10" : "#ffffff";
    ctx.font = "bold 9px Consolas, monospace";
    ctx.textAlign = "center";
    ctx.fillText(String(idx + 1), x, y + 3);
  });

  ctx.restore();
}

export function bindEqEvents() {
  const onSearch = debounce(async () => {
    const q = document.getElementById("eq-preset-search").value;
    await loadPresetsForChannel(state.eqChannel, q);
    renderEqPresetList();
  }, 150);
  document.getElementById("eq-preset-search").addEventListener("input", onSearch);

  document.getElementById("eq-enabled-toggle").addEventListener("change", (ev) => {
    if (!state.editingPreset) return;
    state.editingPreset.eq_enabled = ev.target.checked;
    drawEqCanvas();
    pushLiveEqPreview();
  });

  document.getElementById("eq-preamp-slider").addEventListener("input", (ev) => {
    if (!state.editingPreset) return;
    const v = Number(ev.target.value);
    state.editingPreset.preamp_db = v;
    document.getElementById("eq-preamp-val").textContent = `${v.toFixed(1)} dB`;
    drawEqCanvas();
    pushLiveEqPreview();
  });

  for (const [elId, valId, field] of [
    ["enh-bass", "enh-bass-val", "bass_boost_db"],
    ["enh-clarity", "enh-clarity-val", "voice_clarity"],
    ["enh-treble", "enh-treble-val", "treble_boost_db"],
  ]) {
    document.getElementById(elId).addEventListener("input", (ev) => {
      if (!state.editingPreset) return;
      const v = Number(ev.target.value);
      state.editingPreset.audio_enhancements[field] = v;
      document.getElementById(valId).textContent = `${v.toFixed(1)} dB`;
      drawEqCanvas();
      pushLiveEqPreview();
    });
  }

  function onBandFieldChange() {
    if (!state.editingPreset) return;
    const b = state.editingPreset.bands[state.selectedBandIdx];
    b.enabled = document.getElementById("band-enabled").checked;
    b.type = document.getElementById("band-type").value;
    b.frequency_hz = Math.max(20, Math.min(20000, Number(document.getElementById("band-freq").value) || 1000));
    b.gain_db = Math.max(-15, Math.min(15, Number(document.getElementById("band-gain").value) || 0));
    b.q = Math.max(0.1, Math.min(12, Number(document.getElementById("band-q").value) || 0.71));
    renderBandPills();
    drawEqCanvas();
    pushLiveEqPreview();
  }
  ["band-enabled", "band-type", "band-freq", "band-gain", "band-q"].forEach((id) => {
    document.getElementById(id).addEventListener("change", onBandFieldChange);
  });

  document.getElementById("btn-eq-flat").addEventListener("click", () => {
    if (!state.editingPreset) return;
    state.editingPreset.preamp_db = 0;
    state.editingPreset.audio_enhancements = { bass_boost_db: 0, treble_boost_db: 0, voice_clarity: 0 };
    state.editingPreset.bands.forEach((b) => {
      b.gain_db = 0;
      b.type = "peaking";
      b.q = 0.7071;
    });
    setEditingPreset(state.editingPreset);
    pushLiveEqPreview();
  });

  document.getElementById("btn-eq-save").addEventListener("click", async () => {
    if (!state.editingPreset) return;
    state.editingPreset.name = document.getElementById("eq-preset-name").value.trim() || "Predeterminado";
    state.editingPreset.channel = state.eqChannel;
    const res = await api("POST", "/api/presets/save", { preset: state.editingPreset, activate: true });
    state.eqDirty = false;
    await loadPresetsForChannel(state.eqChannel);
    setEditingPreset(structuredClone(res.preset));
    renderEqPresetList();
    updateEqBusBadge();
    showToast(`Perfil "${res.preset.name}" guardado`);
  });

  document.getElementById("btn-eq-save-as").addEventListener("click", async () => {
    if (!state.editingPreset) return;
    const name = prompt("Nombre del nuevo perfil:", `${state.editingPreset.name} (Copia)`);
    if (!name || !name.trim()) return;
    const copy = structuredClone(state.editingPreset);
    delete copy.id;
    copy.name = name.trim();
    copy.channel = state.eqChannel;
    const res = await api("POST", "/api/presets/save", { preset: copy, activate: true });
    state.eqDirty = false;
    await loadPresetsForChannel(state.eqChannel);
    setEditingPreset(structuredClone(res.preset));
    renderEqPresetList();
    updateEqBusBadge();
    showToast(`Nuevo perfil "${res.preset.name}" creado`);
  });

  document.getElementById("btn-eq-delete").addEventListener("click", async () => {
    if (!state.editingPreset?.id) return;
    if (!confirm(`¿Eliminar el perfil personalizado "${state.editingPreset.name}"?`)) return;
    await api("DELETE", `/api/presets/${encodeURIComponent(state.editingPreset.id)}`);
    await openEqForChannel(state.eqChannel);
    showToast("Perfil eliminado");
  });

  // Canvas interactions
  const canvas = document.getElementById("eq-canvas");
  function getMousePos(ev) {
    const rect = canvas.getBoundingClientRect();
    return { x: ev.clientX - rect.left, y: ev.clientY - rect.top, w: rect.width, h: rect.height };
  }

  canvas.addEventListener("mousedown", (ev) => {
    if (!state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    let bestIdx = -1;
    let bestDist = 16;
    state.editingPreset.bands.forEach((b, idx) => {
      const bx = freqToX(b.frequency_hz, w);
      const by = dbToY(["high_pass", "low_pass", "notch"].includes(b.type) ? 0 : b.gain_db, h);
      const d = Math.hypot(x - bx, y - by);
      if (d < bestDist) {
        bestDist = d;
        bestIdx = idx;
      }
    });
    if (bestIdx >= 0) {
      state.selectedBandIdx = bestIdx;
      state.draggingNodeIdx = bestIdx;
      renderBandPills();
      renderSelectedBandControls();
      drawEqCanvas();
    }
  });

  window.addEventListener("mousemove", (ev) => {
    if (state.draggingNodeIdx < 0 || !state.editingPreset) return;
    const { x, y, w, h } = getMousePos(ev);
    const b = state.editingPreset.bands[state.draggingNodeIdx];
    b.frequency_hz = Math.round(xToFreq(x, w));
    if (!["high_pass", "low_pass", "notch"].includes(b.type)) {
      b.gain_db = Math.round(Math.max(-15, Math.min(15, yToDb(y, h))) * 2) / 2;
    }
    b.enabled = true;
    renderBandPills();
    renderSelectedBandControls();
    drawEqCanvas();
    pushLiveEqPreview();
  });

  window.addEventListener("mouseup", () => {
    state.draggingNodeIdx = -1;
  });

  canvas.addEventListener("wheel", (ev) => {
    if (!state.editingPreset) return;
    ev.preventDefault();
    const b = state.editingPreset.bands[state.selectedBandIdx];
    const delta = ev.deltaY < 0 ? 0.1 : -0.1;
    b.q = Math.max(0.1, Math.min(12, Math.round((Number(b.q) + delta) * 100) / 100));
    renderSelectedBandControls();
    drawEqCanvas();
    pushLiveEqPreview();
  }, { passive: false });

  window.addEventListener("resize", () => {
    if (document.getElementById("panel-eq").classList.contains("active")) {
      resizeAndDrawEqCanvas();
    }
  });
}
