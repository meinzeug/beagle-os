import {
  BULK_ACTION_BUTTON_IDS,
  state
} from './state.js';
import {
  actionButton,
  chip,
  clearSecretVault,
  downloadTextFile,
  escapeHtml,
  fieldBlock,
  formatDate,
  maskedFieldBlock,
  qs
} from './dom.js';
import { postJson, request, runSingleFlight } from './api.js';

const inventoryHooks = {
  setActivePanel() {},
  setBanner() {},
  requestConfirm() {
    return Promise.resolve(true);
  },
  loadDashboard() {
    return Promise.resolve();
  },
  addToActivityLog() {},
  loadDetail() {
    return Promise.resolve();
  }
};

export function configureInventory(nextHooks) {
  Object.assign(inventoryHooks, nextHooks || {});
}

export function profileOf(vm) {
  return vm && vm.profile ? vm.profile : vm || {};
}

// Keep guest-controlled strings out of the dashboard, even on older hosts.
const firstbootSteps = new Map([
  ['indexes', 'Paketlisten aktualisieren'],
  ['system', 'Kernel und Treiber installieren'],
  ['desktop', 'Desktop einrichten'],
  ['apps', 'Anwendungen installieren'],
  ['stream', 'Streaming und USB einrichten'],
  ['ready-check', 'Streaming prüfen'],
]);

export function provisioningProgress(vm) {
  const profile = profileOf(vm);
  const job = profile.provisioning || vm?.provisioning;
  if (!job || job.status !== 'installing') return '';
  if (job.vmid && Number(job.vmid) !== Number(profile.vmid)) return '';
  if (job.phase === 'autoinstall') return 'Ubuntu installieren';
  if (job.phase !== 'firstboot') return '';
  return firstbootSteps.get(job.stage) || 'Ersteinrichtung';
}

// A failed installer can still be running in its recovery console. Keep
// power controls tied to the hypervisor state and show the failure separately.
export function provisioningFailure(vm) {
  const profile = profileOf(vm);
  const job = profile.provisioning || vm?.provisioning;
  if (!job || job.status !== 'failed') return null;
  if (job.vmid && Number(job.vmid) !== Number(profile.vmid)) return null;
  const title = job.phase === 'firstboot' ? 'Ersteinrichtung fehlgeschlagen' : 'Installation fehlgeschlagen';
  // The guest supplies error details. Avoid exposing arbitrary logs or tokens.
  const message = job.error === 'apt_checksum_mismatch'
    ? 'Ubuntu hat ein Paket mit falscher Prüfsumme abgelehnt. Prüfe die Paketquelle und die Netzwerkverbindung.'
    : 'Öffne die VM-Konsole, um die Meldung zu prüfen.';
  return { title, message };
}

export function roleOf(vm) {
  const profile = profileOf(vm);
  return String(profile.beagle_role || profile.role || '').trim().toLowerCase();
}

export function isBeagleVm(vm) {
  const profile = profileOf(vm);
  return Boolean(
    profile.beagle_role ||
    profile.stream_host ||
    profile.installer_target_eligible ||
    (vm && vm.endpoint && vm.endpoint.reported_at)
  );
}

export function isEligible(vm) {
  const profile = profileOf(vm);
  return Boolean(profile.installer_target_eligible);
}

export function matchesRoleFilter(vm, value) {
  const role = roleOf(vm);
  if (value === 'all') {
    return true;
  }
  if (value === 'endpoint') {
    return role === 'endpoint' || role === 'thinclient' || role === 'client';
  }
  if (value === 'desktop') {
    return role === 'desktop';
  }
  return role !== 'desktop' && role !== 'endpoint' && role !== 'thinclient' && role !== 'client';
}

export function filteredInventory() {
  const query = String(qs('search-input') ? qs('search-input').value : '').trim().toLowerCase();
  const roleFilter = String(qs('role-filter') ? qs('role-filter').value : 'all');
  const eligibleOnly = Boolean(qs('eligible-only') && qs('eligible-only').checked);
  return state.inventory.filter((vm) => {
    const profile = profileOf(vm);
    if (!isBeagleVm(vm)) {
      return false;
    }
    if (!matchesRoleFilter(vm, roleFilter)) {
      return false;
    }
    if (eligibleOnly && !isEligible(vm)) {
      return false;
    }
    if (!query) {
      return true;
    }
    const haystack = [
      profile.name,
      profile.identity_hostname,
      profile.stream_host,
      profile.node,
      profile.vmid,
      profile.beagle_role,
      profile.assignment_source,
      profile.beagle_stream_client_app
    ].join(' ').toLowerCase();
    return haystack.indexOf(query) !== -1;
  }).sort((left, right) => {
    const leftProfile = profileOf(left);
    const rightProfile = profileOf(right);
    const leftRunning = leftProfile.status === 'running' ? 0 : 1;
    const rightRunning = rightProfile.status === 'running' ? 0 : 1;
    if (leftRunning !== rightRunning) {
      return leftRunning - rightRunning;
    }
    return String(leftProfile.name || leftProfile.vmid).localeCompare(String(rightProfile.name || rightProfile.vmid), 'de');
  });
}

