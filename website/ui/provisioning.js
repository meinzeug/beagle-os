import {
  MIN_GUEST_PASSWORD_LEN,
  state
} from './state.js';
import { escapeHtml, formatDate, qs } from './dom.js';
import { isTransientNetworkError, postJson, request, runSingleFlight } from './api.js';
import { addToActivityLog as defaultAddToActivityLog } from './activity.js';
import { parseCommaList } from './inventory.js';

const provisioningHooks = {
  setBanner() {},
  loadDashboard() {
    return Promise.resolve();
  },
  addToActivityLog: defaultAddToActivityLog
};

const provisionProgressState = {
  running: false,
  vmid: null,
  stepIndex: -1
};

const QUICK_INTENTS = {
  thinclient: {
    label: 'Thin-Client-VM mieten',
    defaults: {
      namePrefix: 'thinclient',
      memory: 4096,
      cores: 2,
      disk: 64,
      guestUser: 'beagle',
      extraPackages: 'qemu-guest-agent,spice-vdagent',
      desktopHints: ['thinclient', 'endpoint', 'kiosk', 'desktop']
    }
  },
  dedicated: {
    label: 'Dedicated Server mieten',
    defaults: {
      namePrefix: 'dedicated',
      memory: 32768,
      cores: 12,
      disk: 240,
      guestUser: 'ops',
      extraPackages: 'qemu-guest-agent,htop,curl',
      desktopHints: ['server', 'headless', 'kde']
    }
  }
};

export function configureProvisioning(nextHooks) {
  Object.assign(provisioningHooks, nextHooks || {});
}

function randomPassword(length) {
  const size = Math.max(16, Number(length || 20));
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%*+-_=';
  let output = '';
  if (typeof crypto !== 'undefined' && crypto && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint32Array(size);
    crypto.getRandomValues(bytes);
    for (let index = 0; index < size; index += 1) {
      output += alphabet[bytes[index] % alphabet.length];
    }
    return output;
  }
  for (let index = 0; index < size; index += 1) {
    output += alphabet[Math.floor(Math.random() * alphabet.length)];
  }
  return output;
}

function isModalPrefix(idPrefix) {
  return String(idPrefix || '') === 'prov-modal-';
}

function formIdForPrefix(idPrefix) {
  return isModalPrefix(idPrefix) ? 'provision-modal-grid' : 'provision-grid';
}

function setInputValue(id, value) {
  const node = qs(id);
  if (node) {
    node.value = String(value == null ? '' : value);
  }
}

function chooseSelectOption(select, hints) {
  if (!select || !Array.isArray(hints) || !hints.length) {
    return false;
  }
  const options = Array.from(select.options || []);
  const match = options.find((option) => {
    const text = (String(option.value || '') + ' ' + String(option.textContent || '')).toLowerCase();
    return hints.some((hint) => text.includes(String(hint || '').toLowerCase()));
  });
  if (!match) {
    return false;
  }
  select.value = match.value;
  return true;
}

function nextName(idPrefix, namePrefix) {
  const vmid = String(qs(idPrefix + 'vmid') ? qs(idPrefix + 'vmid').value : '').trim();
  const suffix = vmid || String(Date.now()).slice(-5);
  return String(namePrefix || 'beagle') + '-' + suffix;
}

function renderQuickIntentDeck(idPrefix) {
  const buttons = Object.entries(QUICK_INTENTS).map(([key, intent]) => {
    const { memory, cores, disk } = intent.defaults;
    return '<button type="button" class="button ghost provision-profile" data-provision-quick-intent="' + key +
      '" data-provision-prefix="' + escapeHtml(idPrefix) + '" data-provision-quick-create="1">' +
      '<strong>' + escapeHtml(intent.label) + '</strong><small>' + cores + ' vCPU · ' + (memory / 1024) + ' GiB RAM · ' + disk + ' GB</small></button>';
  });
  return '<details class="provision-quick-deck" data-provision-quick-deck="' + escapeHtml(idPrefix) + '">' +
    '<summary>VM mit Standardprofil sofort erstellen</summary><div class="provision-quick-actions">' +
    buttons.join('') + '</div><p class="provision-quick-note" data-provision-quick-note="' + escapeHtml(idPrefix) +
    '">Ein Klick erstellt die VM mit automatisch vergebenem Namen und Gast-Passwort.</p></details>';

}

