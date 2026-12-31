/* Tab 1: Differential Mixer Console, Custom Vertical Faders & Active App Routing */

import {
  CHANNEL_ICONS,
  CHANNEL_META,
  ENGINE_SHORT_LABEL,
  SVG_SLIDERS,
  SVG_VOL_MUTE,
  SVG_VOL_ON,
} from "./constants.js";
import { api, debounce, deviceNameById, esc, formatAppName, showToast, state } from "./state.js";

export function setFaderVisual(chId, pct) {
  const clamped = Math.max(0, Math.min(100, Math.round(pct)));
  const fill = document.getElementById(`fader-fill-${chId}`);
  const thumb = document.getElementById(`fader-thumb-${chId}`);
  const label = document.getElementById(`vol-pct-${chId}`);
  if (fill) fill.style.height = `${clamped}%`;
  if (thumb) thumb.style.bottom = `${clamped}%`;
  if (label) label.textContent = `${clamped}%`;
}

export function ensureMixerBuilt(onSwitchTab) {
  if (state.mixerBuilt) return;
  const grid = document.getElementById("mixer-grid");
  grid.innerHTML = "";

  for (const meta of CHANNEL_META) {
    const strip = document.createElement("div");
    strip.className = "channel-strip";
    strip.id = `strip-${meta.id}`;
    strip.style.setProperty("--accent", meta.accent);
    strip.dataset.channel = meta.id;

    // Header
    const header = document.createElement("div");
    header.className = "strip-header";
    header.innerHTML = `
      <div class="strip-title"><span class="strip-icon">${CHANNEL_ICONS[meta.id] || ""}</span>${meta.label}</div>
      ${!meta.isMaster ? `<button class="strip-eq-link" title="Abrir Ecualizador / DSP">${SVG_SLIDERS} EQ</button>` : ""}
    `;
    if (!meta.isMaster) {
      header.querySelector(".strip-eq-link").addEventListener("click", () => {
        onSwitchTab(meta.isMic ? "mic" : meta.id);
      });
    }
    strip.appendChild(header);

    // Preset Dropdown Row
    const presetRow = document.createElement("div");
    presetRow.className = "strip-preset-row";
    if (meta.isMaster) {
      presetRow.innerHTML = `<div style="font-size:11px;color:var(--muted);padding:4px 2px;" title="Controla el volumen real de tu salida física en Windows (incluye apps sin asignar)">Salida física principal</div>`;
    } else {
      const sel = document.createElement("select");
      sel.className = "strip-preset-select";
      sel.id = `preset-sel-${meta.id}`;
      sel.addEventListener("change", async () => {
        await api("POST", "/api/mixer/preset", { channel: meta.id, preset_id: sel.value });
        showToast(`${meta.label} → ${sel.options[sel.selectedIndex]?.text || ""}`);
      });
      presetRow.appendChild(sel);
    }
    strip.appendChild(presetRow);

    // Device Info Row
    const devRow = document.createElement("div");
    devRow.className = "strip-device-row";
    devRow.innerHTML = `
      <span class="strip-device-name" id="dev-name-${meta.id}">--</span>
      <span class="mode-tag dsp" id="dev-tag-${meta.id}">--</span>
    `;
    strip.appendChild(devRow);

    // Custom Smooth Vertical Fader + Live VU Meter
    const faderStage = document.createElement("div");
    faderStage.className = "fader-stage";
    faderStage.innerHTML = `
      <div class="fader-meter-wrap">
        <div class="fader-ticks" aria-hidden="true"><span></span><span></span><span class="mid"></span><span></span><span></span></div>
        <div class="v-slider-wrap" id="fader-wrap-${meta.id}" title="Arrastrá, usá la rueda del mouse o doble clic para 100%">
          <div class="custom-fader-track">
            <div class="custom-fader-fill" id="fader-fill-${meta.id}"></div>
            <div class="custom-fader-thumb" id="fader-thumb-${meta.id}"></div>
          </div>
        </div>
        <div class="v-vu-track" id="vu-track-${meta.id}">
          <div class="v-vu-fill" id="vu-${meta.id}"></div>
        </div>
      </div>
      <div class="fader-footer">
        <button class="mute-btn" id="mute-btn-${meta.id}" title="Silenciar">${SVG_VOL_ON}</button>
        <span class="vol-pct val-pill" id="vol-pct-${meta.id}">100%</span>
      </div>
    `;

    const faderWrap = faderStage.querySelector(`#fader-wrap-${meta.id}`);
    const muteBtn = faderStage.querySelector(`#mute-btn-${meta.id}`);
    const pushVol = debounce(async (v) => {
      await api("POST", "/api/mixer/volume", { channel: meta.id, volume: v });
    }, 30);

    function applyPointerY(clientY) {
      const rect = faderWrap.getBoundingClientRect();
      const ratio = 1 - Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
      const pct = Math.round(ratio * 100);
      if (meta.isMaster) state.lastMasterEditTs = Date.now();
      setFaderVisual(meta.id, pct);
      pushVol(pct / 100);
    }

    faderWrap.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      state.draggingFaderId = meta.id;
      faderWrap.setPointerCapture(ev.pointerId);
      applyPointerY(ev.clientY);
    });
    faderWrap.addEventListener("pointermove", (ev) => {
      if (state.draggingFaderId !== meta.id) return;
      applyPointerY(ev.clientY);
    });
    faderWrap.addEventListener("pointerup", (ev) => {
      if (state.draggingFaderId === meta.id) {
        state.draggingFaderId = null;
        try { faderWrap.releasePointerCapture(ev.pointerId); } catch (_) {}
      }
    });
    faderWrap.addEventListener("dblclick", () => {
      if (meta.isMaster) state.lastMasterEditTs = Date.now();
      setFaderVisual(meta.id, 100);
      pushVol(1.0);
    });
    faderWrap.addEventListener("wheel", (ev) => {
      ev.preventDefault();
      const curTxt = document.getElementById(`vol-pct-${meta.id}`)?.textContent || "100%";
      const cur = parseInt(curTxt, 10) || 0;
      const next = Math.max(0, Math.min(100, cur + (ev.deltaY < 0 ? 4 : -4)));
      if (meta.isMaster) state.lastMasterEditTs = Date.now();
      setFaderVisual(meta.id, next);
      pushVol(next / 100);
    }, { passive: false });

    muteBtn.addEventListener("click", async () => {
      if (!state.snapshot) return;
      if (meta.isMaster) state.lastMasterEditTs = Date.now();
      const mx = state.snapshot.mixer;
      const curVol = meta.isMaster ? mx.master_volume : mx.channels[meta.id].volume;
      const curMute = meta.isMaster ? mx.master_muted : mx.channels[meta.id].muted;
      await api("POST", "/api/mixer/volume", {
        channel: meta.id,
        volume: Math.min(1, Math.max(0, curVol)),
        muted: !curMute,
      });
    });

    strip.appendChild(faderStage);

    // App Drop Zones
    const appsZone = document.createElement("div");
    appsZone.className = "apps-zone";

    if (meta.isMaster) {
      appsZone.innerHTML = `<div class="apps-zone-head"><span>Apps listas para enrutar</span></div><div class="app-chips" id="chips-unassigned"></div>`;
      bindDropZone(strip, null);
    } else if (meta.isMic) {
      appsZone.innerHTML = `
        <div class="apps-zone-head"><span>Salida virtual de micrófono</span></div>
        <div id="mic-vmic-hint" style="font-size:11px;color:var(--muted);line-height:1.4;margin-top:4px;"></div>
        <div style="margin-top:auto;display:flex;gap:6px;">
          <button class="btn-secondary btn-xs btn-with-icon btn-center" id="quick-mic-calib" style="width:100%">${SVG_SLIDERS} Calibrar IA / Gate</button>
        </div>
      `;
      appsZone.querySelector("#quick-mic-calib").addEventListener("click", () => onSwitchTab("mic"));
    } else {
      appsZone.innerHTML = `
        <div class="apps-zone-head">
          <span>Aplicaciones</span>
          <button class="add-exe-btn" title="Agregar un .exe manualmente">+</button>
        </div>
        <div class="app-chips" id="chips-${meta.id}"></div>
      `;
      appsZone.querySelector(".add-exe-btn").addEventListener("click", async () => {
        const exe = prompt(`Nombre del ejecutable para asignar a ${meta.label} (ej. Spotifast.exe):`);
        if (exe && exe.trim()) {
          const clean = exe.trim().toLowerCase().endsWith(".exe") ? exe.trim() : `${exe.trim()}.exe`;
          await api("POST", "/api/apps/route", { exe: clean, channel: meta.id });
          showToast(`${clean} asignado a ${meta.label}`);
        }
      });
      bindDropZone(strip, meta.id);
    }

    strip.appendChild(appsZone);
    grid.appendChild(strip);
  }

  // ChatMix Bar (spanning Juego + Chat columns)
  const chatmix = document.createElement("div");
  chatmix.className = "chatmix-bar";
  chatmix.innerHTML = `
    <div class="chatmix-head">
      <span class="chatmix-label" style="color:var(--c-game)">${CHANNEL_ICONS.game} Juego</span>
      <span>ChatMix · <span class="mono-val val-pill" id="chatmix-val">50 / 50 (Centro)</span></span>
      <span class="chatmix-label" style="color:var(--c-chat)">Chat ${CHANNEL_ICONS.chat}</span>
    </div>
    <div class="chatmix-slider-row">
      <input type="range" id="chatmix-slider" min="-100" max="100" step="2" value="0" title="Doble clic para centrar" />
    </div>
  `;
  const cmSlider = chatmix.querySelector("#chatmix-slider");
  const cmVal = chatmix.querySelector("#chatmix-val");
  const pushChatMix = debounce(async (val) => {
    await api("POST", "/api/mixer/chatmix", { balance: val });
  }, 30);

  cmSlider.addEventListener("input", () => {
    const p = Number(cmSlider.value);
    cmVal.textContent = p === 0 ? "50 / 50 (Centro)" : p < 0 ? `Juego +${Math.abs(p)}%` : `Chat +${p}%`;
    pushChatMix(p / 100);
  });
  cmSlider.addEventListener("dblclick", async () => {
    cmSlider.value = "0";
    cmVal.textContent = "50 / 50 (Centro)";
    await api("POST", "/api/mixer/chatmix", { balance: 0 });
  });

  grid.appendChild(chatmix);
  state.mixerBuilt = true;
}

