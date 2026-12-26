/* Tab 4: Audio Devices, Virtual Buses & Auto-Fallback Priority Lists */

import { VIRTUAL_KEYWORDS } from "./constants.js";
import { api, esc, showToast, state } from "./state.js";
import { openSetupWizard } from "./wizard.js";

const BUS_SELECT_MAP = [
  { id: "dev-bus-game", key: "game", label: "Juego" },
  { id: "dev-bus-chat", key: "chat", label: "Chat" },
  { id: "dev-bus-media", key: "media", label: "Medios" },
  { id: "dev-bus-aux", key: "aux", label: "Aux" },
];

const SAFE_VIRTUAL_BUS_KEYWORDS = [
  "vb-audio",
  "hi-fi cable",
  "cable input",
  "cable-a",
  "cable-b",
  "cable-c",
  "cable-d",
  "steam streaming",
  "voicemeeter",
  "virtual cable",
  "virtual audio",
];

function isSonarDevice(name) {
  return String(name || "").toLowerCase().includes("steelseries sonar");
}

function isCable16ch(name) {
  return String(name || "").toLowerCase().includes("cable in 16ch");
}

function isSafeVirtualBusDevice(dev) {
  const nl = String(dev?.name || "").toLowerCase();
  if (isSonarDevice(nl) || isCable16ch(nl)) return false;
  return SAFE_VIRTUAL_BUS_KEYWORDS.some((kw) => nl.includes(kw));
}

function renderMicOutSelect(renders, masterId, selectedMicOutId, force = true) {
  const sel = document.getElementById("dev-mic-out");
  if (!sel) return;
  if (!force && document.activeElement === sel) return;
  const micOutPool = renders.filter(
    (d) =>
      (isSafeVirtualBusDevice(d) && d.id !== masterId) ||
      (selectedMicOutId && d.id === selectedMicOutId)
  );
  sel.innerHTML = "";
  const emptyOpt = document.createElement("option");
  emptyOpt.value = "";
  emptyOpt.textContent = "(Solo Sidetone / Sin cable virtual)";
  if (!selectedMicOutId) emptyOpt.selected = true;
  sel.appendChild(emptyOpt);
  for (const d of micOutPool) {
    const opt = document.createElement("option");
    opt.value = d.id;
    opt.textContent = `${d.name} (${d.native_sample_rate || 48000} Hz)`;
    if (d.id === selectedMicOutId) opt.selected = true;
    sel.appendChild(opt);
  }
}

function renderBusSelects(renders, masterId, micOutId, busSelections, force = true) {
  for (const bus of BUS_SELECT_MAP) {
    const sel = document.getElementById(bus.id);
    if (!sel) continue;
    if (!force && document.activeElement === sel) continue;

    const selectedId = busSelections[bus.key] || "";
    const eligible = renders.filter(
      (d) =>
        (isSafeVirtualBusDevice(d) && d.id !== masterId && d.id !== micOutId) ||
        (selectedId && d.id === selectedId)
    );

    sel.innerHTML = "";
    const directOpt = document.createElement("option");
    directOpt.value = "";
    directOpt.textContent = "(Directo — solo volumen)";
    if (!selectedId) directOpt.selected = true;
    sel.appendChild(directOpt);

    for (const d of eligible) {
      const opt = document.createElement("option");
      opt.value = d.id;
      const usedBy = BUS_SELECT_MAP.find(
        (other) => other.key !== bus.key && busSelections[other.key] && busSelections[other.key] === d.id
      );
      const baseLabel = `${d.name} (${d.native_sample_rate || 48000} Hz)`;
      if (usedBy) {
        opt.disabled = true;
        opt.textContent = `${baseLabel} — en uso por ${usedBy.label}`;
      } else {
        opt.textContent = baseLabel;
      }
      if (d.id === selectedId) opt.selected = true;
      sel.appendChild(opt);
    }
  }
}

