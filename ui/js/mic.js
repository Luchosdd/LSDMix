/* Tab 3: Microphone Profiles, Multi-Engine AI/Raw Selector, Silero VAD, Tooltips & 10s Test */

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
let profileModalMode = "create"; // "create" | "rename"
let profileModalTargetId = null;
let tooltipsInitialized = false;

function currentSelectedEngine(dsp) {
  return dsp.engine || (dsp.ai_denoise_enabled === false ? "none" : "deepfilternet3");
}

function isActiveMicProfileDirty(snap) {
  const activeId = snap?.active_mic_profile_id;
  if (!activeId) return false;
  const prof = (snap.mic_profiles || []).find((p) => p.id === activeId);
  if (!prof || !prof.settings) return false;
  const s = prof.settings;
  const dsp = snap.mic_dsp || {};
  const liveEqId = String(snap.mixer?.channels?.mic?.active_preset_id || "");

  const liveEng = currentSelectedEngine(dsp);
  if (String(s.engine || "deepfilternet3") !== liveEng) return true;
  if (String(s.nvidia_mode || "denoiser") !== String(dsp.nvidia_mode || "denoiser")) return true;
  if (Math.round(Number(s.ai_strength ?? 0.95) * 100) !== Math.round(Number(dsp.ai_strength ?? 0.95) * 100)) return true;
  if (Math.round(Number(s.post_filter_beta ?? 0.015) * 1000) !== Math.round(Number(dsp.post_filter_beta ?? 0.015) * 1000)) return true;
  if (Boolean(s.gate_enabled) !== Boolean(dsp.gate_enabled)) return true;
  if (Number(s.gate_threshold_db ?? -47) !== Number(dsp.gate_threshold_db ?? -47)) return true;
  if (Boolean(s.silero_vad_enabled !== false) !== Boolean(dsp.silero_vad_enabled !== false)) return true;
  if (Math.round(Number(s.vad_sensitivity ?? 0.45) * 100) !== Math.round(Number(dsp.vad_sensitivity ?? 0.45) * 100)) return true;
  if (Boolean(s.compressor_enabled) !== Boolean(dsp.compressor_enabled)) return true;
  if (Math.round(Number(s.gain_db ?? 2.0) * 10) !== Math.round(Number(dsp.gain_db ?? 2.0) * 10)) return true;
  if (String(s.eq_preset_id || "") !== liveEqId) return true;
  return false;
}

function renderProfileSummaryChips() {
  const wrap = document.getElementById("mic-prof-summary-preview");
  if (!wrap || !state.snapshot) return;
  const dsp = state.snapshot.mic_dsp || {};
  const eng = currentSelectedEngine(dsp);
  const engLabel = ENGINE_SHORT_LABEL[eng] || eng;
  const chips = [engLabel];

  if (eng === "raw") {
    chips.push("Sin IA, EQ, Gate ni Boost");
  } else {
    if (eng === "nvidia_maxine") {
      const m = dsp.nvidia_mode || "denoiser";
      chips.push(m === "studio_voice" ? "Studio Voice" : m === "dereverb_denoiser" ? "Anti-Eco" : "Denoise");
    }
    if (eng !== "none") {
      chips.push(`Limpieza ${Math.round((dsp.ai_strength ?? 0.95) * 100)}%`);
    }
    if (dsp.gate_enabled) {
      chips.push(`Gate ${Number(dsp.gate_threshold_db ?? -47)} dB`);
      if (dsp.silero_vad_enabled !== false) {
        chips.push(`Silero ${Math.round((dsp.vad_sensitivity ?? 0.45) * 100)}%`);
      }
    } else {
      chips.push("Gate OFF");
    }
    if (dsp.compressor_enabled) chips.push("Nivelador ON");
    const gainDb = Number(dsp.gain_db ?? 2.0);
    chips.push(`Boost ${gainDb >= 0 ? "+" : ""}${gainDb.toFixed(1)} dB`);

    const eqId = state.snapshot.mixer?.channels?.mic?.active_preset_id;
    const eqPreset = (state.presetsByChannel["mic"] || []).find((p) => p.id === eqId);
    if (eqPreset?.name) chips.push(`EQ: ${eqPreset.name}`);
  }

  wrap.innerHTML = chips.map((c) => `<span class="mic-prof-chip">${esc(c)}</span>`).join("");
}

