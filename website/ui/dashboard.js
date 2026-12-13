import { currentUserPermissions, state } from './state.js';
import { renderManagerStatus, renderOverview } from './overview.js';
import { request } from './api.js';

let dashboardLoadInFlight = null;

function canReadWithPermissions(permissions, permission) {
  const needed = String(permission || '').trim();
  if (!needed) {
    return true;
  }
  if (permissions.has('*')) {
    return true;
  }
  return permissions.has(needed);
}

const dashboardHooks = {
  profileOf(vm) {
    return vm || {};
  },
  connectLiveUpdates() {},
  recordAuthSuccess() {},
  recordAuthFailure() {},
  setAuthMode() {},
  updateSettingsVisibility() {},
  renderInventory() {},
  renderEndpointsOverview() {},
  renderVirtualizationOverview() {},
  renderPolicies() {},
  renderIam() {},
  renderVirtualizationPanel() {},
  renderClusterPanel() {},
  renderSessionsPanel() {},
  renderFleetHealth() {},
  renderSchedulerInsights() {},
  renderCostDashboard() {},
  renderEnergyDashboard() {},
  renderProvisioningWorkspace() {},
  updateFleetHealthAlert() {},
  setBanner() {},
  loadDetail() {
    return Promise.resolve();
  }
};

function renderActivePanelWidgets() {
  const panel = String(state.activePanel || 'overview');
  if (panel === 'overview') {
    dashboardHooks.renderEndpointsOverview();
    dashboardHooks.renderVirtualizationOverview();
    dashboardHooks.renderFleetHealth();
    dashboardHooks.renderSchedulerInsights();
    dashboardHooks.renderCostDashboard();
    dashboardHooks.renderEnergyDashboard();
    return;
  }
  if (panel === 'inventory') {
    dashboardHooks.renderInventory();
    dashboardHooks.renderEndpointsOverview();
    return;
  }
  if (panel === 'virtualization') {
    dashboardHooks.renderVirtualizationOverview();
    dashboardHooks.renderVirtualizationPanel();
    return;
  }
  if (panel === 'cluster') {
    dashboardHooks.renderClusterPanel();
    return;
  }
  if (panel === 'sessions') {
    dashboardHooks.renderSessionsPanel();
    return;
  }
  if (panel === 'policies') {
    dashboardHooks.renderPolicies();
    return;
  }
  if (panel === 'fleet_registry') {
    dashboardHooks.renderFleetHealth();
    return;
  }
  if (panel === 'scheduler') {
    dashboardHooks.renderSchedulerInsights();
    return;
  }
  if (panel === 'costs') {
    dashboardHooks.renderCostDashboard();
    return;
  }
  if (panel === 'energy') {
    dashboardHooks.renderEnergyDashboard();
    return;
  }
  if (panel === 'iam') {
    dashboardHooks.renderIam();
    return;
  }
  if (panel === 'provisioning') {
    dashboardHooks.renderProvisioningWorkspace();
  }
}

export function configureDashboard(nextHooks) {
  Object.assign(dashboardHooks, nextHooks || {});
}

