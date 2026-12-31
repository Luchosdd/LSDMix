/* First-Run Friendly 4-Step Setup Wizard (Cables -> Audio -> AI Engine -> Discord & Games) */

import { ENGINE_CATALOG, ENGINE_ICONS, VIRTUAL_KEYWORDS } from "./constants.js";
import { api, esc, preloadAllChannelPresets, showToast, state } from "./state.js";

const TOTAL_STEPS = 4;
const ALL_BUS_CHANNELS = ["game", "chat", "media", "aux"];
const DEFAULT_EQ_ORDER = ["game", "media", "aux", "chat"];

const WIZ_CHANNEL_GUIDE = {
  game: {
    label: "Juego",
    dotClass: "c-game",
    directNote: "Directo · volumen + ChatMix",
    desc: "Juegos competitivos o inmersivos (pasos, explosiones, perfiles FPS/RPG).",
  },
  chat: {
    label: "Chat",
    dotClass: "c-chat",
    directNote: "Directo · volumen + ChatMix",
    desc: "Discord o llamadas. Suele ser el más fácil de dejar sin EQ porque las voces ya suenan claras.",
  },
  media: {
    label: "Medios",
    dotClass: "c-media",
    directNote: "Directo · solo volumen",
    desc: "Navegador, YouTube, películas y series. Ideal para perfiles de cine o diálogo.",
  },
  aux: {
    label: "Aux (Música)",
    dotClass: "c-aux",
    directNote: "Directo · solo volumen",
    desc: "Spotify, Spotifast y reproductores. Ideal para perfiles de música (graves y brillo).",
  },
};