export function actionLabel(action) {
  const map = {
    healthcheck: 'Health Check',
    'support-bundle': 'Support Bundle',
    'restart-session': 'Restart Session',
    'restart-runtime': 'Restart Runtime',
    'os-update-scan': 'Update Scan',
    'os-update-download': 'Update Download',
    'os-update-apply': 'Update Apply',
    'os-update-rollback': 'Update Rollback'
  };
  return map[action] || action;
}

export function powerActionLabel(action) {
  const map = {
    start: 'Start',
    stop: 'Stop',
    reboot: 'Reboot'
  };
  return map[action] || action;
}

export function updateStateLabel(updateState) {
  const normalized = String(updateState || '').trim().toLowerCase();
  return normalized || 'unbekannt';
}

export function humanStatusLabel(status) {
  const normalized = String(status || '').trim().toLowerCase();
  const map = {
    running: 'Läuft',
    stopped: 'Gestoppt',
    'shut off': 'Gestoppt',
    installing: 'In Installation',
    paused: 'Pausiert',
    suspended: 'Pausiert',
    error: 'Fehler',
    failed: 'Fehler',
    unknown: 'Unklar'
  };
  return map[normalized] || (normalized ? normalized : 'Unklar');
}

export function vmStatusTone(status) {
  const tones = { running: 'ok', installing: 'info', paused: 'warn', suspended: 'warn', failed: 'danger', error: 'danger' };
  return tones[String(status || '').trim().toLowerCase()] || 'muted';
}

function humanRoleLabel(role) {
  const normalized = String(role || '').trim().toLowerCase();
  const map = {
    endpoint: 'Endpoint',
    thinclient: 'Thin Client',
    client: 'Client',
    desktop: 'Desktop',
    server: 'Server',
    unassigned: 'Ohne Rolle'
  };
  return map[normalized] || (normalized ? normalized : 'Andere Rolle');
}

