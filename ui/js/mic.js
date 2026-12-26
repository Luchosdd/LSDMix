/* Tab 3: Microphone Calibration, Multi-Engine AI Selector, Silero VAD & 10s Test */

import {
  ENGINE_CATALOG,
  ENGINE_ICONS,
  ENGINE_SHORT_LABEL,
  SVG_BYPASS,
  SVG_HEADPHONES,
  SVG_SPEC_CPU,
  SVG_SPEC_GPU,
  SVG_SPEC_LAT,
} from "./constants.js";
import { api, dbToPct, debounce, esc, showToast, state } from "./state.js";

let lastMicTestPhase = "idle";

export function updateMicFallbackWarn() {
  const warnEl = document.getElementById("mic-fallback-warn");
  if (!warnEl || !state.snapshot) return;
  const dsp = state.snapshot.mic_dsp || {};
  const caps = state.snapshot.engine_capabilities || {};
  const selectedEngine = dsp.engine || (dsp.ai_denoise_enabled === false ? "none" : "deepfilternet3");
  const liveFallback = state.snapshot.telemetry?.mic?.fallback_note;
  if (selectedEngine === "nvidia_maxine" && caps.nvidia_maxine && !caps.nvidia_maxine.available) {
    warnEl.classList.remove("hidden");
    warnEl.innerHTML =
      "<strong>NVIDIA Audio Effects SDK no detectado:</strong> Si tenés una placa GeForce RTX, instalá el paquete oficial gratuito <em>NVIDIA Audio Effects SDK Redistributable</em>. Mientras tanto, LSDMix usa <strong>DeepFilterNet 3</strong> automáticamente como respaldo.";
  } else if (liveFallback) {
    warnEl.classList.remove("hidden");
    warnEl.textContent = liveFallback;
  } else {
    warnEl.classList.add("hidden");
  }
}

