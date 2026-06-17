const state = {
  status: null,
  overview: null,
  report: null,
  plan: null,
  category: "",
  sortBy: "category",
  direction: "asc",
  activeTask: null,
  activeTaskUrl: null,
  browseTargetInput: null,
  browsePath: null,
};

const labels = {
  in_sync: "Synchron",
  only_intern: "Backup-Lücke",
  only_portabel: "Archiv",
  conflict: "Konflikt",
  duplicate: "Duplikat",
};

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("scanFast").addEventListener("click", () => startScan(false));
  document.getElementById("scanHash").addEventListener("click", verifyGaps);
  document.getElementById("refresh").addEventListener("click", refreshAll);
  document.getElementById("cancelTask").addEventListener("click", cancelActiveTask);
  document.getElementById("saveSettings").addEventListener("click", saveSettings);
  document.getElementById("browseSource").addEventListener("click", () => openBrowser("internRootInput"));
  document.getElementById("browseTarget").addEventListener("click", () => openBrowser("portabelRootInput"));
  document.getElementById("browserUse").addEventListener("click", useBrowsedPath);
  document.getElementById("browserClose").addEventListener("click", () => {
    document.getElementById("browserPanel").hidden = true;
  });
  document.getElementById("query").addEventListener("input", debounce(refreshReport, 180));
  document.getElementById("sortBy").addEventListener("change", (event) => {
    state.sortBy = event.target.value;
    refreshReport();
  });
  document.getElementById("sortDirection").addEventListener("click", () => {
    state.direction = state.direction === "asc" ? "desc" : "asc";
    document.getElementById("sortDirection").textContent = state.direction === "asc" ? "↑" : "↓";
    refreshReport();
  });
  document.getElementById("onlyActionable").addEventListener("change", renderRowsFromState);
  document.getElementById("categoryTabs").addEventListener("click", onCategoryClick);
  document.getElementById("makePlan").addEventListener("click", makePlan);
  document.getElementById("applyPlan").addEventListener("click", applyPlan);
  document.getElementById("selectAllActions").addEventListener("click", () => setAllActions(true));
  document.getElementById("selectNoActions").addEventListener("click", () => setAllActions(false));
  document.getElementById("planActions").addEventListener("change", updateSelectedSummary);
  document.getElementById("exportCsv").addEventListener("click", () => exportReport("csv"));
  document.getElementById("exportJson").addEventListener("click", () => exportReport("json"));
  loadDriveOptions();
  refreshSettings();
  refreshAll();
});

async function refreshAll() {
  await Promise.all([refreshStatus(), refreshOverview(), refreshReport()]);
}

async function refreshStatus() {
  state.status = await fetchJson("/status");
  const intern = state.status.drives.intern;
  const portabel = state.status.drives.portabel;
  setText("internFiles", `${intern.file_count || 0} Dateien`);
  setText("portabelFiles", `${portabel.file_count || 0} Dateien`);
  setText("internRoot", `${intern.exists ? "verbunden" : "nicht erreichbar"}: ${intern.root}`);
  setText("portabelRoot", `${portabel.exists ? "verbunden" : "nicht erreichbar"}: ${portabel.root}`);
  renderWarnings(state.status.warnings || []);
}

async function refreshSettings() {
  const settings = await fetchJson("/settings");
  document.getElementById("internRootInput").value = settings.drives.intern.root || "";
  document.getElementById("portabelRootInput").value = settings.drives.portabel.root || "";
  document.getElementById("excludeDirsInput").value = (settings.exclude_dirs || []).join(", ");
  document.getElementById("fileExtensionsInput").value = (settings.file_extensions || []).join(", ");
  renderWarnings(settings.warnings || []);
}

async function loadDriveOptions() {
  const data = await fetchJson("/system/drives");
  document.getElementById("driveOptions").innerHTML = (data.drives || [])
    .map((drive) => `<option value="${escapeHtml(drive.root)}">${escapeHtml(drive.name)}</option>`)
    .join("");
}

