/* Tab 5: Settings (General + Global Hotkeys Sub-Tabs) */

import { HOTKEY_GROUPS, THEME_CATALOG } from "./constants.js";
import { api, copyTextToClipboard, esc, preloadAllChannelPresets, showToast, state } from "./state.js";
import { openSetupWizard } from "./wizard.js";

let checkingUpdates = false;

const WN_TAG_LABELS = {
  feature: "Nuevo",
  fix: "Corrección",
  improvement: "Mejora",
};

const MODE_LABELS = {
  installed: "Instalado",
  portable: "Portable",
  dev: "Desarrollo",
};

function canOneClickInstall(upd) {
  return Boolean(
    state.snapshot?.runtime_mode === "installed" &&
      upd?.ok &&
      upd?.update_available &&
      upd?.installer_asset?.url &&
      upd?.checksums_asset?.url
  );
}

export function renderUpdateStatus() {
  if (!state.snapshot) return;
  const verBadge = document.getElementById("settings-version-badge");
  if (verBadge && state.snapshot.app_version) {
    verBadge.textContent = `v${state.snapshot.app_version}`;
  }
  const modeBadge = document.getElementById("settings-mode-badge");
  if (modeBadge) {
    const mode = state.snapshot.runtime_mode || "portable";
    modeBadge.textContent = MODE_LABELS[mode] || mode;
    modeBadge.className = `mode-tag ${mode === "installed" ? "dsp" : "vol"}`;
  }
  const autoChk = document.getElementById("set-auto-updates");
  if (autoChk) {
    autoChk.checked = Boolean(state.snapshot.settings?.auto_check_updates);
  }
  const box = document.getElementById("update-status-box");
  if (!box) return;

  if (checkingUpdates) {
    box.className = "update-status-box";
    box.textContent = "Consultando el último release en GitHub...";
    return;
  }

  const upd = state.snapshot.update_status;
  if (!upd) {
    box.className = "update-status-box hidden";
    box.innerHTML = "";
    return;
  }

  if (!upd.ok) {
    box.className = "update-status-box error";
    box.innerHTML = `<span>${esc(upd.error || "No se pudo verificar actualizaciones.")}</span>`;
    return;
  }

  if (upd.update_available) {
    const notesHtml = upd.release_notes
      ? `<pre class="update-notes-preview">${esc(upd.release_notes)}</pre>`
      : "";
    const oneClick = canOneClickInstall(upd);
    box.className = "update-status-box available";
    box.innerHTML = `
      <div class="update-status-head">
        <strong>Nueva versión disponible: v${esc(upd.latest_version)}</strong>
        <div class="settings-row-actions">
          ${oneClick ? `<button class="btn-primary btn-sm" id="btn-settings-install-update">Actualizar ahora (1 clic)</button>` : ""}
          <button class="${oneClick ? "btn-secondary" : "btn-primary"} btn-sm" id="btn-open-release-url">${oneClick ? "Ver en GitHub ↗" : "Descargar en GitHub ↗"}</button>
        </div>
      </div>
      ${notesHtml}
    `;
    const installBtn = box.querySelector("#btn-settings-install-update");
    if (installBtn) {
      installBtn.addEventListener("click", () => {
        openUpdateModal();
      });
    }
    const dlBtn = box.querySelector("#btn-open-release-url");
    if (dlBtn) {
      const targetUrl =
        state.snapshot?.runtime_mode === "portable" && upd.portable_asset?.url
          ? upd.portable_asset.url
          : upd.release_url;
      dlBtn.addEventListener("click", async () => {
        if (!targetUrl) return;
        try {
          await api("POST", "/api/open-url", { url: targetUrl });
        } catch (_) {
          window.open(targetUrl, "_blank");
        }
      });
    }
    return;
  }

  box.className = "update-status-box ok";
  box.innerHTML = `<span>Tenés la última versión instalada (<strong>v${esc(upd.current_version || state.snapshot.app_version)}</strong>).</span>`;
}

