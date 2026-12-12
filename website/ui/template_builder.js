import { request, runSingleFlight } from './api.js';
import { parseCommaList } from './inventory.js';
import { qs } from './dom.js';

const templateBuilderHooks = {
  setBanner() {},
  addToActivityLog() {},
  loadDashboard() {
    return Promise.resolve();
  }
};

const templateBuilderProgressState = { running: false };
const TEMPLATE_PROGRESS_STEPS = [
  { title: 'Eingaben geprüft', detail: 'Quell-VM und Vorlagenname stehen fest.' },
  { title: 'Vorlage auf dem Host erstellen', detail: 'VM-Abbild vorbereiten, exportieren und im Katalog registrieren.' }
];

function hasVisibleModal() {
  const modals = document.querySelectorAll('.modal');
  for (let index = 0; index < modals.length; index += 1) {
    if (!modals[index].hasAttribute('hidden')) {
      return true;
    }
  }
  return false;
}

function closeTemplateBuilderModalInternal() {
  const modal = qs('template-builder-modal');
  if (!modal) {
    return;
  }
  modal.setAttribute('hidden', 'hidden');
  modal.setAttribute('aria-hidden', 'true');
  if (!hasVisibleModal()) {
    document.body.classList.remove('modal-open');
  }
}

function setTemplateProgressMessage(message, tone) {
  const node = qs('template-builder-progress-message');
  if (!node) {
    return;
  }
  node.className = 'banner ' + String(tone || 'info') + ' provision-progress-banner';
  node.textContent = String(message || '');
}

function setTemplateProgressStep(stepIndex, status, detail) {
  const list = qs('template-builder-progress-steps');
  if (!list) {
    return;
  }
  const item = list.querySelector('[data-template-step="' + String(stepIndex) + '"]');
  if (!item) {
    return;
  }
  item.classList.remove('is-active', 'is-done', 'is-error');
  if (status === 'active') {
    item.classList.add('is-active');
  } else if (status === 'done') {
    item.classList.add('is-done');
  } else if (status === 'error') {
    item.classList.add('is-error');
  }
  const stateNode = item.querySelector('.step-state');
  if (stateNode) {
    stateNode.textContent = String(detail || status || 'pending');
  }
}

function openTemplateProgressModal(templateName) {
  const modal = qs('template-builder-progress-modal');
  const list = qs('template-builder-progress-steps');
  const title = qs('template-builder-progress-title');
  const subtitle = qs('template-builder-progress-subtitle');
  const closeButton = qs('template-builder-progress-close');
  if (!modal || !list) {
    return;
  }
  templateBuilderProgressState.running = true;
  if (title) {
    title.textContent = String(templateName || 'Neue Vorlage');
  }
  if (subtitle) {
    subtitle.textContent = 'Vorlage erstellen';
  }
  list.innerHTML = TEMPLATE_PROGRESS_STEPS.map((step, index) => {
    return '<li class="provision-progress-step" data-template-step="' + String(index) + '">' +
      '<span class="step-dot"></span><div><strong>' + String(step.title) + '</strong><p>' + String(step.detail) + '</p></div><span class="step-state">Ausstehend</span></li>';
  }).join('');
  setTemplateProgressStep(0, 'done', 'Erledigt');
  setTemplateProgressStep(1, 'active', 'Läuft');
  setTemplateProgressMessage('Warte auf Rückmeldung vom Host …', 'info');
  if (closeButton) {
    closeButton.disabled = true;
    closeButton.textContent = 'Läuft …';
  }
  modal.removeAttribute('hidden');
  modal.setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
}

function finishTemplateProgress(success, message) {
  const closeButton = qs('template-builder-progress-close');
  templateBuilderProgressState.running = false;
  if (success) {
    setTemplateProgressStep(1, 'done', 'Erledigt');
    setTemplateProgressMessage(message || 'Template erfolgreich erstellt.', 'ok');
  } else {
    setTemplateProgressStep(1, 'error', 'Fehlgeschlagen');
    setTemplateProgressMessage(message || 'Vorlage konnte nicht erstellt werden.', 'warn');
  }
  if (closeButton) {
    closeButton.disabled = false;
    closeButton.textContent = 'Schließen';
  }
}

function closeTemplateProgressModalInternal(force) {
  const modal = qs('template-builder-progress-modal');
  if (!modal) {
    return;
  }
  if (templateBuilderProgressState.running && !force) {
    return;
  }
  modal.setAttribute('hidden', 'hidden');
  modal.setAttribute('aria-hidden', 'true');
  if (!hasVisibleModal()) {
    document.body.classList.remove('modal-open');
  }
}

function defaultTemplateName(vmid) {
  const now = new Date();
  const stamp = String(now.getFullYear()) +
    String(now.getMonth() + 1).padStart(2, '0') +
    String(now.getDate()).padStart(2, '0') + '-' +
    String(now.getHours()).padStart(2, '0') +
    String(now.getMinutes()).padStart(2, '0');
  return 'golden-vm' + String(vmid) + '-' + stamp;
}

