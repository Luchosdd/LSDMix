/* First-Run Friendly 4-Step Setup Wizard (Cables -> Audio -> AI Engine -> Discord & Games) */

import { ENGINE_CATALOG, ENGINE_ICONS, VIRTUAL_KEYWORDS } from "./constants.js";
import { api, esc, showToast, state } from "./state.js";

const TOTAL_STEPS = 4;
let currentStep = 1;
let wizardState = {
  masterId: "",
  micInId: "",
  engine: "deepfilternet3",
  useSteam: false,
};

function isVirtualName(name) {
  const nl = (name || "").toLowerCase();
  return VIRTUAL_KEYWORDS.some((kw) => nl.includes(kw));
}

function detectVirtualCables(devices) {
  const renders = (devices || []).filter((d) => d.direction === "render");
  const findRender = (kws) =>
    renders.find((d) => kws.some((k) => d.name.toLowerCase().includes(k.toLowerCase())));

  const vbcable = findRender(["CABLE Input (VB-Audio", "VB-Audio Virtual Cable"]);
  const hifi = findRender(["Hi-Fi Cable Input", "VB-Audio Hi-Fi"]);
  const steamSpk = findRender(["Steam Streaming Speakers"]);
  const steamMic = findRender(["Steam Streaming Microphone"]);

  // Silently detect any extra signed virtual cables (VB-CABLE A/B, VoiceMeeter VAIO/AUX/VAIO3)
  const extraMatchers = [
    "cable-a input",
    "cable-b input",
    "cable-c input",
    "cable-d input",
    "voicemeeter input",
    "voicemeeter aux input",
    "voicemeeter vaio3 input",
  ];
  const extras = renders.filter((d) => {
    const nl = d.name.toLowerCase();
    return extraMatchers.some((m) => nl.includes(m));
  });

  return { vbcable, hifi, steamSpk, steamMic, extras };
}

function computeRecommendedBusMapping(devices) {
  const { vbcable, hifi, steamSpk, steamMic, extras } = detectVirtualCables(devices);
  const used = new Set();

  // Virtual Mic Output: MUST prefer VB-CABLE (2ch 48kHz on both Render & Capture)
  const micOut = vbcable || null;
  if (micOut) used.add(micOut.id);

  // Build output EQ pool: non-Steam cables first (Hi-Fi + silent extras), plus Steam only if user opted in
  const take = (cand) => {
    if (cand && !used.has(cand.id)) {
      used.add(cand.id);
      return cand;
    }
    return null;
  };
  const takeNext = (list) => {
    for (const c of list) {
      const picked = take(c);
      if (picked) return picked;
    }
    return null;
  };

  let game = null;
  let chat = null;
  let aux = null;

  if (wizardState.useSteam) {
    game = take(steamSpk) || take(hifi) || takeNext(extras);
    chat = take(hifi) || takeNext(extras);
    aux = take(steamMic) || takeNext(extras);
  } else {
    const nonSteamPool = [hifi, ...extras].filter(Boolean);
    game = takeNext(nonSteamPool);
    chat = takeNext(nonSteamPool);
    aux = takeNext(nonSteamPool);
  }

  return { micOut, game, chat, aux };
}

function renderStepIndicator() {
  document.querySelectorAll(".wiz-step-dot").forEach((el) => {
    const step = Number(el.dataset.step);
    el.classList.toggle("active", step === currentStep);
    el.classList.toggle("done", step < currentStep);
  });
  for (let i = 1; i <= TOTAL_STEPS; i++) {
    const panel = document.getElementById(`wiz-step-${i}`);
    if (panel) panel.classList.toggle("active", i === currentStep);
  }
  const prevBtn = document.getElementById("wiz-btn-prev");
  const nextBtn = document.getElementById("wiz-btn-next");
  if (prevBtn) prevBtn.classList.toggle("hidden", currentStep === 1);
  if (nextBtn) {
    nextBtn.textContent = currentStep === TOTAL_STEPS ? "Guardar y empezar" : "Siguiente →";
  }
}

function renderStep1Cables() {
  const devs = state.snapshot?.devices || [];
  const { vbcable, hifi, steamSpk, steamMic } = detectVirtualCables(devs);

  const setStatus = (id, ok, okTxt, missTxt) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = ok ? okTxt : missTxt;
    el.className = `mode-tag ${ok ? "dsp" : "vol"}`;
  };

  setStatus("wiz-st-vbcable", Boolean(vbcable), "Instalado", "Recomendado");
  setStatus("wiz-st-hifi", Boolean(hifi), "Instalado", "Opcional · EQ");

  const steamRow = document.getElementById("wiz-steam-row");
  const steamGuide = document.getElementById("wiz-steam-guide");
  const steamChk = document.getElementById("wiz-use-steam");
  const hasSteam = Boolean(steamSpk || steamMic);
  if (steamRow) steamRow.classList.toggle("hidden", !hasSteam);
  if (steamGuide) steamGuide.classList.toggle("hidden", hasSteam);
  if (steamChk) steamChk.checked = hasSteam && wizardState.useSteam;
}