export function renderDevicesTab(force = true) {
  if (!state.snapshot) return;
  const devs = state.snapshot.devices || [];
  const b = state.snapshot.device_bindings || {};
  const sig = JSON.stringify({
    d: devs.map((d) => [d.id, d.direction, d.name, d.native_sample_rate]),
    b,
    af: state.snapshot.settings?.auto_fallback !== false,
  });
  if (!force && sig === state.lastDevicesSignature) return;
  state.lastDevicesSignature = sig;

  const renders = devs.filter((d) => d.direction === "render");
  const captures = devs.filter((d) => d.direction === "capture");

  function fillSelect(elId, pool, selectedId, allowEmptyLabel = null) {
    const sel = document.getElementById(elId);
    if (!sel) return;
    if (!force && document.activeElement === sel) return;
    sel.innerHTML = "";
    if (allowEmptyLabel) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = allowEmptyLabel;
      if (!selectedId) opt.selected = true;
      sel.appendChild(opt);
    }
    for (const d of pool) {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = `${d.name} (${d.native_sample_rate || 48000} Hz)`;
      if (d.id === selectedId) opt.selected = true;
      sel.appendChild(opt);
    }
  }

  const masterPool = renders.filter((d) => !isSonarDevice(d.name) || d.id === b.master_output_device);
  const micInPool = captures.filter((d) => !isSonarDevice(d.name) || d.id === b.mic_source_device);

  fillSelect("dev-master", masterPool, b.master_output_device);
  fillSelect("dev-mic-in", micInPool, b.mic_source_device);
  renderMicOutSelect(renders, b.master_output_device || "", b.mic_virtual_render_device || "", force);

  const busDevs = b.bus_devices || {};
  renderBusSelects(renders, b.master_output_device || "", b.mic_virtual_render_device || "", busDevs, force);

  renderFallbackPriorityUI(
    renders,
    b.fallback_output_devices || [],
    captures,
    b.fallback_mic_devices || [],
    b.master_output_device,
    b.mic_source_device,
    force
  );
}

function renderPriorityColumn({ listId, selectId, addRowId, pool, ids, activeId, fieldKey, emptyHint, force }) {
  const listEl = document.getElementById(listId);
  if (!listEl) return;
  listEl.innerHTML = "";

  const rememberedNames = state.snapshot?.device_names || {};
  const list = Array.isArray(ids) ? [...ids] : [];
  if (!list.length) {
    listEl.innerHTML = `<div class="empty-drop-hint" style="margin:8px 0">${emptyHint}</div>`;
  } else {
    list.forEach((devId, idx) => {
      const liveDev = pool.find((d) => d.id === devId);
      const isActive = devId === activeId && Boolean(liveDev);
      const name = liveDev
        ? liveDev.name
        : rememberedNames[devId] || `Dispositivo guardado (${devId.slice(-8)})`;
      const badgeLabel = isActive ? "Activo" : liveDev ? "Conectado" : "Desconectado";
      const badgeClass = liveDev ? "dsp" : "vol";
      const row = document.createElement("div");
      row.className = `fallback-item ${isActive ? "is-active" : ""}`;
      row.innerHTML = `
        <div class="fallback-left">
          <span class="fallback-rank">#${idx + 1}</span>
          <span class="fallback-name" title="${esc(name)}">${esc(name)}</span>
          <span class="mode-tag ${badgeClass}">${badgeLabel}</span>
        </div>
        <div class="fallback-actions">
          <button class="btn-ghost btn-xs fb-up" title="Subir prioridad" ${idx === 0 ? "disabled" : ""}>↑</button>
          <button class="btn-ghost btn-xs fb-down" title="Bajar prioridad" ${idx === list.length - 1 ? "disabled" : ""}>↓</button>
          <button class="btn-ghost btn-xs fb-del" title="Quitar">✕</button>
        </div>
      `;
      row.querySelector(".fb-up").addEventListener("click", () => moveFallbackItem(fieldKey, idx, -1));
      row.querySelector(".fb-down").addEventListener("click", () => moveFallbackItem(fieldKey, idx, 1));
      row.querySelector(".fb-del").addEventListener("click", () => removeFallbackItem(fieldKey, idx));
      listEl.appendChild(row);
    });
  }

  const addRow = document.getElementById(addRowId);
  const addSel = document.getElementById(selectId);
  if (addSel && (force || document.activeElement !== addSel)) {
    addSel.innerHTML = "";
    const physicals = pool.filter(
      (d) =>
        !list.includes(d.id) &&
        !VIRTUAL_KEYWORDS.some((kw) => d.name.toLowerCase().includes(kw))
    );
    if (addRow) {
      addRow.classList.toggle("hidden", physicals.length === 0);
    }
    for (const d of physicals) {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = d.name;
      addSel.appendChild(opt);
    }
  }
}

function renderFallbackPriorityUI(renders, fallbackOutIds, captures, fallbackMicIds, activeMasterId, activeMicId, force = true) {
  const toggle = document.getElementById("dev-auto-fallback-toggle");
  if (toggle) {
    toggle.checked = state.snapshot?.settings?.auto_fallback !== false;
  }
  renderPriorityColumn({
    listId: "fallback-priority-list",
    selectId: "fallback-add-select",
    addRowId: "fallback-out-add-row",
    pool: renders,
    ids: fallbackOutIds,
    activeId: activeMasterId,
    fieldKey: "fallback_output_devices",
    emptyHint: "Poné tus auris USB como #1 y Wireless como #2.",
    force,
  });
  renderPriorityColumn({
    listId: "fallback-mic-list",
    selectId: "fallback-mic-add-select",
    addRowId: "fallback-mic-add-row",
    pool: captures,
    ids: fallbackMicIds,
    activeId: activeMicId,
    fieldKey: "fallback_mic_devices",
    emptyHint: "Poné tu mic USB como #1 y Wireless como #2.",
    force,
  });
}