export function syncMixerDOM() {
  if (!state.snapshot || !state.mixerBuilt) return;
  const snap = state.snapshot;
  const mixer = snap.mixer;
  const busDevs = snap.device_bindings?.bus_devices || {};
  const hasAnyVirtualBus = ["game", "chat", "media", "aux"].some((c) => Boolean(busDevs[c]));

  for (const meta of CHANNEL_META) {
    const vuTrack = document.getElementById(`vu-track-${meta.id}`);
    if (vuTrack) {
      const hasLiveVu = meta.isMic
        ? true
        : meta.isMaster
        ? hasAnyVirtualBus
        : Boolean(busDevs[meta.id]);
      vuTrack.classList.toggle("hidden", !hasLiveVu);
      if (!hasLiveVu) {
        const vuFill = document.getElementById(`vu-${meta.id}`);
        if (vuFill) vuFill.style.height = "0%";
      }
    }

    if (state.draggingFaderId !== meta.id) {
      const volVal = meta.isMaster ? mixer.master_volume : mixer.channels[meta.id].volume;
      setFaderVisual(meta.id, Math.round(Math.min(1, Math.max(0, volVal)) * 100));
    }
    const isMuted = meta.isMaster ? mixer.master_muted : mixer.channels[meta.id].muted;
    const muteBtn = document.getElementById(`mute-btn-${meta.id}`);
    if (muteBtn) {
      muteBtn.classList.toggle("muted", Boolean(isMuted));
      const wantIcon = isMuted ? "muted" : "on";
      if (muteBtn.dataset.icon !== wantIcon) {
        muteBtn.innerHTML = isMuted ? SVG_VOL_MUTE : SVG_VOL_ON;
        muteBtn.dataset.icon = wantIcon;
      }
    }

    const devNameEl = document.getElementById(`dev-name-${meta.id}`);
    const devTagEl = document.getElementById(`dev-tag-${meta.id}`);
    if (devNameEl && devTagEl) {
      if (meta.isMaster) {
        const n = deviceNameById(snap.device_bindings?.master_output_device);
        devNameEl.textContent = n;
        devNameEl.title = n;
        devTagEl.textContent = "48k";
        devTagEl.className = "mode-tag dsp";
      } else if (meta.isMic) {
        const n = deviceNameById(snap.device_bindings?.mic_source_device);
        devNameEl.textContent = n;
        devNameEl.title = n;
        const engKey = snap.mic_dsp?.engine || (snap.mic_dsp?.ai_denoise_enabled ? "deepfilternet3" : "none");
        const displayKey =
          engKey === "raw"
            ? "raw"
            : snap.mic_dsp?.bypass_all
            ? "bypass"
            : snap.telemetry?.mic?.active_engine || engKey;
        const on = displayKey !== "none" && displayKey !== "bypass" && displayKey !== "raw";
        devTagEl.textContent = ENGINE_SHORT_LABEL[displayKey] || displayKey;
        devTagEl.className = `mode-tag ${on ? "dsp" : "vol"}`;
        const hint = document.getElementById("mic-vmic-hint");
        if (hint) {
          const vn = deviceNameById(snap.device_bindings?.mic_virtual_render_device)
            .replace("Altavoces", "Micrófono")
            .replace("CABLE Input", "CABLE Output");
          hint.innerHTML = `Elegí <strong style="color:#f59e0b">${esc(vn)}</strong> como entrada en Discord o en programas que usan el micrófono.`;
        }
      } else {
        const vdev = busDevs[meta.id];
        if (vdev) {
          const n = deviceNameById(vdev);
          devNameEl.textContent = n;
          devNameEl.title = n;
          devTagEl.textContent = "EQ DSP";
          devTagEl.className = "mode-tag dsp";
        } else {
          const n = deviceNameById(snap.device_bindings?.master_output_device);
          devNameEl.textContent = n;
          devNameEl.title = n;
          devTagEl.textContent = "Directo";
          devTagEl.className = "mode-tag vol";
        }
      }
    }

    if (!meta.isMaster) {
      const sel = document.getElementById(`preset-sel-${meta.id}`);
      if (sel && document.activeElement !== sel) {
        const list = (state.presetsByChannel[meta.id] || []).slice(0, 60);
        const curId = mixer.channels[meta.id]?.active_preset_id;
        if (curId && !list.some((p) => p.id === curId)) {
          const found = (state.presetsByChannel[meta.id] || []).find((p) => p.id === curId);
          if (found) list.unshift(found);
        }
        const sig = list.map((p) => `${p.id}:${p.name}:${p.is_favorite ? 1 : 0}:${p.is_custom ? 1 : 0}`).join("|");
        if (sel.dataset.sig !== sig) {
          sel.innerHTML = "";
          for (const p of list) {
            const opt = document.createElement("option");
            opt.value = p.id;
            const prefix = p.is_favorite ? "★ " : p.is_custom ? "● " : "";
            opt.textContent = prefix + p.name;
            sel.appendChild(opt);
          }
          sel.dataset.sig = sig;
        }
        if (curId && sel.value !== curId) {
          sel.value = curId;
        }
      }
    }
  }

  const cmSlider = document.getElementById("chatmix-slider");
  const cmVal = document.getElementById("chatmix-val");
  if (cmSlider && cmVal && !state.isDraggingRange) {
    const p = Math.round(Number(mixer.chatmix_balance || 0) * 100);
    cmSlider.value = String(p);
    cmVal.textContent = p === 0 ? "50 / 50 (Centro)" : p < 0 ? `Juego +${Math.abs(p)}%` : `Chat +${p}%`;
  }
}

