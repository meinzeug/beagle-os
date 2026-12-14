import {
  MAX_USERNAME_LEN,
  MIN_PASSWORD_LEN,
  SESSION_IDLE_TIMEOUT_MS,
  USERNAME_PATTERN,
  browserCommon,
  config,
  resetVirtualizationInspector,
  state
} from './state.js';
import { qs } from './dom.js';
import { fetchWithTimeout, resolveApiTarget } from './api.js';
import { t } from './i18n.js';

let tokenStore = null;
let refreshTokenStore = null;
let refreshInFlight = null;
let loginInFlight = null;
let authLockCountdownTimer = null;
let sessionLastActivityAt = Date.now();

const uiHooks = {
  setAuthMode() {},
  setBanner() {},
  updateSessionChrome() {},
  renderInventory() {},
  renderVirtualizationOverview() {},
  renderVirtualizationPanel() {},
  renderVirtualizationInspector() {},
  renderProvisioningWorkspace() {},
  renderEndpointsOverview() {},
  renderClusterPanel() {},
  clearSecretVault() {},
  addToActivityLog() {},
  connectLiveUpdates() {},
  disconnectLiveUpdates() {}
};

function readStoredToken() {
  return tokenStore ? tokenStore.read() : '';
}

function writeStoredToken(token) {
  if (tokenStore) {
    tokenStore.write(token);
  }
}

function clearStoredToken() {
  if (tokenStore) {
    tokenStore.clear();
  }
}

function readStoredRefreshToken() {
  return refreshTokenStore ? refreshTokenStore.read() : '';
}

function writeStoredRefreshToken(token) {
  if (refreshTokenStore) {
    refreshTokenStore.write(token);
  }
}

function clearStoredRefreshToken() {
  if (refreshTokenStore) {
    refreshTokenStore.clear();
  }
}

export function configureAuthUi(nextHooks) {
  Object.assign(uiHooks, nextHooks || {});
}

export function setSessionTokens(accessToken, refreshToken, { renewing = false } = {}) {
  if (!renewing) state.sessionGeneration += 1;
  const next = String(accessToken || '').trim();
  if (state.token && state.token !== next) uiHooks.disconnectLiveUpdates();
  state.token = next;
  state.refreshToken = String(refreshToken || '').trim();
  if (state.token) {
    writeStoredToken(state.token);
  } else {
    clearStoredToken();
  }
  if (state.refreshToken) {
    writeStoredRefreshToken(state.refreshToken);
  } else {
    clearStoredRefreshToken();
  }
  if (state.token) {
    uiHooks.connectLiveUpdates();
  } else {
    uiHooks.disconnectLiveUpdates();
  }
}

export function clearPersistedTokens() {
  state.sessionGeneration += 1;
  state.token = '';
  state.refreshToken = '';
  clearStoredToken();
  clearStoredRefreshToken();
}

export function initTokenStores(common = browserCommon) {
  if (!common || typeof common.createSessionTokenStore !== 'function') {
    throw new Error('BeagleBrowserCommon must be loaded before auth initialization');
  }
  tokenStore = common.createSessionTokenStore('beagle.webUi.apiToken');
  refreshTokenStore = common.createSessionTokenStore('beagle.webUi.refreshToken');
  state.token = readStoredToken();
  state.refreshToken = readStoredRefreshToken();
  return {
    tokenStore,
    refreshTokenStore
  };
}

export function buildAuthHeaders() {
  const headers = {};
  if (!state.token) {
    return headers;
  }
  headers.Authorization = 'Bearer ' + state.token;
  if (config.sendLegacyApiTokenHeader === true) {
    headers['X-Beagle-Api-Token'] = state.token;
  }
  return headers;
}

export function markSessionActivity() {
  sessionLastActivityAt = Date.now();
}

export function sanitizeIdentifier(value, label, pattern, minLen, maxLen) {
  const normalized = String(value || '').trim();
  if (!normalized) {
    throw new Error(t('validation.required', { label }));
  }
  if (normalized.length < minLen || normalized.length > maxLen) {
    throw new Error(t('validation.length_between', { label, min: minLen, max: maxLen }));
  }
  if (!pattern.test(normalized)) {
    throw new Error(t('validation.invalid_chars', { label }));
  }
  return normalized;
}

export function sanitizePassword(value, label) {
  const password = String(value || '');
  if (!password) {
    throw new Error(t('validation.required', { label }));
  }
  if (password.length < MIN_PASSWORD_LEN) {
    throw new Error(t('validation.min_length', { label, min: MIN_PASSWORD_LEN }));
  }
  return password;
}