export function parseCommaList(value) {
  return String(value || '')
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export function selectedVmidsFromInventory() {
  return state.selectedVmids.slice().sort((left, right) => Number(left) - Number(right));
}

export function updateBulkUiState() {
  const selectedCount = selectedVmidsFromInventory().length;
  const enabled = Boolean(state.token) && selectedCount > 0;
  BULK_ACTION_BUTTON_IDS.forEach((id) => {
    const button = qs(id);
    if (button) {
      button.disabled = !enabled;
    }
  });
  if (qs('bulk-selection')) {
    qs('bulk-selection').textContent = String(selectedCount) + ' ausgewaehlt';
  }
}

export function resetInventoryFilters() {
  if (qs('search-input')) {
    qs('search-input').value = '';
  }
  if (qs('role-filter')) {
    qs('role-filter').value = 'all';
  }
  if (qs('eligible-only')) {
    qs('eligible-only').checked = false;
  }
  renderInventory();
}

export function openInventoryWithNodeFilter(nodeName) {
  if (!nodeName) {
    return;
  }
  inventoryHooks.setActivePanel('inventory');
  if (qs('search-input')) {
    qs('search-input').value = String(nodeName);
  }
  renderInventory();
  inventoryHooks.setBanner('Inventar nach Node ' + nodeName + ' gefiltert.', 'info');
}

export function exportInventoryJson() {
  const payload = filteredInventory().map((vm) => profileOf(vm));
  downloadTextFile('beagle-inventory.json', JSON.stringify(payload, null, 2), 'application/json;charset=utf-8');
  inventoryHooks.setBanner('Inventar als JSON exportiert.', 'ok');
}

export function exportInventoryCsv() {
  const rows = filteredInventory().map((vm) => {
    const profile = profileOf(vm);
    return [
      profile.vmid,
      profile.name,
      profile.node,
      profile.status,
      profile.beagle_role,
      profile.stream_host,
      profile.beagle_stream_client_port,
      profile.identity_hostname
    ].map((cell) => {
      const textValue = String(cell == null ? '' : cell);
      return '"' + textValue.replace(/"/g, '""') + '"';
    }).join(',');
  });
  rows.unshift('"vmid","name","node","status","role","stream_host","beagle_stream_client_port","hostname"');
  downloadTextFile('beagle-inventory.csv', rows.join('\n') + '\n', 'text/csv;charset=utf-8');
  inventoryHooks.setBanner('Inventar als CSV exportiert.', 'ok');
}

export function exportEndpointsJson() {
  downloadTextFile('beagle-endpoints.json', JSON.stringify(state.endpointReports || [], null, 2), 'application/json;charset=utf-8');
  inventoryHooks.setBanner('Endpoints als JSON exportiert.', 'ok');
}

export function runVmPowerAction(vmid, actionName) {
  const numericVmid = Number(vmid);
  if (!numericVmid || !actionName) {
    return Promise.resolve();
  }
  const confirmStop = actionName === 'stop'
    ? inventoryHooks.requestConfirm({
        title: 'VM ' + numericVmid + ' stoppen?',
        message: 'Die VM wird hart heruntergefahren.',
        confirmLabel: 'Stoppen',
        danger: true
      })
    : Promise.resolve(true);
  return confirmStop.then((ok) => {
    if (!ok) {
      return Promise.resolve();
    }
    return runSingleFlight('vm-power:' + numericVmid + ':' + actionName, () => {
      inventoryHooks.setBanner('VM ' + numericVmid + ': ' + powerActionLabel(actionName) + ' wird ausgefuehrt ...', 'info');
      return request('/virtualization/vms/' + numericVmid + '/power', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: actionName })
      }).then(() => {
        inventoryHooks.addToActivityLog('vm-' + actionName, numericVmid, 'ok', 'VM power action');
        inventoryHooks.setBanner('VM ' + numericVmid + ': ' + powerActionLabel(actionName) + ' erfolgreich.', 'ok');
        return inventoryHooks.loadDashboard().then(() => {
          if (state.selectedVmid === numericVmid) {
            return inventoryHooks.loadDetail(numericVmid);
          }
          return null;
        });
      }).catch((error) => {
        inventoryHooks.addToActivityLog('vm-' + actionName, numericVmid, 'warn', error.message);
        inventoryHooks.setBanner('VM ' + numericVmid + ': ' + powerActionLabel(actionName) + ' fehlgeschlagen: ' + error.message, 'warn');
      });
    });
  });
}

export function bulkVmPowerAction(actionName) {
  const vmids = selectedVmidsFromInventory();
  if (!vmids.length) {
    inventoryHooks.setBanner('Keine VM fuer die Bulk-Power-Aktion ausgewaehlt.', 'warn');
    return;
  }
  runSingleFlight('bulk-vm-power:' + actionName, () => {
    inventoryHooks.setBanner('Bulk VM ' + powerActionLabel(actionName) + ' fuer ' + vmids.length + ' VM(s) wird ausgefuehrt ...', 'info');
    return Promise.all(vmids.map((vmid) => {
      return request('/virtualization/vms/' + Number(vmid) + '/power', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: actionName })
      }).then(() => {
        return { ok: true, vmid };
      }).catch((error) => {
        return { ok: false, vmid, error: error.message };
      });
    })).then((results) => {
      const okCount = results.filter((item) => item.ok).length;
      const failItems = results.filter((item) => !item.ok);
      if (failItems.length) {
        inventoryHooks.setBanner('Bulk VM ' + powerActionLabel(actionName) + ': ' + okCount + ' ok, ' + failItems.length + ' fehlgeschlagen.', 'warn');
      } else {
        inventoryHooks.setBanner('Bulk VM ' + powerActionLabel(actionName) + ' erfolgreich fuer ' + okCount + ' VM(s).', 'ok');
      }
      return inventoryHooks.loadDashboard();
    });
  });
}

export function bulkAction(action) {
  const vmids = selectedVmidsFromInventory();
  if (!vmids.length) {
    inventoryHooks.setBanner('Keine VM fuer die Bulk-Aktion ausgewaehlt.', 'warn');
    return;
  }
  runSingleFlight('bulk-action:' + action, () => {
    inventoryHooks.setBanner('Bulk-Aktion ' + actionLabel(action) + ' fuer ' + vmids.length + ' VM(s) wird eingereiht ...', 'info');
    return postJson('/actions/bulk', {
      vmids,
      action
    }).then((payload) => {
      const queued = payload && payload.queued_count != null ? payload.queued_count : vmids.length;
      inventoryHooks.setBanner('Bulk-Aktion ' + actionLabel(action) + ' eingereiht: ' + queued + ' VM(s).', 'ok');
      return inventoryHooks.loadDashboard();
    }).catch((error) => {
      inventoryHooks.setBanner('Bulk-Aktion fehlgeschlagen: ' + error.message, 'warn');
    });
  });
}

