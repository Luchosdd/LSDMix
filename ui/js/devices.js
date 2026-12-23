/* Tab 4: Audio Devices, Virtual Buses & Auto-Fallback Priority Lists */

import { VIRTUAL_KEYWORDS } from "./constants.js";
import { api, esc, showToast, state } from "./state.js";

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

  fillSelect("dev-master", renders, b.master_output_device);
  fillSelect("dev-mic-in", captures, b.mic_source_device);
  fillSelect("dev-mic-out", renders, b.mic_virtual_render_device, "(Solo Sidetone / Sin cable virtual)");

  const busDevs = b.bus_devices || {};
  fillSelect("dev-bus-game", renders, busDevs.game, "(Sin bus virtual — solo volumen)");
  fillSelect("dev-bus-chat", renders, busDevs.chat, "(Sin bus virtual — solo volumen)");
  fillSelect("dev-bus-media", renders, busDevs.media, "(Directo Flat — sin cable extra)");
  fillSelect("dev-bus-aux", renders, busDevs.aux, "(Sin bus virtual — solo volumen)");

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