function ensureQuickIntentDeck(idPrefix) {
  const form = qs(formIdForPrefix(idPrefix));
  if (!form || !form.parentNode) {
    return;
  }
  const selector = '[data-provision-quick-deck="' + CSS.escape(idPrefix) + '"]';
  if (form.parentNode.querySelector(selector)) {
    return;
  }
  form.insertAdjacentHTML('beforebegin', renderQuickIntentDeck(idPrefix));
}

function applyQuickIntent(idPrefix, intentKey) {
  const intent = QUICK_INTENTS[intentKey];
  if (!intent || !intent.defaults) {
    return false;
  }
  const defaults = intent.defaults;
  const desktopSelect = qs(idPrefix + 'desktop');
  const guestPassword = randomPassword(20);
  setInputValue(idPrefix + 'name', nextName(idPrefix, defaults.namePrefix));
  setInputValue(idPrefix + 'memory', defaults.memory);
  setInputValue(idPrefix + 'cores', defaults.cores);
  setInputValue(idPrefix + 'disk', defaults.disk);
  setInputValue(idPrefix + 'guest-user', defaults.guestUser || 'beagle');
  setInputValue(idPrefix + 'guest-access', 'managed');
  setInputValue(idPrefix + 'guest-password', guestPassword);
  setInputValue(idPrefix + 'extra-packages', defaults.extraPackages || '');
  chooseSelectOption(desktopSelect, defaults.desktopHints || []);
  const note = document.querySelector('[data-provision-quick-note="' + CSS.escape(idPrefix) + '"]');
  if (note) {
    note.textContent = (intent.label || intentKey) + ': Standardwerte geladen. Das Gast-Passwort wurde generiert.';
  }
  provisioningHooks.setBanner((intent.label || intentKey) + ': Standardwerte geladen.', 'info');
  return true;
}

export function runProvisionQuickIntent(intentKey, idPrefix, autoCreate) {
  const prefix = String(idPrefix || 'prov-');
  if (!qs(prefix + 'node')?.options.length) loadProvisioningCatalog(prefix);
  if (!applyQuickIntent(prefix, intentKey)) {
    provisioningHooks.setBanner('One-Click Profil nicht gefunden.', 'warn');
    return;
  }
  if (autoCreate) {
    createProvisionedVmWithPrefix(prefix);
  }
}

export function loadProvisioningCatalog(idPrefix, keepEdits = false) {
  const catalog = state.provisioningCatalog || {};
  const defaults = catalog.defaults || {};
  const nodes = Array.isArray(catalog.nodes) ? catalog.nodes : [];
  const desktopProfiles = Array.isArray(catalog.desktop_profiles) ? catalog.desktop_profiles : [];
  const bridges = Array.isArray(catalog.bridges) ? catalog.bridges : [];
  const storages = catalog.storages || {};
  const imagesStorages = Array.isArray(storages.images) ? storages.images : [];
  const isoStorages = Array.isArray(storages.iso) ? storages.iso : [];

  function fillSelect(selectId, items, valueFn, labelFn, selectedValue) {
    const select = qs(selectId);
    if (!select) {
      return;
    }
    if (!items.length) {
      select.innerHTML = '<option value="">Keine Auswahl verfügbar</option>';
      return;
    }
    const previousValue = select.value;
    const previousDefault = Array.from(select.options).find(option => option.defaultSelected) || select.options[0];
    const keepSelection = keepEdits && previousDefault && previousValue !== previousDefault.value;
    select.innerHTML = items.map((item) => {
      const value = String(valueFn(item));
      const label = String(labelFn(item));
      return '<option value="' + escapeHtml(value) + '"' + (value === String(selectedValue || '') ? ' selected' : '') + '>' + escapeHtml(label) + '</option>';
    }).join('');
    if (keepSelection && Array.from(select.options).some(option => option.value === previousValue)) {
      select.value = previousValue;
    }
  }

  fillSelect(idPrefix + 'node', nodes, (item) => item.name || '', (item) => (item.name || 'node') + ' (' + (item.status || 'unknown') + ')', defaults.node || '');
  fillSelect(idPrefix + 'desktop', desktopProfiles, (item) => item.id || '', (item) => item.label || item.id || 'desktop', defaults.desktop || '');
  fillSelect(idPrefix + 'bridge', bridges, (item) => item, (item) => item, defaults.bridge || '');
  fillSelect(idPrefix + 'disk-storage', imagesStorages, (item) => item.id || '', (item) => (item.id || 'storage') + ' [' + (item.type || 'n/a') + ']', defaults.disk_storage || '');
  fillSelect(idPrefix + 'iso-storage', isoStorages, (item) => item.id || '', (item) => (item.id || 'storage') + ' [' + (item.type || 'n/a') + ']', defaults.iso_storage || '');

  const inputDefaults = {
    vmid: defaults.next_vmid || '',
    name: defaults.next_vmid ? 'ubuntu-beagle-' + defaults.next_vmid : '',
    memory: defaults.memory || 4096,
    cores: defaults.cores || 4,
    disk: defaults.disk_gb || 64,
    'guest-user': defaults.guest_user || 'beagle',
    'guest-password': '',
    'extra-packages': ''
  };
  Object.entries(inputDefaults).forEach(([key, value]) => {
    const field = qs(idPrefix + key);
    if (!field) return;
    const edited = keepEdits && field.value !== field.defaultValue;
    field.defaultValue = String(value);
    if (!edited) field.value = String(value);
  });
  if (!keepEdits) setInputValue(idPrefix + 'guest-access', 'managed');
  ensureQuickIntentDeck(idPrefix);
}