export function renderMicTab(onHeaderRefresh) {
  if (!state.snapshot || state.isDraggingRange) return;
  const dsp = state.snapshot.mic_dsp || {};
  const caps = state.snapshot.engine_capabilities || {};
  const selectedEngine = dsp.engine || (dsp.ai_denoise_enabled === false ? "none" : "deepfilternet3");

  const grid = document.getElementById("mic-engine-grid");
  grid.innerHTML = "";
  for (const eng of ENGINE_CATALOG) {
    const btn = document.createElement("button");
    btn.className = `engine-opt ${selectedEngine === eng.id ? "selected" : ""}`;
    let availTag = eng.tier;
    if (eng.id === "nvidia_maxine" && caps.nvidia_maxine && !caps.nvidia_maxine.available) {
      availTag = "Requiere SDK RTX";
    }
    btn.innerHTML = `
      <div class="engine-opt-top">
        <span class="engine-opt-icon">${ENGINE_ICONS[eng.id] || ""}</span>
        <span class="engine-opt-check"></span>
      </div>
      <span class="engine-opt-name">${eng.name}</span>
      <span class="engine-opt-tier">${availTag}</span>
      <span class="engine-opt-sub">${eng.shortSub}</span>
    `;
    btn.addEventListener("click", async () => {
      state.pendingMicEngine = eng.id;
      state.pendingMicSince = Date.now();
      if (onHeaderRefresh) onHeaderRefresh();
      try {
        state.snapshot = await api("POST", "/api/mic/dsp", {
          engine: eng.id,
          bypass_all: false,
        });
      } catch (err) {
        state.pendingMicEngine = null;
        if (onHeaderRefresh) onHeaderRefresh();
        showToast(err.message || "Error al cambiar motor de micrófono");
        return;
      }
      renderMicTab(onHeaderRefresh);
      if (onHeaderRefresh) onHeaderRefresh();
      showToast(`Motor de micrófono → ${eng.name}`);
    });
    grid.appendChild(btn);
  }

  const aiBadge = document.getElementById("mic-ai-badge");
  if (aiBadge) {
    const liveEng = dsp.bypass_all
      ? "bypass"
      : state.snapshot.telemetry?.mic?.active_engine || selectedEngine;
    aiBadge.textContent = `Activo: ${ENGINE_SHORT_LABEL[liveEng] || liveEng}`;
  }

  const meta = ENGINE_CATALOG.find((e) => e.id === selectedEngine) || ENGINE_CATALOG[1];
  document.getElementById("explain-title").textContent = meta.title;
  document.getElementById("explain-cpu").innerHTML = `${SVG_SPEC_CPU} ${meta.cpu}`;
  document.getElementById("explain-vram").innerHTML = `${SVG_SPEC_GPU} ${meta.vram}`;
  document.getElementById("explain-lat").innerHTML = `${SVG_SPEC_LAT} ${meta.latency}`;
  document.getElementById("explain-desc").textContent = meta.desc;

  updateMicFallbackWarn();

  const isNone = selectedEngine === "none";
  document.getElementById("mic-engine-subcontrols").classList.toggle("hidden", isNone);
  document.getElementById("ctrl-nv-mode-wrap").classList.toggle("hidden", selectedEngine !== "nvidia_maxine");
  document.getElementById("ctrl-pf-wrap").classList.toggle("hidden", selectedEngine !== "deepfilternet3");

  const nvSel = document.getElementById("mic-nv-mode");
  if (nvSel && document.activeElement !== nvSel) {
    nvSel.value = dsp.nvidia_mode || "denoiser";
  }

  const aiPct = Math.round((dsp.ai_strength ?? 0.95) * 100);
  document.getElementById("mic-ai-strength").value = String(aiPct);
  document.getElementById("mic-ai-strength-val").textContent = `${aiPct}%`;

  const pf = Number(dsp.post_filter_beta ?? 0.015);
  document.getElementById("mic-pf-slider").value = String(pf);
  document.getElementById("mic-pf-val").textContent = pf.toFixed(3);

  document.getElementById("mic-gate-toggle").checked = Boolean(dsp.gate_enabled);
  const gateDb = Number(dsp.gate_threshold_db ?? -47);
  document.getElementById("mic-gate-slider").value = String(gateDb);
  document.getElementById("mic-gate-val").textContent = `${gateDb} dB`;
  document.getElementById("mic-gate-marker").style.left = `${dbToPct(gateDb)}%`;
  document.getElementById("mic-gate-marker").style.display = dsp.gate_enabled ? "block" : "none";

  const sileroOn = dsp.silero_vad_enabled !== false;
  document.getElementById("mic-silero-toggle").checked = sileroOn;
  document.getElementById("ctrl-vad-sens-wrap").classList.toggle("hidden", !sileroOn);
  const vadPct = Math.round((dsp.vad_sensitivity ?? 0.45) * 100);
  document.getElementById("mic-vad-sens").value = String(vadPct);
  document.getElementById("mic-vad-sens-val").textContent = `${vadPct}%`;

  document.getElementById("mic-comp-toggle").checked = Boolean(dsp.compressor_enabled);

  const gainDb = Number(dsp.gain_db ?? 2.0);
  document.getElementById("mic-gain-slider").value = String(gainDb);
  document.getElementById("mic-gain-val").textContent = `${gainDb >= 0 ? "+" : ""}${gainDb.toFixed(1)} dB`;

  const stVol = Math.round((dsp.sidetone_volume ?? 0.85) * 100);
  document.getElementById("mic-sidetone-vol").value = String(stVol);
  document.getElementById("mic-sidetone-vol-val").textContent = `${stVol}%`;

  const stBtn = document.getElementById("btn-mic-sidetone");
  stBtn.innerHTML = `${SVG_HEADPHONES} Monitor: ${dsp.sidetone_enabled ? "ON" : "OFF"}`;
  stBtn.className = `btn-toggle ${dsp.sidetone_enabled ? "active-info" : ""}`;

  const byBtn = document.getElementById("btn-mic-bypass");
  byBtn.innerHTML = `${SVG_BYPASS} Comparar A/B: ${dsp.bypass_all ? "CRUDO" : "DSP"}`;
  byBtn.className = `btn-toggle ${dsp.bypass_all ? "active-warn" : ""}`;

  const listWrap = document.getElementById("mic-preset-list");
  const micPresets = state.presetsByChannel["mic"] || [];
  const activeMicId = state.snapshot.mixer?.channels?.mic?.active_preset_id;
  listWrap.innerHTML = "";
  for (const p of micPresets) {
    const btn = document.createElement("button");
    btn.className = `preset-item ${p.id === activeMicId ? "active" : ""}`;
    btn.innerHTML = `<span>${esc(p.name)}</span>${p.is_favorite ? `<span class="preset-tag">Fav</span>` : ""}`;
    btn.addEventListener("click", async () => {
      await api("POST", "/api/mixer/preset", { channel: "mic", preset_id: p.id });
      showToast(`Micrófono EQ → ${p.name}`);
    });
    listWrap.appendChild(btn);
  }
}