async function saveSettings() {
  const excludeDirs = document
    .getElementById("excludeDirsInput")
    .value.split(/[;,]/)
    .map((value) => value.trim())
    .filter(Boolean);
  await fetchJson("/settings", {
    method: "POST",
    body: JSON.stringify({
      intern_root: document.getElementById("internRootInput").value.trim(),
      portabel_root: document.getElementById("portabelRootInput").value.trim(),
      exclude_dirs: excludeDirs,
      file_extensions: splitList(document.getElementById("fileExtensionsInput").value),
    }),
  });
  await refreshAll();
}

function renderWarnings(warnings) {
  const warningBox = document.getElementById("settingsWarnings");
  if (!warnings.length) {
    warningBox.hidden = true;
    warningBox.textContent = "";
    return;
  }
  warningBox.hidden = false;
  warningBox.textContent = warnings.join(" ");
}

async function openBrowser(targetInputId) {
  state.browseTargetInput = targetInputId;
  const current = document.getElementById(targetInputId).value.trim();
  await browsePath(current || undefined);
  document.getElementById("browserPanel").hidden = false;
}

async function browsePath(path) {
  const params = new URLSearchParams();
  if (path) params.set("path", path);
  const data = await fetchJson(`/browse?${params.toString()}`);
  state.browsePath = data.path;
  setText("browserPath", data.path);
  setText(
    "browserTitle",
    state.browseTargetInput === "internRootInput" ? "Quelle auswählen" : "Backup-Ziel auswählen"
  );
  document.getElementById("browserRoots").innerHTML = (data.roots || [])
    .map((root) => `<button type="button" class="secondary" data-path="${escapeHtml(root)}">${escapeHtml(root)}</button>`)
    .join("");
  const parentButton = data.parent
    ? `<button type="button" class="secondary" data-path="${escapeHtml(data.parent)}">..</button>`
    : "";
  document.getElementById("browserDirs").innerHTML =
    parentButton +
    (data.directories || [])
      .map((dir) => `<button type="button" class="secondary" data-path="${escapeHtml(dir.path)}">${escapeHtml(dir.name)}</button>`)
      .join("");
  for (const button of document.querySelectorAll("#browserRoots button, #browserDirs button")) {
    button.addEventListener("click", () => browsePath(button.dataset.path));
  }
}

function useBrowsedPath() {
  if (!state.browseTargetInput || !state.browsePath) return;
  document.getElementById(state.browseTargetInput).value = state.browsePath;
  document.getElementById("browserPanel").hidden = true;
}

async function refreshOverview() {
  state.overview = await fetchJson("/report/summary");
  renderSummary(state.overview.summary, state.overview.copy);
}

async function refreshReport() {
  const params = buildReportParams();
  state.report = await fetchJson(`/report?${params.toString()}`);
  if (!state.overview) {
    renderSummary(state.report.summary, state.report.copy);
  }
  renderRowsFromState();
}