export function renderProvisioningWorkspace() {
  const catalog = state.provisioningCatalog || {};
  const recentRequests = Array.isArray(catalog.recent_requests) ? catalog.recent_requests : [];
  loadProvisioningCatalog('prov-', Boolean(state.token));
  if (!state.token) loadProvisioningCatalog('prov-modal-');
  if (qs('provision-recent-body')) {
    if (!recentRequests.length) {
      qs('provision-recent-body').innerHTML = '<tr><td colspan="5" class="empty-cell">Bisher wurden keine Maschinen angelegt.</td></tr>';
    } else {
      qs('provision-recent-body').innerHTML = recentRequests.slice(0, 20).map((item) => {
        return '<tr data-vmid="' + escapeHtml(item.vmid || '') + '">' +
          '<td>' + escapeHtml(formatDate(item.updated_at || item.created_at || '')) + '</td>' +
          '<td><strong>' + escapeHtml(item.name || ('VM ' + item.vmid)) + '</strong><div class="vm-sub">#' + escapeHtml(item.vmid || '') + '</div></td>' +
          '<td>' + escapeHtml(item.node || '-') + '</td>' +
          '<td>' + escapeHtml(item.desktop_id || item.desktop || '-') + '</td>' +
          '<td>' + escapeHtml(item.provision_status || item.status || 'unknown') + '</td>' +
          '</tr>';
      }).join('');
    }
  }
}

function provisioningStepDescriptors() {
  return [
    { title: 'Eingaben prüfen', detail: 'Host und VM-Einstellungen prüfen.' },
    { title: 'Auftrag senden', detail: 'Der Manager übermittelt die Konfiguration.' },
    { title: 'VM auf dem Host anlegen', detail: 'Der Host bereitet Rechenleistung, Speicher und Netzwerk vor.' },
    { title: 'Inventar aktualisieren', detail: 'Der Manager lädt die aktuelle Maschinenliste.' }
  ];
}

export function openProvisionProgressModal(vmName) {
  const modal = qs('provision-progress-modal');
  const stepsNode = qs('provision-progress-steps');
  const titleNode = qs('provision-progress-title');
  const subtitleNode = qs('provision-progress-subtitle');
  const messageNode = qs('provision-progress-message');
  const openVmButton = qs('provision-progress-open-vm');
  const closeButton = qs('provision-progress-close');
  const descriptors = provisioningStepDescriptors();
  if (!modal || !stepsNode) {
    return;
  }
  provisionProgressState.running = true;
  provisionProgressState.vmid = null;
  provisionProgressState.stepIndex = -1;
  if (titleNode) {
    titleNode.textContent = 'VM wird erstellt: ' + String(vmName || 'Neue Beagle VM');
  }
  if (subtitleNode) {
    subtitleNode.textContent = 'Die Schritte zeigen den Stand des Auftrags.';
  }
  if (messageNode) {
    messageNode.className = 'banner info provision-progress-banner';
    messageNode.textContent = 'Provisioning gestartet ...';
  }
  if (openVmButton) {
    openVmButton.hidden = true;
    openVmButton.disabled = true;
  }
  if (closeButton) {
    closeButton.disabled = true;
    closeButton.textContent = 'Wird erstellt …';
  }
  stepsNode.innerHTML = descriptors.map((item, index) => {
    return '<li class="provision-progress-step" data-provision-step="' + String(index) + '"><span class="step-dot"></span><div><strong>' + escapeHtml(item.title) + '</strong><p>' + escapeHtml(item.detail) + '</p></div><span class="step-state">Ausstehend</span></li>';
  }).join('');
  modal.removeAttribute('hidden');
  modal.setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
}