export function handleUpdateProgress(prog) {
  if (!prog) return;
  if (state.snapshot) state.snapshot.update_install_state = prog;

  const progWrap = document.getElementById("upd-modal-progress-wrap");
  const progTxt = document.getElementById("upd-modal-progress-text");
  const progPct = document.getElementById("upd-modal-progress-pct");
  const progFill = document.getElementById("upd-modal-progress-fill");
  const errEl = document.getElementById("upd-modal-error");
  const installBtn = document.getElementById("btn-upd-modal-install");
  const cancelBtn = document.getElementById("upd-modal-cancel");

  const stage = prog.stage || "idle";
  const active = ["downloading_checksum", "downloading", "verifying", "verified", "launching"].includes(stage);
  if (progWrap) progWrap.classList.toggle("hidden", !active);
  if (active) {
    const pct = Math.max(0, Math.min(100, Math.round(Number(prog.percent || 0))));
    if (progTxt) progTxt.textContent = prog.message || "Procesando...";
    if (progPct) progPct.textContent = `${pct}%`;
    if (progFill) progFill.style.width = `${pct}%`;
    if (errEl) errEl.classList.add("hidden");
    if (installBtn) {
      installBtn.disabled = true;
      installBtn.textContent = stage === "launching" ? "Reiniciando..." : "Descargando...";
    }
    if (cancelBtn) cancelBtn.disabled = stage === "launching";
  } else if (stage === "error") {
    if (errEl) {
      errEl.classList.remove("hidden");
      errEl.textContent = prog.error || "Error al aplicar la actualización.";
    }
    if (installBtn) {
      installBtn.disabled = false;
      installBtn.textContent = "Reintentar actualización";
    }
    if (cancelBtn) cancelBtn.disabled = false;
  }
}

export function openUpdateModal() {
  const overlay = document.getElementById("update-modal-overlay");
  const upd = state.snapshot?.update_status;
  if (!overlay || !upd || !upd.update_available) return;

  const mode = state.snapshot?.runtime_mode || "portable";
  const oneClick = canOneClickInstall(upd);

  document.getElementById("upd-modal-title").textContent = `LSDMix v${upd.latest_version} disponible`;
  document.getElementById("upd-modal-sub").textContent = oneClick
    ? `Versión actual: v${state.snapshot.app_version} · Descarga segura verificada por SHA-256.`
    : `Versión actual: v${state.snapshot.app_version} · Descarga oficial desde GitHub Releases.`;

  const modeBadge = document.getElementById("upd-modal-mode-badge");
  modeBadge.textContent = MODE_LABELS[mode] || mode;
  modeBadge.className = `mode-tag ${mode === "installed" ? "dsp" : "vol"}`;

  const notesEl = document.getElementById("upd-modal-notes");
  notesEl.textContent = upd.release_notes || "Sin notas de versión detalladas en este release.";

  document.getElementById("upd-modal-portable-hint").classList.toggle("hidden", mode === "installed");
  const installBtn = document.getElementById("btn-upd-modal-install");
  installBtn.classList.toggle("hidden", !oneClick);
  installBtn.disabled = false;
  installBtn.textContent = "Actualizar ahora (1 clic)";

  const ghBtn = document.getElementById("btn-upd-modal-github");
  ghBtn.textContent =
    mode !== "installed" && upd.portable_asset?.url ? "Descargar ZIP portable ↗" : "Abrir en GitHub ↗";

  document.getElementById("upd-modal-error").classList.add("hidden");
  document.getElementById("upd-modal-progress-wrap").classList.add("hidden");
  document.getElementById("upd-modal-cancel").disabled = false;

  if (state.snapshot?.update_install_state && state.snapshot.update_install_state.stage !== "idle") {
    handleUpdateProgress(state.snapshot.update_install_state);
  }
  overlay.classList.remove("hidden");
}

export function closeUpdateModal() {
  const stage = state.snapshot?.update_install_state?.stage;
  if (stage === "launching") return;
  document.getElementById("update-modal-overlay")?.classList.add("hidden");
}