function openMicProfileModal(mode, targetProfile = null) {
  profileModalMode = mode;
  profileModalTargetId = targetProfile ? targetProfile.id : null;
  const overlay = document.getElementById("mic-profile-modal-overlay");
  const titleEl = document.getElementById("mic-prof-modal-title");
  const subEl = document.getElementById("mic-prof-modal-sub");
  const saveBtn = document.getElementById("mic-prof-modal-save");
  const input = document.getElementById("mic-prof-name-input");
  const summaryWrap = document.getElementById("mic-prof-summary-wrap");
  if (!overlay || !input) return;

  if (mode === "rename" && targetProfile) {
    titleEl.textContent = "Renombrar perfil de micrófono";
    subEl.textContent = "Elegí un nuevo nombre para este perfil.";
    saveBtn.textContent = "Renombrar";
    input.value = targetProfile.name || "";
    summaryWrap.classList.add("hidden");
  } else {
    titleEl.textContent = "Guardar perfil de micrófono";
    subEl.textContent = "Captura el motor IA, sliders, Gate, Silero VAD, nivelador, boost y EQ de voz actuales.";
    saveBtn.textContent = "Guardar perfil";
    input.value = "";
    summaryWrap.classList.remove("hidden");
    renderProfileSummaryChips();
  }

  overlay.classList.remove("hidden");
  setTimeout(() => {
    input.focus();
    input.select();
  }, 20);
}

function closeMicProfileModal() {
  const overlay = document.getElementById("mic-profile-modal-overlay");
  if (overlay) overlay.classList.add("hidden");
}

function setContainerDisabled(containerEl, disabled) {
  if (!containerEl) return;
  containerEl.classList.toggle("dsp-disabled", disabled);
  containerEl.querySelectorAll("input, select, button").forEach((el) => {
    if (disabled) {
      el.setAttribute("disabled", "disabled");
    } else {
      el.removeAttribute("disabled");
    }
  });
}

function renderMicProfilesBar(onHeaderRefresh) {
  const pillsWrap = document.getElementById("mic-profiles-pills");
  const dirtyBadge = document.getElementById("mic-profile-dirty");
  const btnUpdate = document.getElementById("btn-mic-prof-update");
  const btnRename = document.getElementById("btn-mic-prof-rename");
  const btnDelete = document.getElementById("btn-mic-prof-delete");
  if (!pillsWrap || !state.snapshot) return;

  const profiles = state.snapshot.mic_profiles || [];
  const activeId = state.snapshot.active_mic_profile_id || null;
  const activeProf = profiles.find((p) => p.id === activeId) || null;
  const dirty = activeProf ? isActiveMicProfileDirty(state.snapshot) : false;

  pillsWrap.innerHTML = "";
  if (!profiles.length) {
    pillsWrap.innerHTML = `<span class="mic-profiles-empty">Sin perfiles guardados · configurá tu mic y tocá «+ Nuevo perfil»</span>`;
  } else {
    for (const p of profiles) {
      const btn = document.createElement("button");
      btn.className = `mic-profile-pill ${p.id === activeId ? "active" : ""}`;
      btn.innerHTML = `<span class="pill-dot"></span><span>${esc(p.name)}</span>`;
      btn.title = `Aplicar perfil «${p.name}»`;
      btn.addEventListener("click", async () => {
        try {
          const eng = p.settings?.engine;
          if (eng && eng !== "raw") {
            state.pendingMicEngine = eng;
            state.pendingMicSince = Date.now();
          } else {
            state.pendingMicEngine = null;
          }
          state.snapshot = await api("POST", `/api/mic/profiles/${encodeURIComponent(p.id)}/apply`);
          renderMicTab(onHeaderRefresh);
          if (onHeaderRefresh) onHeaderRefresh();
          showToast(`Perfil aplicado → ${p.name}`);
        } catch (err) {
          state.pendingMicEngine = null;
          showToast(err.message || "Error al aplicar perfil de micrófono");
        }
      });
      pillsWrap.appendChild(btn);
    }
  }

  if (dirtyBadge) dirtyBadge.classList.toggle("hidden", !dirty);
  if (btnUpdate) btnUpdate.classList.toggle("hidden", !(activeProf && dirty));
  if (btnRename) btnRename.classList.toggle("hidden", !activeProf);
  if (btnDelete) btnDelete.classList.toggle("hidden", !activeProf);
}

