import {
  config,
  panelMeta,
  state
} from './state.js';
import { qs, text } from './dom.js';
import { fetchWithTimeout, resolveApiTarget } from './api.js';
import { clearPersistedTokens, setSessionTokens } from './auth.js';

const panelHooks = {
  loadSettingsForPanel() {},
  loadIdentityProviders() {},
  loadAuditPanel() {},
  loadAuditExportTargets() {},
  loadAuditFailureQueue() {},
  stopDetailMetrics() {},
  renderActivePanel() {}
};

export function configurePanels(nextHooks) {
  Object.assign(panelHooks, nextHooks || {});
}

export function applyTitle(pageTitle) {
  const title = String(config.title || 'Beagle OS Web UI');
  document.title = pageTitle ? pageTitle + ' · ' + title : title;
  document.querySelectorAll('.console-hostname').forEach(node => {
    node.textContent = window.location.host;
  });
}

export function consumeTokenFromLocation() {
  if (config.allowHashToken !== true) {
    return;
  }
  const hash = String(window.location.hash || '').replace(/^#/, '');
  if (!hash) {
    return;
  }
  const tokenMatch = hash.match(/(?:^|&)beagle_token=([^&]+)/);
  if (!tokenMatch) {
    return;
  }
  const params = new URLSearchParams(hash);
  const token = String(params.get('beagle_token') || '').trim();
  if (!token) {
    return;
  }
  setSessionTokens(token, '');
  if (qs('api-token')) {
    qs('api-token').value = token;
  }
  if (window.history && window.history.replaceState) {
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
  } else {
    window.location.hash = '';
  }
}

export function parseAppHash() {
  const raw = String(window.location.hash || '').replace(/^#/, '');
  if (!raw || raw.indexOf('beagle_token=') !== -1) {
    return {};
  }
  const params = new URLSearchParams(raw);
  return {
    panel: String(params.get('panel') || '').trim(),
    vmid: String(params.get('vmid') || '').trim(),
    detail: String(params.get('detail') || '').trim()
  };
}

export function syncHash(push = false) {
  const params = new URLSearchParams();
  if (state.activePanel && state.activePanel !== 'overview') {
    params.set('panel', state.activePanel);
  }
  if (state.activePanel === 'inventory' && state.selectedVmid) {
    params.set('vmid', String(state.selectedVmid));
  }
  if (state.activePanel === 'inventory' && state.selectedVmid && state.activeDetailPanel && state.activeDetailPanel !== 'summary') {
    params.set('detail', state.activeDetailPanel);
  }
  const next = params.toString();
  const current = String(window.location.hash || '').replace(/^#/, '');
  if (current !== next) {
    if (window.history && window.history.replaceState) {
      const url = window.location.pathname + window.location.search + (next ? '#' + next : '');
      if (push) window.history.pushState(null, '', url);
      else window.history.replaceState(null, '', url);
    } else {
      window.location.hash = next;
    }
  }
}

export function updateSessionChrome() {
  const chip = qs('session-chip');
  if (chip) chip.textContent = state.user?.username || (state.token ? 'Verbunden' : 'Abgemeldet');
}

export function setAuthMode(connected) {
  document.body.classList.toggle('auth-only', !connected);
  if (connected) {
    document.body.classList.remove('auth-modal-open');
    setModalState(qs('auth-modal'), false);
    setModalState(qs('onboarding-modal'), false);
  } else {
    document.body.classList.add('auth-modal-open');
    if (!state.onboarding?.pending) setModalState(qs('auth-modal'), true);
  }
  updateSessionChrome();
}

export function setBanner(message, tone) {
  const node = qs('auth-status');
  if (node) {
    node.className = 'banner ' + String(tone || 'info');
    node.textContent = message;
    node.hidden = !message;
  }
  for (const id of ['auth-feedback', 'onboarding-feedback']) {
    const feedback = qs(id);
    if (!feedback) continue;
    const visible = Boolean(message) && ['warn', 'danger'].includes(tone) && !feedback.closest('.modal').hidden;
    feedback.textContent = visible ? message : '';
    feedback.hidden = !visible;
    feedback.dataset.tone = String(tone || 'info');
  }
}

function setModalState(modal, open) {
  if (!modal) {
    return;
  }
  if (!open) {
    const active = document.activeElement;
    if (active && modal.contains(active) && typeof active.blur === 'function') {
      active.blur();
    }
  }
  modal.hidden = !open;
  modal.setAttribute('aria-hidden', open ? 'false' : 'true');
  if ('inert' in modal) {
    modal.inert = !open;
  } else if (open) {
    modal.removeAttribute('inert');
  } else {
    modal.setAttribute('inert', '');
  }
}

function closeTransientModalsForNavigation() {
  window.dispatchEvent(new CustomEvent('beagle:before-panel-change'));
  document.querySelectorAll('.modal').forEach((modal) => {
    if (modal.classList.contains('auth-modal')) {
      return;
    }
    if (modal instanceof HTMLDialogElement) {
      if (modal.open) modal.close();
      modal.hidden = false;
      return;
    }
    modal.hidden = true;
    modal.setAttribute('aria-hidden', 'true');
  });
  document.body.classList.remove('modal-open');
}

export function requestConfirm(opts) {
  const options = opts || {};
  return new Promise((resolve) => {
    const modal = qs('confirm-modal');
    const titleEl = qs('confirm-title');
    const msgEl = qs('confirm-message');
    const acceptBtn = qs('confirm-accept');
    const cancelBtn = qs('confirm-cancel');
    if (!modal || !titleEl || !msgEl || !acceptBtn || !cancelBtn) {
      resolve(window.confirm(String(options.message || 'Aktion ausführen?')));
      return;
    }
    if (!modal.hidden) {
      resolve(false);
      return;
    }
    titleEl.textContent = String(options.title || 'Aktion bestätigen');
    msgEl.textContent = String(options.message || 'Aktion ausführen?');
    acceptBtn.textContent = String(options.confirmLabel || 'Bestätigen');
    cancelBtn.textContent = String(options.cancelLabel || 'Abbrechen');
    acceptBtn.classList.remove('danger', 'primary');
    acceptBtn.classList.add(options.danger ? 'danger' : 'primary');
    setModalState(modal, true);
    document.body.classList.add('modal-open');

    function close(result) {
      setModalState(modal, false);
      document.body.classList.remove('modal-open');
      acceptBtn.removeEventListener('click', onAccept);
      cancelBtn.removeEventListener('click', onCancel);
      window.removeEventListener('beagle:before-panel-change', onCancel);
      modal.removeEventListener('click', onBackdrop);
      resolve(Boolean(result));
    }

    function onAccept() {
      close(true);
    }

    function onCancel() {
      close(false);
    }

    function onBackdrop(event) {
      if (event.target === modal) {
        close(false);
      }
    }

    acceptBtn.addEventListener('click', onAccept);
    cancelBtn.addEventListener('click', onCancel);
    window.addEventListener('beagle:before-panel-change', onCancel);
    modal.addEventListener('click', onBackdrop);
    (options.danger ? cancelBtn : acceptBtn).focus();
  });
}

export function setActivePanel(panelName, options) {
  const opts = options || {};
  const next = panelMeta[panelName] ? panelName : 'overview';
  if (next !== state.activePanel) {
    closeTransientModalsForNavigation();
    window.scrollTo(0, 0);
  }
  const leavingDetail = state.selectedVmid && (next !== 'inventory' || !opts.preserveInventorySelection);
  const changed = next !== state.activePanel || leavingDetail;
  state.activePanel = next;
  try {
    localStorage.setItem('beagle.ui.activePanel', next);
  } catch (error) {
    void error;
  }
  document.querySelectorAll('[data-panel]').forEach((node) => {
    const current = node.getAttribute('data-panel') === next;
    node.classList.toggle('nav-item-active', current);
    if (current) {
      node.setAttribute('aria-current', 'page');
      const group = node.closest('.nav-group');
      if (group) group.open = true;
    } else {
      node.removeAttribute('aria-current');
    }
  });
  document.querySelectorAll('[data-panel-section]').forEach((node) => {
    const sectionPanel = node.getAttribute('data-panel-section');
    node.classList.toggle('panel-section-active', sectionPanel === next);
  });
  if (leavingDetail) {
    state.selectedVmid = null;
    panelHooks.stopDetailMetrics();
    const detail = qs('vm-detail-page');
    detail.hidden = true;
    detail.classList.remove('panel-section-active');
    qs('inventory-section').hidden = false;
  }
  const meta = panelMeta[next] || panelMeta.overview;
  text('panel-crumb', next === 'overview' ? 'Übersicht' : meta.title);
  applyTitle(meta.title);
  text('panel-title', meta.title);
  text('panel-description', meta.description);
  if (next.indexOf('settings_') === 0) {
    panelHooks.loadSettingsForPanel(next);
  }
  if (next === 'audit') {
    Promise.resolve(panelHooks.loadAuditPanel()).catch((error) => {
      void error;
    });
    Promise.resolve(panelHooks.loadAuditExportTargets()).catch((error) => {
      void error;
    });
    Promise.resolve(panelHooks.loadAuditFailureQueue()).catch((error) => {
      void error;
    });
  }
  Promise.resolve(panelHooks.renderActivePanel(next)).catch((error) => {
    void error;
  });
  if (!opts.fromHash) syncHash(changed);
}

export function setActiveDetailPanel(panelName) {
  const tabs = Array.from(document.querySelectorAll('#detail-tabbar [role=tab]'));
  const next = tabs.some(tab => tab.dataset.detailPanel === panelName) ? panelName : 'summary';
  state.activeDetailPanel = next;
  try {
    localStorage.setItem('beagle.ui.activeDetailPanel', next);
  } catch (error) {
    void error;
  }
  tabs.forEach(tab => {
    const key = tab.dataset.detailPanel;
    const active = key === next;
    tab.id = 'vm-tab-' + key;
    tab.setAttribute('aria-selected', String(active));
    tab.tabIndex = active ? 0 : -1;
    tab.classList.toggle('detail-tab-active', active);
  });
  document.querySelectorAll('#detail-stack .detail-panel').forEach(panel => {
    const key = panel.dataset.detailPanel;
    const tab = document.getElementById('vm-tab-' + key);
    panel.id = 'vm-panel-' + key;
    panel.setAttribute('aria-labelledby', tab.id);
    tab.setAttribute('aria-controls', panel.id);
    panel.classList.toggle('detail-panel-active', key === next);
  });
  syncHash();
}

export function openAuthModal() {
  if (state.onboarding && state.onboarding.pending) {
    openOnboardingModal();
    return;
  }
  const password = qs('auth-password');
  if (password) password.type = 'password';
  qs('toggle-password')?.setAttribute('aria-pressed', 'false');
  setModalState(qs('auth-modal'), true);
  document.body.classList.add('auth-modal-open');
  Promise.resolve(panelHooks.loadIdentityProviders()).catch((error) => {
    void error;
  });
  const field = qs('auth-username') || qs('api-token');
  let rememberedUsername = '';
  try {
    rememberedUsername = String(localStorage.getItem('beagle.auth.username') || '').trim();
  } catch (error) {
    void error;
  }
  if (rememberedUsername && qs('auth-username') && !String(qs('auth-username').value || '').trim()) {
    qs('auth-username').value = rememberedUsername;
  }
  if (field) {
    window.setTimeout(() => {
      field.focus();
      if (typeof field.select === 'function') {
        field.select();
      }
    }, 30);
  }
}

export function closeAuthModal() {
  if (!document.body.classList.contains('auth-only')) {
    document.body.classList.remove('auth-modal-open');
  }
  setModalState(qs('auth-modal'), false);
}

export function openOnboardingModal() {
  const modal = qs('onboarding-modal');
  if (!modal) {
    return;
  }
  setModalState(qs('auth-modal'), false);
  setModalState(modal, true);
  document.body.classList.add('auth-modal-open');
  const username = qs('onboarding-username');
  if (username && !String(username.value || '').trim()) {
    username.value = 'admin';
  }
  if (username) {
    window.setTimeout(() => {
      username.focus();
      username.select();
    }, 30);
  }
}

export function closeOnboardingModal() {
  const modal = qs('onboarding-modal');
  if (!modal) {
    return;
  }
  setModalState(modal, false);
  setModalState(qs('auth-modal'), !state.token);
}

export function fetchOnboardingStatus() {
  const requestStatus = () => {
    return fetchWithTimeout(resolveApiTarget('/auth/onboarding/status'), {
      method: 'GET',
      credentials: 'same-origin'
    }).then((response) => {
      if (!response.ok) {
        throw new Error('HTTP ' + response.status);
      }
      return response.json();
    });
  };

  // Frontend bootstrap should tolerate short backend restarts and upstream warmup.
  const retryableStatus = { 502: true, 503: true, 504: true };
  const requestWithRetry = (attempt) => {
    return requestStatus().catch((error) => {
      const match = /HTTP\s+(\d{3})/i.exec(String(error && error.message ? error.message : ''));
      const status = match ? Number(match[1]) : 0;
      const shouldRetry = Boolean(retryableStatus[status]) && attempt < 3;
      if (!shouldRetry) {
        throw error;
      }
      const delayMs = 350 * attempt;
      return new Promise((resolve) => window.setTimeout(resolve, delayMs)).then(() => {
        return requestWithRetry(attempt + 1);
      });
    });
  };

  return requestWithRetry(1).then((payload) => {
    const onboarding = payload && payload.onboarding ? payload.onboarding : {};
    state.onboarding = {
      pending: Boolean(onboarding.pending),
      completed: Boolean(onboarding.completed)
    };
    if (state.onboarding.pending) {
      clearPersistedTokens();
      state.user = null;
      setAuthMode(false);
      setBanner('Ersteinrichtung erforderlich: bitte Administrator anlegen.', 'warn');
      openOnboardingModal();
    } else {
      closeOnboardingModal();
    }
    return state.onboarding;
  });
}

export function completeOnboarding() {
  const username = String(qs('onboarding-username') ? qs('onboarding-username').value : '').trim();
  const password = String(qs('onboarding-password') ? qs('onboarding-password').value : '');
  const passwordConfirm = String(qs('onboarding-password-confirm') ? qs('onboarding-password-confirm').value : '');
  if (!username || !password) {
    setBanner('Onboarding: Benutzername und Passwort sind erforderlich.', 'warn');
    return Promise.resolve();
  }
  if (password !== passwordConfirm) {
    setBanner('Die eingegebenen Passwörter stimmen nicht überein.', 'warn');
    qs('onboarding-password-confirm')?.focus();
    return Promise.resolve();
  }
  return fetchWithTimeout(resolveApiTarget('/auth/onboarding/complete'), {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username,
      password,
      password_confirm: passwordConfirm
    })
  }).then((response) => {
    return response.text().then((body) => {
      let payload = {};
      try {
        payload = JSON.parse(body || '{}');
      } catch (error) {
        void error;
      }
      if (!response.ok) {
        throw new Error(payload.error || ('HTTP ' + response.status));
      }
      state.onboarding = {
        pending: false,
        completed: true
      };
      closeOnboardingModal();
      if (qs('onboarding-password')) {
        qs('onboarding-password').value = '';
      }
      if (qs('onboarding-password-confirm')) {
        qs('onboarding-password-confirm').value = '';
      }
      if (qs('auth-username')) {
        qs('auth-username').value = username;
      }
      setBanner('Ersteinrichtung abgeschlossen. Bitte jetzt anmelden.', 'ok');
    });
  }).catch((error) => {
    setBanner('Onboarding fehlgeschlagen: ' + error.message, 'warn');
  });
}

export function accountShell() {
  const toggle = qs('avatar-toggle');
  return toggle ? toggle.closest('.account-shell') : null;
}

export function closeAccountMenu() {
  const shell = accountShell();
  if (shell) {
    shell.classList.remove('menu-open');
    qs('avatar-toggle')?.setAttribute('aria-expanded', 'false');
  }
}