function collectTemplatePayload() {
  const vmid = Number(qs('template-source-vmid') ? qs('template-source-vmid').value : 0) || 0;
  const payload = {
    template_id: String(qs('template-id') ? qs('template-id').value : '').trim(),
    source_vmid: vmid,
    template_name: String(qs('template-name') ? qs('template-name').value : '').trim(),
    os_family: String(qs('template-os-family') ? qs('template-os-family').value : 'linux').trim() || 'linux',
    storage_pool: String(qs('template-storage-pool') ? qs('template-storage-pool').value : 'local').trim() || 'local',
    snapshot_name: String(qs('template-snapshot-name') ? qs('template-snapshot-name').value : 'sealed').trim() || 'sealed',
    cpu_cores: Number(qs('template-cpu-cores') ? qs('template-cpu-cores').value : 2) || 2,
    memory_mib: Number(qs('template-memory-mib') ? qs('template-memory-mib').value : 4096) || 4096,
    software_packages: parseCommaList(qs('template-software-packages') ? qs('template-software-packages').value : ''),
    notes: String(qs('template-notes') ? qs('template-notes').value : '').trim()
  };
  return payload;
}

export function configureTemplateBuilder(nextHooks) {
  Object.assign(templateBuilderHooks, nextHooks || {});
}

export function openTemplateBuilderModal(vmid, seed) {
  const template = seed && typeof seed === 'object' ? seed : null;
  const numericVmid = Number((template && template.source_vmid) || vmid || 0) || 0;
  const modal = qs('template-builder-modal');
  if (!modal || !numericVmid) {
    return;
  }
  if (qs('template-source-vmid')) {
    qs('template-source-vmid').value = String(numericVmid);
  }
  if (qs('template-id')) {
    qs('template-id').value = template && template.template_id ? String(template.template_id) : '';
  }
  if (qs('template-name')) {
    qs('template-name').value = template && template.template_name
      ? String(template.template_name)
      : defaultTemplateName(numericVmid);
  }
  if (qs('template-os-family')) {
    qs('template-os-family').value = template && template.os_family ? String(template.os_family) : 'linux';
  }
  if (qs('template-storage-pool')) {
    qs('template-storage-pool').value = template && template.storage_pool ? String(template.storage_pool) : 'local';
  }
  if (qs('template-snapshot-name')) {
    qs('template-snapshot-name').value = template && template.snapshot_name ? String(template.snapshot_name) : 'sealed';
  }
  if (qs('template-cpu-cores')) {
    qs('template-cpu-cores').value = template && Number.isFinite(Number(template.cpu_cores)) ? String(template.cpu_cores) : '2';
  }
  if (qs('template-memory-mib')) {
    qs('template-memory-mib').value = template && Number.isFinite(Number(template.memory_mib)) ? String(template.memory_mib) : '4096';
  }
  if (qs('template-software-packages')) {
    qs('template-software-packages').value = template && Array.isArray(template.software_packages)
      ? template.software_packages.join(',')
      : '';
  }
  if (qs('template-notes')) {
    qs('template-notes').value = template && template.notes ? String(template.notes) : '';
  }
  modal.removeAttribute('hidden');
  modal.setAttribute('aria-hidden', 'false');
  document.body.classList.add('modal-open');
}

export function closeTemplateBuilderModal() {
  closeTemplateBuilderModalInternal();
}

export function closeTemplateBuilderProgressModal() {
  closeTemplateProgressModalInternal(false);
}

export function createTemplateFromModal() {
  const payload = collectTemplatePayload();
  if (!payload.source_vmid) {
    templateBuilderHooks.setBanner('Bitte eine Quell-VM auswählen.', 'warn');
    return;
  }
  if (!payload.template_name) {
    templateBuilderHooks.setBanner('Bitte einen Namen für die Vorlage eingeben.', 'warn');
    return;
  }

  closeTemplateBuilderModalInternal();
  openTemplateProgressModal(payload.template_name);

  runSingleFlight('template-builder:' + String(payload.source_vmid), () => {
    return request('/pool-templates', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then((result) => {
      const templateId = String(result && result.template_id || payload.template_id || payload.template_name || 'template');
      finishTemplateProgress(true, 'Vorlage ' + templateId + ' erfolgreich erstellt.');
      templateBuilderHooks.addToActivityLog('template-create', payload.source_vmid, 'ok', templateId);
      templateBuilderHooks.setBanner('Vorlage ' + templateId + ' erstellt.', 'ok');
      return Promise.resolve(templateBuilderHooks.loadDashboard({ force: true })).catch(() => {
        templateBuilderHooks.setBanner('Vorlage erstellt. Der Katalog konnte nicht aktualisiert werden.', 'warn');
      });
    }).catch((error) => {
      finishTemplateProgress(false, 'Vorlage konnte nicht erstellt werden: ' + error.message);
      templateBuilderHooks.addToActivityLog('template-create', payload.source_vmid, 'warn', error.message);
      templateBuilderHooks.setBanner('Vorlage konnte nicht erstellt werden: ' + error.message, 'warn');
    });
  });
}