function renderStep2Devices() {
  const devs = state.snapshot?.devices || [];
  const b = state.snapshot?.device_bindings || {};
  const physRenders = devs.filter((d) => d.direction === "render" && !isVirtualName(d.name));
  const physCaptures = devs.filter((d) => d.direction === "capture" && !isVirtualName(d.name));

  const outSel = document.getElementById("wiz-sel-master");
  const micSel = document.getElementById("wiz-sel-mic");
  if (!outSel || !micSel) return;

  if (!wizardState.masterId || !physRenders.some((d) => d.id === wizardState.masterId)) {
    wizardState.masterId =
      (physRenders.some((d) => d.id === b.master_output_device) && b.master_output_device) ||
      physRenders.find((d) => d.is_default)?.id ||
      physRenders[0]?.id ||
      "";
  }
  if (!wizardState.micInId || !physCaptures.some((d) => d.id === wizardState.micInId)) {
    wizardState.micInId =
      (physCaptures.some((d) => d.id === b.mic_source_device) && b.mic_source_device) ||
      physCaptures.find((d) => d.is_default)?.id ||
      physCaptures[0]?.id ||
      "";
  }

  outSel.innerHTML = "";
  for (const d of physRenders) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name;
    if (d.id === wizardState.masterId) opt.selected = true;
    outSel.appendChild(opt);
  }

  micSel.innerHTML = "";
  for (const d of physCaptures) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = d.name;
    if (d.id === wizardState.micInId) opt.selected = true;
    micSel.appendChild(opt);
  }

  const map = computeRecommendedBusMapping(devs);
  const sum = document.getElementById("wiz-auto-summary");
  if (sum) {
    sum.innerHTML = `
      <div><strong>Micrófono virtual:</strong> ${esc(map.micOut ? map.micOut.name : "Sin VB-CABLE (solo monitor local)")}</div>
      <div><strong>En Juego:</strong> ${esc(map.game ? map.game.name : "Directo (volumen + ChatMix)")}</div>
      <div><strong>Chat:</strong> ${esc(map.chat ? map.chat.name : "Directo (volumen + ChatMix)")}</div>
      <div><strong>Aux (Música):</strong> ${esc(map.aux ? map.aux.name : "Directo (volumen)")}</div>
    `;
  }
}

function renderStep3Engine() {
  const grid = document.getElementById("wiz-engine-grid");
  const rtxHint = document.getElementById("wiz-rtx-sdk-hint");
  if (!grid) return;
  const caps = state.snapshot?.engine_capabilities || {};

  grid.innerHTML = "";
  for (const eng of ENGINE_CATALOG.filter((e) => e.id !== "none")) {
    const btn = document.createElement("button");
    btn.className = `engine-opt ${wizardState.engine === eng.id ? "selected" : ""}`;
    let tier = eng.tier;
    if (eng.id === "nvidia_maxine" && caps.nvidia_maxine && !caps.nvidia_maxine.available) {
      tier = "Requiere SDK RTX";
    }
    btn.innerHTML = `
      <div class="engine-opt-top">
        <span class="engine-opt-icon">${ENGINE_ICONS[eng.id] || ""}</span>
        <span class="engine-opt-check"></span>
      </div>
      <span class="engine-opt-name">${eng.name}</span>
      <span class="engine-opt-tier">${tier}</span>
      <span class="engine-opt-sub">${eng.cpu} · ${eng.vram}</span>
    `;
    btn.addEventListener("click", () => {
      wizardState.engine = eng.id;
      renderStep3Engine();
    });
    grid.appendChild(btn);
  }

  if (rtxHint) {
    const rtxAvail = Boolean(caps.nvidia_maxine && caps.nvidia_maxine.available);
    const needsSdk = wizardState.engine === "nvidia_maxine" && !rtxAvail;
    rtxHint.classList.toggle("warn-highlight", needsSdk);
    const badge = document.getElementById("wiz-st-rtx-sdk");
    if (badge) {
      if (rtxAvail) {
        badge.textContent = "SDK instalado ✓";
        badge.className = "mode-tag dsp";
      } else if (needsSdk) {
        badge.textContent = "Falta instalar SDK";
        badge.className = "mode-tag warn";
      } else {
        badge.textContent = "Solo para RTX";
        badge.className = "mode-tag vol";
      }
    }
  }
}