export function clearSessionState(reason, tone) {
  clearPersistedTokens();
  state.user = null;
  if (qs('auth-password')) {
    qs('auth-password').value = '';
  }
  if (qs('api-token')) {
    qs('api-token').value = '';
  }
  state.inventory = [];
  state.inventoryUnavailable = false;
  state.endpointReports = [];
  state.virtualizationOverview = null;
  state.virtualizationNodeFilter = '';
  resetVirtualizationInspector();
  state.provisioningCatalog = null;
  state.selectedVmid = null;
  state.selectedVmids = [];
  uiHooks.clearSecretVault();
  uiHooks.renderInventory();
  uiHooks.renderVirtualizationOverview();
  uiHooks.renderVirtualizationPanel();
  uiHooks.renderVirtualizationInspector();
  uiHooks.renderProvisioningWorkspace();
  uiHooks.renderEndpointsOverview();
  uiHooks.renderClusterPanel();
  uiHooks.disconnectLiveUpdates();
  uiHooks.setAuthMode(false);
  uiHooks.setBanner(reason || t('auth.session_locked'), tone || 'warn');
}

export function logoutSession() {
  if (!state.token && !state.refreshToken) {
    return Promise.resolve();
  }
  const headers = Object.assign({ 'Content-Type': 'application/json' }, buildAuthHeaders());
  return fetchWithTimeout(resolveApiTarget('/auth/logout'), {
    method: 'POST',
    credentials: 'same-origin',
    headers,
    body: JSON.stringify({ refresh_token: state.refreshToken || '' })
  }, undefined, response => response.text()).then(() => null).catch(() => null);
}

export function refreshAccessToken() {
  if (!state.refreshToken) {
    return Promise.reject(new Error('missing refresh token'));
  }
  const generation = state.sessionGeneration;
  if (refreshInFlight?.generation === generation) {
    return refreshInFlight.promise;
  }
  const promise = fetchWithTimeout(resolveApiTarget('/auth/refresh'), {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh_token: state.refreshToken })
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
      const token = String(payload.access_token || '').trim();
      if (!token) throw new Error('no access token in refresh response');
      if (generation !== state.sessionGeneration) throw new Error(t('auth.session_locked'));
      state.user = payload.user || state.user;
      setSessionTokens(token, payload.refresh_token || state.refreshToken, { renewing: true });
      uiHooks.updateSessionChrome();
      return state.token;
    });
  }).finally(() => {
    if (refreshInFlight?.promise === promise) refreshInFlight = null;
  });
  refreshInFlight = { generation, promise };
  return promise;
}

export function canRefreshAfterAuthError(path) {
  const normalized = String(path || '').trim();
  if (!normalized) {
    return false;
  }
  if (normalized.indexOf('/auth/refresh') === 0) {
    return false;
  }
  if (normalized.indexOf('/auth/login') === 0) {
    return false;
  }
  if (normalized.indexOf('/auth/logout') === 0) {
    return false;
  }
  if (normalized.indexOf('/auth/onboarding/') === 0) {
    return false;
  }
  return true;
}

export function shouldHardLockOnUnauthorized(path) {
  return String(path || '').trim().indexOf('/auth/me') === 0;
}

export function lockSession(reason) {
  clearSessionState(reason || t('auth.session_locked'), 'warn');
}

export function checkSessionTimeout() {
  if (!state.token) {
    return;
  }
  if ((Date.now() - sessionLastActivityAt) > SESSION_IDLE_TIMEOUT_MS) {
    lockSession(t('auth.idle_timeout_locked'));
  }
}

export function isAuthLocked() {
  return state.authLockUntil > Date.now();
}

export function updateConnectButton() {
  const btn = qs('connect-button');
  if (!btn) {
    return;
  }
  if (isAuthLocked()) {
    const remaining = Math.max(0, Math.ceil((state.authLockUntil - Date.now()) / 1000));
    btn.disabled = true;
    qs('connect-label').textContent = t('auth.locked_button', { seconds: remaining });
  } else {
    btn.disabled = false;
    qs('connect-label').textContent = t('action.connect');
  }
}

export function startAuthLockCountdown() {
  if (authLockCountdownTimer) {
    return;
  }
  authLockCountdownTimer = window.setInterval(() => {
    updateConnectButton();
    if (!isAuthLocked()) {
      window.clearInterval(authLockCountdownTimer);
      authLockCountdownTimer = null;
      uiHooks.setBanner(t('auth.lock_lifted'), 'info');
    }
  }, 1000);
}