export function syncAppChips(force = false) {
  if (!state.snapshot || !state.mixerBuilt || state.isDraggingChip) return;
  const sessions = state.snapshot.sessions || [];
  const activeSessions = sessions.filter((s) => Boolean(s.active));
  const rules = state.snapshot.app_rules || {};

  const sig = JSON.stringify({
    r: rules,
    s: activeSessions.map((x) => x.exe_key),
  });
  if (!force && sig === state.lastChipsSignature) return;
  state.lastChipsSignature = sig;

  const unassignedWrap = document.getElementById("chips-unassigned");
  if (unassignedWrap) {
    unassignedWrap.innerHTML = "";
    const unassigned = activeSessions.filter((s) => !rules[s.exe_key]);
    if (!unassigned.length) {
      unassignedWrap.innerHTML = `<div class="empty-drop-hint">Sin apps sonando</div>`;
    } else {
      for (const s of unassigned) {
        unassignedWrap.appendChild(
          makeAppChip(s.exe_key, formatAppName(s.exe_key, s.display_name), true, null, "#60a5fa")
        );
      }
    }
  }

  for (const meta of CHANNEL_META) {
    if (meta.isMaster || meta.isMic) continue;
    const wrap = document.getElementById(`chips-${meta.id}`);
    if (!wrap) continue;
    wrap.innerHTML = "";

    const activeInChannel = activeSessions.filter((s) => rules[s.exe_key] === meta.id);
    if (!activeInChannel.length) {
      const savedCount = Object.values(rules).filter((ch) => ch === meta.id).length;
      wrap.innerHTML = `<div class="empty-drop-hint">${savedCount > 0 ? "Sin apps sonando" : "Arrastrá una app acá"}</div>`;
    } else {
      for (const s of activeInChannel) {
        wrap.appendChild(
          makeAppChip(s.exe_key, formatAppName(s.exe_key, s.display_name), true, meta.id, meta.accent)
        );
      }
    }
  }
}