function renderStep4DiscordAndGames() {
  const devs = state.snapshot?.devices || [];
  const map = computeRecommendedBusMapping(devs);
  const micOutName = map.micOut
    ? map.micOut.name.replace("CABLE Input", "CABLE Output")
    : "CABLE Output (VB-Audio Virtual Cable)";
  const chatOutName = map.chat ? map.chat.name : "Predeterminado (tus auriculares)";

  const dMic = document.getElementById("wiz-discord-mic");
  const dSpk = document.getElementById("wiz-discord-spk");
  const gMic = document.getElementById("wiz-games-mic");
  if (dMic) dMic.textContent = micOutName;
  if (dSpk) dSpk.textContent = chatOutName;
  if (gMic) gMic.textContent = micOutName;
}

function renderCurrentStep() {
  renderStepIndicator();
  if (currentStep === 1) renderStep1Cables();
  else if (currentStep === 2) renderStep2Devices();
  else if (currentStep === 3) renderStep3Engine();
  else if (currentStep === 4) renderStep4DiscordAndGames();
}

export function openSetupWizard() {
  const overlay = document.getElementById("wizard-overlay");
  if (!overlay) return;
  currentStep = 1;
  const devs = state.snapshot?.devices || [];
  const b = state.snapshot?.device_bindings || {};
  const dsp = state.snapshot?.mic_dsp || {};
  const busVals = Object.values(b.bus_devices || {});
  const curUsesSteam = busVals.some((id) => {
    const dev = devs.find((d) => d.id === id);
    return dev && dev.name.toLowerCase().includes("steam streaming");
  });
  wizardState = {
    masterId: b.master_output_device || "",
    micInId: b.mic_source_device || "",
    engine: dsp.engine || "deepfilternet3",
    useSteam: curUsesSteam,
  };
  overlay.classList.remove("hidden");
  renderCurrentStep();
}

export function closeSetupWizard() {
  const overlay = document.getElementById("wizard-overlay");
  if (overlay) overlay.classList.add("hidden");
}

export function bindWizardEvents(onSyncAll) {
  document.getElementById("wiz-btn-close").addEventListener("click", async () => {
    closeSetupWizard();
    if (state.snapshot && !state.snapshot.settings?.onboarding_completed) {
      state.snapshot = await api("POST", "/api/settings", { onboarding_completed: true });
    }
  });

  document.getElementById("wiz-btn-prev").addEventListener("click", () => {
    if (currentStep > 1) {
      currentStep--;
      renderCurrentStep();
    }
  });

  document.getElementById("wiz-btn-next").addEventListener("click", async () => {
    if (currentStep < TOTAL_STEPS) {
      currentStep++;
      renderCurrentStep();
      return;
    }

    // Final step: apply devices + recommended virtual cables + AI engine + mark onboarding done
    const devs = state.snapshot?.devices || [];
    const map = computeRecommendedBusMapping(devs);
    const curB = state.snapshot?.device_bindings || {};

    const devPayload = {
      master_output_device: wizardState.masterId || curB.master_output_device || "",
      mic_source_device: wizardState.micInId || curB.mic_source_device || "",
      mic_virtual_render_device: map.micOut?.id || curB.mic_virtual_render_device || "",
      bus_devices: {
        game: map.game?.id || "",
        chat: map.chat?.id || "",
        media: curB.bus_devices?.media || "",
        aux: map.aux?.id || "",
      },
    };

    try {
      await api("POST", "/api/mic/dsp", { engine: wizardState.engine, bypass_all: false });
      await api("POST", "/api/devices", devPayload);
      state.snapshot = await api("POST", "/api/settings", { onboarding_completed: true });
      closeSetupWizard();
      onSyncAll(true);
      showToast("¡LSDMix configurado y listo para usar!");
    } catch (err) {
      showToast(err.message || "Error al guardar configuración inicial");
    }
  });

  const steamChk = document.getElementById("wiz-use-steam");
  if (steamChk) {
    steamChk.addEventListener("change", (ev) => {
      wizardState.useSteam = Boolean(ev.target.checked);
    });
  }

  document.getElementById("wiz-sel-master").addEventListener("change", (ev) => {
    wizardState.masterId = ev.target.value;
  });
  document.getElementById("wiz-sel-mic").addEventListener("change", (ev) => {
    wizardState.micInId = ev.target.value;
  });

  document.getElementById("wiz-btn-rescan").addEventListener("click", async () => {
    state.snapshot = await api("POST", "/api/devices/refresh");
    renderCurrentStep();
    showToast("Dispositivos re-escaneados");
  });

  document.getElementById("wiz-btn-rescan-rtx").addEventListener("click", async () => {
    state.snapshot = await api("POST", "/api/devices/refresh");
    renderStep3Engine();
    showToast("SDK de NVIDIA verificado");
  });

  document.querySelectorAll("[data-open-url]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const url = btn.dataset.openUrl;
      try {
        await api("POST", "/api/open-url", { url });
      } catch (_) {
        window.open(url, "_blank");
      }
    });
  });

  const reopenBtn = document.getElementById("btn-reopen-wizard");
  if (reopenBtn) {
    reopenBtn.addEventListener("click", () => openSetupWizard());
  }
}
