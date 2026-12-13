export const browserCommon = window.BeagleBrowserCommon || null;
export const config = window.BEAGLE_WEB_UI_CONFIG || {};

export const SESSION_IDLE_TIMEOUT_MS = 20 * 60 * 1000;
export const ACTIVITY_LOG_MAX = 50;
export const FETCH_TIMEOUT_MS = 20000;
export const USAGE_WARN_THRESHOLD = 90;
export const USAGE_INFO_THRESHOLD = 70;
export const MIN_PASSWORD_LEN = 8;
export const MIN_GUEST_PASSWORD_LEN = 8;
export const MAX_USERNAME_LEN = 64;
export const USERNAME_PATTERN = /^[A-Za-z0-9._-]+$/;
export const ROLE_NAME_PATTERN = /^[A-Za-z0-9._:-]+$/;
export const POLICY_NAME_PATTERN = /^[A-Za-z0-9._:-]+$/;
export const DISK_KEY_PATTERN = /^(virtio|ide|sata|scsi|efidisk|tpmstate)\d*$/;
export const NET_KEY_PATTERN = /^net\d+$/;
export const VM_MAIN_KEYS = [
  'vmid',
  'name',
  'node',
  'status',
  'tags',
  'cores',
  'memory',
  'machine',
  'bios',
  'ostype',
  'boot',
  'agent',
  'balloon',
  'onboot',
  'cpu'
];

export const BULK_ACTION_BUTTON_IDS = [
  'bulk-healthcheck',
  'bulk-support-bundle',
  'bulk-restart-session',
  'bulk-restart-runtime',
  'bulk-update-scan',
  'bulk-update-download',
  'bulk-vm-start',
  'bulk-vm-stop',
  'bulk-vm-reboot'
];

export const panelMeta = {
  overview: {
    title: 'Systemübersicht',
    description: ''
  },
  inventory: {
    title: 'Virtuelle Maschinen',
    description: 'Zustand, Konfiguration und Konsolen deiner VMs.'
  },
  virtualization: {
    title: 'Nodes',
    description: 'Rechenleistung, Datenträger und Netzwerk der Hosts.'
  },
  cluster: {
    title: 'Cluster',
    description: 'Status, Kapazität und VM-Verteilung der Cluster-Knoten.'
  },
  provisioning: {
    title: 'Bereitstellung',
    description: 'Desktops einrichten und Installationen verfolgen.'
  },
  policies: {
    title: 'Pools & Richtlinien',
    description: 'Desktop-Pools, Zuweisungen und Betriebsrichtlinien.'
  },
  fleet_registry: {
    title: 'Thin Clients',
    description: 'Registrierte Geräte, Richtlinien und Updates.'
  },
  scheduler: {
    title: 'Scheduler',
    description: 'Platzierung, Vorwärmung und Lastverteilung im Cluster.'
  },
  costs: {
    title: 'Kosten',
    description: 'VM-Kosten, Budgets und Abrechnung nach Abteilung.'
  },
  energy: {
    title: 'Energie & CO2',
    description: 'Leistungsaufnahme, CO₂-Verlauf und Nachhaltigkeitsberichte.'
  },
  iam: {
    title: 'Benutzer & Rollen',
    description: 'Konten, Zugriffsrechte und Anmeldesitzungen.'
  },
  audit: {
    title: 'Audit',
    description: 'Ereignisse durchsuchen und Prüfberichte exportieren.'
  },
  settings_general: {
    title: 'Allgemein',
    description: 'Servername, Zeitzone und öffentliche Adresse.'
  },
  settings_security: {
    title: 'Sicherheit & TLS',
    description: 'TLS-Zertifikate, Passwort-Richtlinien und Session-Konfiguration.'
  },
  settings_firewall: {
    title: 'Firewall',
    description: 'UFW-Firewall-Regeln verwalten und Ports freigeben.'
  },
  settings_network: {
    title: 'Interfaces & DNS',
    description: 'Netzwerkschnittstellen, DNS-Server und Gateway-Konfiguration.'
  },
  settings_services: {
    title: 'Dienste',
    description: 'Status und Steuerung der Beagle-Systemdienste.'
  },
  settings_updates: {
    title: 'System-Updates',
    description: 'Verfügbare Aktualisierungen für den Server.'
  },
  settings_backup: {
    title: 'Backup & Recovery',
    description: 'Automatische Sicherung der Beagle-Konfiguration verwalten.'
  },
  settings_webhooks: {
    title: 'Webhooks',
    description: 'Externe Integrationen via Events und HMAC-signierten HTTP-POSTs anbinden.'
  },
  sessions: {
    title: 'Sitzungen',
    description: 'Aktive Desktop-Verbindungen und zugehörige Endpunkte.'
  }
};

export const state = {
  token: '',
  refreshToken: '',
  sessionGeneration: 0,
  identityProviders: [],
  user: null,
  onboarding: {
    pending: false,
    completed: false
  },
  inventory: [],
  inventoryUnavailable: false,
  endpointReports: [],
  sessions: [],
  gamingMetrics: null,
  handoverHistory: null,
  selectedSessionId: '',
  policies: [],
  desktopPools: [],
  poolTemplates: [],
  selectedPoolId: '',
  selectedTemplateId: '',
  poolVmStates: Object.create(null),
  poolEntitlements: Object.create(null),
  authUsers: [],
  authRoles: [],
  permissionCatalog: [],
  auditReport: [],
  auditFilters: {
    range: '24h',
    start: '',
    end: '',
    tenant_id: '',
    action: '',
    resource_type: '',
    user_id: ''
  },
  selectedAuthUser: '',
  selectedAuthRole: '',
  virtualizationOverview: null,
  healthPayload: null,
  clusterStatus: null,
  haStatus: null,
  installChecks: null,
  virtualizationNodeFilter: '',
  virtualizationInspector: {
    vmid: null,
    lastVmid: null,
    recentVmids: [],
    loading: false,
    config: null,
    interfaces: [],
    error: ''
  },
  provisioningCatalog: null,
  selectedVmid: null,
  selectedVmids: [],
  selectedPolicyName: '',
  activeDetailPanel: 'summary',
  activePanel: 'overview',
  detailCache: Object.create(null),
  autoRefresh: true,
  liveFeedConnected: false,
  liveLastSnapshotAt: 0,
  liveLastTickAt: 0,
  authFailCount: 0,
  authLockUntil: 0
};

export function resetVirtualizationInspector() {
  state.virtualizationInspector = {
    vmid: null,
    lastVmid: null,
    recentVmids: [],
    loading: false,
    config: null,
    interfaces: [],
    error: ''
  };
}

export function currentUserPermissions(user = state.user) {
  const source = user && typeof user === 'object' ? user : null;
  const raw = source && Array.isArray(source.permissions) ? source.permissions : [];
  return new Set(raw.map((value) => String(value || '').trim()).filter(Boolean));
}

export function hasPermission(permission, user = state.user) {
  const needed = String(permission || '').trim();
  if (!needed) {
    return true;
  }
  const permissions = currentUserPermissions(user);
  if (permissions.has('*')) {
    return true;
  }
  return permissions.has(needed);
}