function initInfoTooltips() {
  if (tooltipsInitialized) return;
  tooltipsInitialized = true;
  const tipEl = document.getElementById("global-tooltip");
  if (!tipEl) return;

  let activeTarget = null;

  function showTip(target) {
    const text = target.getAttribute("data-tip");
    if (!text) return;
    activeTarget = target;
    tipEl.textContent = text;
    tipEl.classList.remove("hidden");
    const rect = target.getBoundingClientRect();
    const tw = tipEl.offsetWidth || 260;
    const th = tipEl.offsetHeight || 60;
    const pad = 10;

    let left = rect.left + rect.width / 2 - tw / 2;
    left = Math.max(pad, Math.min(window.innerWidth - tw - pad, left));

    let top = rect.top - th - 8;
    if (top < pad) {
      top = Math.min(window.innerHeight - th - pad, rect.bottom + 8);
    }
    tipEl.style.left = `${Math.round(left)}px`;
    tipEl.style.top = `${Math.round(top)}px`;
  }

  function hideTip() {
    activeTarget = null;
    tipEl.classList.add("hidden");
  }

  document.addEventListener("mouseenter", (ev) => {
    const t = ev.target?.closest?.(".info-tip[data-tip]");
    if (t) showTip(t);
  }, true);
  document.addEventListener("mouseleave", (ev) => {
    if (activeTarget && ev.target === activeTarget) hideTip();
  }, true);
  document.addEventListener("focusin", (ev) => {
    const t = ev.target?.closest?.(".info-tip[data-tip]");
    if (t) showTip(t);
  });
  document.addEventListener("focusout", (ev) => {
    if (activeTarget && ev.target === activeTarget) hideTip();
  });
  document.addEventListener("scroll", () => {
    if (activeTarget) hideTip();
  }, true);
}