function makeAppChip(exeKey, label, isPlaying, assignedChannel, accentColor) {
  const chip = document.createElement("div");
  chip.className = `app-chip ${isPlaying ? "playing" : ""}`;
  chip.draggable = true;
  chip.style.setProperty("--chip-accent", accentColor || "#60a5fa");
  chip.title = `${label} (${exeKey}) — arrastrá para mover de canal`;

  chip.innerHTML = `
    <div class="chip-left">
      <span class="chip-pulse"></span>
      <span class="chip-name">${esc(label)}</span>
    </div>
    ${assignedChannel ? `<button class="chip-remove" title="Devolver a Maestro">×</button>` : ""}
  `;

  chip.addEventListener("dragstart", (ev) => {
    state.isDraggingChip = true;
    ev.dataTransfer.setData("text/plain", exeKey);
    ev.dataTransfer.effectAllowed = "move";
  });
  chip.addEventListener("dragend", () => {
    state.isDraggingChip = false;
  });

  const rem = chip.querySelector(".chip-remove");
  if (rem) {
    rem.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await api("POST", "/api/apps/route", { exe: exeKey, channel: null });
      showToast(`${label} devuelto a salida por defecto`);
    });
  }
  return chip;
}

function bindDropZone(stripEl, targetChannel) {
  stripEl.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    stripEl.classList.add("drag-over");
  });
  stripEl.addEventListener("dragleave", () => {
    stripEl.classList.remove("drag-over");
  });
  stripEl.addEventListener("drop", async (ev) => {
    ev.preventDefault();
    stripEl.classList.remove("drag-over");
    state.isDraggingChip = false;
    const exeKey = ev.dataTransfer.getData("text/plain");
    if (!exeKey) return;
    await api("POST", "/api/apps/route", { exe: exeKey, channel: targetChannel });
    showToast(targetChannel ? `${exeKey} → ${targetChannel.toUpperCase()}` : `${exeKey} desasignado`);
  });
}