async function saveFallbackList(fieldKey, newList) {
  state.snapshot = await api("POST", "/api/devices", { [fieldKey]: newList });
  renderDevicesTab(true);
  showToast("Prioridad de Auto-Fallback actualizada");
}

function moveFallbackItem(fieldKey, idx, delta) {
  const cur = [...(state.snapshot?.device_bindings?.[fieldKey] || [])];
  const next = idx + delta;
  if (next < 0 || next >= cur.length) return;
  [cur[idx], cur[next]] = [cur[next], cur[idx]];
  saveFallbackList(fieldKey, cur);
}

function removeFallbackItem(fieldKey, idx) {
  const cur = [...(state.snapshot?.device_bindings?.[fieldKey] || [])];
  cur.splice(idx, 1);
  saveFallbackList(fieldKey, cur);
}

export function bindDevicesEvents(onSyncAll) {
  const assignWizBtn = document.getElementById("btn-bus-assign-wizard");
  if (assignWizBtn) {
    assignWizBtn.addEventListener("click", () => openSetupWizard({ forceFullMode: true }));
  }

  const refreshLiveBusSelects = () => {
    if (!state.snapshot) return;
    const renders = (state.snapshot.devices || []).filter((d) => d.direction === "render");
    const masterId = document.getElementById("dev-master")?.value || "";
    let micOutId = document.getElementById("dev-mic-out")?.value || "";
    if (micOutId && micOutId === masterId) micOutId = "";
    renderMicOutSelect(renders, masterId, micOutId, true);
    const selections = {
      game: document.getElementById("dev-bus-game")?.value || "",
      chat: document.getElementById("dev-bus-chat")?.value || "",
      media: document.getElementById("dev-bus-media")?.value || "",
      aux: document.getElementById("dev-bus-aux")?.value || "",
    };
    for (const bus of BUS_SELECT_MAP) {
      if (selections[bus.key] && (selections[bus.key] === masterId || selections[bus.key] === micOutId)) {
        selections[bus.key] = "";
      }
    }
    renderBusSelects(renders, masterId, micOutId, selections, true);
  };

  for (const id of ["dev-master", "dev-mic-out", "dev-bus-game", "dev-bus-chat", "dev-bus-media", "dev-bus-aux"]) {
    const el = document.getElementById(id);
    if (el) el.addEventListener("change", refreshLiveBusSelects);
  }

  document.getElementById("btn-save-devices").addEventListener("click", async () => {
    const payload = {
      master_output_device: document.getElementById("dev-master").value,
      mic_source_device: document.getElementById("dev-mic-in").value,
      mic_virtual_render_device: document.getElementById("dev-mic-out").value,
      bus_devices: {
        game: document.getElementById("dev-bus-game").value,
        chat: document.getElementById("dev-bus-chat").value,
        media: document.getElementById("dev-bus-media").value,
        aux: document.getElementById("dev-bus-aux").value,
      },
    };
    state.snapshot = await api("POST", "/api/devices", payload);
    onSyncAll(true);
    showToast("Dispositivos guardados y motor DSP reiniciado");
  });

  const simpleSaveBtn = document.getElementById("btn-save-devices-simple");
  if (simpleSaveBtn) {
    simpleSaveBtn.addEventListener("click", async () => {
      const payload = {
        master_output_device: document.getElementById("dev-master").value,
        mic_source_device: document.getElementById("dev-mic-in").value,
        mic_virtual_render_device: document.getElementById("dev-mic-out").value,
      };
      state.snapshot = await api("POST", "/api/devices", payload);
      onSyncAll(true);
      showToast("Dispositivos guardados y motor DSP reiniciado");
    });
  }

  document.getElementById("dev-auto-fallback-toggle").addEventListener("change", async (ev) => {
    const val = ev.target.checked;
    state.snapshot = await api("POST", "/api/settings", { auto_fallback: val });
    showToast(val ? "Auto-Fallback activado" : "Auto-Fallback desactivado");
  });

  document.getElementById("btn-fallback-add").addEventListener("click", () => {
    const sel = document.getElementById("fallback-add-select");
    if (!sel || !sel.value) return;
    const cur = [...(state.snapshot?.device_bindings?.fallback_output_devices || [])];
    if (!cur.includes(sel.value)) {
      cur.push(sel.value);
      saveFallbackList("fallback_output_devices", cur);
    }
  });

  document.getElementById("btn-fallback-mic-add").addEventListener("click", () => {
    const sel = document.getElementById("fallback-mic-add-select");
    if (!sel || !sel.value) return;
    const cur = [...(state.snapshot?.device_bindings?.fallback_mic_devices || [])];
    if (!cur.includes(sel.value)) {
      cur.push(sel.value);
      saveFallbackList("fallback_mic_devices", cur);
    }
  });
}
