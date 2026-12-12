import { state } from './state.js';
import { escapeHtml, formatDate, qs, text } from './dom.js';
import { apiBase, blobRequest, request } from './api.js';

const settingsHooks = {
  setBanner() {}
};

let webhookRows = [];
let artifactRefreshPollTimer = 0;
let artifactBuildModalOpen = false;
let latestArtifactStatus = null;
let latestRepoUpdateStatus = null;
let artifactProgressKey = '';
let artifactProgressValue = 0;
let updateStatusEventSource = null;
let updateStatusReconnectTimer = 0;
let updateStatusStreamActive = false;
let lastSettingsVisibilityPanel = '';
let artifactLiveFilter = 'all';
let artifactLiveAutoScroll = true;

function formatBytesCompact(value) {
  const bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) {
    return '0 B';
  }
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let current = bytes;
  let index = 0;
  while (current >= 1024 && index < units.length - 1) {
    current /= 1024;
    index += 1;
  }
  return current.toFixed(current >= 10 || index === 0 ? 0 : 1) + ' ' + units[index];
}

function setArtifactLink(id, href) {
  const node = qs(id);
  if (!node) {
    return;
  }
  const target = String(href || '').trim();
  if (!target) {
    node.setAttribute('href', '#');
    node.setAttribute('aria-disabled', 'true');
    return;
  }
  node.setAttribute('href', target);
  node.removeAttribute('aria-disabled');
}

function setButtonBusy(id, busy) {
  const node = qs(id);
  if (node) {
    node.disabled = Boolean(busy);
  }
}

function normalizeUpdateChannel(value) {
  const channel = String(value || '').trim().toLowerCase();
  return channel === 'rolling' ? 'rolling' : 'stable';
}