function updateInventoryWorkspaceLayout(_visibleCount) {
  // No-op: layout is now full-width, no split grid needed
}

export function renderInventory() {
  const rows = filteredInventory();
  const selectedCount = rows.filter((vm) => {
    return state.selectedVmids.indexOf(profileOf(vm).vmid) !== -1;
  }).length;
  const runningCount = rows.filter((vm) => {
    return String(profileOf(vm).status || '').trim().toLowerCase() === 'running';
  }).length;
  const installingCount = rows.filter((vm) => {
    return String(profileOf(vm).status || '').trim().toLowerCase() === 'installing';
  }).length;
  const stoppedCount = rows.filter((vm) => {
    const status = String(profileOf(vm).status || '').trim().toLowerCase();
    return status === 'stopped' || status === 'shut off';
  }).length;
  if (qs('inv-stat-visible')) {
    qs('inv-stat-visible').textContent = String(rows.length);
  }
  if (qs('inv-stat-selected')) {
    qs('inv-stat-selected').textContent = String(selectedCount);
  }
  if (qs('inv-stat-running')) {
    qs('inv-stat-running').textContent = String(runningCount);
  }
  if (qs('inv-stat-installing')) {
    qs('inv-stat-installing').textContent = String(installingCount);
  }
  if (qs('inv-stat-stopped')) {
    qs('inv-stat-stopped').textContent = String(stoppedCount);
  }
  const body = qs('inventory-body');
  if (!body) {
    return;
  }
  updateInventoryWorkspaceLayout(rows.length);
  if (!rows.length) {
    const selectAll = qs('inventory-select-all');
    selectAll.checked = false;
    selectAll.indeterminate = false;
    const message = state.inventoryUnavailable
      ? 'Das VM-Inventar konnte nicht geladen werden.'
      : 'Keine passenden Beagle-VMs gefunden.';
    body.innerHTML = '<div class="vm-cards-empty">' + message + '</div>';
    updateBulkUiState();
    return;
  }
  // SVG icons inlined for card buttons
  var iconPlay    = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 3 19 12 5 21 5 3"/></svg>';
  var iconStop    = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"/></svg>';
  var iconReboot  = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>';
  var iconConsole = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/></svg>';
  var iconMore    = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/></svg>';
  var iconInfo    = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg>';
  var iconVm      = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M8 10l4 3 4-3"/></svg>';
  body.innerHTML = rows.map((vm) => {
    const profile = profileOf(vm);
    const vmid = profile.vmid;
    const normalizedStatus = String(profile.status || '').trim().toLowerCase();
    const isRunning = normalizedStatus === 'running';
    const failure = provisioningFailure(vm);
    const step = provisioningProgress(vm);
    const isInstalling = normalizedStatus === 'installing';
    const statusTone = vmStatusTone(normalizedStatus);
    const canStart = !isRunning && !isInstalling;
    const canStop = isRunning || isInstalling;
    const isSelected = state.selectedVmid === vmid;
    const isChecked = state.selectedVmids.indexOf(vmid) !== -1;
    const cardClass = 'vm-card' +
      (isRunning ? ' vm-card-running' : (isInstalling ? ' vm-card-installing' : '')) +
      (isSelected ? ' vm-card-selected' : '');
    const role = roleOf(vm) || 'unassigned';
    const streamInfo = profile.stream_host
      ? escapeHtml(profile.stream_host) + (profile.beagle_stream_client_port ? ':' + escapeHtml(profile.beagle_stream_client_port) : '')
      : '';
    const hostname = profile.identity_hostname || profile.hostname || '';
    const nodeInfo = profile.node
      ? '<span class="vm-card-node"><span class="vm-card-node-label">Node</span><span class="vm-card-node-value">' + escapeHtml(profile.node) + '</span></span>'
      : '';
    return '' +
      '<div class="' + cardClass + '" data-vmid="' + escapeHtml(vmid) + '">' +
      '  <label class="vm-card-check">' +
      '    <input class="row-select" type="checkbox" aria-label="VM ' + escapeHtml(vmid) + ' auswählen" data-select-vmid="' + escapeHtml(vmid) + '"' + (isChecked ? ' checked' : '') + '>' +
      '  </label>' +
      '  <span class="vm-card-dot" aria-hidden="true"></span>' +
      '  <span class="vm-card-icon" aria-hidden="true">' + iconVm + '</span>' +
      '  <div class="vm-card-content">' +
      '    <div class="vm-card-primary">' +
      '      <button class="vm-card-name" type="button" data-vm-detail="' + escapeHtml(vmid) + '">' + escapeHtml(profile.name || ('VM ' + vmid)) + '</button>' +
      '      <span class="vm-card-id">#' + escapeHtml(vmid) + '</span>' +
      '    </div>' +
      '    <div class="vm-card-secondary">' +
      nodeInfo +
        (hostname ? '<span class="vm-card-host">' + escapeHtml(hostname) + '</span>' : '') +
      (streamInfo ? '<span class="vm-card-stream">' + streamInfo + '</span>' : '') +
      '    </div>' +
      '  </div>' +
      '  <div class="vm-card-badges">' +
        chip(humanStatusLabel(profile.status), statusTone) +
        (failure ? chip(failure.title, 'danger') : step ? chip(step, 'info') :
          chip(humanRoleLabel(role), role === 'desktop' ? 'info' : 'muted')) +
      '  </div>' +
      '  <div class="vm-card-actions">' +
        '    <button type="button" class="vm-card-btn inv-action-start" data-vm-power="start" data-vmid="' + escapeHtml(vmid) + '" title="Starten" aria-label="Starten"' + (canStart ? '' : ' disabled') + '>' + iconPlay + '</button>' +
        '    <details class="vm-card-menu">' +
        '      <summary title="Weitere Aktionen" aria-label="Weitere Aktionen">' + iconMore + '</summary>' +
        '      <div class="vm-card-menu-panel">' +
        '        <button type="button" data-vm-power="stop" data-vmid="' + escapeHtml(vmid) + '"' + (canStop ? '' : ' disabled') + '>' + iconStop + '<span>Stoppen</span></button>' +
        '        <button type="button" data-vm-power="reboot" data-vmid="' + escapeHtml(vmid) + '">' + iconReboot + '<span>Neustart</span></button>' +
        '        <details class="vm-card-submenu">' +
        '          <summary>' + iconConsole + '<span>Konsole</span></summary>' +
        '          <div class="vm-card-submenu-panel">' +
        '            <button type="button" data-vm-console="novnc" data-vmid="' + escapeHtml(vmid) + '"><span>noVNC</span></button>' +
        '            <button type="button" data-vm-console="spice" data-vmid="' + escapeHtml(vmid) + '"><span>SPICE (.vv)</span></button>' +
        '          </div>' +
        '        </details>' +
        '        <button type="button" data-vm-detail="' + escapeHtml(vmid) + '">' + iconInfo + '<span>Details</span></button>' +
        '      </div>' +
        '    </details>' +
      '  </div>' +
      '</div>';
  }).join('');
  if (qs('inventory-select-all')) {
    qs('inventory-select-all').checked = selectedCount === rows.length;
    qs('inventory-select-all').indeterminate = selectedCount > 0 && selectedCount < rows.length;
  }
  updateBulkUiState();
}

