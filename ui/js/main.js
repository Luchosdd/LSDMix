/* LSDMix Frontend Entrypoint — WebSocket Sync, Tab Router & Bootstrap */

import { ENGINE_SHORT_LABEL, SVG_VOL_MUTE, SVG_VOL_ON } from "./constants.js";
import { bindDevicesEvents, renderDevicesTab } from "./devices.js";
import { bindEqEvents, openEqForChannel, updateEqBusBadge } from "./eq.js";
import { bindMicEvents, renderMicTab, updateMicFallbackWarn, updateMicTestUI } from "./mic.js";
import { ensureMixerBuilt, setFaderVisual, syncAppChips, syncMixerDOM } from "./mixer.js";
import {
  applyTheme,
  applyUiMode,
  bindSettingsEvents,
  cancelHotkeyRecording,
  copyDiagnostics,
  openWhatsNewModal,
  renderSettingsTab,
  renderUpdateStatus,
  runManualUpdateCheck,
} from "./settings.js";
import { api, dbToPct, loadPresetsForChannel, preloadAllChannelPresets, showToast, state } from "./state.js";
import { bindWizardEvents, openSetupWizard } from "./wizard.js";

let lastTelemetryEngine = null;
let lastTelemetryFallback = null;

function renderHeaderStatus() {
  if (!state.snapshot) return;
  const led = document.getElementById("engine-led");
  const txt = document.getElementById("engine-status-text");
  const errBanner = document.getElementById("error-banner");
  const updBtn = document.getElementById("btn-header-update");
  const updTxt = document.getElementById("header-update-text");

  if (state.snapshot.engine_running) {
    led.className = "status-led ok";
    const dsp = state.snapshot.mic_dsp || {};
    const telEng = state.snapshot.telemetry?.mic?.active_engine || "";
    let activeEng = telEng || dsp.engine || "deepfilternet3";
    let pendingSuffix = "";
    if (dsp.engine === "raw") {
      activeEng = "raw";
    } else if (dsp.bypass_all) {
      activeEng = "bypass";
    } else if (
      state.pendingMicEngine &&
      Date.now() - state.pendingMicSince < 4000 &&
      telEng !== state.pendingMicEngine
    ) {
      activeEng = state.pendingMicEngine;
      pendingSuffix = "...";
    }
    const label = ENGINE_SHORT_LABEL[activeEng] || activeEng;
    txt.textContent = `Motor Rust · 48 kHz · ${label}${pendingSuffix}`;
  } else {
    led.className = "status-led err";
    txt.textContent = "Motor detenido";
  }

  if (updBtn && updTxt) {
    const upd = state.snapshot.update_status;
    const hasUpdate = Boolean(upd?.ok && upd?.update_available && upd.latest_version);
    if (hasUpdate) {
      updTxt.textContent = `v${upd.latest_version} disponible`;
      updBtn.classList.remove("hidden");
    } else {
      updBtn.classList.add("hidden");
    }
    const headerCheckBtn = document.getElementById("btn-header-check-updates");
    if (headerCheckBtn) {
      headerCheckBtn.classList.toggle("hidden", hasUpdate);
    }
  }

  if (state.snapshot.last_error) {
    errBanner.classList.remove("hidden");
    document.getElementById("error-banner-text").textContent = state.snapshot.last_error;
  } else {
    errBanner.classList.add("hidden");
  }
}

function switchTab(tab) {
  cancelHotkeyRecording();
  if (
    state.snapshot?.settings?.simple_mode &&
    ["game", "chat", "media", "aux"].includes(tab)
  ) {
    tab = "mixer";
  }
  state.activeTab = tab;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  const gearBtn = document.getElementById("btn-open-settings");
  if (gearBtn) gearBtn.classList.toggle("active", tab === "settings");

  document.getElementById("panel-mixer").classList.toggle("active", tab === "mixer");
  document.getElementById("panel-mic").classList.toggle("active", tab === "mic");
  document.getElementById("panel-devices").classList.toggle("active", tab === "devices");
  document.getElementById("panel-settings").classList.toggle("active", tab === "settings");

  const isEqTab = ["game", "chat", "media", "aux"].includes(tab);
  document.getElementById("panel-eq").classList.toggle("active", isEqTab);

  if (isEqTab) {
    openEqForChannel(tab);
  } else if (tab === "mic") {
    renderMicTab(renderHeaderStatus);
  } else if (tab === "devices") {
    renderDevicesTab(true);
  } else if (tab === "settings") {
    renderSettingsTab();
  } else if (tab === "mixer") {
    ensureMixerBuilt(switchTab);
    syncMixerDOM();
    syncAppChips(true);
  }
}