export function loadDashboard(options) {
  const opts = options || {};
  const silent = Boolean(opts.silent || opts.background);
  const generation = state.sessionGeneration;
  if (dashboardLoadInFlight?.generation === generation && !opts.force) {
    return dashboardLoadInFlight.promise;
  }
  if (state.onboarding && state.onboarding.pending) {
    dashboardHooks.setAuthMode(false);
    return Promise.resolve();
  }
  if (!state.token) {
    dashboardHooks.setAuthMode(false);
    dashboardHooks.setBanner('', 'info');
    return Promise.resolve();
  }
  if (!silent) {
    dashboardHooks.setBanner('Lade Beagle Manager...', 'info');
  }
  const login = opts.loginUser;
  const freshLogin = login === state.user && Boolean(login?.username);
  if (freshLogin) {
    // Successful password authentication is independent of slow inventory requests.
    dashboardHooks.setAuthMode(true);
    dashboardHooks.updateSettingsVisibility();
  }
  // Existing sessions, API tokens and older servers still require an identity lookup.
  const identity = freshLogin && Array.isArray(login.permissions)
    ? Promise.resolve({ user: login }) : request('/auth/me');
  const current = () => generation === state.sessionGeneration && dashboardLoadInFlight?.promise === promise;
  const promise = identity.then((me) => {
    if (!current()) return null;
    if (!me?.user?.username) throw new Error('Das Benutzerprofil fehlt.');
    const firstIdentity = !state.user?.username;
    state.user = me.user;
    if (firstIdentity) dashboardHooks.connectLiveUpdates();
    dashboardHooks.recordAuthSuccess();
    if (!freshLogin) dashboardHooks.setAuthMode(true);
    if (!freshLogin || me.user !== login) dashboardHooks.updateSettingsVisibility();
    const permissions = currentUserPermissions(me.user);
    const shouldLoadIam = state.activePanel === 'iam';
    const endpointRequests = [
      request('/health'),
      request('/vms'),
      request('/endpoints'),
      request('/policies'),
      request('/virtualization/overview'),
      canReadWithPermissions(permissions, 'cluster:read')
        ? request('/ha/status', { __suppressAuthLock: true })
        : Promise.resolve(null),
      canReadWithPermissions(permissions, 'cluster:read')
        ? request('/cluster/status', { __suppressAuthLock: true })
        : Promise.resolve(null),
      canReadWithPermissions(permissions, 'cluster:read')
        ? request('/nodes/install-checks', { __suppressAuthLock: true })
        : Promise.resolve({ reports: [], recent_reports: [], latest_ready_report: null }),
      request('/provisioning/catalog', { __suppressAuthLock: true }),
      shouldLoadIam && canReadWithPermissions(permissions, 'auth:read')
        ? request('/auth/users', { __suppressAuthLock: true })
        : Promise.resolve(state.authUsers),
      shouldLoadIam && canReadWithPermissions(permissions, 'auth:read')
        ? request('/auth/roles', { __suppressAuthLock: true })
        : Promise.resolve(state.authRoles),
      canReadWithPermissions(permissions, 'pool:read')
        ? request('/pools', { __suppressAuthLock: true })
        : Promise.resolve({ pools: [] }),
      canReadWithPermissions(permissions, 'pool:read')
        ? request('/pool-templates', { __suppressAuthLock: true })
        : Promise.resolve({ templates: [] }),
      canReadWithPermissions(permissions, 'pool:read')
        ? request('/sessions', { __suppressAuthLock: true })
        : Promise.resolve({ sessions: [] })
    ];
    return Promise.allSettled(endpointRequests).then((results) => {
      if (!current()) return null;
      const health = results[0].status === 'fulfilled' ? (results[0].value || {}) : {};
      const vms = results[1].status === 'fulfilled' ? (results[1].value || {}) : {};
      const endpoints = results[2].status === 'fulfilled' ? (results[2].value || {}) : {};
      const policies = results[3].status === 'fulfilled' ? (results[3].value || {}) : {};
      const virtualizationOverview = results[4].status === 'fulfilled' ? (results[4].value || null) : null;
      const haStatus = results[5].status === 'fulfilled' ? (results[5].value || null) : null;
      const clusterStatus = results[6].status === 'fulfilled' ? (results[6].value || null) : null;
      const installChecks = results[7].status === 'fulfilled' ? (results[7].value || { reports: [], recent_reports: [], latest_ready_report: null }) : { reports: [], recent_reports: [], latest_ready_report: null };
      const provisioningCatalog = results[8].status === 'fulfilled' ? (results[8].value || { catalog: null }) : { catalog: null };
      const authUsers = results[9].status === 'fulfilled' && Array.isArray(results[9].value) ? results[9].value : [];
      const authRoles = results[10].status === 'fulfilled' && Array.isArray(results[10].value) ? results[10].value : [];
      const pools = results[11].status === 'fulfilled' ? (results[11].value || { pools: [] }) : { pools: [] };
      const templates = results[12].status === 'fulfilled' ? (results[12].value || { templates: [] }) : { templates: [] };
      const sessions = results[13].status === 'fulfilled' ? (results[13].value || { sessions: [] }) : { sessions: [] };
      const failedRequests = results.filter((result) => result.status !== 'fulfilled').length;

      state.healthPayload = health;
      const inventoryUnavailable = !Array.isArray(vms.vms) || (vms.warnings || []).some(
        (warning) => String(warning).startsWith('vm_inventory_unavailable:')
      );
      const availabilityChanged = inventoryUnavailable !== state.inventoryUnavailable;
      state.inventoryUnavailable = inventoryUnavailable;
      state.inventory = inventoryUnavailable ? [] : vms.vms;
      state.endpointReports = endpoints.endpoints || [];
      state.policies = policies.policies || [];
      state.virtualizationOverview = virtualizationOverview;
      state.clusterStatus = clusterStatus;
      state.haStatus = haStatus;
      state.installChecks = installChecks;
      state.provisioningCatalog = provisioningCatalog.catalog || null;
      state.authUsers = authUsers;
      state.authRoles = authRoles;
      state.desktopPools = Array.isArray(pools.pools) ? pools.pools : [];
      state.poolTemplates = Array.isArray(templates.templates) ? templates.templates : [];
      state.sessions = Array.isArray(sessions.sessions) ? sessions.sessions : [];
      renderOverview();
      if (!silent) {
        renderActivePanelWidgets();
      } else if (state.activePanel === 'inventory' && availabilityChanged) {
        dashboardHooks.renderInventory();
      } else if (String(state.activePanel || 'overview') === 'overview') {
        renderActivePanelWidgets();
      }
      dashboardHooks.updateFleetHealthAlert();
      if (silent) {
        return null;
      }
      if (inventoryUnavailable) {
        dashboardHooks.setBanner('Das VM-Inventar konnte nicht geladen werden.', 'warn');
      } else if (failedRequests > 0) {
        dashboardHooks.setBanner('Verbunden. ' + String(failedRequests) + ' API-Aufrufe momentan nicht verfuegbar.', 'warn');
      } else {
        dashboardHooks.setBanner('', 'ok');
      }

      if (state.selectedVmid && !inventoryUnavailable) {
        // Only restore detail if the VM still exists in the loaded inventory
        const exists = state.inventory.some((v) => Number(dashboardHooks.profileOf(v).vmid) === state.selectedVmid);
        if (exists) {
          return dashboardHooks.loadDetail(state.selectedVmid);
        }
        // VM no longer exists — clear it and show the list
        state.selectedVmid = null;
        dashboardHooks.renderInventory();
      }
      return null;
    });
  }).catch((error) => {
    if (!current()) return;
    if (error.status === 401 || error.status === 403) dashboardHooks.recordAuthFailure();
    renderManagerStatus(false, error.message);
    if (state.token && !silent) {
      const message = state.user?.username
        ? 'Die Sitzung ist aktiv. Einige Daten fehlen. ' + error.message
        : 'Zugang konnte nicht geprüft werden. ' + error.message;
      dashboardHooks.setBanner(message, 'warn');
    }
  }).finally(() => {
    if (dashboardLoadInFlight?.promise === promise) dashboardLoadInFlight = null;
  });
  dashboardLoadInFlight = { generation, promise };
  return promise;
}