function renderSummary(summary, copy) {
  const inSync = summary.in_sync || { count: 0, bytes: 0 };
  const onlyIntern = summary.only_intern || { count: 0, bytes: 0 };
  const onlyPortabel = summary.only_portabel || { count: 0, bytes: 0 };
  const conflicts = summary.conflict || { count: 0, bytes: 0 };
  const duplicates = summary.duplicate || { count: 0, bytes: 0 };
  const missingCount = onlyIntern.count;
  const missingBytes = onlyIntern.bytes;
  const totalComparable = inSync.count + missingCount + conflicts.count;
  const coverage = totalComparable ? Math.round((inSync.count / totalComparable) * 100) : 0;

  setText("inSync", inSync.count);
  setText("inSyncBytes", formatBytes(inSync.bytes));
  setText("missing", missingCount);
  setText("missingBytes", formatBytes(missingBytes));
  setText("conflicts", onlyPortabel.count);
  setText("duplicates", `${conflicts.count} Konflikte`);
  setText("coverageLabel", `${coverage}%`);
  document.getElementById("coverageBar").style.width = `${coverage}%`;

  setText("tabAll", inSync.count + onlyIntern.count + onlyPortabel.count + conflicts.count + duplicates.count);
  setText("tabSync", inSync.count);
  setText("tabOnlyIntern", onlyIntern.count);
  setText("tabOnlyPortabel", onlyPortabel.count);
  setText("tabConflict", conflicts.count);
  setText("tabDuplicate", duplicates.count);

  const toPortabel = copy?.intern_to_portabel || { count: 0, bytes: 0 };
  setText("copyToPortabel", `Quelle → Ziel: ${toPortabel.count} Dateien, ${formatBytes(toPortabel.bytes)}`);
  setText("copyToIntern", `Archiv: ${onlyPortabel.count} Dateien, ${formatBytes(onlyPortabel.bytes)}`);
  setText("lastBackup", formatLastBackup(state.overview?.last_backup));
  renderSafety(state.overview?.safety);
}

function renderRowsFromState() {
  if (!state.report) return;
  const onlyActionable = document.getElementById("onlyActionable").checked;
  const rows = [];
  const items = onlyActionable
    ? state.report.items.filter(isBackupAction)
    : state.report.items;
  const duplicates = onlyActionable ? [] : state.report.duplicates;

  for (const item of items) {
    rows.push(`
      <tr>
        <td><span class="badge ${item.category}">${labels[item.category] || item.category}</span></td>
        <td>
          <strong>${escapeHtml(item.name)}</strong>
          ${item.verified_hash ? "<small>SHA-256 bestätigt</small>" : ""}
        </td>
        <td class="number">${formatBytes(item.size)}</td>
        <td>${escapeHtml(item.intern_relpath || "-")}</td>
        <td>${escapeHtml(item.portabel_relpath || "-")}</td>
        <td>
          <span>${escapeHtml(actionText(item))}</span>
          <small>${escapeHtml(item.reason || "")}</small>
        </td>
      </tr>
    `);
  }

  for (const duplicate of duplicates) {
    rows.push(`
      <tr>
        <td><span class="badge duplicate">Duplikat</span></td>
        <td><strong>${escapeHtml(duplicate.sha256.slice(0, 16))}...</strong></td>
        <td class="number">${formatBytes(duplicate.size)}</td>
        <td>${duplicate.drive === "intern" ? duplicate.paths.map(escapeHtml).join("<br>") : "-"}</td>
        <td>${duplicate.drive === "portabel" ? duplicate.paths.map(escapeHtml).join("<br>") : "-"}</td>
        <td><span>${duplicate.count} Kopien</span></td>
      </tr>
    `);
  }

  const visibleCount = items.length + duplicates.length;
  const filtered = state.report.filtered || { items: state.report.items.length, duplicates: state.report.duplicates.length };
  const filteredCount = filtered.items + filtered.duplicates;
  setText("rowCount", `${visibleCount} von ${filteredCount} Einträgen`);
  document.getElementById("diffRows").innerHTML =
    rows.join("") || `<tr><td colspan="6" class="empty-cell">Keine Einträge.</td></tr>`;
}

function onCategoryClick(event) {
  const button = event.target.closest("button[data-category]");
  if (!button) return;
  state.category = button.dataset.category;
  for (const tab of document.querySelectorAll("#categoryTabs button")) {
    tab.classList.toggle("active", tab === button);
  }
  refreshReport();
}

function actionText(item) {
  if (item.category === "only_intern") return "Ins Backup kopieren";
  if (item.category === "only_portabel") return "Archiv auf Backup";
  if (!item.suggested_action) return "Keine Auto-Aktion";
  const action = item.suggested_action;
  return `${action.source_drive} → ${action.target_drive}`;
}

