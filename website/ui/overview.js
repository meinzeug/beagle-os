import { escapeHtml, formatDate, qs, text } from './dom.js';
import { humanStatusLabel, isBeagleVm, profileOf, provisioningFailure, provisioningProgress, vmStatusTone } from './inventory.js';
import { state } from './state.js';

const number = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 1 });
const timestamp = new Intl.DateTimeFormat('de-DE', {
  weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit'
});

function showUsage(key, used, total, showCapacity) {
  const meter = qs('host-' + key);
  const known = typeof used === 'number' && Number.isFinite(used) && used >= 0
    && typeof total === 'number' && Number.isFinite(total) && total > 0;
  meter.hidden = !known;
  if (!known) {
    if (showCapacity) text('host-' + key + '-capacity', '');
    text('host-' + key + '-value', 'Keine Daten');
    return;
  }
  const percent = Math.min(100, Math.round(100 * used / total));
  meter.value = percent;
  const capacity = showCapacity ? number.format(used / 2 ** 30) + ' von ' + number.format(total / 2 ** 30) + ' GiB' : '';
  if (showCapacity) text('host-' + key + '-capacity', capacity);
  meter.title = capacity || percent + ' %';
  meter.setAttribute('aria-valuetext', [capacity, percent + ' %'].filter(Boolean).join(' · '));
  text('host-' + key + '-value', percent + ' %');
}

let renderedMachines;

function renderMachines(profiles) {
  const body = qs('overview-vms');
  let html;
  if (!profiles.length || state.inventoryUnavailable) {
    const message = state.inventoryUnavailable ? 'Das VM-Inventar ist momentan nicht verfügbar.' : 'Keine virtuellen Maschinen vorhanden.';
    html = '<tr><td class="empty-cell" colspan="5">' + message + '</td></tr>';
  } else {
    html = profiles.slice(0, 5).map((vm) => {
      const id = Number(vm.vmid);
      const href = '#panel=inventory&amp;vmid=' + id;
      const name = escapeHtml(vm.name || 'VM ' + id);
      const failure = provisioningFailure(vm);
      const detail = escapeHtml(failure?.title || provisioningProgress(vm) || vm.desktop_label || vm.beagle_role || '');
      const tone = vmStatusTone(vm.status);
      return '<tr><td><a class="machine-name" href="' + href + '"><span class="machine-icon"><svg aria-hidden="true"><use href="#i-endpoint"/></svg></span>'
        + '<span><strong>' + name + '</strong>' + (detail ? '<small' + (failure ? ' class="machine-failure"' : '') + '>' + detail + '</small>' : '') + '</span></a></td>'
        + '<td class="machine-id">' + id + '</td><td>' + escapeHtml(vm.node || '–') + '</td>'
        + '<td><span class="machine-status ' + tone + '">' + escapeHtml(humanStatusLabel(vm.status)) + '</span></td>'
        + '<td><a class="machine-open" href="' + href + '" aria-label="Details für ' + name + '"><svg aria-hidden="true"><use href="#i-next"/></svg></a></td></tr>';
    }).join('');
  }
  // Keep keyboard focus on a machine while telemetry refreshes.
  if (html !== renderedMachines) {
    body.innerHTML = html;
    renderedMachines = html;
  }
}

export function renderManagerStatus(online, detail) {
  const marker = qs('stat-manager');
  marker.textContent = online ? 'Online' : 'Unbekannt';
  marker.title = 'Managerstatus · ' + marker.textContent;
  marker.dataset.online = String(online);
  text('stat-manager-meta', detail);
}

function machineSummary(profiles) {
  const counts = { running: 0, stopped: 0, installing: 0, paused: 0, failed: 0, other: 0 };
  for (const vm of profiles) {
    switch (String(vm.status || '').trim().toLowerCase()) {
      case 'running': counts.running++; break;
      case 'stopped': case 'shut off': counts.stopped++; break;
      case 'installing': counts.installing++; break;
      case 'paused': case 'suspended': counts.paused++; break;
      case 'failed': case 'error': counts.failed++; break;
      default: counts.other++;
    }
  }
  return [
    counts.running && counts.running + ' laufend',
    counts.stopped && counts.stopped + ' gestoppt',
    counts.installing && (counts.installing === 1 ? '1 wird installiert' : counts.installing + ' werden installiert'),
    counts.paused && counts.paused + ' pausiert',
    counts.failed && counts.failed + ' mit Fehler',
    counts.other && counts.other + ' mit anderem Status'
  ].filter(Boolean).join(' · ') || 'Keine VMs';
}

export function renderOverview() {
  const health = state.healthPayload || {};
  const overview = state.virtualizationOverview;
  const profiles = state.inventory.filter(isBeagleVm).map(profileOf).filter(vm => Number.isInteger(Number(vm.vmid)) && Number(vm.vmid) > 0);
  const nodes = overview?.nodes || [];
  const node = nodes.find(item => item.status === 'online') || nodes[0];
  const storage = overview?.storage?.find(item => item.active && item.total > 0 && node && (
    item.node === node.name || item.node === node.provider_node_name || (!item.node && nodes.length === 1)
  ));
  const healthLabels = { healthy: 'Betriebsbereit', degraded: 'Eingeschränkt', unhealthy: 'Störung' };
  const hostStatus = qs('host-health');
  hostStatus.textContent = healthLabels[health.status] || 'Status unbekannt';
  hostStatus.dataset.status = healthLabels[health.status] ? health.status : 'unknown';
  renderManagerStatus(Boolean(health.ok || health.version), health.version ? 'Manager · v' + health.version : 'Managerstatus unbekannt');
  text('host-version', ['Beagle OS' + (health.version ? ' ' + health.version : ''), node?.maxcpu ? node.maxcpu + ' CPUs' : '', node?.maxmem ? number.format(node.maxmem / 2 ** 30) + ' GiB RAM' : ''].filter(Boolean).join(' · '));
  const when = new Date(health.generated_at || overview?.generated_at || '');
  if (state.activePanel === 'overview') {
    text('panel-description', Number.isNaN(when.getTime()) ? '' : timestamp.format(when));
  }
  text('resource-node', node?.name || '–');
  text('storage-label', storage ? 'Speicher · ' + storage.name : 'Speicherplatz');
  showUsage('cpu', node?.cpu, 1, false);
  showUsage('memory', node?.mem, node?.maxmem, true);
  showUsage('storage', storage?.used, storage?.total, true);

  text('stat-vms', state.inventoryUnavailable ? '–' : profiles.length);
  text('stat-vms-meta', state.inventoryUnavailable ? 'Inventar nicht verfügbar' : machineSummary(profiles));
  text('stat-endpoints', health.endpoint_count ?? '–');
  const lastReport = state.endpointReports.reduce((latest, report) => {
    const time = Date.parse(report.reported_at || report.updated_at);
    return time > latest ? time : latest;
  }, 0);
  text('stat-endpoints-meta', lastReport ? 'Zuletzt ' + formatDate(lastReport) : 'Keine Meldung vorhanden');
  text('stat-nodes', overview?.node_count ?? '–');
  text('stat-nodes-meta', overview ? nodes.filter(item => item.status === 'online').length + ' online' : 'Status unbekannt');
  text('stat-policies', health.policy_count ?? '–');
  text('stat-policies-meta', 'In Pools verwalten');
  renderMachines(profiles);
}