export function recordAuthSuccess() {
  state.authFailCount = 0;
  state.authLockUntil = 0;
  updateConnectButton();
}

export function recordAuthFailure() {
  state.authFailCount += 1;
  if (state.authFailCount >= 5) {
    state.authLockUntil = Date.now() + 60000;
    uiHooks.addToActivityLog('connect', null, 'warn', t('auth.too_many_failures'));
    startAuthLockCountdown();
  }
  updateConnectButton();
}

export function saveToken() {
  const input = qs('api-token');
  state.user = null;
  setSessionTokens(input?.value, '');
}

export function loginWithCredentials(username, password) {
  const safeUsername = sanitizeIdentifier(username, t('auth.username'), USERNAME_PATTERN, 1, MAX_USERNAME_LEN);
  const safePassword = sanitizePassword(password, t('auth.password'));
  if (loginInFlight) {
    return loginInFlight;
  }
  const generation = state.sessionGeneration;
  loginInFlight = fetchWithTimeout(resolveApiTarget('/auth/login'), {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      username: safeUsername,
      password: safePassword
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
        if (response.status === 429) {
          const retryAfter = Number(payload.retry_after_seconds || response.headers.get('Retry-After') || 0);
          const suffix = Number.isFinite(retryAfter) && retryAfter > 0
            ? t('auth.retry_in', { seconds: Math.ceil(retryAfter) })
            : '';
          throw new Error((payload.error || t('auth.locked_temporary')) + suffix);
        }
        throw new Error(payload.error || ('HTTP ' + response.status));
      }
      const token = String(payload.access_token || '').trim();
      const refresh = String(payload.refresh_token || '').trim();
      if (!token) throw new Error(t('auth.no_access_token'));
      if (!refresh) throw new Error(t('auth.no_refresh_token'));
      if (generation !== state.sessionGeneration) throw new Error(t('auth.session_locked'));
      state.user = payload.user || null;
      setSessionTokens(token, refresh);
      try {
        localStorage.setItem('beagle.auth.username', safeUsername);
      } catch (error) {
        void error;
      }
      if (qs('auth-password')) {
        qs('auth-password').value = '';
      }
      return state.user;
    }).catch((error) => {
      if (error && (error.name === 'AbortError' || /aborted/i.test(String(error.message || '')))) {
        throw new Error(t('error.timeout'));
      }
      throw error;
    });
  }).finally(() => {
    loginInFlight = null;
  });
  return loginInFlight;
}

function providerUrl(value) {
  if (!value) return null;
  try {
    const url = new URL(value, window.location.href);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

function renderIdentityProviderMethods() {
  const list = qs('auth-provider-methods');
  if (!list) return;
  list.replaceChildren();
  for (const provider of state.identityProviders) {
    const type = String(provider.type || provider.id || '').trim().toLowerCase();
    if (type === 'local') continue;
    const login = provider.enabled !== false && providerUrl(provider.login_url);
    const metadata = type === 'saml' && providerUrl(provider.metadata_url);
    if (!login && !metadata) continue;
    if (login) {
      const link = document.createElement('a');
      link.className = 'button ghost';
      link.href = login;
      link.textContent = 'Mit ' + (provider.label || type.toUpperCase()) + ' anmelden';
      if (provider.description) link.title = provider.description;
      list.append(link);
    }
    if (metadata) {
      const link = document.createElement('a');
      link.className = 'text-link';
      link.href = metadata;
      link.download = 'beagle-sp-metadata.xml';
      link.textContent = 'SAML-Metadaten herunterladen';
      list.append(link);
    }
  }
  qs('auth-methods').hidden = !list.childElementCount;
}

export function loadIdentityProviders() {
  return fetchWithTimeout(resolveApiTarget('/auth/providers'), {
    method: 'GET',
    credentials: 'same-origin'
  }).then((response) => {
    if (!response.ok) {
      throw new Error('HTTP ' + response.status);
    }
    return response.json();
  }).then((payload) => {
    const providers = payload && Array.isArray(payload.providers)
      ? payload.providers
      : [{ id: 'local', type: 'local', label: t('auth.local_account'), description: t('auth.username_password'), enabled: true, login_url: '' }];
    state.identityProviders = providers;
    renderIdentityProviderMethods();
    return providers;
  }).catch((error) => {
    state.identityProviders = [{ id: 'local', type: 'local', label: t('auth.local_account'), description: t('auth.username_password'), enabled: true, login_url: '' }];
    renderIdentityProviderMethods();
    throw error;
  });
}