export function updateMicTestUI(mt) {
  const phase = mt.phase || "idle";
  lastMicTestPhase = phase;

  const recBtn = document.getElementById("btn-mic-test-rec");
  const playBtn = document.getElementById("btn-mic-test-play");
  const statusEl = document.getElementById("mic-test-status");
  const progEl = document.getElementById("mic-test-progress");
  if (!recBtn || !playBtn || !statusEl || !progEl) return;

  const pct = Math.round(Math.max(0, Math.min(1, Number(mt.progress || 0))) * 100);
  const el = Number(mt.elapsed_sec || 0).toFixed(1);
  const dur = Number(mt.duration_sec || 10).toFixed(1);

  const SVG_REC = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5" fill="currentColor"/></svg>`;
  const SVG_STOP = `<svg class="svg-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/></svg>`;

  if (phase === "recording") {
    recBtn.innerHTML = `${SVG_STOP} Detener y escuchar`;
    recBtn.classList.add("btn-rec-active");
    playBtn.classList.add("hidden");
    statusEl.textContent = `Grabando... ${el} s / ${dur} s`;
    statusEl.className = "mono-val mic-test-status rec";
    progEl.style.width = `${pct}%`;
    progEl.className = "mic-test-progress-fill rec";
  } else if (phase === "playing") {
    recBtn.innerHTML = `${SVG_STOP} Detener`;
    recBtn.classList.remove("btn-rec-active");
    playBtn.classList.add("hidden");
    statusEl.textContent = `Reproduciendo... ${el} s / ${dur} s`;
    statusEl.className = "mono-val mic-test-status play";
    progEl.style.width = `${pct}%`;
    progEl.className = "mic-test-progress-fill play";
  } else {
    recBtn.innerHTML = `${SVG_REC} Grabar 10 s`;
    recBtn.classList.remove("btn-rec-active");
    playBtn.classList.toggle("hidden", !mt.has_recording);
    statusEl.textContent = mt.has_recording
      ? `Grabación lista (${dur} s)`
      : "Prueba de 10 s lista · escuchá tu voz tal como sale en Discord";
    statusEl.className = "mono-val mic-test-status";
    progEl.style.width = "0%";
    progEl.className = "mic-test-progress-fill";
  }
}