export function updateMicFallbackWarn() {
  const warnEl = document.getElementById("mic-fallback-warn");
  if (!warnEl || !state.snapshot) return;
  const dsp = state.snapshot.mic_dsp || {};
  const caps = state.snapshot.engine_capabilities || {};
  const selectedEngine = currentSelectedEngine(dsp);
  const liveFallback = state.snapshot.telemetry?.mic?.fallback_note;
  if (selectedEngine === "raw") {
    warnEl.classList.add("hidden");
  } else if (selectedEngine === "nvidia_maxine" && caps.nvidia_maxine && !caps.nvidia_maxine.available) {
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
  const selectedEngine = currentSelectedEngine(dsp);
  const isRaw = selectedEngine === "raw";
  const isNoneOrRaw = selectedEngine === "none" || isRaw;

  renderMicProfilesBar(onHeaderRefresh);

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
      state.pendingMicEngine = eng.id === "raw" ? null : eng.id;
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
    const liveEng = isRaw
      ? "raw"
      : dsp.bypass_all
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

  const rawBanner = document.getElementById("mic-raw-banner");
  if (rawBanner) rawBanner.classList.toggle("hidden", !isRaw);

  document.getElementById("mic-engine-subcontrols").classList.toggle("hidden", isNoneOrRaw);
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
  document.getElementById("mic-gate-marker").style.display = !isRaw && dsp.gate_enabled ? "block" : "none";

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
  if (isRaw) {
    byBtn.innerHTML = `${SVG_BYPASS} Comparar A/B: Crudo`;
    byBtn.className = "btn-toggle active-warn";
    byBtn.setAttribute("disabled", "disabled");
  } else {
    byBtn.removeAttribute("disabled");
    byBtn.innerHTML = `${SVG_BYPASS} Comparar A/B: ${dsp.bypass_all ? "CRUDO" : "DSP"}`;
    byBtn.className = `btn-toggle ${dsp.bypass_all ? "active-warn" : ""}`;
  }

  // Disable Noise Gate/Silero, Compressor/Boost, and Voice EQ in Crudo mode (Sidetone stays enabled!)
  setContainerDisabled(document.getElementById("mic-gate-card"), isRaw);
  setContainerDisabled(document.getElementById("mic-gain-dsp-group"), isRaw);
  setContainerDisabled(document.getElementById("mic-eq-card"), isRaw);

  const listWrap = document.getElementById("mic-preset-list");
  const micPresets = state.presetsByChannel["mic"] || [];
  const activeMicId = state.snapshot.mixer?.channels?.mic?.active_preset_id;
  listWrap.innerHTML = "";
  for (const p of micPresets) {
    const btn = document.createElement("button");
    btn.className = `preset-item ${p.id === activeMicId ? "active" : ""}`;
    if (isRaw) btn.setAttribute("disabled", "disabled");
    btn.innerHTML = `<span class="preset-item-name">${p.is_favorite ? "★ " : ""}${esc(p.name)}</span>${p.is_custom ? `<span class="preset-tag custom">Custom</span>` : p.is_favorite ? `<span class="preset-tag">Fav</span>` : ""}`;
    btn.addEventListener("click", async () => {
      if (isRaw) return;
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
  initInfoTooltips();

  const pushMic = debounce(async (patch) => {
    await api("POST", "/api/mic/dsp", patch);
  }, 40);

  // Mic Profiles Bar actions
  document.getElementById("btn-mic-prof-new").addEventListener("click", () => {
    openMicProfileModal("create");
  });
  document.getElementById("btn-mic-prof-update").addEventListener("click", async () => {
    const activeId = state.snapshot?.active_mic_profile_id;
    const prof = (state.snapshot?.mic_profiles || []).find((p) => p.id === activeId);
    if (!prof) return;
    try {
      const res = await api("POST", "/api/mic/profiles", {
        name: prof.name,
        profile_id: prof.id,
      });
      state.snapshot = res.state;
      renderMicProfilesBar(onHeaderRefresh);
      showToast(`Perfil actualizado → ${prof.name}`);
    } catch (err) {
      showToast(err.message || "Error al guardar cambios del perfil");
    }
  });
  document.getElementById("btn-mic-prof-rename").addEventListener("click", () => {
    const activeId = state.snapshot?.active_mic_profile_id;
    const prof = (state.snapshot?.mic_profiles || []).find((p) => p.id === activeId);
    if (!prof) return;
    openMicProfileModal("rename", prof);
  });
  document.getElementById("btn-mic-prof-delete").addEventListener("click", async () => {
    const activeId = state.snapshot?.active_mic_profile_id;
    const prof = (state.snapshot?.mic_profiles || []).find((p) => p.id === activeId);
    if (!prof) return;
    if (!confirm(`¿Eliminar el perfil de micrófono «${prof.name}»?`)) return;
    try {
      state.snapshot = await api("DELETE", `/api/mic/profiles/${encodeURIComponent(prof.id)}`);
      renderMicProfilesBar(onHeaderRefresh);
      showToast(`Perfil eliminado → ${prof.name}`);
    } catch (err) {
      showToast(err.message || "Error al eliminar el perfil");
    }
  });

  // Mic Profile Modal actions
  async function submitMicProfileModal() {
    const input = document.getElementById("mic-prof-name-input");
    const name = (input?.value || "").trim();
    if (!name) {
      showToast("Ingresá un nombre para el perfil");
      input?.focus();
      return;
    }
    try {
      if (profileModalMode === "rename" && profileModalTargetId) {
        state.snapshot = await api(
          "PATCH",
          `/api/mic/profiles/${encodeURIComponent(profileModalTargetId)}`,
          { name }
        );
        showToast(`Perfil renombrado → ${name}`);
      } else {
        const res = await api("POST", "/api/mic/profiles", { name });
        state.snapshot = res.state;
        showToast(`Perfil guardado → ${name}`);
      }
      closeMicProfileModal();
      renderMicProfilesBar(onHeaderRefresh);
    } catch (err) {
      showToast(err.message || "No se pudo guardar el perfil");
    }
  }

  document.getElementById("mic-prof-modal-close").addEventListener("click", closeMicProfileModal);
  document.getElementById("mic-prof-modal-cancel").addEventListener("click", closeMicProfileModal);
  document.getElementById("mic-prof-modal-save").addEventListener("click", submitMicProfileModal);
  document.getElementById("mic-prof-name-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      submitMicProfileModal();
    } else if (ev.key === "Escape") {
      closeMicProfileModal();
    }
  });
  document.getElementById("mic-profile-modal-overlay").addEventListener("click", (ev) => {
    if (ev.target.id === "mic-profile-modal-overlay") closeMicProfileModal();
  });

  // Engine & DSP sliders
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
    if (currentSelectedEngine(state.snapshot?.mic_dsp || {}) === "raw") return;
    const cur = Boolean(state.snapshot?.mic_dsp?.bypass_all);
    state.snapshot = await api("POST", "/api/mic/dsp", { bypass_all: !cur });
    renderMicTab(onHeaderRefresh);
    if (onHeaderRefresh) onHeaderRefresh();
  });
  document.getElementById("btn-mic-open-eq").addEventListener("click", () => {
    if (currentSelectedEngine(state.snapshot?.mic_dsp || {}) === "raw") return;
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