let currentStep = 1;
let wizardState = {
  masterId: "",
  micInId: "",
  engine: "deepfilternet3",
  useSteam: false,
  autoCheckUpdates: false,
  simpleMode: false,
  eqChannels: [],
  eqTouched: false,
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

function getOutputCablePool(devices) {
  const { vbcable, hifi, steamSpk, steamMic, extras } = detectVirtualCables(devices);
  const used = new Set();

  // Virtual Mic Output: MUST prefer VB-CABLE (2ch 48kHz on both Render & Capture)
  const micOut = vbcable || null;
  if (micOut) used.add(micOut.id);

  const rawPool = wizardState.useSteam
    ? [steamSpk, hifi, steamMic, ...extras]
    : [hifi, ...extras];

  const pool = [];
  for (const cand of rawPool) {
    if (cand && !used.has(cand.id)) {
      used.add(cand.id);
      pool.push(cand);
    }
  }

  return { micOut, pool };
}

function reconcileEqChannels(poolLen, existingBusDevices = null) {
  if (poolLen <= 0) {
    wizardState.eqChannels = [];
    return;
  }

  if (existingBusDevices && typeof existingBusDevices === "object") {
    const seeded = ALL_BUS_CHANNELS.filter((ch) => Boolean(existingBusDevices[ch]));
    if (seeded.length > 0) {
      wizardState.eqChannels = seeded.slice(0, Math.min(4, poolLen));
      return;
    }
  }

  const maxSlots = Math.min(4, poolLen);
  let next = wizardState.eqChannels.filter((ch) => ALL_BUS_CHANNELS.includes(ch));
  if (!wizardState.eqTouched) {
    for (const ch of DEFAULT_EQ_ORDER) {
      if (next.length >= maxSlots) break;
      if (!next.includes(ch)) next.push(ch);
    }
  }
  if (next.length > maxSlots) {
    next = next.slice(0, maxSlots);
  }
  wizardState.eqChannels = next;
}

function computeRecommendedBusMapping(devices) {
  const { micOut, pool } = getOutputCablePool(devices);
  reconcileEqChannels(pool.length);

  const map = { micOut, pool, game: null, chat: null, media: null, aux: null };
  const orderedSelected = DEFAULT_EQ_ORDER.filter((ch) => wizardState.eqChannels.includes(ch));
  orderedSelected.forEach((ch, idx) => {
    map[ch] = pool[idx] || null;
  });
  return map;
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

  const modeSimpleBtn = document.getElementById("wiz-mode-simple");
  const modeFullBtn = document.getElementById("wiz-mode-full");
  if (modeSimpleBtn) modeSimpleBtn.classList.toggle("selected", Boolean(wizardState.simpleMode));
  if (modeFullBtn) modeFullBtn.classList.toggle("selected", !wizardState.simpleMode);

  const step1Desc = document.getElementById("wiz-step1-desc");
  if (step1Desc) {
    step1Desc.innerHTML = wizardState.simpleMode
      ? "En <strong>Modo Simple</strong> solo necesitás <strong>VB-CABLE</strong> para enviar tu micrófono limpio a Discord y juegos. El volumen por app, mute, atajos y ChatMix funcionan sin cables extra."
      : "Los cables virtuales de salida son <strong>solo para poder ecualizar</strong> cada canal por separado. Sin cables extra, el volumen independiente, mute, atajos y ChatMix funcionan igual.";
  }

  const setStatus = (id, ok, okTxt, missTxt) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = ok ? okTxt : missTxt;
    el.className = `mode-tag ${ok ? "dsp" : "vol"}`;
  };

  setStatus("wiz-st-vbcable", Boolean(vbcable), "Instalado", "Recomendado");
  setStatus("wiz-st-hifi", Boolean(hifi), "Instalado", "Opcional · EQ");

  const hifiRow = document.getElementById("wiz-hifi-row");
  if (hifiRow) hifiRow.classList.toggle("hidden", Boolean(wizardState.simpleMode));

  const steamRow = document.getElementById("wiz-steam-row");
  const steamGuide = document.getElementById("wiz-steam-guide");
  const steamChk = document.getElementById("wiz-use-steam");
  const hasSteam = Boolean(steamSpk || steamMic);
  if (wizardState.simpleMode) {
    if (steamRow) steamRow.classList.add("hidden");
    if (steamGuide) steamGuide.classList.add("hidden");
  } else {
    if (steamRow) steamRow.classList.toggle("hidden", !hasSteam);
    if (steamGuide) steamGuide.classList.toggle("hidden", hasSteam);
  }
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
  const step2Title = document.getElementById("wiz-step2-title");
  const step2Desc = document.getElementById("wiz-step2-desc");
  const eqPickerBox = document.getElementById("wiz-eq-picker-box");
  if (step2Title) {
    step2Title.textContent = wizardState.simpleMode
      ? "Paso 2 · Elegí tus Auriculares y tu Micrófono"
      : "Paso 2 · Auriculares, Micrófono y Canales con EQ";
  }
  if (step2Desc) {
    step2Desc.textContent = wizardState.simpleMode
      ? "En Modo Simple todos los canales funcionan en modo Directo (volumen por app, mute, atajos y ChatMix sin cables de EQ)."
      : "Elegí tus dispositivos físicos y decidí qué canales llevarán ecualizador independiente.";
  }
  if (eqPickerBox) {
    eqPickerBox.classList.toggle("hidden", Boolean(wizardState.simpleMode));
  }

  const maxSlots = Math.min(4, map.pool.length);

  const badgeEl = document.getElementById("wiz-eq-quota-badge");
  if (badgeEl) {
    if (maxSlots === 0) {
      badgeEl.textContent = "Sin cables EQ";
      badgeEl.className = "badge mono-val";
    } else {
      badgeEl.textContent = `${wizardState.eqChannels.length} / ${maxSlots} con EQ`;
      badgeEl.className = `badge mono-val ${wizardState.eqChannels.length === maxSlots ? "gate-open" : ""}`;
    }
  }

  const descEl = document.getElementById("wiz-eq-quota-desc");
  if (descEl) {
    if (maxSlots === 0) {
      descEl.textContent =
        "No se detectaron cables virtuales de salida extra. Los 4 canales funcionarán en modo Directo (volumen, mute, atajos y ChatMix). Podés instalar Hi-Fi Cable en el Paso 1 si querés ecualizar.";
    } else if (maxSlots < 4) {
      const chWord = maxSlots === 1 ? "canal" : "canales";
      const rem = 4 - maxSlots;
      const remVerb = rem === 1 ? "queda" : "quedan";
      descEl.textContent = `Por la cantidad de cables virtuales firmados disponibles (${maxSlots}), podés ecualizar hasta ${maxSlots} ${chWord} a la vez y ${rem} ${remVerb} en modo Directo (mantiene volumen independiente, mute, atajos y ChatMix, solo sin EQ). Elegí cuáles preferís:`;
    } else {
      descEl.textContent =
        "¡Tenés 4 o más cables virtuales disponibles! Podés activar el ecualizador independiente en los 4 canales al mismo tiempo.";
    }
  }

  const gridEl = document.getElementById("wiz-eq-channels-grid");
  if (gridEl) {
    gridEl.innerHTML = "";
    for (const chId of ALL_BUS_CHANNELS) {
      const guide = WIZ_CHANNEL_GUIDE[chId];
      const isSelected = wizardState.eqChannels.includes(chId);
      const assignedCable = map[chId];
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `wiz-eq-card ${isSelected ? "selected" : ""} ${maxSlots === 0 ? "disabled" : ""}`;
      btn.disabled = maxSlots === 0;
      btn.innerHTML = `
        <div class="wiz-eq-card-head">
          <span class="wiz-eq-card-title"><span class="dot ${guide.dotClass}"></span>${esc(guide.label)}</span>
          <span class="mode-tag ${isSelected ? "dsp" : "vol"}">${isSelected ? "EQ Activo" : "Directo · sin EQ"}</span>
        </div>
        <span class="wiz-eq-card-desc">${esc(guide.desc)}</span>
        <span class="wiz-eq-card-cable">${esc(isSelected && assignedCable ? assignedCable.name : guide.directNote)}</span>
      `;
      btn.addEventListener("click", () => {
        if (maxSlots === 0) return;
        wizardState.eqTouched = true;
        if (wizardState.eqChannels.includes(chId)) {
          wizardState.eqChannels = wizardState.eqChannels.filter((c) => c !== chId);
          renderStep2Devices();
        } else if (maxSlots === 1) {
          wizardState.eqChannels = [chId];
          renderStep2Devices();
        } else if (wizardState.eqChannels.length < maxSlots) {
          wizardState.eqChannels = [...wizardState.eqChannels, chId];
          renderStep2Devices();
        } else {
          showToast(
            `Ya elegiste ${maxSlots} de ${maxSlots} canales con EQ. Desmarcá primero el que quieras dejar sin EQ.`
          );
        }
      });
      gridEl.appendChild(btn);
    }
  }

  const micSum = document.getElementById("wiz-mic-summary");
  if (micSum) {
    micSum.innerHTML = `<strong>Micrófono virtual:</strong> ${esc(map.micOut ? map.micOut.name : "Sin VB-CABLE (solo monitor local)")}`;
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
  const chatOutName =
    !wizardState.simpleMode && map.chat
      ? map.chat.name
      : "Predeterminado (tus auriculares)";

  const dMic = document.getElementById("wiz-discord-mic");
  const dSpk = document.getElementById("wiz-discord-spk");
  const gMic = document.getElementById("wiz-games-mic");
  if (dMic) dMic.textContent = micOutName;
  if (dSpk) dSpk.textContent = chatOutName;
  if (gMic) gMic.textContent = micOutName;

  const updChk = document.getElementById("wiz-auto-updates");
  if (updChk) updChk.checked = Boolean(wizardState.autoCheckUpdates);
}

function renderCurrentStep() {
  renderStepIndicator();
  if (currentStep === 1) renderStep1Cables();
  else if (currentStep === 2) renderStep2Devices();
  else if (currentStep === 3) renderStep3Engine();
  else if (currentStep === 4) renderStep4DiscordAndGames();
}

export function openSetupWizard(opts = {}) {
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
    autoCheckUpdates: Boolean(state.snapshot?.settings?.auto_check_updates),
    simpleMode: opts.forceFullMode ? false : Boolean(state.snapshot?.settings?.simple_mode),
    eqChannels: [],
    eqTouched: false,
  };
  reconcileEqChannels(getOutputCablePool(devs).pool.length, b.bus_devices);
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
      state.snapshot = await api("POST", "/api/settings", {
        onboarding_completed: true,
        last_seen_version: state.snapshot?.app_version || "",
      });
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
      bus_devices: wizardState.simpleMode
        ? { game: "", chat: "", media: "", aux: "" }
        : {
            game: map.game?.id || "",
            chat: map.chat?.id || "",
            media: map.media?.id || "",
            aux: map.aux?.id || "",
          },
    };

    try {
      await api("POST", "/api/mic/dsp", { engine: wizardState.engine, bypass_all: false });
      await api("POST", "/api/devices", devPayload);
      state.snapshot = await api("POST", "/api/settings", {
        onboarding_completed: true,
        simple_mode: Boolean(wizardState.simpleMode),
        auto_check_updates: Boolean(wizardState.autoCheckUpdates),
        last_seen_version: state.snapshot?.app_version || "",
      });
      closeSetupWizard();
      onSyncAll(true);
      showToast("¡LSDMix configurado y listo para usar!");
    } catch (err) {
      showToast(err.message || "Error al guardar configuración inicial");
    }
  });

  const modeSimpleBtn = document.getElementById("wiz-mode-simple");
  const modeFullBtn = document.getElementById("wiz-mode-full");
  if (modeSimpleBtn) {
    modeSimpleBtn.addEventListener("click", () => {
      wizardState.simpleMode = true;
      wizardState.eqTouched = false;
      renderStep1Cables();
    });
  }
  if (modeFullBtn) {
    modeFullBtn.addEventListener("click", () => {
      wizardState.simpleMode = false;
      wizardState.eqTouched = false;
      renderStep1Cables();
    });
  }

  const steamChk = document.getElementById("wiz-use-steam");
  if (steamChk) {
    steamChk.addEventListener("change", (ev) => {
      wizardState.useSteam = Boolean(ev.target.checked);
      wizardState.eqTouched = false;
    });
  }

  const wizUpdChk = document.getElementById("wiz-auto-updates");
  if (wizUpdChk) {
    wizUpdChk.addEventListener("change", (ev) => {
      wizardState.autoCheckUpdates = Boolean(ev.target.checked);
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

  const wizPortableBtn = document.getElementById("wiz-btn-import-portable");
  const wizPortableInput = document.getElementById("wiz-portable-file-input");
  if (wizPortableBtn && wizPortableInput) {
    wizPortableBtn.addEventListener("click", () => wizPortableInput.click());
    wizPortableInput.addEventListener("change", () => {
      const file = wizPortableInput.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const parsed = JSON.parse(String(reader.result || "{}"));
          const res = await api("POST", "/api/backup/import", { backup: parsed });
          await preloadAllChannelPresets();
          state.snapshot = res.state;
          if (state.snapshot?.settings?.simple_mode) wizardState.simpleMode = true;
          renderCurrentStep();
          onSyncAll(true);
          const s = res.summary || {};
          showToast(
            `Configuración portable importada: ${s.custom_presets ?? 0} EQ · ${s.mic_profiles ?? 0} Mic · ${s.app_rules ?? 0} reglas`
          );
        } catch (err) {
          let msg = err.message || "Archivo inválido.";
          try {
            const j = JSON.parse(msg);
            if (j.detail) msg = j.detail;
          } catch (_) {}
          showToast(`No se pudo importar: ${msg}`);
        } finally {
          wizPortableInput.value = "";
        }
      };
      reader.readAsText(file, "utf-8");
    });
  }
}