export function setProvisionProgressMessage(message, tone) {
  const messageNode = qs('provision-progress-message');
  if (!messageNode) {
    return;
  }
  messageNode.className = 'banner ' + String(tone || 'info') + ' provision-progress-banner';
  messageNode.textContent = String(message || '');
}

export function setProvisionProgressStep(stepIndex, status, message) {
  const stepsNode = qs('provision-progress-steps');
  if (!stepsNode) {
    return;
  }
  const row = stepsNode.querySelector('[data-provision-step="' + String(stepIndex) + '"]');
  if (!row) {
    return;
  }
  row.classList.remove('is-active', 'is-done', 'is-error');
  if (status === 'active') {
    row.classList.add('is-active');
    provisionProgressState.stepIndex = stepIndex;
  } else if (status === 'done') {
    row.classList.add('is-done');
  } else if (status === 'error') {
    row.classList.add('is-error');
    provisionProgressState.stepIndex = stepIndex;
  }
  const stateNode = row.querySelector('.step-state');
  if (stateNode) {
    stateNode.textContent = String(message || status || 'pending');
  }
}

export function finishProvisionProgress(success, vmid, message) {
  const closeButton = qs('provision-progress-close');
  const openVmButton = qs('provision-progress-open-vm');
  provisionProgressState.running = false;
  provisionProgressState.vmid = Number(vmid || 0) || null;
  const title = qs('provision-progress-title');
  if (title) title.textContent = success ? 'Bereitstellung gestartet' : 'Bereitstellung fehlgeschlagen';
  if (success) {
    setProvisionProgressMessage(message || 'Bereitstellung gestartet.', 'ok');
  } else {
    setProvisionProgressMessage(message || 'Provisioning fehlgeschlagen.', 'warn');
  }
  if (closeButton) {
    closeButton.disabled = false;
    closeButton.textContent = 'Schließen';
  }
  if (openVmButton) {
    if (success && provisionProgressState.vmid) {
      openVmButton.hidden = false;
      openVmButton.disabled = false;
    } else {
      openVmButton.hidden = true;
      openVmButton.disabled = true;
    }
  }
}

export function openProvisionedVm() {
  const vmid = provisionProgressState.vmid;
  if (!vmid) return;
  closeProvisionProgressModal(false);
  window.location.hash = 'panel=inventory&vmid=' + vmid;
}

export function closeProvisionProgressModal(force) {
  const modal = qs('provision-progress-modal');
  let anyModalVisible = false;
  if (provisionProgressState.running && !force) {
    return;
  }
  if (!modal) {
    return;
  }
  modal.setAttribute('hidden', 'hidden');
  modal.setAttribute('aria-hidden', 'true');
  const modals = document.querySelectorAll('.modal');
  for (let index = 0; index < modals.length; index += 1) {
    if (!modals[index].hasAttribute('hidden')) {
      anyModalVisible = true;
      break;
    }
  }
  if (!anyModalVisible) {
    document.body.classList.remove('modal-open');
  }
}

export function setProvisionCreateButtonsDisabled(disabled) {
  if (qs('provision-create')) {
    qs('provision-create').disabled = Boolean(disabled);
  }
  if (qs('provision-modal-create')) {
    qs('provision-modal-create').disabled = Boolean(disabled);
  }
}