export function bindMicEvents(onOpenMicEq, onHeaderRefresh) {
  const pushMic = debounce(async (patch) => {
    await api("POST", "/api/mic/dsp", patch);
  }, 40);

  document.getElementById("mic-nv-mode").addEventListener("change", async (ev) => {
    state.snapshot = await api("POST", "/api/mic/dsp", { nvidia_mode: ev.target.value, bypass_all: false });
    renderMicTab(onHeaderRefresh);
  });
  document.getElementById("mic-ai-strength").addEventListener("input", (ev) => {
    const pct = Number(ev.target.value);
    document.getElementById("mic-ai-strength-val").textContent = `${pct}%`;
    pushMic({ ai_strength: pct / 100 });
  });
  document.getElementById("mic-pf-slider").addEventListener("input", (ev) => {
    const v = Number(ev.target.value);
    document.getElementById("mic-pf-val").textContent = v.toFixed(3);
    pushMic({ post_filter_beta: v });
  });

  document.getElementById("mic-gate-toggle").addEventListener("change", (ev) => {
    pushMic({ gate_enabled: ev.target.checked, bypass_all: false });
  });
  document.getElementById("mic-gate-slider").addEventListener("input", (ev) => {
    const db = Number(ev.target.value);
    document.getElementById("mic-gate-val").textContent = `${db} dB`;
    document.getElementById("mic-gate-marker").style.left = `${dbToPct(db)}%`;
    pushMic({ gate_threshold_db: db });
  });
  document.getElementById("mic-silero-toggle").addEventListener("change", async (ev) => {
    const on = ev.target.checked;
    document.getElementById("ctrl-vad-sens-wrap").classList.toggle("hidden", !on);
    await api("POST", "/api/mic/dsp", { silero_vad_enabled: on });
  });
  document.getElementById("mic-vad-sens").addEventListener("input", (ev) => {
    const pct = Number(ev.target.value);
    document.getElementById("mic-vad-sens-val").textContent = `${pct}%`;
    pushMic({ vad_sensitivity: pct / 100 });
  });

  document.getElementById("mic-comp-toggle").addEventListener("change", (ev) => {
    pushMic({ compressor_enabled: ev.target.checked, bypass_all: false });
  });
  document.getElementById("mic-gain-slider").addEventListener("input", (ev) => {
    const db = Number(ev.target.value);
    document.getElementById("mic-gain-val").textContent = `${db >= 0 ? "+" : ""}${db.toFixed(1)} dB`;
    pushMic({ gain_db: db });
  });
  document.getElementById("mic-sidetone-vol").addEventListener("input", (ev) => {
    const pct = Number(ev.target.value);
    document.getElementById("mic-sidetone-vol-val").textContent = `${pct}%`;
    pushMic({ sidetone_volume: pct / 100 });
  });

  document.getElementById("btn-mic-sidetone").addEventListener("click", async () => {
    const cur = Boolean(state.snapshot?.mic_dsp?.sidetone_enabled);
    await api("POST", "/api/mic/dsp", { sidetone_enabled: !cur });
  });
  document.getElementById("btn-mic-bypass").addEventListener("click", async () => {
    const cur = Boolean(state.snapshot?.mic_dsp?.bypass_all);
    state.snapshot = await api("POST", "/api/mic/dsp", { bypass_all: !cur });
    renderMicTab(onHeaderRefresh);
    if (onHeaderRefresh) onHeaderRefresh();
  });
  document.getElementById("btn-mic-open-eq").addEventListener("click", () => {
    onOpenMicEq();
  });

  document.getElementById("btn-mic-test-rec").addEventListener("click", async () => {
    try {
      if (lastMicTestPhase === "recording" || lastMicTestPhase === "playing") {
        await api("POST", "/api/mic/test", { action: "stop", duration_sec: 10 });
      } else {
        await api("POST", "/api/mic/test", { action: "record", duration_sec: 10 });
      }
    } catch (err) {
      showToast(err.message || "Error al iniciar prueba de micrófono");
    }
  });

  document.getElementById("btn-mic-test-play").addEventListener("click", async () => {
    try {
      await api("POST", "/api/mic/test", { action: "play", duration_sec: 10 });
    } catch (err) {
      showToast(err.message || "No hay grabación disponible");
    }
  });
}