export async function runManualUpdateCheck(triggerBtn = null, onDone = null) {
  if (checkingUpdates) return;
  checkingUpdates = true;
  const settingsBtn = document.getElementById("btn-check-updates");
  const btns = [...new Set([triggerBtn, settingsBtn].filter(Boolean))];
  for (const b of btns) {
    b.disabled = true;
    b.classList.add("is-loading");
  }
  renderUpdateStatus();
  try {
    const res = await api("POST", "/api/updates/check");
    if (state.snapshot) state.snapshot.update_status = res;
    if (res.ok && res.update_available) {
      showToast(`¡Nueva versión disponible: v${res.latest_version}!`);
    } else if (res.ok) {
      showToast("Ya tenés la última versión de LSDMix");
    } else {
      showToast(res.error || "No se pudo consultar actualizaciones");
    }
  } catch (err) {
    showToast(err.message || "Error al buscar actualizaciones");
  } finally {
    checkingUpdates = false;
    for (const b of btns) {
      b.disabled = false;
      b.classList.remove("is-loading");
    }
    renderUpdateStatus();
    if (typeof onDone === "function") onDone();
  }
}

export async function copyDiagnostics() {
  try {
    const res = await api("GET", "/api/diagnostics");
    const ok = await copyTextToClipboard(res.report || "");
    if (ok) {
      showToast("Diagnóstico copiado al portapapeles (sin datos personales)");
    } else {
      showToast("No se pudo acceder al portapapeles");
    }
  } catch (err) {
    showToast(err.message || "Error al generar diagnóstico");
  }
}

export function openWhatsNewModal() {
  const overlay = document.getElementById("whats-new-overlay");
  const titleEl = document.getElementById("wn-title");
  const bodyEl = document.getElementById("wn-body");
  if (!overlay || !bodyEl || !state.snapshot) return;

  const curVer = state.snapshot.app_version || "";
  if (titleEl) {
    titleEl.textContent = curVer ? `Novedades de LSDMix v${curVer}` : "Novedades de LSDMix";
  }

  const changelog = Array.isArray(state.snapshot.changelog) ? state.snapshot.changelog : [];
  if (!changelog.length) {
    bodyEl.innerHTML = `<p class="card-desc">No hay notas de versión disponibles.</p>`;
  } else {
    bodyEl.innerHTML = changelog
      .map((entry) => {
        const isCurrent = entry.version === curVer;
        const itemsHtml = (entry.items || [])
          .map((it) => {
            const t = ["feature", "fix", "improvement"].includes(it.type) ? it.type : "feature";
            return `
              <li class="wn-item">
                <span class="wn-tag ${t}">${WN_TAG_LABELS[t]}</span>
                <span>${esc(it.text)}</span>
              </li>
            `;
          })
          .join("");
        return `
          <div class="wn-version-block ${isCurrent ? "current" : ""}">
            <div class="wn-version-head">
              <strong>v${esc(entry.version)} · ${esc(entry.title || "")}</strong>
              ${isCurrent ? `<span class="mode-tag dsp">Actual</span>` : `<span class="badge mono-val">${esc(entry.date || "")}</span>`}
            </div>
            <ul class="wn-items">${itemsHtml}</ul>
          </div>
        `;
      })
      .join("");
  }
  overlay.classList.remove("hidden");
}

export async function closeWhatsNewModal() {
  const overlay = document.getElementById("whats-new-overlay");
  if (overlay) overlay.classList.add("hidden");
  const curVer = state.snapshot?.app_version || "";
  if (curVer && state.snapshot?.settings?.last_seen_version !== curVer) {
    try {
      state.snapshot = await api("POST", "/api/settings", { last_seen_version: curVer });
    } catch (_) {}
  }
}

export function applyTheme(themeId) {
  const id = themeId || "obsidian";
  if (id === "obsidian") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", id);
  }
}

export function applyUiMode(isSimple) {
  if (isSimple) {
    document.documentElement.setAttribute("data-ui-mode", "simple");
  } else {
    document.documentElement.removeAttribute("data-ui-mode");
  }
}