export async function prepareInstallationMedia() {
  if (!state.provisioningCatalog?.media_preparation_supported) return;
  setProvisionProgressMessage('Der Host bereitet das Installationsmedium vor. Beim ersten Start lädt er das Ubuntu-Abbild herunter.', 'info');
  const job = await postJson('/provisioning/media/prepare', {}, { __timeoutMs: 120000 });
  if (!job.job_id) throw new Error('Der Host hat keine Auftrags-ID gemeldet.');
  const path = '/jobs/' + encodeURIComponent(job.job_id);
  let failures = 0;
  while (true) {
    let current;
    try {
      current = await request(path, { __timeoutMs: 45000 });
    } catch (error) {
      // Only retry the status read. The original host job can still be running.
      if (!isTransientNetworkError(error) && ![408, 429, 502, 503, 504].includes(error.status)) throw error;
      if (++failures > 5) {
        throw new Error('Der Host meldet keinen Fortschritt. Die Vorbereitung läuft möglicherweise weiter. Bitte die Bereitstellung erneut öffnen.');
      }
      setProvisionProgressMessage('Der Host antwortet gerade nicht. Der Status wird erneut abgefragt …', 'warn');
      await new Promise(resolve => window.setTimeout(resolve, Math.min(10000, 2000 * failures)));
      continue;
    }
    failures = 0;
    if (current.status === 'completed') return;
    if (current.status !== 'pending' && current.status !== 'running') {
      throw new Error(current.error || 'Das Installationsmedium konnte nicht vorbereitet werden.');
    }
    setProvisionProgressMessage(current.message || 'Der Host bereitet das Installationsmedium vor …', 'info');
    await new Promise(resolve => window.setTimeout(resolve, 2000));
  }
}