function isBackupAction(item) {
  const action = item.suggested_action;
  return Boolean(
    action &&
      action.type === "copy" &&
      action.source_drive === "intern" &&
      action.target_drive === "portabel"
  );
}

async function startScan(withHash) {
  const drive = document.getElementById("scanDrive").value;
  const response = await fetchJson("/scan", {
    method: "POST",
    body: JSON.stringify({ drive, with_hash: withHash }),
  });
  pollTask(response.status_url, withHash ? "Hash-Scan" : "Scan");
}

async function verifyGaps() {
  const response = await fetchJson("/verify-gaps", {
    method: "POST",
    body: JSON.stringify({}),
  });
  pollTask(response.status_url, "Lücken verifizieren");
}

async function makePlan() {
  const plan = await fetchJson("/plan", {
    method: "POST",
    body: JSON.stringify({
      categories: ["only_intern"],
      conflict_strategy: "skip",
    }),
  });
  state.plan = plan;
  renderPlan(plan);
}

function renderPlan(plan) {
  const toPortabel = plan.actions.filter((action) => action.target_drive === "portabel");
  const externalExtra = state.overview?.summary?.only_portabel || { count: 0 };
  setText("planToPortabel", toPortabel.length);
  setText("planToIntern", externalExtra.count);
  setText("planSummary", `${plan.action_count} Dateien ins Ziel, ${formatBytes(plan.total_bytes)}. Dry-Run.`);
  renderPlanWarnings(plan.warnings || []);

  const hasActions = plan.actions.length > 0;
  document.getElementById("selectAllActions").disabled = !hasActions;
  document.getElementById("selectNoActions").disabled = !hasActions;
  document.getElementById("planActions").innerHTML = plan.actions
    .map(
      (action) => `
        <label class="action">
          <input type="checkbox" value="${escapeHtml(action.id)}" data-size="${action.size}" checked>
          <span>
            <strong>${escapeHtml(action.source_drive)} → ${escapeHtml(action.target_drive)}</strong>
            <small>${escapeHtml(action.source_relpath)}</small>
            <small>${formatBytes(action.size)}</small>
          </span>
        </label>
      `
    )
    .join("");
  updateSelectedSummary();
}

function updateSelectedSummary() {
  const selected = Array.from(document.querySelectorAll("#planActions input:checked"));
  const bytes = selected.reduce((sum, input) => sum + Number(input.dataset.size || 0), 0);
  setText("selectedSummary", `${selected.length} ausgewählt, ${formatBytes(bytes)}`);
  document.getElementById("applyPlan").disabled = selected.length === 0;
}

function setAllActions(checked) {
  for (const input of document.querySelectorAll("#planActions input")) {
    input.checked = checked;
  }
  updateSelectedSummary();
}

async function applyPlan() {
  if (!state.plan) return;
  const selected = Array.from(document.querySelectorAll("#planActions input:checked")).map(
    (input) => input.value
  );
  const response = await fetchJson("/apply", {
    method: "POST",
    body: JSON.stringify({
      confirm: true,
      plan_id: state.plan.plan_id,
      selected_action_ids: selected,
    }),
  });
  pollTask(response.status_url, "Apply");
}

async function pollTask(url, title) {
  state.activeTask = url;
  state.activeTaskUrl = url;
  const strip = document.getElementById("taskStrip");
  strip.hidden = false;
  setText("taskTitle", title);

  while (state.activeTask === url) {
    const task = await fetchJson(url);
    setText("taskMessage", task.message || task.status);
    const progress = task.progress || {};
    const index = Number(progress.index || progress.files || 0);
    const total = Number(progress.total || 0);
    const progressEl = document.getElementById("taskProgress");
    if (total > 0) {
      progressEl.value = Math.min(100, Math.round((index / total) * 100));
      progressEl.removeAttribute("aria-busy");
    } else {
      progressEl.removeAttribute("value");
      progressEl.setAttribute("aria-busy", "true");
    }
    const eta = formatEta(progress.eta_seconds);
    const current = progress.current ? ` · ${progress.current}` : "";
    const etaLabel = eta ? ` · ETA ${eta}` : "";
    setText("taskMessage", `${task.message || task.status}${etaLabel}${current}`);
    renderLog(task.log || []);

    if (task.status === "finished" || task.status === "failed" || task.status === "cancelled") {
      state.activeTask = null;
      state.activeTaskUrl = null;
      await refreshAll();
      if (task.status === "failed") {
        renderLog([...(task.log || []), task.error || "Fehler"]);
      }
      break;
    }
    await sleep(1000);
  }
}