function renderThemeSelector(activeTheme) {
  const grid = document.getElementById("theme-selector-grid");
  if (!grid) return;
  grid.innerHTML = "";

  for (const t of THEME_CATALOG) {
    const btn = document.createElement("button");
    btn.className = `theme-card ${activeTheme === t.id ? "selected" : ""}`;
    btn.innerHTML = `
      <div class="theme-swatches">
        ${t.swatches.map((c) => `<span class="theme-swatch" style="background:${c}"></span>`).join("")}
      </div>
      <div>
        <div class="theme-card-name">${esc(t.name)}</div>
        <div class="theme-card-sub">${esc(t.sub)}</div>
      </div>
    `;
    btn.addEventListener("click", async () => {
      applyTheme(t.id);
      state.snapshot = await api("POST", "/api/settings", { theme: t.id });
      renderThemeSelector(t.id);
      showToast(`Tema aplicado: ${t.name}`);
    });
    grid.appendChild(btn);
  }
}

let recordingHotkeyAction = null;

export function cancelHotkeyRecording() {
  recordingHotkeyAction = null;
}

function keyEventToCombo(ev) {
  if (["Control", "Shift", "Alt", "Meta"].includes(ev.key)) return null;

  const parts = [];
  if (ev.ctrlKey) parts.push("Ctrl");
  if (ev.altKey) parts.push("Alt");
  if (ev.shiftKey) parts.push("Shift");

  let keyName = null;
  const code = ev.code || "";
  if (code.startsWith("Key") && code.length === 4) {
    keyName = code.slice(3).toUpperCase();
  } else if (code.startsWith("Digit") && code.length === 6) {
    keyName = code.slice(5);
  } else if (/^F([1-9]|1[0-9]|2[0-4])$/.test(code)) {
    keyName = code;
  } else if (code.startsWith("Numpad")) {
    const sub = code.slice(6);
    if (/^[0-9]$/.test(sub)) keyName = `Numpad${sub}`;
    else if (sub === "Add") keyName = "NumpadAdd";
    else if (sub === "Subtract") keyName = "NumpadSub";
    else if (sub === "Multiply") keyName = "NumpadMul";
    else if (sub === "Divide") keyName = "NumpadDiv";
  } else {
    const special = {
      ArrowUp: "Up",
      ArrowDown: "Down",
      ArrowLeft: "Left",
      ArrowRight: "Right",
      Space: "Space",
      Enter: "Enter",
      Tab: "Tab",
      Backspace: "Backspace",
      Insert: "Insert",
      Delete: "Delete",
      Home: "Home",
      End: "End",
      PageUp: "PageUp",
      PageDown: "PageDown",
      Equal: "Plus",
      Minus: "Minus",
      Comma: ",",
      Period: ".",
    };
    keyName = special[code] || null;
  }

  if (!keyName) return null;
  const standaloneOk = /^F([1-9]|1[0-9]|2[0-4])$/.test(keyName) || keyName.startsWith("Numpad");
  if (!parts.length && !standaloneOk) return null;

  parts.push(keyName);
  return parts.join("+");
}