export function renderEndpointsOverview() {
  const body = qs('endpoints-body');
  if (!body) {
    return;
  }
  const rows = Array.isArray(state.endpointReports) ? state.endpointReports : [];
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty-cell">Keine Endpunktdaten verfügbar.</td></tr>';
    return;
  }
  body.innerHTML = rows.map((item) => {
    const status = String(item.status || item.health_status || 'unknown');
    const labels = { healthy: 'Betriebsbereit', stale: 'Veraltet', unknown: 'Unbekannt', degraded: 'Eingeschränkt' };
    const tone = status === 'healthy' ? 'ok' : status === 'stale' ? 'warn' : 'muted';
    const vmid = item.vmid || (item.assigned_target && item.assigned_target.vmid) || '-';
    return '' +
      '<tr>' +
      '  <td><strong>' + escapeHtml(item.hostname || item.endpoint_id || 'endpoint') + '</strong></td>' +
      '  <td>' + chip(labels[status] || status, tone) + '</td>' +
      '  <td>' + escapeHtml(vmid) + '</td>' +
      '  <td>' + escapeHtml(item.stream_host || '-') + '</td>' +
      '  <td>' + escapeHtml(formatDate(item.reported_at || item.updated_at || '')) + '</td>' +
      '</tr>';
  }).join('');
}