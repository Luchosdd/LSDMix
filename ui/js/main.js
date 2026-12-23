/* LSDMix Frontend Entrypoint — WebSocket Sync, Tab Router & Bootstrap */

import { ENGINE_SHORT_LABEL } from "./constants.js";
import { bindDevicesEvents, renderDevicesTab } from "./devices.js";
import { bindEqEvents, openEqForChannel, updateEqBusBadge } from "./eq.js";
import { bindMicEvents, renderMicTab, updateMicTestUI } from "./mic.js";
import { ensureMixerBuilt, syncAppChips, syncMixerDOM } from "./mixer.js";
import { applyTheme, bindSettingsEvents, cancelHotkeyRecording, renderSettingsTab } from "./settings.js";
import { api, dbToPct, preloadAllChannelPresets, showToast, state } from "./state.js";
import { bindWizardEvents, openSetupWizard } from "./wizard.js";

function renderHeaderStatus() {
  if (!state.snapshot) return;
  const led = document.getElementById("engine-led");
  const txt = document.getElementById("engine-status-text");
  const errBanner = document.getElementById("error-banner");

  if (state.snapshot.engine_running) {
    led.className = "status-led ok";
    const dsp = state.snapshot.mic_dsp || {};
    const activeEng = dsp.bypass_all
      ? "Bypass"
      : state.snapshot.telemetry?.mic?.active_engine || dsp.engine || "deepfilternet3";
    const label = ENGINE_SHORT_LABEL[activeEng] || activeEng;
    txt.textContent = `Motor Rust · 48 kHz · ${label}`;
  } else {
    led.className = "status-led err";
    txt.textContent = "Motor detenido";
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
  const buses = tel.buses || {};
  let maxBusDb = -96;
  for (const ch of ["game", "chat", "media", "aux"]) {
    const db = buses[ch]?.rms_db ?? -96;
    if (db > maxBusDb) maxBusDb = db;
    const vu = document.getElementById(`vu-${ch}`);
    if (vu) vu.style.height = `${dbToPct(db)}%`;
  }
  const masterVu = document.getElementById("vu-master");
  if (masterVu) masterVu.style.height = `${dbToPct(maxBusDb)}%`;

  const mic = tel.mic;
  if (mic) {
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
    if (aiBadge && mic.active_engine) {
      aiBadge.textContent = `Activo: ${ENGINE_SHORT_LABEL[mic.active_engine] || mic.active_engine}`;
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

  bindEqEvents();
  bindMicEvents(() => openEqForChannel("mic"), renderHeaderStatus);
  bindDevicesEvents(syncUIWithSnapshot);
  bindSettingsEvents(switchTab);
  bindWizardEvents(syncUIWithSnapshot);
}

async function bootstrap() {
  bindGlobalEvents();
  await preloadAllChannelPresets();
  state.snapshot = await api("GET", "/api/state");
  syncUIWithSnapshot(true);
  if (state.snapshot?.settings && state.snapshot.settings.onboarding_completed === false) {
    openSetupWizard();
  }
  connectWebSocket();
}

bootstrap();
