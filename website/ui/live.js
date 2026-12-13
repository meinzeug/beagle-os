import { resolveApiTarget } from './api.js';
import { state } from './state.js';

const liveHooks = {
  applyLiveSnapshot(_snapshot) {},
  loadAuditReport() {
    return Promise.resolve();
  },
  addToActivityLog() {},
  setBanner() {}
};

let source = null;
let reconnectTimer = null;
let reconnectDelayMs = 1500;

export function configureLive(nextHooks) {
  Object.assign(liveHooks, nextHooks || {});
}

function scheduleReconnect() {
  if (reconnectTimer || !state.token || !state.user?.username) {
    return;
  }
  liveHooks.setBanner('Live-Updates getrennt. Neuer Verbindungsversuch laeuft ...', 'warn');
  liveHooks.addToActivityLog('live-reconnect', null, 'warn', 'SSE getrennt, Reconnect geplant');
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = null;
    connectLiveUpdates();
  }, reconnectDelayMs);
  reconnectDelayMs = Math.min(15000, reconnectDelayMs * 2);
}

function onTickEvent() {
  state.liveLastTickAt = Date.now();
  if (!state.token || document.hidden) {
    return;
  }
  if (state.activePanel === 'audit') {
    liveHooks.loadAuditReport();
  }
}

function onSnapshotEvent(evt) {
  if (!evt || !evt.data) {
    return;
  }
  try {
    const payload = JSON.parse(evt.data);
    state.liveLastSnapshotAt = Date.now();
    liveHooks.applyLiveSnapshot(payload);
  } catch (error) {
    void error;
  }
}

function closeSource() {
  if (source) {
    source.close();
    source = null;
  }
  state.liveFeedConnected = false;
}

export function connectLiveUpdates() {
  if (!state.token || !state.user?.username) {
    closeSource();
    return;
  }
  if (source) {
    return;
  }
  let url = '';
  try {
    const streamBase = resolveApiTarget('/events/stream');
    const parsed = new URL(streamBase, window.location.origin);
    parsed.searchParams.set('access_token', state.token);
    url = parsed.toString();
  } catch (error) {
    liveHooks.setBanner('Live-Updates konnten nicht initialisiert werden.', 'warn');
    return;
  }

  const stream = new EventSource(url);
  source = stream;
  stream.addEventListener('hello', () => {
    if (source !== stream) return;
    state.liveFeedConnected = true;
    if (reconnectDelayMs > 1500) liveHooks.setBanner('', 'ok');
    reconnectDelayMs = 1500;
    liveHooks.addToActivityLog('live-connect', null, 'ok', 'SSE verbunden');
  });

  stream.addEventListener('tick', () => {
    if (source === stream) onTickEvent();
  });
  stream.addEventListener('snapshot', (event) => {
    if (source === stream) onSnapshotEvent(event);
  });

  stream.onerror = () => {
    if (source !== stream) return;
    state.liveFeedConnected = false;
    closeSource();
    scheduleReconnect();
  };
}

export function disconnectLiveUpdates() {
  if (reconnectTimer) {
    window.clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  closeSource();
}