export function renderHotkeysSubtab() {
  if (!state.snapshot) return;
  const hk = state.snapshot.hotkeys || { enabled: false, volume_step: 5, mic_mute_beep: true, bindings: {} };
  const conflicts = state.snapshot.hotkey_conflicts || {};

  document.getElementById("hk-enabled-toggle").checked = Boolean(hk.enabled);
  document.getElementById("hk-beep-toggle").checked = hk.mic_mute_beep !== false;
  const stepSel = document.getElementById("hk-step-select");
  if (stepSel && document.activeElement !== stepSel) {
    stepSel.value = String(hk.volume_step || 5);
  }

  const grid = document.getElementById("hk-groups-grid");
  if (!grid) return;
  grid.classList.toggle("disabled-state", !hk.enabled);
  grid.innerHTML = "";

  const bindings = hk.bindings || {};

  for (const grp of HOTKEY_GROUPS) {
    const card = document.createElement("div");
    card.className = "hk-group-card";
    card.innerHTML = `<div class="hk-group-title"><span class="dot ${grp.dotClass}"></span>${esc(grp.title)}</div>`;

    for (const item of grp.items) {
      const curCombo = bindings[item.id] || "";
      const conflictMsg = conflicts[item.id] || "";
      const isRec = recordingHotkeyAction === item.id;

      const row = document.createElement("div");
      row.className = "hk-row";
      const btnClass = isRec
        ? "hk-bind-btn recording"
        : conflictMsg
        ? "hk-bind-btn conflict"
        : curCombo
        ? "hk-bind-btn has-key"
        : "hk-bind-btn";
      const btnText = isRec ? "Presioná teclas..." : curCombo || "Sin asignar";

      row.innerHTML = `
        <span class="hk-label">${esc(item.label)}</span>
        <div class="hk-bind-wrap">
          <button class="${btnClass}" data-action="${item.id}" title="Hacé clic y presioná tu combinación (Esc para cancelar)">${esc(btnText)}</button>
          <button class="hk-clear-btn ${curCombo ? "" : "hidden"}" data-clear="${item.id}" title="Quitar atajo">✕</button>
        </div>
      `;

      row.querySelector(".hk-bind-btn").addEventListener("click", () => {
        recordingHotkeyAction = recordingHotkeyAction === item.id ? null : item.id;
        renderHotkeysSubtab();
      });

      row.querySelector(".hk-clear-btn").addEventListener("click", async () => {
        const next = { ...(state.snapshot?.hotkeys?.bindings || {}) };
        delete next[item.id];
        recordingHotkeyAction = null;
        state.snapshot = await api("POST", "/api/hotkeys", { bindings: next });
        renderHotkeysSubtab();
        showToast(`Atajo quitado (${item.label})`);
      });

      card.appendChild(row);
      if (conflictMsg) {
        const err = document.createElement("div");
        err.className = "hk-conflict-msg";
        err.textContent = conflictMsg;
        card.appendChild(err);
      }
    }
    grid.appendChild(card);
  }
}

export function renderSettingsTab() {
  if (!state.snapshot) return;
  const st = state.snapshot.settings || {};
  const theme = st.theme || "obsidian";
  applyTheme(theme);
  applyUiMode(Boolean(st.simple_mode));
  renderThemeSelector(theme);
  document.getElementById("set-start-windows").checked = Boolean(st.start_with_windows);
  document.getElementById("set-start-minimized").checked = Boolean(st.start_minimized);
  document.getElementById("set-auto-route").checked = st.auto_route_apps !== false;
  document.getElementById("set-restore-routes").checked = st.restore_routes_on_exit !== false;
  const simpleChk = document.getElementById("set-simple-mode");
  if (simpleChk) simpleChk.checked = Boolean(st.simple_mode);
  renderUpdateStatus();
  renderHotkeysSubtab();
}