function setRepoUpdateChannel(channel) {
  const normalized = normalizeUpdateChannel(channel);
  if (qs('repo-update-channel')) {
    qs('repo-update-channel').value = normalized;
  }
  text('repo-update-channel-label', normalized === 'rolling' ? 'Rolling GitHub' : 'Stable Release');
  const advisory = qs('repo-update-channel-advisory');
  if (advisory) {
    advisory.textContent = normalized === 'rolling' ? 'Rolling folgt dem aktuellen GitHub-Branch.' : 'Stable folgt echten Release-Tags.';
    advisory.className = 'repo-channel-advisory';
  }
  document.querySelectorAll('[data-repo-update-channel]').forEach((button) => {
    const active = String(button.getAttribute('data-repo-update-channel') || '').trim().toLowerCase() === normalized;
    button.classList.toggle('is-active', active);
    button.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
}

function describeRepoUpdatePosition(config, status, installedVersion, targetVersion) {
  const channel = normalizeUpdateChannel((config && config.channel) || (status && status.channel) || 'stable');
  const position = String((status && status.channel_position) || '').trim().toLowerCase();
  const stableHolding = Boolean(status && status.stable_channel_holding);
  const targetLabel = targetVersion || formatProductVersion((status && status.target_version) || (status && status.remote_version) || '') || shortCommit((status && status.target_commit) || (status && status.remote_commit));
  if (channel === 'stable' && (stableHolding || position === 'ahead_of_stable')) {
    return {
      label: 'Voraus',
      shortLabel: 'Stable wartet',
      className: 'warn',
      flow: 'Stable haelt',
      message: 'Stable ist gewaehlt, aber der installierte Stand ist durch vorheriges Rolling neuer als ' + (targetLabel || 'das letzte Release') + '. Kein Downgrade wird ausgefuehrt; der Server wartet auf ein neues echtes Stable-Tag.',
      advisory: 'Ist-Stand ist neuer als Stable. Kein Downgrade, bis ein neues Release diesen Stand erreicht.'
    };
  }
  if (channel === 'stable' && position === 'diverged_from_stable') {
    return {
      label: 'Geschuetzt',
      shortLabel: 'Kein Downgrade',
      className: 'warn',
      flow: 'Stable haelt',
      message: 'Stable ist gewaehlt, aber der installierte Commit passt nicht sauber zum letzten Stable-Tag. Der Server bleibt auf dem aktuellen Stand, um keinen riskanten Ruecksprung auszufuehren.',
      advisory: 'Stable wuerde zurueckspringen. Der Server haelt den aktuellen Stand.'
    };
  }
  if (status && status.update_available) {
    return {
      label: 'Hinterher',
      shortLabel: 'Update wartet',
      className: 'warn',
      flow: 'Update da',
      message: 'Der installierte Stand liegt hinter dem Ziel fuer ' + (channel === 'rolling' ? 'Rolling' : 'Stable') + '. Ziel ist ' + (targetLabel || 'der neue Remote-Stand') + '.',
      advisory: channel === 'rolling' ? 'Rolling hat neuere Commits im Branch.' : 'Stable hat ein neueres Release-Tag.'
    };
  }
  if (position === 'behind_target') {
    return {
      label: 'Hinterher',
      shortLabel: 'Update laeuft an',
      className: 'warn',
      flow: 'Update da',
      message: 'Der Zielstand wurde erkannt und wird von der Automatik uebernommen.',
      advisory: 'Zielstand ist neuer als installiert.'
    };
  }
  if (position === 'at_target' || (status && String(status.state || '') === 'healthy')) {
    return {
      label: channel === 'rolling' ? 'Bei Rolling' : 'Bei Stable',
      shortLabel: 'Im Ziel',
      className: 'good',
      flow: 'aktuell',
      message: 'Der installierte Stand entspricht dem Ziel fuer ' + (channel === 'rolling' ? 'Rolling' : 'Stable') + '.',
      advisory: channel === 'rolling' ? 'Rolling folgt dem aktuellen GitHub-Branch.' : 'Stable folgt dem neuesten echten Release-Tag.'
    };
  }
  return {
    label: installedVersion || 'Unklar',
    shortLabel: 'Unklar',
    className: 'subtle',
    flow: 'wartet',
    message: 'Der reale Repo-Stand wird gerade ermittelt.',
    advisory: channel === 'rolling' ? 'Rolling folgt dem aktuellen GitHub-Branch.' : 'Stable folgt echten Release-Tags.'
  };
}

function setOptionalLink(id, href) {
  const node = qs(id);
  if (!node) {
    return;
  }
  const target = String(href || '').trim();
  if (!target) {
    node.setAttribute('href', '#');
    node.setAttribute('aria-disabled', 'true');
    return;
  }
  node.setAttribute('href', target);
  node.removeAttribute('aria-disabled');
}

function stableArtifactProgress(payload, rawProgress) {
  const refreshStatus = payload && payload.refresh_status ? payload.refresh_status : {};
  const running = Boolean(payload && payload.running_refresh);
  const buildKey = String(refreshStatus.started_at || refreshStatus.status_id || refreshStatus.updated_at || 'idle');
  const numeric = Number(rawProgress);
  const next = Number.isFinite(numeric) ? Math.max(0, Math.min(100, Math.round(numeric))) : 0;
  if (!running) {
    artifactProgressKey = buildKey;
    artifactProgressValue = next;
    return next;
  }
  if (buildKey !== artifactProgressKey) {
    artifactProgressKey = buildKey;
    artifactProgressValue = next;
    return next;
  }
  artifactProgressValue = Math.max(artifactProgressValue, next);
  return artifactProgressValue;
}

function computeArtifactEta(progressValue, elapsedSeconds) {
  const progress = Number(progressValue);
  const elapsed = Number(elapsedSeconds);
  if (!Number.isFinite(progress) || !Number.isFinite(elapsed) || progress <= 0 || progress >= 100 || elapsed <= 0) {
    return '—';
  }
  const remaining = Math.max(0, Math.round((elapsed / progress) * (100 - progress)));
  return formatDurationCompact(remaining);
}

function computeArtifactHealth(payload, running, missingCount) {
  const refreshStatus = payload && payload.refresh_status ? payload.refresh_status : {};
  const result = String(refreshStatus.last_result || '').toLowerCase();
  const failed = result.includes('fail') || result.includes('error') || result.includes('aborted');
  if (failed) {
    return 'kritisch';
  }
  if (running) {
    return 'aktiv';
  }
  if (missingCount > 0) {
    return 'instabil';
  }
  return 'stabil';
}

function pushArtifactStatusMessage(rows, tone, label, message, meta) {
  const textValue = String(message || '').trim();
  if (!textValue) {
    return;
  }
  rows.push({
    tone: tone || 'info',
    label: label || 'Status',
    message: textValue,
    meta: String(meta || '').trim()
  });
}

function renderArtifactStatusFeed(context) {
  const node = qs('artifact-status-feed');
  if (!node) {
    return;
  }
  const rows = [];
  const data = context.data || {};
  const primaryStatus = context.primaryStatus || {};
  const refreshStatus = context.refreshStatus || {};
  const watchdogStatus = context.watchdogStatus || {};
  const watchdogConfig = context.watchdogConfig || {};
  const publishGate = context.publishGate || {};
  const preflight = context.preflight || {};
  const missing = context.missing || [];
  const runningRefresh = Boolean(context.runningRefresh);
  const missingRequired = context.missingRequired || [];
  const missingOptional = context.missingOptional || [];
  const missingLatest = context.missingLatest || [];
  const missingVersioned = context.missingVersioned || [];

  pushArtifactStatusMessage(
    rows,
    primaryStatus.severity === 'warn' ? 'warn' : 'good',
    String(primaryStatus.label || (data.ready ? 'Bereit' : 'Status')),
    String(primaryStatus.message || (data.ready ? 'Alle benoetigten Downloads sind vorhanden.' : 'Artefaktstatus wird geprueft.'))
  );

  if (runningRefresh) {
    pushArtifactStatusMessage(rows, 'info', 'Build aktiv', String((context.buildActivity || {}).detail || refreshStatus.message || 'Artefakte werden gerade aktualisiert.'), String(refreshStatus.step || ''));
  } else if (String(refreshStatus.status || '').toLowerCase() === 'ok' || String(refreshStatus.last_result || '').toLowerCase() === 'ok') {
    pushArtifactStatusMessage(rows, 'good', 'Letzter Build', String(refreshStatus.message || 'Abgeschlossen. Es laeuft gerade kein Build.'), formatDate(refreshStatus.finished_at || refreshStatus.updated_at || ''));
  } else if (String(refreshStatus.status || '').toLowerCase() === 'failed') {
    pushArtifactStatusMessage(rows, 'warn', 'Letzter Build', String(refreshStatus.message || refreshStatus.error_excerpt || 'Der letzte Build ist fehlgeschlagen.'), formatDate(refreshStatus.updated_at || ''));
  } else {
    pushArtifactStatusMessage(rows, 'muted', 'Build', 'Kein Build aktiv. Der naechste Refresh startet manuell oder per Automatik.');
  }

  if (watchdogStatus.state === 'repairing') {
    pushArtifactStatusMessage(rows, 'info', 'Watchdog', String(watchdogStatus.message || 'Automatische Reparatur laeuft.'), formatDate(watchdogStatus.checked_at || ''));
  } else if (watchdogStatus.state === 'healthy') {
    pushArtifactStatusMessage(rows, 'good', 'Watchdog', String(watchdogStatus.message || 'Alle Pflichtartefakte sind vorhanden und aktuell.'), watchdogConfig.auto_repair ? 'Automatik aktiv' : 'Nur Ueberwachung');
  } else if (!watchdogConfig.enabled) {
    pushArtifactStatusMessage(rows, 'muted', 'Watchdog', 'Die Download-Ueberwachung ist deaktiviert.');
  } else {
    pushArtifactStatusMessage(rows, 'muted', 'Watchdog', String(watchdogStatus.message || 'Noch keine Watchdog-Pruefung gelaufen.'));
  }

  if (missingRequired.length || !preflight.service_unit_present) {
    pushArtifactStatusMessage(rows, 'warn', 'Preflight', missingRequired.length ? ('Fehlende Pflicht-Tools: ' + missingRequired.join(', ')) : 'Die systemd-Unit beagle-artifacts-refresh.service fehlt.');
  } else if (missingOptional.length) {
    pushArtifactStatusMessage(rows, 'muted', 'Preflight', 'Optionale Build-Tools fehlen: ' + missingOptional.join(', '));
  } else {
    pushArtifactStatusMessage(rows, 'good', 'Preflight', 'Host ist fuer Artifact-Refresh bereit.');
  }

  if (publishGate.public_ready) {
    pushArtifactStatusMessage(rows, 'good', 'Public Downloads', 'Latest-Payload und versionierte Installer sind vorhanden.');
  } else {
    const missingText = [];
    if (missingLatest.length) missingText.push('Latest: ' + missingLatest.join(', '));
    if (missingVersioned.length) missingText.push('Versionierte Installer: ' + missingVersioned.join(', '));
    pushArtifactStatusMessage(rows, 'warn', 'Public Downloads', missingText.join(' | ') || 'Public-Gate wartet auf Artefakte.');
  }

  if (missing.length && !runningRefresh) {
    pushArtifactStatusMessage(rows, 'warn', 'Fehlende Dateien', missing.join(', '));
  }

  node.innerHTML = rows.slice(0, 6).map((item) => {
    const meta = item.meta ? '<em>' + escapeHtml(item.meta) + '</em>' : '';
    return '<div class="artifact-status-feed-item is-' + escapeHtml(item.tone) + '">' +
      '<span>' + escapeHtml(item.label) + meta + '</span>' +
      '<strong>' + escapeHtml(item.message) + '</strong>' +
      '</div>';
  }).join('');
}

function eventMatchesArtifactFilter(item) {
  const mode = String(artifactLiveFilter || 'all');
  if (mode === 'all') {
    return true;
  }
  const tone = String(item && item.tone ? item.tone : '').toLowerCase();
  const message = String(item && item.message ? item.message : '').toLowerCase();
  if (mode === 'warn') {
    return tone === 'warn' || tone === 'error' || tone === 'failed' || message.includes('error') || message.includes('failed');
  }
  if (mode === 'process') {
    return tone === 'process' || message.includes('pid') || message.includes('mksquashfs') || message.includes('unsquashfs');
  }
  if (mode === 'log') {
    return tone === 'log' || tone === 'info';
  }
  return true;
}

function renderArtifactBuildModal(data) {
  if (!artifactBuildModalOpen) {
    return;
  }
  const payload = data || latestArtifactStatus || {};
  const refreshStatus = payload.refresh_status || {};
  const buildActivity = payload.build_activity || refreshStatus.build_activity || {};
  const primaryStatus = payload.primary_status || {};
  const context = payload.context || {};
  const repoContext = context.repo || {};
  const githubContext = context.github || {};
  const downloadsContext = context.downloads || {};
  const repoAutoUpdate = payload.repo_auto_update || latestRepoUpdateStatus || {};
  const repoStatus = repoAutoUpdate.status || repoContext || {};
  const services = payload.services || {};
  const missing = Array.isArray(payload.missing) ? payload.missing : [];
  const activeProcesses = Array.isArray(buildActivity.active_processes) ? buildActivity.active_processes : [];
  const liveEvents = Array.isArray(payload.live_events) ? payload.live_events : [];
  const buildHistory = Array.isArray(payload.build_history) ? payload.build_history : [];
  const running = Boolean(payload.running_refresh);
  const visibleProgress = buildActivity.progress != null ? Number(buildActivity.progress) : Number(refreshStatus.progress);
  const progress = stableArtifactProgress(payload, visibleProgress);
  const elapsedSeconds = buildActivity.elapsed_seconds != null ? buildActivity.elapsed_seconds : refreshStatus.duration_seconds;
  const eta = computeArtifactEta(progress, elapsedSeconds);
  const health = computeArtifactHealth(payload, running, missing.length);

  text('artifact-modal-state', running ? 'LIVE BUILD' : String(primaryStatus.label || refreshStatus.last_result || 'wartet'));
  text('artifact-modal-phase', String(buildActivity.label || refreshStatus.step || primaryStatus.label || 'Noch kein Build aktiv'));
  text('artifact-modal-detail', String(buildActivity.detail || refreshStatus.message || primaryStatus.message || 'Der Server wartet auf den naechsten Artefakt-Build.'));
  text('artifact-modal-hint', String(buildActivity.hint || 'SSE aktualisiert diesen Dialog, sobald sich Service, Prozess oder Status aendern.'));
  text('artifact-modal-progress', progress ? String(progress) + '%' : '—');
  text('artifact-modal-elapsed', formatDurationCompact(elapsedSeconds));
  text('artifact-modal-eta', eta);
  text('artifact-modal-process-count', String(activeProcesses.length));
  text('artifact-modal-service', String(services['beagle-artifacts-refresh.service'] || 'unknown'));
  text('artifact-modal-timer', String(services['beagle-artifacts-refresh.timer'] || 'unknown'));
  text('artifact-modal-updated', formatDate(refreshStatus.updated_at || refreshStatus.finished_at || refreshStatus.started_at || ''));
  text('artifact-modal-missing', missing.length ? missing.join(', ') : 'keine');
  text('artifact-modal-health', health);
  text('artifact-modal-github-repo', String(githubContext.repository || repoContext.github_repository || '—'));
  text('artifact-modal-github-branch', 'Branch: ' + String(repoContext.branch || (repoAutoUpdate.config && repoAutoUpdate.config.branch) || '—'));
  text('artifact-modal-current-commit', shortCommit(repoContext.current_commit || repoStatus.current_commit));
  text('artifact-modal-remote-commit', 'Remote: ' + shortCommit(repoContext.remote_commit || repoStatus.remote_commit));
  text('artifact-modal-repo-state', String(repoContext.state || repoStatus.state || 'unknown'));
  text('artifact-modal-repo-message', String(repoContext.message || repoStatus.message || 'Noch kein Repo-Status.'));
  text('artifact-modal-download-summary', String(downloadsContext.present_count ?? artifactsPresentCount(payload)) + ' / ' + String(downloadsContext.artifact_count ?? artifactsTotalCount(payload)) + ' vorhanden');
  text('artifact-modal-download-size', formatBytesCompact(downloadsContext.total_size_bytes || 0));
  text('artifact-modal-version', String(downloadsContext.version || payload.version || repoStatus.installed_version || '—'));
  text('artifact-modal-public-gate', downloadsContext.public_ready ? 'Public-Gate bereit' : 'Public-Gate wartet');
  text('artifact-modal-workflow', String(githubContext.workflow_run_id ? ('Run #' + githubContext.workflow_run_id) : 'GitHub Actions'));
  setOptionalLink('artifact-modal-github-link', githubContext.branch_url || githubContext.actions_url || repoContext.url);
  setOptionalLink('artifact-modal-commit-link', githubContext.commit_url);
  setOptionalLink('artifact-modal-workflow-link', githubContext.workflow_url || githubContext.actions_url);
  renderArtifactLiveEvents(liveEvents);
  renderArtifactBuildHistory(buildHistory);

  const modal = qs('artifact-build-modal');
  if (modal) {
    modal.classList.toggle('is-running', running);
  }
  const bar = qs('artifact-modal-progress-bar');
  if (bar) {
    bar.value = progress;
  }
  const body = qs('artifact-modal-process-body');
  if (body) {
    if (!activeProcesses.length) {
      body.innerHTML = '<tr><td colspan="5" class="empty-cell">Keine passenden Build-Prozesse sichtbar.</td></tr>';
    } else {
      body.innerHTML = activeProcesses.map((processInfo) => {
        return '<tr>' +
          '<td>' + escapeHtml(String(processInfo.pid || '')) + '</td>' +
          '<td>' + escapeHtml(formatDurationCompact(processInfo.elapsed_seconds)) + '</td>' +
          '<td>' + escapeHtml(String(processInfo.cpu_percent || '—')) + '</td>' +
          '<td>' + escapeHtml(String(processInfo.mem_percent || '—')) + '</td>' +
          '<td><code>' + escapeHtml(String(processInfo.command || '')) + '</code></td>' +
          '</tr>';
      }).join('');
    }
  }
}

function renderArtifactBuildHistory(history) {
  const body = qs('artifact-modal-build-history');
  const count = qs('artifact-modal-history-count');
  const rows = Array.isArray(history) ? history : [];
  if (count) {
    count.textContent = String(rows.length) + (rows.length === 1 ? ' Eintrag' : ' Eintraege');
  }
  if (!body) {
    return;
  }
  if (!rows.length) {
    body.innerHTML = '<div class="artifact-live-event is-muted"><span>—</span><strong>Noch keine Build-Historie.</strong></div>';
    return;
  }
  body.innerHTML = rows.slice(-20).reverse().map((item) => {
    const status = String(item.status || 'unknown');
    const commit = shortCommit(item.build_commit || '');
    const step = String(item.step || '—');
    const ts = String(item.updated_at || item.started_at || '—');
    const progress = Number(item.progress);
    const progressText = Number.isFinite(progress) ? ' · ' + String(Math.round(progress)) + '%' : '';
    return '<div class="artifact-live-event is-' + escapeHtml(status === 'failed' ? 'warn' : 'log') + '">' +
      '<span>' + escapeHtml(ts) + ' · ' + escapeHtml(status) + progressText + '</span>' +
      '<strong>' + escapeHtml(commit + ' · ' + step + ' · ' + String(item.message || '')) + '</strong>' +
      '</div>';
  }).join('');
}

function renderArtifactLiveEvents(events) {
  const body = qs('artifact-modal-live-events');
  const count = qs('artifact-modal-live-count');
  const rows = (Array.isArray(events) ? events : []).filter((item) => eventMatchesArtifactFilter(item));
  if (count) {
    count.textContent = String(rows.length) + (rows.length === 1 ? ' Event' : ' Events');
  }
  if (!body) {
    return;
  }
  if (!rows.length) {
    body.innerHTML = '<div class="artifact-live-event is-muted"><span>—</span><strong>Noch keine Serverdetails verfuegbar.</strong></div>';
    return;
  }
  body.innerHTML = rows.slice(-30).reverse().map((item) => {
    const source = String(item.source || 'server');
    const tone = String(item.tone || 'info');
    const ts = String(item.ts || 'live');
    const message = String(item.message || '');
    return '<div class="artifact-live-event is-' + escapeHtml(tone) + '">' +
      '<span>' + escapeHtml(ts) + ' · ' + escapeHtml(source) + '</span>' +
      '<strong>' + escapeHtml(message) + '</strong>' +
      '</div>';
  }).join('');
  if (artifactLiveAutoScroll) {
    body.scrollTop = 0;
  }
}

function artifactsTotalCount(payload) {
  return Array.isArray(payload && payload.artifacts) ? payload.artifacts.length : 0;
}

function artifactsPresentCount(payload) {
  const rows = Array.isArray(payload && payload.artifacts) ? payload.artifacts : [];
  return rows.filter((item) => item && item.exists).length;
}

function openArtifactBuildModal(options) {
  const withLiveData = !(options && options.withLiveData === false);
  const modal = qs('artifact-build-modal');
  if (!modal) {
    return;
  }
  artifactBuildModalOpen = true;
  modal.hidden = false;
  modal.setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
  if (qs('artifact-modal-live-filter')) {
    qs('artifact-modal-live-filter').value = artifactLiveFilter;
  }
  if (qs('artifact-modal-live-autoscroll')) {
    qs('artifact-modal-live-autoscroll').checked = artifactLiveAutoScroll;
  }
  renderArtifactBuildModal(latestArtifactStatus || {});
  if (withLiveData) {
    startUpdateStatusStream();
    loadArtifactStatus({ silent: true });
  }
}

function closeArtifactBuildModal() {
  const modal = qs('artifact-build-modal');
  if (!modal) {
    return;
  }
  artifactBuildModalOpen = false;
  modal.hidden = true;
  modal.setAttribute('aria-hidden', 'true');
  document.body.classList.remove('modal-open');
}

window.addEventListener('beagle:before-panel-change', () => {
  artifactBuildModalOpen = false;
});

function shortCommit(value) {
  const textValue = String(value || '').trim();
  if (!textValue) {
    return '—';
  }
  return textValue.slice(0, 12);
}

function formatDurationCompact(secondsValue) {
  const seconds = Number(secondsValue);
  if (!Number.isFinite(seconds) || seconds < 0) {
    return '—';
  }
  if (seconds < 60) {
    return String(Math.round(seconds)) + 's';
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return String(minutes) + ' min';
  }
  const hours = (seconds / 3600);
  if (hours < 48) {
    return hours.toFixed(hours >= 10 ? 0 : 1) + ' h';
  }
  return (hours / 24).toFixed(1) + ' d';
}

function setUpdateFlowStep(name, stateName, label) {
  const node = qs('update-flow-' + name);
  if (node) {
    const baseClass = node.classList.contains('settings-update-card-pulse')
      ? 'settings-update-card-pulse'
      : 'settings-update-flow-node';
    node.className = baseClass + ' is-' + String(stateName || 'idle');
  }
  text('update-flow-' + name + '-state', label || 'wartet');
}

function setUpdateConsoleState(stateName, title, subtitle) {
  const consoleNode = qs('settings-update-console');
  if (consoleNode) {
    consoleNode.className = 'settings-update-console is-' + String(stateName || 'idle');
  }
  text('update-console-title', title || 'Status wird geladen');
  text('update-console-subtitle', subtitle || 'Die Pruefung startet automatisch, sobald diese Seite geoeffnet wird.');
}

function setUpdateAutoMode(enabled) {
  const label = enabled ? 'AUTO AKTIV' : 'AUTO AUS';
  text('update-auto-mode', label);
  const node = qs('update-auto-mode');
  if (node) {
    node.className = 'settings-update-mode ' + (enabled ? 'is-on' : 'is-off');
  }
}

function stopArtifactRefreshPolling() {
  if (artifactRefreshPollTimer) {
    window.clearTimeout(artifactRefreshPollTimer);
    artifactRefreshPollTimer = 0;
  }
}

function scheduleArtifactRefreshPolling() {
  stopArtifactRefreshPolling();
  if (updateStatusStreamActive) {
    return;
  }
  artifactRefreshPollTimer = window.setTimeout(() => {
    loadArtifactStatus({ silent: true });
  }, 5000);
}

function setUpdateLiveState(stateName, label) {
  const node = qs('update-live-state');
  if (!node) {
    return;
  }
  node.className = 'settings-update-mode is-' + String(stateName || 'off');
  node.textContent = label || 'LIVE AUS';
}

function stopUpdateStatusStream() {
  updateStatusStreamActive = false;
  if (updateStatusEventSource) {
    updateStatusEventSource.close();
    updateStatusEventSource = null;
  }
  if (updateStatusReconnectTimer) {
    window.clearTimeout(updateStatusReconnectTimer);
    updateStatusReconnectTimer = 0;
  }
  setUpdateLiveState('off', 'LIVE AUS');
}

function scheduleUpdateStatusReconnect() {
  if (updateStatusReconnectTimer || String(state.activePanel || '') !== 'settings_updates') {
    return;
  }
  updateStatusReconnectTimer = window.setTimeout(() => {
    updateStatusReconnectTimer = 0;
    if (String(state.activePanel || '') === 'settings_updates') {
      loadSettingsUpdates({ silent: true, skipStreamStart: true });
      startUpdateStatusStream();
    }
  }, 10000);
}

function renderUpdateStreamPayload(payload) {
  if (!payload || typeof payload !== 'object') {
    return;
  }
  if (payload.repo_auto_update) {
    latestRepoUpdateStatus = payload.repo_auto_update;
    renderRepoUpdateStatus(payload.repo_auto_update);
  }
  if (payload.artifacts) {
    renderArtifactStatus(payload.artifacts);
  }
}

function startUpdateStatusStream() {
  if (typeof EventSource !== 'function') {
    setUpdateLiveState('off', 'LIVE FALLBACK');
    scheduleArtifactRefreshPolling();
    return;
  }
  if (updateStatusEventSource) {
    return;
  }
  const streamUrl = new URL(apiBase() + '/settings/updates/stream', window.location.origin);
  if (state.token) {
    streamUrl.searchParams.set('access_token', state.token);
  }
  updateStatusStreamActive = true;
  setUpdateLiveState('on', 'LIVE SSE');
  const source = new EventSource(streamUrl.toString());
  updateStatusEventSource = source;
  source.addEventListener('hello', () => {
    setUpdateLiveState('on', 'LIVE SSE');
  });
  source.addEventListener('updates', (event) => {
    try {
      renderUpdateStreamPayload(JSON.parse(event.data || '{}'));
      setUpdateLiveState('on', 'LIVE SSE');
    } catch (error) {
      void error;
    }
  });
  source.addEventListener('done', () => {
    if (updateStatusEventSource === source) {
      updateStatusEventSource = null;
      source.close();
      scheduleUpdateStatusReconnect();
    }
  });
  source.addEventListener('error', (event) => {
    void event;
    if (updateStatusEventSource === source) {
      updateStatusEventSource = null;
      updateStatusStreamActive = false;
      source.close();
      setUpdateLiveState('warn', 'LIVE RECONNECT');
      scheduleUpdateStatusReconnect();
    }
  });
}

export function configureSettings(nextHooks) {
  Object.assign(settingsHooks, nextHooks || {});
}

export function isAdminRole() {
  const role = (state.user && state.user.role) ? String(state.user.role).toLowerCase() : '';
  return role === 'admin' || role === 'superadmin';
}

export function updateSettingsVisibility() {
  const show = isAdminRole();
  document.querySelectorAll('.sidebar-admin-item, .admin-group').forEach(item => {
    item.hidden = !show;
  });
  if (!show) {
    lastSettingsVisibilityPanel = '';
    return;
  }
  const activePanel = String(state.activePanel || '');
  if (activePanel.indexOf('settings_') === 0 && activePanel !== lastSettingsVisibilityPanel) {
    lastSettingsVisibilityPanel = activePanel;
    window.setTimeout(() => {
      if (String(state.activePanel || '') === activePanel) {
        loadSettingsForPanel(activePanel);
      }
    }, 0);
  }
}

export function loadSettingsGeneral() {
  return request('/settings/general').then((data) => {
    if (qs('sg-server-name')) { qs('sg-server-name').value = data.server_name || ''; }
    if (qs('sg-hostname')) { qs('sg-hostname').value = data.hostname || ''; }
    if (qs('sg-timezone')) { qs('sg-timezone').value = data.timezone || ''; }
    if (qs('sg-public-url')) { qs('sg-public-url').value = data.public_url || ''; }
  }).catch((error) => {
    settingsHooks.setBanner('Allgemein laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function saveSettingsGeneral() {
  const payload = {
    server_name: String(qs('sg-server-name') ? qs('sg-server-name').value : '').trim(),
    hostname: String(qs('sg-hostname') ? qs('sg-hostname').value : '').trim(),
    timezone: String(qs('sg-timezone') ? qs('sg-timezone').value : '').trim(),
    public_url: String(qs('sg-public-url') ? qs('sg-public-url').value : '').trim()
  };
  return request('/settings/general', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Allgemeine Einstellungen gespeichert.', 'info');
      loadSettingsGeneral();
    } else {
      settingsHooks.setBanner('Fehler: ' + (data.errors || []).join(', '), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function loadSettingsSecurity() {
  return request('/settings/security').then((data) => {
    const tls = data.tls || {};
    text('tls-domain', tls.domain || '(nicht konfiguriert)');
    text('tls-provider', tls.provider || 'self-signed');
    text('tls-cert-exists', tls.certificate_exists ? 'Ja' : 'Nein');
    text('tls-nginx-active', tls.nginx_tls_enabled ? 'Ja' : 'Nein');
    if (qs('tls-req-domain') && tls.domain) { qs('tls-req-domain').value = tls.domain; }
    if (qs('tls-req-email') && tls.email) { qs('tls-req-email').value = tls.email; }
    const passwordPolicy = data.password_policy || {};
    if (qs('sec-pw-min-length')) { qs('sec-pw-min-length').value = passwordPolicy.min_length || 8; }
    const session = data.session || {};
    if (qs('sec-session-idle')) { qs('sec-session-idle').value = session.idle_timeout_minutes || 30; }
    if (qs('sec-session-max')) { qs('sec-session-max').value = session.max_sessions_per_user || 5; }
  }).catch((error) => {
    settingsHooks.setBanner('Sicherheit laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function saveSettingsSecurity() {
  const payload = {
    password_policy: {
      min_length: Number(qs('sec-pw-min-length') ? qs('sec-pw-min-length').value : 8)
    },
    session: {
      idle_timeout_minutes: Number(qs('sec-session-idle') ? qs('sec-session-idle').value : 30),
      max_sessions_per_user: Number(qs('sec-session-max') ? qs('sec-session-max').value : 5)
    }
  };
  return request('/settings/security', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Sicherheitseinstellungen gespeichert.', 'info');
    } else {
      settingsHooks.setBanner('Fehler: ' + (data.errors || []).join(', '), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function requestLetsEncrypt() {
  const domain = String(qs('tls-req-domain') ? qs('tls-req-domain').value : '').trim();
  const email = String(qs('tls-req-email') ? qs('tls-req-email').value : '').trim();
  if (!domain || !email) {
    settingsHooks.setBanner('Domain und E-Mail sind erforderlich.', 'warn');
    return;
  }
  settingsHooks.setBanner('Let\'s Encrypt Zertifikat wird angefordert...', 'info');
  request('/settings/security/tls/letsencrypt', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ domain, email }),
    __timeoutMs: 180000
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Zertifikat erfolgreich erstellt fuer ' + escapeHtml(domain), 'info');
      window.setTimeout(() => {
        loadSettingsSecurity().catch((error) => {
          settingsHooks.setBanner('TLS-Status-Refresh nach Zertifikatswechsel fehlgeschlagen: ' + error.message, 'warn');
        });
      }, 1500);
    } else {
      settingsHooks.setBanner('Let\'s Encrypt fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannter Fehler'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Let\'s Encrypt Fehler: ' + error.message, 'warn');
  });
}

export function loadSettingsFirewall() {
  return request('/settings/firewall').then((data) => {
    const active = Boolean(data.active);
    const serviceActive = Boolean(data.service_active);
    text('fw-status', active ? 'AKTIV' : 'INAKTIV');
    text('fw-console-title', active ? 'Beagle Guard aktiv' : 'Beagle Guard inaktiv');
    text('fw-console-subtitle', active
      ? 'Host-Ingress und VM-Forwarding laufen ueber die nftables-Baseline.'
      : 'Die Baseline ist nicht aktiv. Anwenden aktiviert nftables und schreibt die Guard-Regeln.');
    text('fw-guard-state', active ? 'aktiv' : 'aus');
    text('fw-engine', data.engine || 'nftables');
    text('fw-service-state', serviceActive ? 'active' : 'inactive');
    text('fw-host-state', active ? '22/80/443' : 'offen');
    text('fw-cluster-state', active ? 'peer-only' : 'ungefiltert');
    text('fw-vm-state', active ? 'egress + DNAT' : 'ungefiltert');
    text('fw-raw-status', data.raw_status || 'Keine nftables-Ausgabe vorhanden.');

    const statusEl = qs('fw-status');
    if (statusEl) {
      statusEl.classList.toggle('is-on', active);
      statusEl.classList.toggle('is-off', !active);
    }
    const consoleEl = qs('settings-firewall-console');
    if (consoleEl) {
      consoleEl.classList.toggle('is-good', active);
      consoleEl.classList.toggle('is-warn', !active);
      consoleEl.classList.remove('is-error', 'is-checking');
    }
    const pulse = qs('settings-firewall-pulse');
    if (pulse) {
      pulse.classList.toggle('is-good', active);
      pulse.classList.toggle('is-warn', !active);
      pulse.classList.remove('is-running', 'is-error');
      const small = pulse.querySelector('small');
      if (small) { small.textContent = active ? 'Geschuetzt' : 'Aus'; }
    }
    [
      ['fw-flow-host', active],
      ['fw-flow-cluster', active],
      ['fw-flow-vm', active]
    ].forEach(([id, ok]) => {
      const node = qs(id);
      if (!node) { return; }
      node.classList.toggle('is-good', Boolean(ok));
      node.classList.toggle('is-warn', !ok);
      node.classList.remove('is-idle', 'is-running', 'is-error');
    });

    const tbody = qs('fw-rules-body');
    if (!tbody) {
      return;
    }
    const rules = Array.isArray(data.rules) ? data.rules : [];
    text('fw-rule-count', String(rules.length));
    if (!rules.length) {
      tbody.innerHTML = '<tr><td colspan="3" class="empty-cell">Keine Regeln vorhanden.</td></tr>';
      return;
    }
    tbody.innerHTML = rules.map((rule) => {
      const managed = Boolean(rule.managed);
      const action = managed
        ? '<span class="pill muted">Standard</span>'
        : '<button class="button danger small fw-delete-rule" data-rule-num="' + escapeHtml(rule.number) + '">Loeschen</button>';
      return '<tr><td>' + escapeHtml(rule.number) + '</td><td>' + escapeHtml(rule.rule) + '</td><td>' + action + '</td></tr>';
    }).join('');
  }).catch((error) => {
    settingsHooks.setBanner('Firewall laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function firewallAction(action, extra) {
  const payload = Object.assign({ action }, extra || {});
  return request('/settings/firewall', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Firewall-Aktion erfolgreich.', 'info');
      loadSettingsFirewall();
    } else {
      settingsHooks.setBanner('Firewall-Fehler: ' + (data.errors || []).join(', '), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Firewall-Fehler: ' + error.message, 'warn');
  });
}

export function loadSettingsNetwork() {
  return request('/settings/network').then((data) => {
    const tbody = qs('net-interfaces-body');
    if (tbody) {
      const interfaces = data.interfaces || [];
      if (!interfaces.length) {
        tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Keine Schnittstellen.</td></tr>';
      } else {
        tbody.innerHTML = interfaces.map((iface) => {
          const addrs = (iface.addresses || []).map((addr) => {
            return escapeHtml(addr.address + '/' + addr.prefix);
          }).join(', ');
          return '<tr><td>' + escapeHtml(iface.name) + '</td><td>' + escapeHtml(iface.state) + '</td><td><code>' + escapeHtml(iface.mac) + '</code></td><td>' + (addrs || '—') + '</td></tr>';
        }).join('');
      }
    }
    text('net-dns-current', (data.dns_servers || []).join(', ') || '—');
    text('net-gateway', data.default_gateway || '—');
    if (qs('net-dns-input')) {
      qs('net-dns-input').value = (data.dns_servers || []).join(', ');
    }
    loadIpamZones();
  }).catch((error) => {
    settingsHooks.setBanner('Netzwerk laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function loadIpamZones() {
  return request('/network/ipam/zones').then((data) => {
    const select = document.getElementById('ipam-zone-select');
    if (!select) { return; }
    const zones = data.zones || {};
    const zoneIds = Object.keys(zones);
    const current = select.value;
    select.innerHTML = '<option value="">— Zone wählen —</option>' +
      zoneIds.map((zid) => {
        const info = zones[zid];
        const label = escapeHtml(zid) + ' (' + escapeHtml(info.subnet || '') + ')';
        return '<option value="' + escapeHtml(zid) + '">' + label + '</option>';
      }).join('');
    if (current && zoneIds.includes(current)) {
      select.value = current;
      loadIpamLeases(current);
    } else {
      const tbody = qs('ipam-leases-body');
      if (tbody) { tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Zone wählen.</td></tr>'; }
    }
  }).catch((error) => {
    settingsHooks.setBanner('IPAM-Zonen laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function loadIpamLeases(zoneId) {
  if (!zoneId) { return Promise.resolve(); }
  return request('/network/ipam/zones/' + encodeURIComponent(zoneId) + '/leases').then((data) => {
    const tbody = qs('ipam-leases-body');
    if (!tbody) { return; }
    const leases = data.leases || [];
    if (!leases.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Keine Leases in dieser Zone.</td></tr>';
      return;
    }
    tbody.innerHTML = leases.map((lease) => {
      const typ = lease.static ? '<span class="badge badge-ok">statisch</span>' : 'dynamisch';
      const expires = lease.expires_at ? escapeHtml(lease.expires_at.slice(0, 19).replace('T', ' ')) : '—';
      return '<tr>' +
        '<td><code>' + escapeHtml(lease.ip_address || '—') + '</code></td>' +
        '<td><code>' + escapeHtml(lease.mac_address || '—') + '</code></td>' +
        '<td>' + escapeHtml(String(lease.vm_id || '—')) + '</td>' +
        '<td>' + escapeHtml(lease.hostname || '—') + '</td>' +
        '<td>' + typ + '</td>' +
        '<td>' + expires + '</td>' +
      '</tr>';
    }).join('');
  }).catch((error) => {
    settingsHooks.setBanner('IPAM-Leases laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function saveNetworkDns() {
  const raw = String(qs('net-dns-input') ? qs('net-dns-input').value : '').trim();
  const servers = raw.split(/[,\s]+/).filter((server) => server.length > 0);
  return request('/settings/network/dns', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dns_servers: servers })
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('DNS-Einstellungen gespeichert.', 'info');
      loadSettingsNetwork();
    } else {
      settingsHooks.setBanner('DNS-Fehler: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('DNS speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function loadSettingsServices() {
  return request('/settings/services').then((data) => {
    const tbody = qs('svc-body');
    if (!tbody) {
      return;
    }
    const services = data.services || [];
    if (!services.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Keine Dienste.</td></tr>';
      return;
    }
    tbody.innerHTML = services.map((service) => {
      const statusClass = service.status === 'active' ? 'badge-ok' : 'badge-warn';
      return '<tr><td>' + escapeHtml(service.name) + '</td><td><span class="badge ' + statusClass + '">' + escapeHtml(service.status) + '</span></td><td>' + escapeHtml(service.enabled) + '</td><td><button class="button ghost small svc-restart-btn" data-svc="' + escapeHtml(service.name) + '">Neustarten</button></td></tr>';
    }).join('');
  }).catch((error) => {
    settingsHooks.setBanner('Dienste laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function restartService(name) {
  return request('/settings/services/' + encodeURIComponent(name) + '/restart', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({})
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Dienst "' + escapeHtml(name) + '" neugestartet. Status: ' + escapeHtml(data.status), 'info');
      loadSettingsServices();
    } else {
      settingsHooks.setBanner('Neustart fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Neustart-Fehler: ' + error.message, 'warn');
  });
}

export function loadSettingsUpdates(options) {
  const silent = Boolean(options && options.silent);
  const skipStreamStart = Boolean(options && options.skipStreamStart);
  if (!skipStreamStart) {
    startUpdateStatusStream();
  }
  if (!silent) {
    settingsHooks.setBanner('Suche nach Updates...', 'info');
  }
  setUpdateConsoleState('checking', 'Live-Pruefung laeuft', 'Der Server fragt Systempakete ab; Repo und Artefakte laufen per SSE live weiter.');
  setUpdateFlowStep('packages', 'running', 'fragt an');
  setUpdateFlowStep('repo', 'running', 'fragt an');
  setUpdateFlowStep('artifacts', 'running', 'fragt an');
  if (!updateStatusStreamActive) {
    loadArtifactStatus({ silent: true });
  }
  return request('/settings/updates', { __timeoutMs: 60000 }).then((data) => {
    const packageCount = Number(data.upgradable_count || 0);
    const autoEnabled = Boolean(data && data.repo_auto_update && data.repo_auto_update.config && data.repo_auto_update.config.enabled);
    text('upd-count', String(packageCount));
    text('upd-source', String(data.source || 'apt').toUpperCase());
    const policyMessage = qs('upd-policy-message');
    if (policyMessage) {
      policyMessage.textContent = autoEnabled
        ? 'Systemupdates koennen sofort manuell gestartet werden und werden bei aktiver Vollautomatik regelmaessig im Hintergrund installiert.'
        : 'Systemupdates koennen hier sofort manuell gestartet werden. Mit Vollautomatik werden sie ausserdem regelmaessig im Hintergrund installiert.';
      policyMessage.className = 'settings-update-status-banner subtle';
    }
    const updateSummary = qs('upd-summary-message');
    if (updateSummary) {
      if (packageCount <= 0) {
        updateSummary.textContent = 'Der Server ist aktuell. Momentan sind keine neuen Betriebssystem-Updates noetig.';
        updateSummary.className = 'banner info';
      } else if (packageCount === 1) {
        updateSummary.textContent = autoEnabled
          ? 'Es ist 1 Betriebssystem-Update verfuegbar. Die Vollautomatik installiert es im Hintergrund; per Klick kannst du es sofort anstossen.'
          : 'Es ist 1 Betriebssystem-Update verfuegbar. Per Klick kannst du die Installation sofort starten.';
        updateSummary.className = 'banner warn';
      } else {
        updateSummary.textContent = autoEnabled
          ? 'Es sind ' + String(packageCount) + ' Betriebssystem-Updates verfuegbar. Die Vollautomatik installiert sie im Hintergrund; per Klick kannst du sofort starten.'
          : 'Es sind ' + String(packageCount) + ' Betriebssystem-Updates verfuegbar. Per Klick kannst du die Installation sofort starten.';
        updateSummary.className = 'banner warn';
      }
    }
    const tbody = qs('upd-packages-body');
    if (!tbody) {
      return;
    }
    const packages = data.upgradable || [];
    if (!packages.length) {
      tbody.innerHTML = '<tr><td colspan="2" class="empty-cell">System ist aktuell.</td></tr>';
      setUpdateFlowStep('packages', 'good', 'aktuell');
      if (!silent) {
        settingsHooks.setBanner('Systempakete sind aktuell.', 'info');
      }
      renderRepoUpdateStatus(data.repo_auto_update || {});
      return;
    }
    setUpdateFlowStep('packages', 'warn', String(packages.length) + ' offen');
    tbody.innerHTML = packages.map((pkg) => {
      return '<tr><td>' + escapeHtml(pkg.package) + '</td><td><code>' + escapeHtml(pkg.line) + '</code></td></tr>';
    }).join('');
    renderRepoUpdateStatus(data.repo_auto_update || {});
    if (!silent) {
      settingsHooks.setBanner(packages.length + ' Paket-Update(s) verfuegbar.', 'info');
    }
  }).catch((error) => {
    setUpdateConsoleState('error', 'Update-Pruefung fehlgeschlagen', error.message);
    setUpdateFlowStep('packages', 'error', 'Fehler');
    if (!silent) {
      settingsHooks.setBanner('Update-Check fehlgeschlagen: ' + error.message, 'warn');
    }
  });
}

function renderRepoUpdateStatus(data) {
  const repoData = data || {};
  const config = repoData.config || {};
  const status = repoData.status || {};
  const services = repoData.services || {};
  const enabled = Boolean(config.enabled);
  const healthy = String(status.state || '') === 'healthy';
  const channel = normalizeUpdateChannel(config.channel || status.channel || 'stable');
  const installedVersion = formatProductVersion(status.installed_version || '');
  const remoteVersion = formatProductVersion(status.remote_version || '');
  const targetVersion = formatProductVersion(status.target_version || status.remote_version || '');
  const targetLabel = targetVersion || shortCommit(status.target_commit || status.remote_commit);
  const position = describeRepoUpdatePosition(config, status, installedVersion, targetVersion);
  setUpdateAutoMode(enabled);
  text('repo-update-state', String(status.state || (config.enabled ? 'unknown' : 'disabled')));
  text('repo-update-checked', formatDate(status.checked_at || ''));
  text('repo-update-last-update', formatDate(status.last_update_at || ''));
  text('repo-update-available', status.update_available ? 'Ja' : 'Nein');
  text('repo-update-current', installedVersion);
  text('update-center-installed-version', installedVersion);
  text('repo-update-target', targetLabel);
  text('repo-update-position', position.label);
  text('update-center-position', position.shortLabel);
  text('repo-update-current-commit', shortCommit(status.current_commit));
  text('repo-update-remote-version', remoteVersion);
  text('update-center-remote-version', targetLabel);
  text('repo-update-remote', shortCommit(status.remote_commit));
  text('repo-update-stable-ref', String(status.stable_ref || '—') + (status.stable_version ? ' / ' + formatProductVersion(status.stable_version) : ''));
  text('repo-update-rolling-ref', shortCommit(status.rolling_commit) + (status.rolling_version ? ' / ' + formatProductVersion(status.rolling_version) : ''));
  text('repo-update-service', String(services['beagle-repo-auto-update.service'] || 'unknown'));
  text('repo-update-timer', String(services['beagle-repo-auto-update.timer'] || 'unknown'));
  const advisory = qs('repo-update-channel-advisory');
  if (advisory) {
    advisory.textContent = position.advisory;
    advisory.className = 'repo-channel-advisory is-' + String(position.className || 'subtle');
  }
  const message = qs('repo-update-message');
  if (message) {
    message.textContent = String(status.message || (config.enabled ? 'Noch nicht geprueft.' : 'Repo-Auto-Update ist deaktiviert.'));
    message.className = 'banner ' + (
      status.state === 'healthy' ? 'info' :
        status.state === 'updating' ? 'info' :
          status.state === 'error' ? 'warn' :
            status.update_available ? 'warn' : 'subtle'
    );
  }
  const simpleMessage = qs('repo-update-simple-message');
  if (simpleMessage) {
    if (!enabled) {
      simpleMessage.textContent = 'Automatische Beagle-Updates sind ausgeschaltet. Updates muessen dann manuell angestossen werden.';
      simpleMessage.className = 'banner subtle';
    } else if (status.stable_channel_holding) {
      simpleMessage.textContent = position.message;
      simpleMessage.className = 'banner warn';
    } else if (healthy && !status.update_available) {
      simpleMessage.textContent = 'Automatische Beagle-Updates sind aktiv. Ist-Stand ' + installedVersion + ', Ziel ' + (targetLabel || '—') + ': ' + position.label + '.';
      simpleMessage.className = 'banner info';
    } else if (status.state === 'updating') {
      simpleMessage.textContent = 'Der Server verarbeitet gerade ein Beagle-Update aus GitHub.';
      simpleMessage.className = 'banner info';
    } else if (status.update_available) {
      simpleMessage.textContent = position.message;
      simpleMessage.className = 'banner warn';
    } else if (status.state === 'error') {
      simpleMessage.textContent = 'Die automatische GitHub-Pruefung braucht Aufmerksamkeit. Details stehen unten im Status.';
      simpleMessage.className = 'banner warn';
    } else {
      simpleMessage.textContent = 'Automatische Beagle-Updates sind aktiv. Der naechste GitHub-Check erfolgt im Hintergrund.';
      simpleMessage.className = 'banner subtle';
    }
  }
  if (status.state === 'error') {
    setUpdateFlowStep('repo', 'error', 'Fehler');
  } else if (status.state === 'updating') {
    setUpdateFlowStep('repo', 'running', 'installiert');
  } else if (status.stable_channel_holding) {
    setUpdateFlowStep('repo', 'warn', position.flow);
  } else if (status.update_available) {
    setUpdateFlowStep('repo', 'warn', position.flow);
  } else if (healthy) {
    setUpdateFlowStep('repo', 'good', 'aktuell');
  } else if (!enabled) {
    setUpdateFlowStep('repo', 'idle', 'Auto aus');
  } else {
    setUpdateFlowStep('repo', 'idle', 'wartet');
  }
  const packageCount = Number(qs('upd-count') ? qs('upd-count').textContent : 0) || 0;
  const artifactReady = String(qs('artifact-ready') ? qs('artifact-ready').textContent : '').toLowerCase() === 'ja';
  if (status.state === 'error') {
    setUpdateConsoleState('error', 'Automatik braucht Aufmerksamkeit', String(status.message || 'Der GitHub-Check ist fehlgeschlagen.'));
  } else if (status.stable_channel_holding) {
    setUpdateConsoleState('warn', 'Stable wartet auf Release', position.message);
  } else if (packageCount > 0 || status.update_available) {
    setUpdateConsoleState('warn', 'Updates verfuegbar', 'Ein Teil des Systems kann aktualisiert werden.');
  } else if (healthy && artifactReady) {
    setUpdateConsoleState('good', 'Alles aktuell', enabled ? 'Vollautomatik ist aktiv und die Downloads sind bereit.' : 'Der Server ist aktuell. Die Vollautomatik ist ausgeschaltet.');
  } else {
    setUpdateConsoleState('checking', 'Status wird zusammengefuehrt', 'Der Server prueft noch die Download-Artefakte.');
  }
  if (qs('repo-update-enabled')) {
    qs('repo-update-enabled').checked = Boolean(config.enabled);
  }
  if (qs('repo-update-url')) {
    qs('repo-update-url').value = String(config.repo_url || 'https://github.com/meinzeug/beagle-os.git');
  }
  if (qs('repo-update-branch')) {
    qs('repo-update-branch').value = String(config.branch || 'main');
  }
  setRepoUpdateChannel(channel);
  if (advisory) {
    advisory.textContent = position.advisory;
    advisory.className = 'repo-channel-advisory is-' + String(position.className || 'subtle');
  }
  if (qs('repo-update-interval')) {
    qs('repo-update-interval').value = String(config.interval_minutes || 1);
  }
}

function formatProductVersion(value) {
  const normalized = String(value || '').trim();
  if (!normalized) {
    return '—';
  }
  return normalized.startsWith('v') ? normalized : ('v' + normalized);
}

function renderArtifactStatus(data) {
  latestArtifactStatus = data || {};
  const artifacts = Array.isArray(data && data.artifacts) ? data.artifacts : [];
  const missing = Array.isArray(data && data.missing) ? data.missing : [];
  const refreshStatus = data && data.refresh_status ? data.refresh_status : {};
  const buildActivity = data && data.build_activity
    ? data.build_activity
    : (refreshStatus && refreshStatus.build_activity ? refreshStatus.build_activity : {});
  const preflight = data && data.preflight ? data.preflight : {};
  const publishGate = data && data.publish_gate ? data.publish_gate : {};
  const primaryStatus = data && data.primary_status ? data.primary_status : {};
  const links = data && data.links ? data.links : {};
  const watchdog = data && data.watchdog ? data.watchdog : {};
  const watchdogConfig = watchdog && watchdog.config ? watchdog.config : {};
  const watchdogStatus = watchdog && watchdog.status ? watchdog.status : {};
  const runningRefresh = Boolean(data && data.running_refresh);
  const missingRequired = Array.isArray(preflight.missing_required_tools) ? preflight.missing_required_tools : [];
  const missingOptional = Array.isArray(preflight.missing_optional_build_tools) ? preflight.missing_optional_build_tools : [];
  const missingLatest = Array.isArray(publishGate.missing_latest) ? publishGate.missing_latest : [];
  const missingVersioned = Array.isArray(publishGate.missing_versioned) ? publishGate.missing_versioned : [];
  const refreshState = String(refreshStatus.status || '').toLowerCase();
  const refreshResult = String(refreshStatus.last_result || refreshStatus.status || '').toLowerCase();
  const completedRefresh = !runningRefresh && (refreshState === 'ok' || refreshResult === 'ok');

  text('artifact-ready', runningRefresh ? 'Nach Build' : (data && data.ready ? 'Ja' : 'Nein'));
  text('artifact-missing-count', runningRefresh && missing.length ? 'wird gebaut' : String(missing.length));
  text('artifact-refresh-service', String((data && data.services && data.services['beagle-artifacts-refresh.service']) || 'unknown'));
  text('artifact-refresh-timer', String((data && data.services && data.services['beagle-artifacts-refresh.timer']) || 'unknown'));
  text('artifact-refresh-step', runningRefresh ? String(refreshStatus.step || '—') : 'kein Build aktiv');
  const visibleProgress = buildActivity && buildActivity.progress != null
    ? Number(buildActivity.progress)
    : Number(refreshStatus.progress);
  text('artifact-refresh-progress', runningRefresh && Number.isFinite(visibleProgress) ? (String(Math.max(0, Math.min(100, Math.round(visibleProgress)))) + '%') : '—');
  text('artifact-refresh-updated', formatDate(refreshStatus.updated_at || refreshStatus.finished_at || refreshStatus.started_at || ''));
  text('artifact-refresh-result', runningRefresh ? String(refreshStatus.status || 'aktiv') : (completedRefresh ? 'abgeschlossen' : String(refreshStatus.last_result || refreshStatus.status || '—')));
  text('artifact-build-label', runningRefresh ? 'Live-Build' : 'Build-Status');
  text('artifact-build-phase', String((runningRefresh && buildActivity && buildActivity.label) || (runningRefresh ? 'Build laeuft' : 'kein Build aktiv')));
  text('artifact-build-detail', String((runningRefresh && buildActivity && buildActivity.detail) || (runningRefresh ? 'Der Server baut gerade Artefakte. Die Details werden live aktualisiert.' : (completedRefresh ? 'Letzter Build abgeschlossen. Es laufen aktuell keine Build-Prozesse.' : 'Bereit fuer den naechsten manuellen oder automatischen Refresh.'))));
  text('artifact-build-hint', String((runningRefresh && buildActivity && buildActivity.hint) || (runningRefresh ? 'Lange ISO-/SquashFS-Builds koennen mehrere Minuten dauern.' : 'Automatische Reparatur bedeutet Bereitschaft, nicht dass gerade ein Build laeuft.')));
  text('artifact-build-elapsed', runningRefresh ? formatDurationCompact(buildActivity && buildActivity.elapsed_seconds != null ? buildActivity.elapsed_seconds : refreshStatus.duration_seconds) : '—');
  const activeProcesses = Array.isArray(buildActivity && buildActivity.active_processes) ? buildActivity.active_processes : [];
  text('artifact-build-process-count', runningRefresh ? (String(activeProcesses.length) + (activeProcesses.length === 1 ? ' Prozess' : ' Prozesse')) : '0 Prozesse');
  const buildActivityNode = qs('artifact-build-activity');
  if (buildActivityNode) {
    buildActivityNode.classList.toggle('is-running', runningRefresh);
  }
  const buildProgressBar = qs('artifact-build-progress-bar');
  if (buildProgressBar) {
    const width = runningRefresh && Number.isFinite(visibleProgress) ? Math.max(0, Math.min(100, Math.round(visibleProgress))) : 0;
    buildProgressBar.value = width;
  }
  text('artifact-preflight-free', formatBytesCompact(preflight.free_bytes || 0));
  text('artifact-preflight-deps', missingRequired.length ? ('fehlt: ' + missingRequired.join(', ')) : 'ok');
  text('artifact-preflight-service-unit', preflight.service_unit_present ? 'vorhanden' : 'fehlt');
  text('artifact-preflight-start-capable', preflight.systemd_start_capable ? 'Ja' : 'Nein');
  text('artifact-gate-missing-latest', String(missingLatest.length));
  text('artifact-gate-missing-versioned', String(missingVersioned.length));
  text('artifact-watchdog-state', String(watchdogStatus.state || (watchdogConfig.enabled ? 'unknown' : 'disabled')));
  text('artifact-watchdog-checked', formatDate(watchdogStatus.checked_at || ''));
  text('artifact-watchdog-age', formatDurationCompact(watchdogStatus.artifact_age_seconds));
  text('artifact-watchdog-reaction', watchdogConfig.auto_repair ? 'Aktiv' : 'Nur Hinweis');
  text('artifact-watchdog-timer', String((data && data.services && data.services['beagle-artifacts-watchdog.timer']) || 'unknown'));
  text('artifact-watchdog-enabled-state', watchdogConfig.enabled ? 'Ja' : 'Nein');
  text('artifact-watchdog-max-age-state', String(watchdogConfig.max_age_hours || 6) + ' h');
  if (qs('artifact-watchdog-enabled')) {
    qs('artifact-watchdog-enabled').checked = Boolean(watchdogConfig.enabled);
  }
  if (qs('artifact-watchdog-auto-repair')) {
    qs('artifact-watchdog-auto-repair').checked = Boolean(watchdogConfig.auto_repair);
  }
  if (qs('artifact-watchdog-max-age-hours')) {
    qs('artifact-watchdog-max-age-hours').value = String(watchdogConfig.max_age_hours || 6);
  }
  setArtifactLink('artifact-status-link', links.status_json);
  setArtifactLink('artifact-downloads-link', links.downloads_index);

  renderArtifactStatusFeed({ data, primaryStatus, refreshStatus, buildActivity, watchdogStatus, watchdogConfig, preflight, publishGate, missing, missingRequired, missingOptional, missingLatest, missingVersioned, runningRefresh });
  const artifactSummaryMessage = qs('artifact-summary-message');
  if (artifactSummaryMessage) {
    if (primaryStatus.message) {
      artifactSummaryMessage.textContent = String(primaryStatus.message);
      artifactSummaryMessage.className = 'banner ' + (primaryStatus.severity === 'warn' ? 'warn' : primaryStatus.severity === 'info' ? 'info' : 'subtle');
    } else if (data && data.ready && !missing.length) {
      artifactSummaryMessage.textContent = 'Alle benoetigten Downloads und Installationsdateien sind vorhanden.';
      artifactSummaryMessage.className = 'banner info';
    } else if (runningRefresh) {
      artifactSummaryMessage.textContent = 'Artefakte werden gerade neu gebaut. Fehlende Payload-/Bootstrap-Dateien sind waehrenddessen normal.';
      artifactSummaryMessage.className = 'banner info';
    } else if (missing.length) {
      artifactSummaryMessage.textContent = 'Es fehlen ' + String(missing.length) + ' wichtige Datei(en). Mit "Artefakte neu bauen/refreshen" kann der Server sie neu erstellen.';
      artifactSummaryMessage.className = 'banner warn';
    } else {
      artifactSummaryMessage.textContent = 'Der Server prueft, ob alle benoetigten Downloads und Installationsdateien vorhanden sind.';
      artifactSummaryMessage.className = 'banner subtle';
    }
  }
  const preflightMessage = qs('artifact-preflight-message');
  if (preflightMessage) {
    let preflightText = 'Host ist fuer Artifact-Refresh bereit.';
    if (runningRefresh) {
      preflightText = 'Ein Refresh laeuft bereits. Neuer Start sollte warten.';
    } else if (!preflight.service_unit_present) {
      preflightText = 'Die systemd-Unit beagle-artifacts-refresh.service fehlt.';
    } else if (missingRequired.length) {
      preflightText = 'Fehlende Pflicht-Tools: ' + missingRequired.join(', ');
    } else if (missingOptional.length) {
      preflightText = 'Optionale Build-Tools fehlen: ' + missingOptional.join(', ');
    }
    preflightMessage.textContent = preflightText;
    preflightMessage.className = 'banner ' + ((missingRequired.length || !preflight.service_unit_present) ? 'warn' : runningRefresh ? 'info' : 'subtle');
  }
  const gateMessage = qs('artifact-gate-message');
  if (gateMessage) {
    if (publishGate.public_ready) {
      gateMessage.textContent = 'Installimage/Public-Release ist freigegeben: latest-Payload und versionierte Installer sind vorhanden.';
      gateMessage.className = 'banner info';
    } else if (runningRefresh) {
      gateMessage.textContent = 'Public-Gate wartet auf den laufenden Build. Fehlende latest-Payloads oder versionierte Installer werden gerade erzeugt.';
      gateMessage.className = 'banner subtle';
    } else {
      gateMessage.textContent = 'Public-Gate blockiert. Latest fehlt: ' +
        (missingLatest.length ? missingLatest.join(', ') : '0') +
        '. Versioniert fehlt: ' +
        (missingVersioned.length ? missingVersioned.join(', ') : '0') + '.';
      gateMessage.className = 'banner warn';
    }
  }
  const watchdogMessage = qs('artifact-watchdog-message');
  if (watchdogMessage) {
    watchdogMessage.textContent = String(watchdogStatus.message || (watchdogConfig.enabled ? 'Watchdog noch nicht gelaufen.' : 'Watchdog ist deaktiviert.'));
    watchdogMessage.className = 'banner ' + (
      watchdogStatus.state === 'healthy' ? 'info' :
        watchdogStatus.state === 'repairing' ? 'info' :
          watchdogStatus.state === 'drift' ? 'warn' : 'subtle'
    );
  }
  const watchdogSimpleMessage = qs('artifact-watchdog-simple-message');
  if (watchdogSimpleMessage) {
    if (watchdogConfig.enabled && watchdogConfig.auto_repair) {
      watchdogSimpleMessage.textContent = 'Die automatische Download-Reparatur ist aktiv. Fehlende oder veraltete Dateien werden selbststaendig korrigiert.';
      watchdogSimpleMessage.className = 'banner info';
    } else if (watchdogConfig.enabled) {
      watchdogSimpleMessage.textContent = 'Die Download-Ueberwachung ist aktiv, repariert aber nicht automatisch.';
      watchdogSimpleMessage.className = 'banner warn';
    } else {
      watchdogSimpleMessage.textContent = 'Die automatische Download-Reparatur ist ausgeschaltet.';
      watchdogSimpleMessage.className = 'banner subtle';
    }
  }
  if (runningRefresh) {
    setUpdateFlowStep('artifacts', 'running', 'refresh');
  } else if (missing.length) {
    setUpdateFlowStep('artifacts', 'warn', String(missing.length) + ' fehlen');
  } else if (watchdogStatus.state === 'drift') {
    setUpdateFlowStep('artifacts', 'warn', 'Drift');
  } else if (watchdogStatus.state === 'repairing') {
    setUpdateFlowStep('artifacts', 'running', 'Reparatur');
  } else if (data && data.ready) {
    setUpdateFlowStep('artifacts', 'good', 'bereit');
  } else {
    setUpdateFlowStep('artifacts', 'idle', 'wartet');
  }
  const repoState = String(qs('repo-update-state') ? qs('repo-update-state').textContent : '');
  const packageCount = Number(qs('upd-count') ? qs('upd-count').textContent : 0) || 0;
  const repoHealthy = repoState === 'healthy';
  if (runningRefresh) {
    setUpdateConsoleState('checking', 'Build laeuft live', String((primaryStatus && primaryStatus.label) || (buildActivity && buildActivity.label) || 'Artefakte werden aktualisiert.'));
  } else if (missing.length || watchdogStatus.state === 'drift') {
    setUpdateConsoleState('warn', 'Downloads brauchen Pflege', 'Fehlende oder veraltete Dateien koennen automatisch repariert werden.');
  } else if (repoHealthy && packageCount <= 0 && data && data.ready) {
    setUpdateConsoleState('good', 'Alles aktuell', watchdogConfig.enabled && watchdogConfig.auto_repair ? 'Vollautomatik ist aktiv und alle Downloads sind bereit.' : 'Der Server ist aktuell. Die Download-Automatik ist eingeschraenkt.');
  }

  if (runningRefresh && !updateStatusStreamActive) {
    scheduleArtifactRefreshPolling();
  } else {
    stopArtifactRefreshPolling();
  }

  renderArtifactBuildModal(data);

  const tbody = qs('artifact-body');
  if (!tbody) {
    return;
  }
  if (!artifacts.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Noch keine Artefaktdaten.</td></tr>';
    return;
  }
  tbody.innerHTML = artifacts.map((item) => {
    const exists = Boolean(item && item.exists);
    const size = Number(item && item.size_bytes ? item.size_bytes : 0);
    const mtime = item && item.mtime_epoch ? formatDate(new Date(Number(item.mtime_epoch) * 1000).toISOString()) : '—';
    return (
      '<tr>' +
      '<td><code>' + escapeHtml(String(item.path || '')) + '</code></td>' +
      '<td><span class="' + (exists ? 'chip good' : 'chip bad') + '">' + (exists ? 'vorhanden' : 'fehlt') + '</span></td>' +
      '<td>' + escapeHtml(formatBytesCompact(size)) + '</td>' +
      '<td>' + escapeHtml(mtime) + '</td>' +
      '</tr>'
    );
  }).join('');
}

export function loadArtifactStatus(options) {
  const silent = Boolean(options && options.silent);
  return request('/settings/artifacts', { __timeoutMs: 30000 }).then((data) => {
    renderArtifactStatus(data);
  }).catch((error) => {
    stopArtifactRefreshPolling();
    setUpdateFlowStep('artifacts', 'error', 'Fehler');
    if (!silent) {
      settingsHooks.setBanner('Artifact-Status laden fehlgeschlagen: ' + error.message, 'warn');
    }
  });
}

export function refreshArtifacts() {
  openArtifactBuildModal();
  setButtonBusy('artifact-modal-start', true);
  setButtonBusy('artifacts-refresh-start', true);
  settingsHooks.setBanner('Artifact-Refresh wird gestartet...', 'info');
  return request('/settings/artifacts/refresh', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 60000
  }).then((data) => {
    if (data.ok) {
      renderArtifactStatus(data.artifacts || {});
      settingsHooks.setBanner('Artifact-Refresh wurde gestartet. Fortschritt wird automatisch aktualisiert.', 'info');
    } else {
      settingsHooks.setBanner('Artifact-Refresh fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Artifact-Refresh Fehler: ' + error.message, 'warn');
  }).finally(() => {
    setButtonBusy('artifact-modal-start', false);
    setButtonBusy('artifacts-refresh-start', false);
  });
}

export function stopArtifactBuild() {
  openArtifactBuildModal();
  setButtonBusy('artifact-modal-stop', true);
  settingsHooks.setBanner('Artifact-Build wird gestoppt...', 'info');
  return request('/settings/artifacts/stop', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 90000
  }).then((data) => {
    if (data.ok) {
      renderArtifactStatus(data.artifacts || {});
      settingsHooks.setBanner('Artifact-Build wurde gestoppt. Das Modal bleibt offen.', 'info');
    } else {
      settingsHooks.setBanner('Artifact-Build stoppen fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Artifact-Build Stop-Fehler: ' + error.message, 'warn');
  }).finally(() => {
    setButtonBusy('artifact-modal-stop', false);
  });
}

export function restartArtifactBuild() {
  openArtifactBuildModal();
  setButtonBusy('artifact-modal-restart', true);
  settingsHooks.setBanner('Artifact-Build wird sauber neu gestartet...', 'info');
  return request('/settings/artifacts/restart', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 120000
  }).then((data) => {
    if (data.ok) {
      renderArtifactStatus(data.artifacts || {});
      settingsHooks.setBanner('Artifact-Build wurde neu gestartet. Fortschritt kommt live per SSE.', 'info');
    } else {
      settingsHooks.setBanner('Artifact-Build Restart fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Artifact-Build Restart-Fehler: ' + error.message, 'warn');
  }).finally(() => {
    setButtonBusy('artifact-modal-restart', false);
  });
}

export function saveArtifactWatchdog() {
  const enabled = Boolean(qs('artifact-watchdog-enabled') && qs('artifact-watchdog-enabled').checked);
  const autoRepairInput = qs('artifact-watchdog-auto-repair');
  const payload = {
    enabled,
    auto_repair: enabled && (autoRepairInput ? Boolean(autoRepairInput.checked) : true),
    max_age_hours: Number(qs('artifact-watchdog-max-age-hours') ? qs('artifact-watchdog-max-age-hours').value : 6) || 6
  };
  settingsHooks.setBanner('Watchdog-Einstellungen werden gespeichert...', 'info');
  return request('/settings/artifacts/watchdog', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    __timeoutMs: 30000
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Die automatische Download-Ueberwachung wurde gespeichert.', 'info');
      return loadArtifactStatus({ silent: true });
    }
    settingsHooks.setBanner('Watchdog konnte nicht gespeichert werden: ' + escapeHtml((data.errors || []).join(', ') || data.error || 'Unbekannt'), 'warn');
  }).catch((error) => {
    settingsHooks.setBanner('Watchdog speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function runArtifactWatchdog() {
  settingsHooks.setBanner('Die Download-Ueberwachung startet...', 'info');
  return request('/settings/artifacts/watchdog/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 30000
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Artifact-Watchdog gestartet. Status wird aktualisiert.', 'info');
      return loadArtifactStatus({ silent: true });
    }
    settingsHooks.setBanner('Artifact-Watchdog fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
  }).catch((error) => {
    settingsHooks.setBanner('Artifact-Watchdog Fehler: ' + error.message, 'warn');
  });
}

export function enableFullAutoMaintenance() {
  settingsHooks.setBanner('Vollautomatik wird aktiviert. Repo-, Artefakt- und Systemupdates werden vorbereitet...', 'info');
  return request('/settings/maintenance/auto-enable', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 60000
  })
    .then(() => Promise.all([loadSettingsUpdates(), loadArtifactStatus({ silent: true })]))
    .then(() => {
      settingsHooks.setBanner('Vollautomatik aktiv: Repo-Checks, Artefakt-Reparatur und Systemupdates laufen jetzt automatisch.', 'info');
    })
    .catch((error) => {
      settingsHooks.setBanner('Vollautomatik konnte nicht vollstaendig aktiviert werden: ' + error.message, 'warn');
    });
}

export function disableFullAutoMaintenance() {
  settingsHooks.setBanner('Vollautomatik wird deaktiviert...', 'info');
  const repoPayload = {
    enabled: false,
    repo_url: String(qs('repo-update-url') ? qs('repo-update-url').value : 'https://github.com/meinzeug/beagle-os.git').trim(),
    branch: String(qs('repo-update-branch') ? qs('repo-update-branch').value : 'main').trim(),
    channel: normalizeUpdateChannel(qs('repo-update-channel') ? qs('repo-update-channel').value : 'stable'),
    interval_minutes: Number(qs('repo-update-interval') ? qs('repo-update-interval').value : 1) || 1
  };
  const watchdogPayload = {
    enabled: false,
    auto_repair: false,
    max_age_hours: 6
  };
  return request('/settings/updates/repo-auto', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(repoPayload),
    __timeoutMs: 30000
  }).then((repoData) => {
    if (!repoData.ok) {
      throw new Error((repoData.errors || []).join(', ') || repoData.error || 'Repo-Auto-Update konnte nicht deaktiviert werden');
    }
    return request('/settings/artifacts/watchdog', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(watchdogPayload),
      __timeoutMs: 30000
    });
  }).then((watchdogData) => {
    if (!watchdogData.ok) {
      throw new Error((watchdogData.errors || []).join(', ') || watchdogData.error || 'Artifact-Watchdog konnte nicht deaktiviert werden');
    }
    if (qs('repo-update-enabled')) {
      qs('repo-update-enabled').checked = false;
    }
    if (qs('artifact-watchdog-enabled')) {
      qs('artifact-watchdog-enabled').checked = false;
    }
    settingsHooks.setBanner('Vollautomatik deaktiviert. Repo-Updates und Download-Reparaturen laufen nicht mehr automatisch.', 'info');
    return Promise.all([loadSettingsUpdates(), loadArtifactStatus({ silent: true })]);
  }).catch((error) => {
    settingsHooks.setBanner('Vollautomatik konnte nicht deaktiviert werden: ' + error.message, 'warn');
  });
}

export function runFullMaintenanceNow() {
  settingsHooks.setBanner('Komplettpflege wird gestartet...', 'info');
  return request('/settings/maintenance/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 120000
  })
    .then(() => Promise.all([loadSettingsUpdates(), loadArtifactStatus({ silent: true })]))
    .then(() => {
      settingsHooks.setBanner('Komplettpflege gestartet. Status wird automatisch aktualisiert.', 'info');
    })
    .catch((error) => {
      settingsHooks.setBanner('Komplettpflege fehlgeschlagen: ' + error.message, 'warn');
    });
}

export function applyUpdates() {
  if (!window.confirm('Alle verfuegbaren Updates jetzt installieren?')) {
    return;
  }
  settingsHooks.setBanner('Systemupdates werden gestartet...', 'info');
  request('/settings/updates/apply', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 600000
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Systemupdate-Installation wurde gestartet. Der Status aktualisiert sich automatisch.', 'info');
      loadSettingsUpdates();
    } else {
      settingsHooks.setBanner('Update fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Update-Fehler: ' + error.message, 'warn');
  });
}

export function saveRepoAutoUpdate() {
  const enabled = Boolean(qs('repo-update-enabled') && qs('repo-update-enabled').checked);
  const payload = {
    enabled,
    repo_url: String(qs('repo-update-url') ? qs('repo-update-url').value : 'https://github.com/meinzeug/beagle-os.git').trim(),
    branch: String(qs('repo-update-branch') ? qs('repo-update-branch').value : 'main').trim(),
    channel: normalizeUpdateChannel(qs('repo-update-channel') ? qs('repo-update-channel').value : 'stable'),
    interval_minutes: Number(qs('repo-update-interval') ? qs('repo-update-interval').value : 1) || 1
  };
  const watchdogPayload = {
    enabled,
    auto_repair: enabled,
    max_age_hours: 6
  };
  settingsHooks.setBanner('Die Update-Automatik wird gespeichert...', 'info');
  return request('/settings/updates/repo-auto', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    __timeoutMs: 30000
  }).then((data) => {
    if (!data.ok) {
      settingsHooks.setBanner('Repo-Auto-Update konnte nicht gespeichert werden: ' + escapeHtml((data.errors || []).join(', ') || data.error || 'Unbekannt'), 'warn');
      return;
    }
    return request('/settings/artifacts/watchdog', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(watchdogPayload),
      __timeoutMs: 30000
    }).then((watchdogData) => {
      if (!watchdogData.ok) {
        settingsHooks.setBanner('Die Download-Automatik konnte nicht mitgezogen werden: ' + escapeHtml((watchdogData.errors || []).join(', ') || watchdogData.error || 'Unbekannt'), 'warn');
        return;
      }
      settingsHooks.setBanner(enabled
        ? 'Die volle Automatik ist aktiv: GitHub-Updates und Download-Reparaturen laufen jetzt selbststaendig.'
        : 'Die Automatik wurde ausgeschaltet. Updates und Reparaturen muessen nun manuell angestossen werden.', 'info');
      return Promise.all([loadSettingsUpdates(), loadArtifactStatus({ silent: true })]);
    });
  }).catch((error) => {
    settingsHooks.setBanner('Repo-Auto-Update speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function runRepoAutoUpdateCheck() {
  settingsHooks.setBanner('GitHub wird auf neue Beagle-Versionen geprueft...', 'info');
  return request('/settings/updates/repo-auto/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
    __timeoutMs: 30000
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Repo-Check gestartet. Status wird neu geladen.', 'info');
      return loadSettingsUpdates();
    }
    settingsHooks.setBanner('Repo-Check fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
  }).catch((error) => {
    settingsHooks.setBanner('Repo-Check Fehler: ' + error.message, 'warn');
  });
}

function backupScope() {
  const scopeType = String(qs('bak-scope-type') ? qs('bak-scope-type').value : 'pool').trim().toLowerCase();
  const scopeId = String(qs('bak-scope-id') ? qs('bak-scope-id').value : '').trim();
  if ((scopeType !== 'pool' && scopeType !== 'vm') || !scopeId) {
    return null;
  }
  return { scopeType, scopeId };
}

function backupPolicyPath(scope) {
  if (scope.scopeType === 'pool') {
    return '/backups/policies/pools/' + encodeURIComponent(scope.scopeId);
  }
  return '/backups/policies/vms/' + encodeURIComponent(scope.scopeId);
}

function renderBackupJobs(jobs) {
  const tbody = qs('bak-jobs-body');
  if (!tbody) {
    return;
  }
  if (!Array.isArray(jobs) || !jobs.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-cell">Keine Backup-Jobs vorhanden.</td></tr>';
    return;
  }
  tbody.innerHTML = jobs.map((job) => {
    const jid = escapeHtml(String(job.job_id || ''));
    const actions = job.status === 'success'
      ? '<button class="button ghost small" data-backup-restore="' + jid + '" type="button">Wiederherstellen</button> ' +
        '<button class="button ghost small" data-backup-files="' + jid + '" type="button">Dateien</button>'
      : '';
    return '<tr>' +
      '<td><code>' + jid + '</code></td>' +
      '<td>' + escapeHtml(String(job.status || '')) + '</td>' +
      '<td>' + escapeHtml(String(job.created_at || '')) + '</td>' +
      '<td>' + escapeHtml(String(job.finished_at || '')) + '</td>' +
      '<td>' + escapeHtml(String(job.archive || job.error || '')) + '</td>' +
      '<td>' + actions + '</td>' +
    '</tr>';
  }).join('');
}

function loadBackupJobs(scope) {
  const path = '/backups/jobs?scope_type=' + encodeURIComponent(scope.scopeType) + '&scope_id=' + encodeURIComponent(scope.scopeId);
  return request(path).then((data) => {
    renderBackupJobs(data.jobs || []);
  }).catch((error) => {
    settingsHooks.setBanner('Backup-Jobs laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function loadSettingsBackup() {
  const scope = backupScope();
  if (!scope) {
    settingsHooks.setBanner('Backup-Scope ungueltig: Typ und ID setzen.', 'warn');
    renderBackupJobs([]);
    return Promise.resolve();
  }
  return request(backupPolicyPath(scope)).then((data) => {
    if (qs('bak-enabled')) { qs('bak-enabled').checked = Boolean(data.enabled); }
    if (qs('bak-schedule')) { qs('bak-schedule').value = data.schedule || 'daily'; }
    if (qs('bak-retention')) { qs('bak-retention').value = data.retention_days || 7; }
    if (qs('bak-target')) { qs('bak-target').value = data.target_path || '/var/backups/beagle'; }
    const targetType = data.target_type || 'local';
    if (qs('bak-target-type')) { qs('bak-target-type').value = targetType; }
    updateBackupTargetFields(targetType);
    if (qs('bak-nfs-mount')) { qs('bak-nfs-mount').value = data.nfs_mount_point || ''; }
    if (qs('bak-s3-bucket')) { qs('bak-s3-bucket').value = data.s3_bucket || ''; }
    if (qs('bak-s3-prefix')) { qs('bak-s3-prefix').value = data.s3_prefix || 'beagle-backup/'; }
    if (qs('bak-s3-endpoint')) { qs('bak-s3-endpoint').value = data.s3_endpoint_url || ''; }
    if (qs('bak-s3-key')) { qs('bak-s3-key').value = data.s3_access_key || ''; }
    text('bak-last-run', data.last_backup || '(noch nie)');
    return loadBackupJobs(scope);
  }).catch((error) => {
    settingsHooks.setBanner('Backup laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

function updateBackupTargetFields(targetType) {
  const localDiv = document.getElementById('bak-target-local');
  const nfsDiv = document.getElementById('bak-target-nfs');
  const s3Div = document.getElementById('bak-target-s3');
  if (localDiv) { localDiv.classList.toggle('hidden', targetType !== 'local'); }
  if (nfsDiv) { nfsDiv.classList.toggle('hidden', targetType !== 'nfs'); }
  if (s3Div) { s3Div.classList.toggle('hidden', targetType !== 's3'); }
}

export function saveSettingsBackup() {
  const scope = backupScope();
  if (!scope) {
    settingsHooks.setBanner('Backup-Scope ungueltig: Typ und ID setzen.', 'warn');
    return Promise.resolve();
  }
  const targetType = qs('bak-target-type') ? qs('bak-target-type').value : 'local';
  const payload = {
    enabled: Boolean(qs('bak-enabled') && qs('bak-enabled').checked),
    schedule: String(qs('bak-schedule') ? qs('bak-schedule').value : 'daily'),
    retention_days: Number(qs('bak-retention') ? qs('bak-retention').value : 7),
    target_type: targetType,
    target_path: String(qs('bak-target') ? qs('bak-target').value : '').trim(),
    nfs_mount_point: String(qs('bak-nfs-mount') ? qs('bak-nfs-mount').value : '').trim(),
    s3_bucket: String(qs('bak-s3-bucket') ? qs('bak-s3-bucket').value : '').trim(),
    s3_prefix: String(qs('bak-s3-prefix') ? qs('bak-s3-prefix').value : 'beagle-backup/').trim(),
    s3_endpoint_url: String(qs('bak-s3-endpoint') ? qs('bak-s3-endpoint').value : '').trim(),
    s3_access_key: String(qs('bak-s3-key') ? qs('bak-s3-key').value : '').trim(),
    s3_secret_key: String(qs('bak-s3-secret') ? qs('bak-s3-secret').value : '').trim(),
    s3_encryption_key: String(qs('bak-s3-enc') ? qs('bak-s3-enc').value : '').trim(),
  };
  return request(backupPolicyPath(scope), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Backup-Einstellungen gespeichert.', 'info');
      loadSettingsBackup();
    } else {
      settingsHooks.setBanner('Backup speichern fehlgeschlagen.', 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Backup speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function runBackupNow() {
  const scope = backupScope();
  if (!scope) {
    settingsHooks.setBanner('Backup-Scope ungueltig: Typ und ID setzen.', 'warn');
    return;
  }
  settingsHooks.setBanner('Backup wird erstellt...', 'info');
  request('/backups/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope_type: scope.scopeType, scope_id: scope.scopeId })
  }).then((data) => {
    if (data.ok) {
      const job = data.job || {};
      settingsHooks.setBanner('Backup erstellt: ' + escapeHtml(String(job.archive || '')), 'info');
      loadSettingsBackup();
    } else {
      const job = data.job || {};
      settingsHooks.setBanner('Backup fehlgeschlagen: ' + escapeHtml(String(job.error || data.error || 'Unbekannt')), 'warn');
      loadSettingsBackup();
    }
  }).catch((error) => {
    settingsHooks.setBanner('Backup-Fehler: ' + error.message, 'warn');
  });
}

// ---------- Restore Modal (Schritt 4) ----------

function openRestoreModal(jobId) {
  const modal = document.getElementById('bak-restore-modal');
  if (!modal) { return; }
  document.getElementById('bak-restore-job-id').value = jobId;
  document.getElementById('bak-restore-job-label').textContent = jobId;
  document.getElementById('bak-restore-path').value = '';
  document.getElementById('bak-restore-result').innerHTML = '';
  modal.showModal ? modal.showModal() : (modal.open = true);
}

function initRestoreModal() {
  const confirmBtn = document.getElementById('bak-restore-confirm');
  const cancelBtn = document.getElementById('bak-restore-cancel');
  if (cancelBtn) {
    cancelBtn.addEventListener('click', () => {
      const modal = document.getElementById('bak-restore-modal');
      if (modal) { modal.close ? modal.close() : (modal.open = false); }
    });
  }
  if (confirmBtn) {
    confirmBtn.addEventListener('click', () => {
      const jobId = document.getElementById('bak-restore-job-id').value;
      const restorePath = document.getElementById('bak-restore-path').value.trim();
      const resultDiv = document.getElementById('bak-restore-result');
      resultDiv.textContent = 'Wiederherstellen…';
      request('/backups/' + encodeURIComponent(jobId) + '/restore', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(restorePath ? { restore_path: restorePath } : {})
      }).then((data) => {
        if (data.ok) {
          resultDiv.innerHTML = '<span class="settings-restore-result-ok">Fertig: ' + escapeHtml(String(data.restored_to || '')) + ' (' + (data.files_count || 0) + ' Dateien)</span>';
        } else {
          resultDiv.innerHTML = '<span class="settings-restore-result-error">Fehler: ' + escapeHtml(String(data.error || 'Unbekannt')) + '</span>';
        }
      }).catch((err) => { resultDiv.innerHTML = '<span class="settings-restore-result-error">Fehler: ' + escapeHtml(err.message) + '</span>'; });
    });
  }
}

// ---------- File Browser Modal (Schritt 5) ----------

function openFileBrowser(jobId) {
  const modal = document.getElementById('bak-files-modal');
  const tbody = document.getElementById('bak-files-body');
  if (!modal || !tbody) { return; }
  modal.dataset.jobId = jobId;
  text('bak-files-status', '');
  tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Lade Dateien…</td></tr>';
  modal.showModal ? modal.showModal() : (modal.open = true);
  request('/backups/' + encodeURIComponent(jobId) + '/files').then((data) => {
    if (modal.dataset.jobId !== jobId) return;
    if (!data.ok || !Array.isArray(data.files) || !data.files.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Keine Dateien gefunden.</td></tr>';
      return;
    }
    tbody.innerHTML = data.files.map((f) => {
      const dlBtn = !f.is_dir
        ? '<button type="button" class="button ghost small" data-backup-file="' + escapeHtml(f.path) + '">Herunterladen</button>'
        : '';
      return '<tr>' +
        '<td><code>' + escapeHtml(String(f.path || '')) + '</code></td>' +
        '<td>' + escapeHtml(formatBytesCompact(f.size)) + '</td>' +
        '<td>' + (f.is_dir ? 'Ordner' : 'Datei') + '</td>' +
        '<td>' + dlBtn + '</td>' +
        '</tr>';
    }).join('');
  }).catch((err) => {
    if (modal.dataset.jobId !== jobId) return;
    tbody.innerHTML = '<tr><td colspan="4" class="empty-cell">Fehler: ' + escapeHtml(err.message) + '</td></tr>';
  });
}

function initFileBrowserModal() {
  const closeBtn = document.getElementById('bak-files-close');
  if (closeBtn) {
    closeBtn.addEventListener('click', () => {
      const modal = document.getElementById('bak-files-modal');
      if (modal) { modal.close ? modal.close() : (modal.open = false); }
    });
  }
}

// ---------- Replication (Schritt 6) ----------

export function loadSettingsReplication() {
  return request('/backups/replication/config').then((data) => {
    if (qs('repl-enabled')) { qs('repl-enabled').checked = Boolean(data.enabled); }
    if (qs('repl-auto')) { qs('repl-auto').checked = Boolean(data.auto_replicate); }
    if (qs('repl-url')) { qs('repl-url').value = data.remote_url || ''; }
    const statusEl = document.getElementById('repl-status');
    if (statusEl) {
      statusEl.textContent = data.api_token_set ? 'API-Token gesetzt.' : 'Kein API-Token konfiguriert.';
    }
  }).catch((err) => {
    settingsHooks.setBanner('Replikation laden fehlgeschlagen: ' + err.message, 'warn');
  });
}

export function saveSettingsReplication() {
  const payload = {
    enabled: Boolean(qs('repl-enabled') && qs('repl-enabled').checked),
    auto_replicate: Boolean(qs('repl-auto') && qs('repl-auto').checked),
    remote_url: String(qs('repl-url') ? qs('repl-url').value : '').trim(),
  };
  const token = String(qs('repl-token') ? qs('repl-token').value : '').trim();
  if (token) { payload.api_token = token; }
  return request('/backups/replication/config', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Replikations-Einstellungen gespeichert.', 'info');
      if (qs('repl-token')) { qs('repl-token').value = ''; }
      loadSettingsReplication();
    } else {
      settingsHooks.setBanner('Replikation speichern fehlgeschlagen.', 'warn');
    }
  }).catch((err) => { settingsHooks.setBanner('Replikation-Fehler: ' + err.message, 'warn'); });
}

export function runReplicationNow() {
  // Replicate the most recent successful job
  const scope = backupScope();
  request('/backups/jobs' + (scope ? '?scope_type=' + encodeURIComponent(scope.scopeType) + '&scope_id=' + encodeURIComponent(scope.scopeId) : '')).then((data) => {
    const jobs = (data.jobs || []).filter((j) => j.status === 'success');
    if (!jobs.length) {
      settingsHooks.setBanner('Kein erfolgreicher Backup-Job vorhanden.', 'warn');
      return;
    }
    const jobId = jobs[0].job_id;
    settingsHooks.setBanner('Repliziere Job ' + escapeHtml(String(jobId)) + '…', 'info');
    return request('/backups/' + encodeURIComponent(jobId) + '/replicate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({})
    }).then((res) => {
      if (res.ok) {
        settingsHooks.setBanner('Replikation erfolgreich.', 'info');
      } else {
        settingsHooks.setBanner('Replikation fehlgeschlagen: ' + escapeHtml(String(res.error || 'Unbekannt')), 'warn');
      }
    });
  }).catch((err) => { settingsHooks.setBanner('Replikation-Fehler: ' + err.message, 'warn'); });
}

function parseWebhookEvents(raw) {
  const values = String(raw || '').split(/[\s,]+/).map((value) => value.trim().toLowerCase()).filter((value) => value.length > 0);
  return Array.from(new Set(values));
}

function resetWebhookForm() {
  if (qs('wh-url')) { qs('wh-url').value = ''; }
  if (qs('wh-events')) { qs('wh-events').value = ''; }
  if (qs('wh-secret')) { qs('wh-secret').value = ''; }
  if (qs('wh-enabled')) { qs('wh-enabled').checked = true; }
}

function renderWebhookRows() {
  const tbody = qs('wh-body');
  if (!tbody) {
    return;
  }
  if (!webhookRows.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">Keine Webhooks konfiguriert.</td></tr>';
    return;
  }
  tbody.innerHTML = webhookRows.map((hook, idx) => {
    const statusText = hook.enabled ? 'aktiv' : 'inaktiv';
    const secretText = hook.has_secret || hook.secret ? 'gesetzt' : 'fehlt';
    const lastDelivery = hook.last_delivery_at || '—';
    const title = hook.last_error ? (' title="' + escapeHtml(hook.last_error) + '"') : '';
    return '<tr>' +
      '<td><code>' + escapeHtml(hook.id || ('draft-' + String(idx + 1))) + '</code></td>' +
      '<td>' + escapeHtml(hook.url || '') + '</td>' +
      '<td>' + escapeHtml((hook.events || []).join(', ')) + '</td>' +
      '<td><span class="badge ' + (hook.enabled ? 'badge-ok' : 'badge-warn') + '">' + escapeHtml(statusText) + '</span></td>' +
      '<td>' + escapeHtml(secretText) + '</td>' +
      '<td><span' + title + '>' + escapeHtml(lastDelivery) + '</span></td>' +
      '<td>' +
        '<button class="button ghost small wh-test" data-wh-idx="' + escapeHtml(String(idx)) + '">Test</button> ' +
        '<button class="button danger small wh-delete" data-wh-idx="' + escapeHtml(String(idx)) + '">Loeschen</button>' +
      '</td>' +
    '</tr>';
  }).join('');
}

export function loadSettingsWebhooks() {
  return request('/settings/webhooks').then((data) => {
    webhookRows = Array.isArray(data.webhooks) ? data.webhooks.map((item) => ({
      id: String(item.id || '').trim(),
      url: String(item.url || '').trim(),
      events: Array.isArray(item.events) ? item.events.map((value) => String(value || '').trim().toLowerCase()).filter((value) => value.length > 0) : [],
      enabled: Boolean(item.enabled),
      has_secret: Boolean(item.has_secret),
      secret: '',
      last_delivery_at: String(item.last_delivery_at || ''),
      last_status: Number(item.last_status || 0),
      last_error: String(item.last_error || '')
    })) : [];
    renderWebhookRows();
  }).catch((error) => {
    settingsHooks.setBanner('Webhooks laden fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function addWebhookFromForm() {
  const url = String(qs('wh-url') ? qs('wh-url').value : '').trim();
  const events = parseWebhookEvents(qs('wh-events') ? qs('wh-events').value : '');
  const secret = String(qs('wh-secret') ? qs('wh-secret').value : '').trim();
  const enabled = Boolean(qs('wh-enabled') && qs('wh-enabled').checked);

  if (!url || !(url.startsWith('https://') || url.startsWith('http://'))) {
    settingsHooks.setBanner('Webhook-URL muss mit http:// oder https:// beginnen.', 'warn');
    return;
  }
  if (!events.length) {
    settingsHooks.setBanner('Mindestens ein Event ist erforderlich.', 'warn');
    return;
  }
  if (!secret || secret.length < 12) {
    settingsHooks.setBanner('Webhook-Secret muss mindestens 12 Zeichen lang sein.', 'warn');
    return;
  }

  webhookRows.push({
    id: '',
    url,
    events,
    enabled,
    has_secret: true,
    secret,
    last_delivery_at: '',
    last_status: 0,
    last_error: ''
  });
  renderWebhookRows();
  resetWebhookForm();
  settingsHooks.setBanner('Webhook zur lokalen Liste hinzugefuegt. Zum Anwenden bitte speichern.', 'info');
}

export function saveSettingsWebhooks() {
  const webhooksPayload = webhookRows.map((hook) => {
    const entry = {
      id: hook.id || undefined,
      url: hook.url,
      events: Array.isArray(hook.events) ? hook.events : [],
      enabled: Boolean(hook.enabled)
    };
    const secret = String(hook.secret || '').trim();
    if (secret) {
      entry.secret = secret;
    }
    return entry;
  });
  return request('/settings/webhooks', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ webhooks: webhooksPayload })
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Webhooks gespeichert.', 'info');
      loadSettingsWebhooks();
    } else if (Array.isArray(data.errors) && data.errors.length) {
      settingsHooks.setBanner('Webhook-Fehler: ' + data.errors.join(', '), 'warn');
    } else {
      settingsHooks.setBanner('Webhook-Speichern fehlgeschlagen.', 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Webhook-Speichern fehlgeschlagen: ' + error.message, 'warn');
  });
}

function testWebhook(index) {
  const item = webhookRows[index];
  if (!item || !item.id) {
    settingsHooks.setBanner('Webhook muss erst gespeichert werden, bevor ein Test moeglich ist.', 'warn');
    return;
  }
  request('/settings/webhooks/test', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: item.id })
  }).then((data) => {
    if (data.ok) {
      settingsHooks.setBanner('Webhook-Test gesendet: ' + String(data.delivered || 0) + '/' + String(data.attempted || 0) + ' erfolgreich.', 'info');
      loadSettingsWebhooks();
    } else {
      settingsHooks.setBanner('Webhook-Test fehlgeschlagen: ' + escapeHtml(data.error || 'Unbekannt'), 'warn');
    }
  }).catch((error) => {
    settingsHooks.setBanner('Webhook-Test fehlgeschlagen: ' + error.message, 'warn');
  });
}

function deleteWebhook(index) {
  if (index < 0 || index >= webhookRows.length) {
    return;
  }
  webhookRows.splice(index, 1);
  renderWebhookRows();
  settingsHooks.setBanner('Webhook aus lokaler Liste entfernt. Zum Anwenden bitte speichern.', 'info');
}

export function loadSettingsForPanel(panel) {
  if (!isAdminRole()) {
    return;
  }
  if (panel !== 'settings_updates') {
    stopUpdateStatusStream();
    stopArtifactRefreshPolling();
  }
  switch (panel) {
    case 'settings_general':
      loadSettingsGeneral();
      break;
    case 'settings_security':
      loadSettingsSecurity();
      break;
    case 'settings_firewall':
      loadSettingsFirewall();
      break;
    case 'settings_network':
      loadSettingsNetwork();
      break;
    case 'settings_services':
      loadSettingsServices();
      break;
    case 'settings_updates':
      loadSettingsUpdates();
      break;
    case 'settings_backup':
      loadSettingsBackup();
      loadSettingsReplication();
      break;
    case 'settings_webhooks':
      loadSettingsWebhooks();
      break;
    default:
      break;
  }
}

export function bindSettingsEvents() {
  if (qs('settings-general-save')) {
    qs('settings-general-save').addEventListener('click', saveSettingsGeneral);
  }
  if (qs('settings-general-refresh')) {
    qs('settings-general-refresh').addEventListener('click', loadSettingsGeneral);
  }
  if (qs('settings-security-save')) {
    qs('settings-security-save').addEventListener('click', saveSettingsSecurity);
  }
  if (qs('settings-security-refresh')) {
    qs('settings-security-refresh').addEventListener('click', loadSettingsSecurity);
  }
  if (qs('tls-request-cert')) {
    qs('tls-request-cert').addEventListener('click', requestLetsEncrypt);
  }
  if (qs('settings-firewall-refresh')) {
    qs('settings-firewall-refresh').addEventListener('click', loadSettingsFirewall);
  }
  if (qs('fw-enable')) {
    qs('fw-enable').addEventListener('click', () => {
      firewallAction('enable');
    });
  }
  if (qs('fw-disable')) {
    qs('fw-disable').addEventListener('click', () => {
      firewallAction('disable');
    });
  }
  if (qs('fw-add-rule')) {
    qs('fw-add-rule').addEventListener('click', () => {
      const rule = String(qs('fw-new-rule') ? qs('fw-new-rule').value : '').trim();
      if (!rule) {
        settingsHooks.setBanner('Bitte eine Regel eingeben.', 'warn');
        return;
      }
      firewallAction('add_rule', { rule });
    });
  }
  if (qs('fw-rules-body')) {
    qs('fw-rules-body').addEventListener('click', (event) => {
      const btn = event.target.closest('.fw-delete-rule');
      if (!btn) {
        return;
      }
      const num = btn.getAttribute('data-rule-num');
      if (num && window.confirm('Regel #' + num + ' wirklich loeschen?')) {
        firewallAction('delete_rule', { rule_number: num });
      }
    });
  }
  if (qs('settings-network-refresh')) {
    qs('settings-network-refresh').addEventListener('click', loadSettingsNetwork);
  }
  if (qs('net-dns-save')) {
    qs('net-dns-save').addEventListener('click', saveNetworkDns);
  }
  const ipamZoneSelect = document.getElementById('ipam-zone-select');
  if (ipamZoneSelect) {
    ipamZoneSelect.addEventListener('change', () => loadIpamLeases(ipamZoneSelect.value));
  }
  if (qs('settings-services-refresh')) {
    qs('settings-services-refresh').addEventListener('click', loadSettingsServices);
  }
  if (qs('svc-body')) {
    qs('svc-body').addEventListener('click', (event) => {
      const btn = event.target.closest('.svc-restart-btn');
      if (!btn) {
        return;
      }
      const name = btn.getAttribute('data-svc');
      if (name && window.confirm('Dienst "' + name + '" wirklich neustarten?')) {
        restartService(name);
      }
    });
  }
  if (qs('settings-updates-refresh')) {
    qs('settings-updates-refresh').addEventListener('click', loadSettingsUpdates);
  }
  if (qs('settings-artifacts-refresh')) {
    qs('settings-artifacts-refresh').addEventListener('click', loadArtifactStatus);
  }
  if (qs('artifacts-refresh-start')) {
    qs('artifacts-refresh-start').addEventListener('click', () => {
      openArtifactBuildModal({ withLiveData: false });
    });
  }
  if (qs('artifact-modal-close')) {
    qs('artifact-modal-close').addEventListener('click', closeArtifactBuildModal);
  }
  if (qs('artifact-modal-status-refresh')) {
    qs('artifact-modal-status-refresh').addEventListener('click', () => {
      openArtifactBuildModal();
      loadArtifactStatus({ silent: false });
    });
  }
  if (qs('artifact-modal-live-filter')) {
    qs('artifact-modal-live-filter').addEventListener('change', () => {
      artifactLiveFilter = String(qs('artifact-modal-live-filter').value || 'all');
      renderArtifactBuildModal(latestArtifactStatus || {});
    });
  }
  if (qs('artifact-modal-live-autoscroll')) {
    qs('artifact-modal-live-autoscroll').addEventListener('change', () => {
      artifactLiveAutoScroll = Boolean(qs('artifact-modal-live-autoscroll').checked);
    });
  }
  if (qs('artifact-modal-copy-status')) {
    qs('artifact-modal-copy-status').addEventListener('click', () => {
      const payload = JSON.stringify(latestArtifactStatus || {}, null, 2);
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        navigator.clipboard.writeText(payload).then(() => {
          settingsHooks.setBanner('Artifact-Status als JSON in die Zwischenablage kopiert.', 'info');
        }).catch(() => {
          settingsHooks.setBanner('Kopieren fehlgeschlagen. Browser-Zugriff verweigert.', 'warn');
        });
        return;
      }
      settingsHooks.setBanner('Zwischenablage nicht verfuegbar. Bitte Browser aktualisieren.', 'warn');
    });
  }
  if (qs('artifact-modal-diagnose')) {
    qs('artifact-modal-diagnose').addEventListener('click', () => {
      openArtifactBuildModal();
      loadArtifactStatus({ silent: false });
      settingsHooks.setBanner('Schnelldiagnose laeuft: Status und Live-Events werden aktualisiert.', 'info');
    });
  }
  if (qs('artifact-modal-start')) {
    qs('artifact-modal-start').addEventListener('click', refreshArtifacts);
  }
  if (qs('artifact-modal-stop')) {
    qs('artifact-modal-stop').addEventListener('click', stopArtifactBuild);
  }
  if (qs('artifact-modal-restart')) {
    qs('artifact-modal-restart').addEventListener('click', restartArtifactBuild);
  }
  if (qs('artifact-modal-watchdog')) {
    qs('artifact-modal-watchdog').addEventListener('click', () => {
      openArtifactBuildModal();
      runArtifactWatchdog();
    });
  }
  if (qs('artifact-watchdog-save')) {
    qs('artifact-watchdog-save').addEventListener('click', saveArtifactWatchdog);
  }
  if (qs('artifact-watchdog-check')) {
    qs('artifact-watchdog-check').addEventListener('click', runArtifactWatchdog);
  }
  if (qs('upd-apply')) {
    qs('upd-apply').addEventListener('click', applyUpdates);
  }
  if (qs('repo-update-save')) {
    qs('repo-update-save').addEventListener('click', saveRepoAutoUpdate);
  }
  document.querySelectorAll('[data-repo-update-channel]').forEach((button) => {
    button.addEventListener('click', () => {
      setRepoUpdateChannel(button.getAttribute('data-repo-update-channel'));
      saveRepoAutoUpdate();
    });
  });
  if (qs('repo-update-check')) {
    qs('repo-update-check').addEventListener('click', runRepoAutoUpdateCheck);
  }
  if (qs('updates-auto-enable')) {
    qs('updates-auto-enable').addEventListener('click', enableFullAutoMaintenance);
  }
  if (qs('updates-auto-disable')) {
    qs('updates-auto-disable').addEventListener('click', disableFullAutoMaintenance);
  }
  if (qs('updates-maintenance-run')) {
    qs('updates-maintenance-run').addEventListener('click', runFullMaintenanceNow);
  }
  if (qs('settings-backup-refresh')) {
    qs('settings-backup-refresh').addEventListener('click', loadSettingsBackup);
  }
  if (qs('bak-scope-type')) {
    qs('bak-scope-type').addEventListener('change', loadSettingsBackup);
  }
  if (qs('bak-scope-id')) {
    qs('bak-scope-id').addEventListener('change', loadSettingsBackup);
  }
  if (qs('bak-target-type')) {
    qs('bak-target-type').addEventListener('change', () => {
      updateBackupTargetFields(qs('bak-target-type').value);
    });
  }
  if (qs('settings-backup-save')) {
    qs('settings-backup-save').addEventListener('click', saveSettingsBackup);
  }
  if (qs('settings-backup-run')) {
    qs('settings-backup-run').addEventListener('click', runBackupNow);
  }
  // Replication
  if (qs('settings-replication-refresh')) {
    qs('settings-replication-refresh').addEventListener('click', loadSettingsReplication);
  }
  if (qs('settings-replication-save')) {
    qs('settings-replication-save').addEventListener('click', saveSettingsReplication);
  }
  if (qs('settings-replication-run')) {
    qs('settings-replication-run').addEventListener('click', runReplicationNow);
  }
  qs('bak-jobs-body')?.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (button?.dataset.backupRestore) openRestoreModal(button.dataset.backupRestore);
    if (button?.dataset.backupFiles) openFileBrowser(button.dataset.backupFiles);
  });
  qs('bak-files-body')?.addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-backup-file]');
    if (!button) return;
    const jobId = qs('bak-files-modal').dataset.jobId;
    const path = button.dataset.backupFile;
    button.disabled = true;
    try {
      await blobRequest('/backups/' + encodeURIComponent(jobId) + '/files?path=' + encodeURIComponent(path), path.split('/').pop() || 'Datei');
    } catch (error) {
      if (qs('bak-files-modal').dataset.jobId === jobId) text('bak-files-status', 'Download fehlgeschlagen. ' + error.message);
    } finally {
      button.disabled = false;
    }
  });
  // Restore + File Browser modals
  initRestoreModal();
  initFileBrowserModal();
  if (qs('settings-webhooks-refresh')) {
    qs('settings-webhooks-refresh').addEventListener('click', loadSettingsWebhooks);
  }
  if (qs('wh-add')) {
    qs('wh-add').addEventListener('click', addWebhookFromForm);
  }
  if (qs('wh-clear')) {
    qs('wh-clear').addEventListener('click', resetWebhookForm);
  }
  if (qs('wh-save')) {
    qs('wh-save').addEventListener('click', saveSettingsWebhooks);
  }
  if (qs('wh-body')) {
    qs('wh-body').addEventListener('click', (event) => {
      const testBtn = event.target.closest('.wh-test');
      if (testBtn) {
        const idx = Number(testBtn.getAttribute('data-wh-idx'));
        if (!Number.isNaN(idx)) {
          testWebhook(idx);
        }
        return;
      }
      const deleteBtn = event.target.closest('.wh-delete');
      if (deleteBtn) {
        const idx = Number(deleteBtn.getAttribute('data-wh-idx'));
        if (!Number.isNaN(idx) && window.confirm('Webhook wirklich loeschen?')) {
          deleteWebhook(idx);
        }
      }
    });
  }
}