export function createProvisionedVmWithPrefix(idPrefix) {
  const payload = {
    node: String(qs(idPrefix + 'node') ? qs(idPrefix + 'node').value : '').trim(),
    vmid: Number(qs(idPrefix + 'vmid') ? qs(idPrefix + 'vmid').value : 0) || undefined,
    name: String(qs(idPrefix + 'name') ? qs(idPrefix + 'name').value : '').trim(),
    desktop: String(qs(idPrefix + 'desktop') ? qs(idPrefix + 'desktop').value : '').trim(),
    memory: Number(qs(idPrefix + 'memory') ? qs(idPrefix + 'memory').value : 0) || undefined,
    cores: Number(qs(idPrefix + 'cores') ? qs(idPrefix + 'cores').value : 0) || undefined,
    disk_gb: Number(qs(idPrefix + 'disk') ? qs(idPrefix + 'disk').value : 0) || undefined,
    bridge: String(qs(idPrefix + 'bridge') ? qs(idPrefix + 'bridge').value : '').trim(),
    disk_storage: String(qs(idPrefix + 'disk-storage') ? qs(idPrefix + 'disk-storage').value : '').trim(),
    iso_storage: String(qs(idPrefix + 'iso-storage') ? qs(idPrefix + 'iso-storage').value : '').trim(),
    guest_user: String(qs(idPrefix + 'guest-user') ? qs(idPrefix + 'guest-user').value : '').trim(),
    guest_access: qs(idPrefix + 'guest-access')?.value || 'managed',
    guest_password: String(qs(idPrefix + 'guest-password') ? qs(idPrefix + 'guest-password').value : ''),
    extra_packages: parseCommaList(qs(idPrefix + 'extra-packages') ? qs(idPrefix + 'extra-packages').value : ''),
    start: true
  };
  const form = qs(formIdForPrefix(idPrefix));
  if (form && !form.reportValidity()) return;
  if (!payload.node) {
    provisioningHooks.setBanner('Kein Zielhost verfügbar. Bitte den Katalog aktualisieren.', 'warn');
    return;
  }
  if (!payload.guest_password) {
    provisioningHooks.setBanner('Provisioning: Guest-Passwort ist erforderlich.', 'warn');
    return;
  }
  if (payload.guest_password.length < MIN_GUEST_PASSWORD_LEN) {
    provisioningHooks.setBanner('Provisioning: Guest-Passwort ist zu kurz (min. ' + String(MIN_GUEST_PASSWORD_LEN) + ').', 'warn');
    return;
  }
  if (idPrefix === 'prov-modal-') {
    closeProvisionModal();
  }
  openProvisionProgressModal(payload.name || ('vm-' + String(payload.vmid || 'auto')));
  setProvisionProgressStep(0, 'active', 'Läuft');
  setProvisionProgressMessage('Konfiguration wird geprüft …', 'info');
  setProvisionCreateButtonsDisabled(true);
  return runSingleFlight('provision-create', () => {
    setProvisionProgressStep(0, 'done', 'ok');
    setProvisionProgressStep(1, 'active', 'Läuft');
    setProvisionProgressMessage('Provisioning-Request wird an den Host gesendet ...', 'info');
    provisioningHooks.setBanner('Provisioning: VM wird erstellt ...', 'info');
    return prepareInstallationMedia().then(() => {
      setProvisionProgressMessage('Der Host erstellt die virtuelle Maschine …', 'info');
      return postJson('/provisioning/vms', payload, { __timeoutMs: 180000 });
    }).then((response) => {
      loadProvisioningCatalog(idPrefix);
      const vm = response && response.provisioned_vm ? response.provisioned_vm : {};
      const vmid = Number(vm.vmid || payload.vmid || 0);
      setProvisionProgressStep(1, 'done', 'ok');
      setProvisionProgressStep(2, 'active', 'Läuft');
      setProvisionProgressMessage('Host meldet VM-Initialisierung fuer #' + String(vmid || '?') + ' ...', 'info');
      provisioningHooks.addToActivityLog('provision-create', vmid || null, 'ok', 'VM erstellt: ' + (payload.name || ''));
      provisioningHooks.setBanner('Provisioning gestartet fuer VM ' + (vmid || '?') + '.', 'ok');
      state.provisioningCatalog = state.provisioningCatalog || {};
      state.provisioningCatalog.recent_requests = [{
        vmid,
        name: vm.name || payload.name || ('VM ' + String(vmid || '?')),
        node: vm.node || payload.node || '',
        desktop_id: payload.desktop || '',
        provision_status: 'queued',
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString()
      }].concat(Array.isArray(state.provisioningCatalog.recent_requests) ? state.provisioningCatalog.recent_requests : []).slice(0, 20);
      renderProvisioningWorkspace();
      setProvisionProgressStep(2, 'done', 'ok');
      setProvisionProgressStep(3, 'active', 'Läuft');
      setProvisionProgressMessage('Dashboard und Inventar werden aktualisiert ...', 'info');
      return provisioningHooks.loadDashboard().then(() => {
        setProvisionProgressStep(3, 'done', 'ok');
        finishProvisionProgress(true, vmid, vmid
          ? 'Bereitstellung für VM #' + vmid + ' erfolgreich gestartet.'
          : 'Bereitstellung gestartet. Der Host hat keine VM-ID gemeldet.');
      }).catch(() => {
        setProvisionProgressStep(3, 'error', 'Ausstehend');
        finishProvisionProgress(true, vmid, 'Auftrag angenommen. Das Inventar ist derzeit nicht erreichbar.');

      });
    }).catch((error) => {
      if (provisionProgressState.stepIndex >= 0) {
        setProvisionProgressStep(provisionProgressState.stepIndex, 'error', 'Fehler');
      }
      finishProvisionProgress(false, null, 'Bereitstellung fehlgeschlagen: ' + error.message);
      provisioningHooks.addToActivityLog('provision-create', null, 'warn', error.message);
      provisioningHooks.setBanner('Bereitstellung fehlgeschlagen: ' + error.message, 'warn');
    });
  }).finally(() => {
    setProvisionCreateButtonsDisabled(false);
  });
}

export function createProvisionedVm() {
  return createProvisionedVmWithPrefix('prov-');
}

export function createProvisionedVmFromModal() {
  return createProvisionedVmWithPrefix('prov-modal-');
}

export function openProvisionModal() {
  const modal = qs('provision-modal');
  if (modal) {
    modal.removeAttribute('hidden');
    modal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('modal-open');
    loadProvisioningCatalog('prov-modal-');
    if (qs('prov-modal-name')) {
      qs('prov-modal-name').focus();
    }
  }
}

export function closeProvisionModal() {
  const modal = qs('provision-modal');
  if (modal) {
    modal.setAttribute('hidden', 'hidden');
    modal.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('modal-open');
  }
}

export function openProvisioningWorkspace() {
  openProvisionModal();
}