export function bindSettingsEvents(onSwitchTab, onHeaderRefresh = null, onStateRestored = null) {
  document.getElementById("btn-open-settings").addEventListener("click", () => {
    recordingHotkeyAction = null;
    onSwitchTab(state.activeTab === "settings" ? "mixer" : "settings");
  });

  document.querySelectorAll(".subnav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      recordingHotkeyAction = null;
      const target = btn.dataset.subtab;
      document.querySelectorAll(".subnav-btn").forEach((b) => b.classList.toggle("active", b === btn));
      document.getElementById("subpanel-general").classList.toggle("active", target === "general");
      document.getElementById("subpanel-hotkeys").classList.toggle("active", target === "hotkeys");
      if (target === "hotkeys") renderHotkeysSubtab();
    });
  });

  document.getElementById("hk-enabled-toggle").addEventListener("change", async (ev) => {
    const on = ev.target.checked;
    state.snapshot = await api("POST", "/api/hotkeys", { enabled: on });
    renderHotkeysSubtab();
    showToast(on ? "Atajos globales activados" : "Atajos globales desactivados");
  });

  document.getElementById("hk-step-select").addEventListener("change", async (ev) => {
    state.snapshot = await api("POST", "/api/hotkeys", { volume_step: Number(ev.target.value) });
    renderHotkeysSubtab();
    showToast(`Paso de volumen → ${ev.target.value}%`);
  });

  document.getElementById("hk-beep-toggle").addEventListener("change", async (ev) => {
    state.snapshot = await api("POST", "/api/hotkeys", { mic_mute_beep: ev.target.checked });
    renderHotkeysSubtab();
  });

  window.addEventListener("keydown", async (ev) => {
    if (ev.key === "Escape") {
      const um = document.getElementById("update-modal-overlay");
      if (um && !um.classList.contains("hidden")) {
        ev.preventDefault();
        closeUpdateModal();
        return;
      }
      const wn = document.getElementById("whats-new-overlay");
      if (wn && !wn.classList.contains("hidden")) {
        ev.preventDefault();
        closeWhatsNewModal();
        return;
      }
    }
    if (!recordingHotkeyAction) return;
    ev.preventDefault();
    ev.stopPropagation();
    if (ev.key === "Escape") {
      recordingHotkeyAction = null;
      renderHotkeysSubtab();
      return;
    }
    const combo = keyEventToCombo(ev);
    if (!combo) return;

    const actionId = recordingHotkeyAction;
    recordingHotkeyAction = null;
    const next = { ...(state.snapshot?.hotkeys?.bindings || {}) };
    next[actionId] = combo;
    state.snapshot = await api("POST", "/api/hotkeys", { bindings: next });
    renderHotkeysSubtab();
    showToast(`Atajo guardado: ${combo}`);
  });

  const bindSettingToggle = (elId, key, labelOn, labelOff) => {
    document.getElementById(elId).addEventListener("change", async (ev) => {
      const val = ev.target.checked;
      state.snapshot = await api("POST", "/api/settings", { [key]: val });
      renderSettingsTab();
      showToast(val ? labelOn : labelOff);
    });
  };
  bindSettingToggle("set-start-windows", "start_with_windows", "LSDMix se iniciará con Windows", "Inicio con Windows desactivado");
  bindSettingToggle("set-start-minimized", "start_minimized", "LSDMix arrancará minimizado en la bandeja", "LSDMix abrirá la ventana al iniciar");
  bindSettingToggle("set-auto-route", "auto_route_apps", "Enrutamiento automático activado", "Enrutamiento automático desactivado");
  bindSettingToggle("set-restore-routes", "restore_routes_on_exit", "Las rutas se restaurarán al salir", "Se mantendrán las rutas al salir");
  const simpleChk = document.getElementById("set-simple-mode");
  if (simpleChk) {
    simpleChk.addEventListener("change", async (ev) => {
      const val = ev.target.checked;
      applyUiMode(val);
      state.snapshot = await api("POST", "/api/settings", { simple_mode: val });
      renderSettingsTab();
      if (val) {
        showToast("Modo Simple activado (solo Mezcla, Micrófono y Dispositivos)");
      } else {
        const busDevs = state.snapshot?.device_bindings?.bus_devices || {};
        const hasAnyBus = ["game", "chat", "media", "aux"].some((c) => Boolean(busDevs[c]));
        if (!hasAnyBus) {
          openSetupWizard({ forceFullMode: true });
          showToast("Modo Completo activado · Elegí tus cables y canales con EQ");
        } else {
          showToast("Modo Completo activado (ecualizadores visibles)");
        }
      }
    });
  }
  bindSettingToggle(
    "set-auto-updates",
    "auto_check_updates",
    "Búsqueda automática de actualizaciones activada",
    "Búsqueda automática desactivada (100% Zero Telemetry)"
  );

  const checkBtn = document.getElementById("btn-check-updates");
  if (checkBtn) {
    checkBtn.addEventListener("click", () => runManualUpdateCheck(checkBtn, onHeaderRefresh));
  }

  const diagBtn = document.getElementById("btn-copy-diagnostics");
  if (diagBtn) {
    diagBtn.addEventListener("click", () => copyDiagnostics());
  }

  const exportBackupBtn = document.getElementById("btn-export-backup");
  if (exportBackupBtn) {
    exportBackupBtn.addEventListener("click", async () => {
      try {
        const res = await api("GET", "/api/backup/export");
        const blob = new Blob([JSON.stringify(res.backup, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = res.filename || "LSDMix_Backup.json";
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
        showToast(`Backup exportado: ${a.download}`);
      } catch (err) {
        showToast(err.message || "Error al exportar backup");
      }
    });
  }

  const importBackupBtn = document.getElementById("btn-import-backup");
  const backupInput = document.getElementById("backup-file-input");
  if (importBackupBtn && backupInput) {
    importBackupBtn.addEventListener("click", () => backupInput.click());
    backupInput.addEventListener("change", () => {
      const file = backupInput.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = async () => {
        try {
          const parsed = JSON.parse(String(reader.result || "{}"));
          const res = await api("POST", "/api/backup/import", { backup: parsed });
          await preloadAllChannelPresets();
          state.snapshot = res.state;
          renderSettingsTab();
          if (typeof onStateRestored === "function") onStateRestored(true);
          const s = res.summary || {};
          showToast(
            `Backup restaurado: ${s.custom_presets ?? 0} perfiles EQ · ${s.mic_profiles ?? 0} perfiles Mic · ${s.app_rules ?? 0} reglas`
          );
        } catch (err) {
          let msg = err.message || "Archivo de backup inválido.";
          try {
            const j = JSON.parse(msg);
            if (j.detail) msg = j.detail;
          } catch (_) {}
          showToast(`No se pudo restaurar: ${msg}`);
        } finally {
          backupInput.value = "";
        }
      };
      reader.readAsText(file, "utf-8");
    });
  }

  const openWnBtn = document.getElementById("btn-open-whats-new");
  if (openWnBtn) {
    openWnBtn.addEventListener("click", () => openWhatsNewModal());
  }
  const wnClose = document.getElementById("wn-btn-close");
  if (wnClose) wnClose.addEventListener("click", () => closeWhatsNewModal());
  const wnOk = document.getElementById("wn-btn-ok");
  if (wnOk) wnOk.addEventListener("click", () => closeWhatsNewModal());

  // Update modal bindings
  const updClose = document.getElementById("upd-modal-close");
  if (updClose) updClose.addEventListener("click", closeUpdateModal);
  const updCancel = document.getElementById("upd-modal-cancel");
  if (updCancel) updCancel.addEventListener("click", closeUpdateModal);
  const updOv = document.getElementById("update-modal-overlay");
  if (updOv) {
    updOv.addEventListener("click", (ev) => {
      if (ev.target.id === "update-modal-overlay") closeUpdateModal();
    });
  }
  const updGhBtn = document.getElementById("btn-upd-modal-github");
  if (updGhBtn) {
    updGhBtn.addEventListener("click", async () => {
      const upd = state.snapshot?.update_status;
      if (!upd) return;
      const mode = state.snapshot?.runtime_mode || "portable";
      const targetUrl =
        mode !== "installed" && upd.portable_asset?.url ? upd.portable_asset.url : upd.release_url;
      if (!targetUrl) return;
      try {
        await api("POST", "/api/open-url", { url: targetUrl });
      } catch (_) {
        window.open(targetUrl, "_blank");
      }
    });
  }
  const updInstBtn = document.getElementById("btn-upd-modal-install");
  if (updInstBtn) {
    updInstBtn.addEventListener("click", async () => {
      try {
        const res = await api("POST", "/api/updates/install");
        if (res?.state) handleUpdateProgress(res.state);
      } catch (err) {
        let msg = err.message || "No se pudo iniciar la actualización.";
        try {
          const j = JSON.parse(msg);
          if (j.detail) msg = j.detail;
        } catch (_) {}
        handleUpdateProgress({ stage: "error", percent: 0, message: "", error: msg });
      }
    });
  }
}