async function cancelActiveTask() {
  if (!state.activeTaskUrl) return;
  const taskId = state.activeTaskUrl.split("/").filter(Boolean).pop();
  if (!taskId) return;
  await fetchJson(`/tasks/${taskId}/cancel`, { method: "POST", body: JSON.stringify({}) });
}

function exportReport(format) {
  const params = buildReportParams();
  window.location.href = `/export/report.${format}?${params.toString()}`;
}

function buildReportParams() {
  const params = new URLSearchParams();
  const query = document.getElementById("query").value.trim();
  if (state.category) params.set("category", state.category);
  if (query) params.set("q", query);
  params.set("sort", state.sortBy);
  params.set("direction", state.direction);
  return params;
}

function renderLog(lines) {
  document.getElementById("log").textContent = lines.slice(-80).join("\n");
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text);
  }
  return response.json();
}

function setText(id, value) {
  document.getElementById(id).textContent = value;
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let size = value / 1024;
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size.toFixed(size >= 10 ? 1 : 2)} ${units[index]}`;
}

function renderSafety(safety) {
  const target = safety?.storage?.portabel;
  if (target?.available) {
    setText("targetFree", `Ziel frei: ${formatBytes(target.free)} von ${formatBytes(target.total)}`);
  } else {
    setText("targetFree", "Ziel frei: unbekannt");
  }
  const duplicateText =
    safety && safety.duplicate_groups
      ? `Duplikate: ${safety.duplicate_groups} Gruppen, ca. ${formatBytes(safety.duplicate_bytes)} möglich frei.`
      : "Duplikate: keine Hash-Gruppen bekannt.";
  const warnings = safety?.warnings || [];
  setText("safetySummary", warnings.length ? `${warnings.length} Warnung(en). ${duplicateText}` : `Keine Warnungen. ${duplicateText}`);
  document.getElementById("safetyWarnings").innerHTML = warnings
    .map((warning) => `<span>${escapeHtml(warning)}</span>`)
    .join("");
}

function renderPlanWarnings(warnings) {
  if (!warnings.length) return;
  document.getElementById("planSummary").textContent += ` Warnung: ${warnings.join(" ")}`;
}

function formatEta(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return "";
  if (value < 60) return `${Math.ceil(value)}s`;
  const minutes = Math.floor(value / 60);
  const rest = Math.ceil(value % 60);
  if (minutes < 60) return `${minutes}m ${rest}s`;
  const hours = Math.floor(minutes / 60);
  return `${hours}h ${minutes % 60}m`;
}

function formatLastBackup(lastBackup) {
  if (!lastBackup) return "Noch kein Backup-Lauf";
  const date = new Date(Number(lastBackup.finished_at || 0) * 1000);
  if (Number.isNaN(date.getTime())) return "Letzter Backup-Lauf unbekannt";
  const copied = Number(lastBackup.copied || 0);
  const skipped = Number(lastBackup.skipped || 0);
  const bytes = formatBytes(lastBackup.bytes || 0);
  return `Letztes Backup: ${date.toLocaleString()} · ${copied} kopiert, ${skipped} übersprungen, ${bytes}`;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function debounce(fn, delay) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => fn(...args), delay);
  };
}

function splitList(value) {
  return value
    .split(/[;,]/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}