function updateTelemetryUI(tel) {
  if (!tel) return;
  if (state.snapshot) state.snapshot.telemetry = tel;
  const buses = tel.buses || {};
  let maxBusDb = -96;
  for (const ch of ["game", "chat", "media", "aux"]) {
    const db = buses[ch]?.rms_db ?? -96;
    if (db > maxBusDb) maxBusDb = db;
    const vu = document.getElementById(`vu-${ch}`);
    if (vu) vu.style.height = `${dbToPct(db)}%`;
  }
  const masterVu = document.getElementById("vu-master");
  if (masterVu) {
    const mDb = typeof tel.master_rms_db === "number" ? tel.master_rms_db : maxBusDb;
    masterVu.style.height = `${dbToPct(mDb)}%`;
  }

  // Bidirectional live sync of Master fader with Windows system volume wheel / taskbar
  if (
    typeof tel.master_volume === "number" &&
    state.snapshot?.mixer &&
    state.draggingFaderId !== "master" &&
    Date.now() - (state.lastMasterEditTs || 0) > 300
  ) {
    const winVol = Math.max(0, Math.min(1, tel.master_volume));
    const winMute = Boolean(tel.master_muted);
    const prevPct = Math.round(Number(state.snapshot.mixer.master_volume ?? 1) * 100);
    const nextPct = Math.round(winVol * 100);
    const prevMute = Boolean(state.snapshot.mixer.master_muted);
    state.snapshot.mixer.master_volume = winVol;
    state.snapshot.mixer.master_muted = winMute;
    if (state.activeTab === "mixer" && state.mixerBuilt) {
      if (nextPct !== prevPct) {
        setFaderVisual("master", nextPct);
      }
      if (winMute !== prevMute) {
        const muteBtn = document.getElementById("mute-btn-master");
        if (muteBtn) {
          muteBtn.classList.toggle("muted", winMute);
          muteBtn.innerHTML = winMute ? SVG_VOL_MUTE : SVG_VOL_ON;
          muteBtn.dataset.icon = winMute ? "muted" : "on";
        }
      }
    }
  }

  const mic = tel.mic;
  if (mic) {
    const curEng = mic.active_engine || null;
    const curFb = mic.fallback_note || null;
    if (state.pendingMicEngine) {
      const elapsed = Date.now() - state.pendingMicSince;
      if (curEng === state.pendingMicEngine || (curFb && elapsed > 200) || elapsed >= 4000) {
        state.pendingMicEngine = null;
        renderHeaderStatus();
      }
    }
    if (curEng !== lastTelemetryEngine || curFb !== lastTelemetryFallback) {
      lastTelemetryEngine = curEng;
      lastTelemetryFallback = curFb;
      renderHeaderStatus();
      if (state.activeTab === "mic") {
        updateMicFallbackWarn();
      }
    }

    const micVu = document.getElementById("vu-mic");
    if (micVu) micVu.style.height = `${dbToPct(mic.output_rms_db)}%`;

    const inBar = document.getElementById("mic-in-bar");
    const outBar = document.getElementById("mic-out-bar");
    if (inBar) inBar.style.width = `${dbToPct(mic.input_rms_db)}%`;
    if (outBar) outBar.style.width = `${dbToPct(mic.output_rms_db)}%`;

    const inDb = document.getElementById("mic-in-db");
    const outDb = document.getElementById("mic-out-db");
    if (inDb) inDb.textContent = `${Number(mic.input_rms_db).toFixed(1)} dB`;
    if (outDb) outDb.textContent = `${Number(mic.output_rms_db).toFixed(1)} dB`;

    const aiBadge = document.getElementById("mic-ai-badge");
    if (aiBadge) {
      const wantRaw = state.snapshot?.mic_dsp?.engine === "raw";
      const displayKey = wantRaw ? "raw" : mic.active_engine;
      if (displayKey) {
        aiBadge.textContent = `Activo: ${ENGINE_SHORT_LABEL[displayKey] || displayKey}`;
      }
    }

    const gateBadge = document.getElementById("mic-gate-badge");
    if (gateBadge) {
      gateBadge.textContent = mic.gate_open ? "GATE: ABIERTO" : "GATE: CERRADO";
      gateBadge.className = `badge ${mic.gate_open ? "gate-open" : "gate-closed"}`;
    }

    const lsnrBadge = document.getElementById("mic-lsnr-badge");
    if (lsnrBadge) {
      const vp = Math.round(Number(mic.voice_prob ?? 0) * 100);
      lsnrBadge.textContent = `Voz IA: ${vp}%`;
    }
  }

  if (tel.mic_test) {
    updateMicTestUI(tel.mic_test);
  }
}

