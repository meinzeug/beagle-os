import { request } from './api.js';
import { escapeHtml, qs } from './dom.js';
import { hasPermission, state } from './state.js';

const kioskHooks = {
  setBanner() {},
  requestConfirm() { return Promise.resolve(false); }
};

export function configureKioskController(nextHooks) {
  Object.assign(kioskHooks, nextHooks || {});
}

function formatRemaining(seconds) {
  if (seconds < 0) return 'Unbegrenzt';
  if (seconds === 0) return 'Abgelaufen';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}m ${s < 10 ? '0' : ''}${s}s`;
}

function metricValue(value, suffix = '') {
  if (value === null || value === undefined || value === '') return '–';
  return `${value}${suffix}`;
}

function titleValue(streamHealth) {
  const title = String(streamHealth.window_title ?? streamHealth.game_title ?? '').trim();
  return title || '–';
}

function gpuValue(streamHealth) {
  const util = streamHealth.gpu_util_pct;
  const temp = streamHealth.gpu_temp_c;
  if ((util === null || util === undefined || util === '') && (temp === null || temp === undefined || temp === '')) {
    return '–';
  }
  const parts = [];
  if (util !== null && util !== undefined && util !== '') parts.push(`${util} %`);
  if (temp !== null && temp !== undefined && temp !== '') parts.push(`${temp} °C`);
  return parts.join(' / ');
}

function sessionAlertChips(streamHealth) {
  const metrics = streamHealth && typeof streamHealth === 'object' ? streamHealth : {};
  const chips = [];
  const encoderLoad = Number(metrics.encoder_load);
  const droppedFrames = Number(metrics.dropped_frames);
  if (Number.isFinite(encoderLoad) && encoderLoad >= 90) {
    chips.push(`<span class="chip warn">Encoder ${escapeHtml(String(Math.round(encoderLoad)))} %</span>`);
  }
  if (Number.isFinite(droppedFrames) && droppedFrames > 0) {
    const tone = droppedFrames >= 10 ? 'warn' : 'muted';
    chips.push(`<span class="chip ${tone}">Drops ${escapeHtml(String(Math.round(droppedFrames)))}</span>`);
  }
  return chips.join('');
}

function extensionButtons(session) {
  const rawOptions = Array.isArray(session.session_extension_options_minutes)
    ? session.session_extension_options_minutes
    : [];
  const options = rawOptions
    .map((item) => Number(item))
    .filter((item, idx, all) => Number.isFinite(item) && item > 0 && all.indexOf(item) === idx)
    .sort((a, b) => a - b);
  return options.map((minutes) => `<button
        type="button" class="button ghost small"
        data-action="extend-kiosk-session"
        data-vmid="${escapeHtml(String(session.vm_id ?? ''))}"
        data-minutes="${escapeHtml(String(minutes))}"
        aria-label="Sitzung der VM ${escapeHtml(String(session.vm_id))} um ${escapeHtml(String(minutes))} Minuten verlängern"
      >+${escapeHtml(String(minutes))}m</button>`).join('');
}

function sessionRow(session) {
  const remaining = formatRemaining(session.time_remaining_seconds ?? -1);
  const tone = session.time_remaining_seconds >= 0 && session.time_remaining_seconds < 300 ? 'warn' : 'ok';
  const streamHealth = session.stream_health ?? {};
  const title = titleValue(streamHealth);
  const fps = metricValue(streamHealth.fps);
  const rtt = metricValue(streamHealth.rtt_ms, ' ms');
  const gpu = gpuValue(streamHealth);
  const alertChips = sessionAlertChips(streamHealth);
  const extendActions = extensionButtons(session);
  return `<tr>
    <td data-label="VM">${escapeHtml(String(session.vm_id ?? ''))}</td>
    <td data-label="Benutzer">${escapeHtml(session.user_id ?? '-')}</td>
    <td data-label="Pool">${escapeHtml(session.pool_id ?? '-')}</td>
    <td data-label="Spiel">
      <div>${escapeHtml(title)}</div>
      ${alertChips ? `<div class="gaming-alert-list">${alertChips}</div>` : ''}
    </td>
    <td data-label="Restzeit" class="tone-${tone}">${escapeHtml(remaining)}</td>
    <td data-label="FPS">${escapeHtml(fps)}</td>
    <td data-label="RTT">${escapeHtml(rtt)}</td>
    <td data-label="GPU">${escapeHtml(gpu)}</td>
    <td data-label="Aktionen"><div class="button-row compact-row">
      ${extendActions}
      <button
        type="button" class="button danger small"
        data-action="end-kiosk-session"
        data-vmid="${escapeHtml(String(session.vm_id ?? ''))}"
        aria-label="Sitzung beenden und VM ${escapeHtml(String(session.vm_id))} zurücksetzen"
      >Beenden und zurücksetzen</button>
    </div></td>
  </tr>`;
}

export async function renderKioskController() {
  const container = qs('kiosk-controller-panel');
  if (!container) return;

  if (!state.token) {
    container.innerHTML = '<div class="empty-card">Anmeldung erforderlich.</div>';
    return;
  }

  if (!hasPermission('kiosk:operate')) {
    container.innerHTML = '<div class="empty-card">Für Kiosk-Sitzungen fehlt die Berechtigung <code>kiosk:operate</code>.</div>';
    return;
  }

  container.innerHTML = '<p class="loading">Kiosk-Sitzungen werden geladen …</p>';

  let sessions = [];
  try {
    const data = await request('/pools/kiosk/sessions');
    sessions = Array.isArray(data) ? data : (data.sessions ?? []);
  } catch (err) {
    container.innerHTML = `<p class="error">Fehler beim Laden: ${escapeHtml(String(err.message ?? err))}</p>`;
    return;
  }

  if (sessions.length === 0) {
    container.innerHTML = '<div class="empty-card">Aktuell sind keine Kiosk-Sitzungen aktiv.</div>';
    return;
  }

  const rows = sessions.map(sessionRow).join('');
  container.innerHTML = `
    <table class="data-table kiosk-session-table" aria-label="Aktive Kiosk-Sitzungen">
      <thead>
        <tr>
          <th>VM</th>
          <th>Benutzer</th>
          <th>Pool</th>
          <th>Spiel</th>
          <th>Restzeit</th>
          <th>FPS</th>
          <th>RTT</th>
          <th>GPU</th>
          <th>Aktion</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>`;

  container.querySelectorAll('[data-action="extend-kiosk-session"]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const vmId = btn.dataset.vmid;
      const minutes = Number(btn.dataset.minutes || '15');
      btn.disabled = true;
      try {
        const payload = await request(`/pools/kiosk/sessions/${vmId}/extend`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ minutes })
        });
        const remaining = formatRemaining(Number(payload.time_remaining_seconds ?? -1));
        kioskHooks.setBanner(`Sitzung der VM ${vmId} um ${minutes} Minuten verlängert (${remaining} verbleibend).`, 'ok');
        renderKioskController();
      } catch (err) {
        kioskHooks.setBanner(`Fehler: ${err.message ?? err}`, 'warn');
        btn.disabled = false;
      }
    });
  });

  container.querySelectorAll('[data-action="end-kiosk-session"]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const vmId = btn.dataset.vmid;
      const confirmed = await kioskHooks.requestConfirm({
        title: 'Kiosk-Sitzung beenden',
        message: `Die Sitzung wird beendet und VM ${vmId} auf den Stand der Vorlage zurückgesetzt.`,
        confirmLabel: 'Beenden und zurücksetzen',
        danger: true
      });
      if (!confirmed) return;
      btn.disabled = true;
      try {
        await request(`/pools/kiosk/sessions/${vmId}/end`, { method: 'POST' });
        kioskHooks.setBanner(`Sitzung der VM ${vmId} beendet. Das Zurücksetzen wurde gestartet.`, 'ok');
        renderKioskController();
      } catch (err) {
        kioskHooks.setBanner(`Fehler: ${err.message ?? err}`, 'warn');
        btn.disabled = false;
      }
    });
  });
}