function syncUIWithSnapshot(forceDevices = false) {
  if (state.snapshot?.settings?.theme) {
    applyTheme(state.snapshot.settings.theme);
  }
  const isSimple = Boolean(state.snapshot?.settings?.simple_mode);
  applyUiMode(isSimple);
  if (isSimple && ["game", "chat", "media", "aux"].includes(state.activeTab)) {
    switchTab("mixer");
  }
  renderHeaderStatus();
  if (state.activeTab === "mixer") {
    ensureMixerBuilt(switchTab);
    syncMixerDOM();
    syncAppChips();
  }
  if (state.activeTab === "mic") {
    renderMicTab(renderHeaderStatus);
  }
  if (state.activeTab === "devices") {
    renderDevicesTab(forceDevices);
  }
  if (state.activeTab === "settings") {
    renderSettingsTab();
  } else {
    renderUpdateStatus();
  }
  if (document.getElementById("panel-eq").classList.contains("active")) {
    updateEqBusBadge();
  }
}

function connectWebSocket() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;

  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "state") {
        state.snapshot = msg.data;
        syncUIWithSnapshot(false);
      } else if (msg.type === "sessions" && state.snapshot) {
        state.snapshot.sessions = msg.data.sessions || [];
        state.snapshot.app_rules = msg.data.app_rules || state.snapshot.app_rules;
        if (state.activeTab === "mixer" && !state.isDraggingChip) {
          syncAppChips();
        }
      } else if (msg.type === "telemetry") {
        updateTelemetryUI(msg.data);
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    setTimeout(connectWebSocket, 1500);
  };
}

// Lightweight session-only refresh while Mixer tab is visible
setInterval(() => {
  if (
    state.ws &&
    state.ws.readyState === WebSocket.OPEN &&
    state.activeTab === "mixer" &&
    !state.isDraggingChip
  ) {
    state.ws.send(JSON.stringify({ action: "refresh_sessions" }));
  }
}, 2500);

function bindGlobalEvents() {
  document.addEventListener("pointerdown", (ev) => {
    if (ev.target && ev.target.matches && ev.target.matches('input[type="range"]')) {
      state.isDraggingRange = true;
    }
  });
  window.addEventListener("pointerup", () => {
    state.isDraggingRange = false;
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("btn-refresh-devices").addEventListener("click", async () => {
    state.snapshot = await api("POST", "/api/devices/refresh");
    syncUIWithSnapshot(true);
    showToast("Dispositivos de audio actualizados");
  });
  document.getElementById("btn-dev-refresh-2").addEventListener("click", async () => {
    state.snapshot = await api("POST", "/api/devices/refresh");
    syncUIWithSnapshot(true);
    showToast("Dispositivos re-escaneados");
  });
  document.getElementById("btn-restart-engine").addEventListener("click", async () => {
    state.snapshot = await api("POST", "/api/engine/restart");
    syncUIWithSnapshot(true);
    showToast("Motor DSP reiniciado");
  });
  const errDiagBtn = document.getElementById("btn-error-copy-diag");
  if (errDiagBtn) {
    errDiagBtn.addEventListener("click", () => copyDiagnostics());
  }
  const headerUpdBtn = document.getElementById("btn-header-update");
  if (headerUpdBtn) {
    headerUpdBtn.addEventListener("click", () => {
      switchTab("settings");
      const genBtn = document.querySelector('.subnav-btn[data-subtab="general"]');
      if (genBtn) genBtn.click();
      document.getElementById("card-updates-diagnostics")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });
  }
  const headerCheckUpdBtn = document.getElementById("btn-header-check-updates");
  if (headerCheckUpdBtn) {
    headerCheckUpdBtn.addEventListener("click", () => {
      runManualUpdateCheck(headerCheckUpdBtn, renderHeaderStatus);
    });
  }

  bindEqEvents();
  bindMicEvents(() => openEqForChannel("mic"), renderHeaderStatus);
  bindDevicesEvents(syncUIWithSnapshot);
  bindSettingsEvents(switchTab, renderHeaderStatus, syncUIWithSnapshot);
  bindWizardEvents(syncUIWithSnapshot);
}

async function bootstrap() {
  bindGlobalEvents();
  state.snapshot = await api("GET", "/api/state");
  syncUIWithSnapshot(true);
  if (state.snapshot?.settings && state.snapshot.settings.onboarding_completed === false) {
    openSetupWizard();
  } else if (
    state.snapshot?.app_version &&
    state.snapshot?.settings?.last_seen_version !== state.snapshot.app_version
  ) {
    openWhatsNewModal();
  }
  connectWebSocket();

  // Load preset catalogs asynchronously after first paint so startup UI appears immediately
  const isSimple = Boolean(state.snapshot?.settings?.simple_mode);
  const preloadPromise = isSimple ? loadPresetsForChannel("mic") : preloadAllChannelPresets();
  preloadPromise
    .then(() => {
      if (state.activeTab === "mixer") syncMixerDOM();
      else if (state.activeTab === "mic") renderMicTab(renderHeaderStatus);
    })
    .catch(() => {});
}

bootstrap();
