import { request } from './api.js';
import { escapeHtml, qs } from './dom.js';
import { hasPermission, state } from './state.js';

const energyHooks = {
  setBanner() {}
};

export function configureEnergyDashboard(nextHooks) {
  Object.assign(energyHooks, nextHooks || {});
}

function renderAccessState(container) {
  if (!state.token) {
    container.innerHTML = '<div class="empty-card">Anmeldung erforderlich, um Energie-Daten zu laden.</div>';
    return false;
  }
  if (!hasPermission('settings:read')) {
    container.innerHTML = '<div class="empty-card">Keine Berechtigung für Energie-Daten. Erforderlich: settings:read.</div>';
    return false;
  }
  return true;
}

function powerBar(node) {
  const pct = Math.min(100, Math.round((node.current_power_w / (node.max_power_w || 1)) * 100));
  const tone = pct > 85 ? 'critical' : pct > 65 ? 'warn' : 'ok';
  const bucket = percentBucket(pct);
  return `<div class="power-bar-row">
    <span class="power-label">${escapeHtml(node.node_id ?? '-')}</span>
    <div class="bar-track">
      <div class="bar-fill tone-${tone} fill-pct-${bucket}"></div>
    </div>
    <span class="power-value">${escapeHtml(String(Math.round(node.current_power_w ?? 0)))} W</span>
    <span class="kwh-value">${escapeHtml((node.month_kwh ?? 0).toFixed(2))} kWh</span>
  </div>`;
}

function percentBucket(pct) {
  return Math.max(0, Math.min(10, Math.ceil(Number(pct || 0) / 10)));
}

function co2TrendRow(entry) {
  return `<tr>
    <td>${escapeHtml(entry.month ?? '-')}</td>
    <td>${escapeHtml((entry.total_kwh ?? 0).toFixed(3))}</td>
    <td>${escapeHtml((entry.total_co2_kg ?? 0).toFixed(3))}</td>
    <td>${escapeHtml(entry.total_cost_eur != null ? (entry.total_cost_eur.toFixed(2) + ' €') : '-')}</td>
  </tr>`;
}

function rankingRow(item, unitLabel = 'kWh') {
  const amount = Number(item.energy_kwh ?? item.month_kwh ?? 0);
  const cost = Number(item.energy_cost_eur ?? 0);
  return `<tr>
    <td>${escapeHtml(String(item.vm_id ?? item.node_id ?? '-'))}</td>
    <td>${escapeHtml(item.department ?? item.status ?? '-')}</td>
    <td>${escapeHtml((amount || 0).toFixed(3))} ${unitLabel}</td>
    <td>${cost > 0 ? escapeHtml(cost.toFixed(2) + ' €') : '—'}</td>
  </tr>`;
}

function greenHourTile(item) {
  const hour = escapeHtml(String(item.hour ?? 0).padStart(2, '0'));
  const intensity = Number(item.estimated_co2_grams_per_kwh ?? 0);
  const price = Number(item.estimated_electricity_price_per_kwh ?? 0);
  const active = Boolean(item.is_green_hour);
  const classes = ['green-hour-tile', active ? 'is-green' : 'is-neutral', item.active_now ? 'is-current' : ''].filter(Boolean).join(' ');
  return `<div class="${classes}" title="${hour}:00 · ${intensity.toFixed(1)} g/kWh · ${price.toFixed(4)} €/kWh">
    <div class="green-hour-hour">${hour}:00</div>
    <div class="muted-text">${intensity.toFixed(0)} g</div>
    <div class="muted-text">${price.toFixed(2)} €</div>
  </div>`;
}

export async function renderEnergyDashboard() {
  const compactMode = state.activePanel === 'overview';
  const container = qs(compactMode ? 'energy-dashboard-summary-panel' : 'energy-dashboard-panel');
  if (!container) return;
  if (!compactMode && state.activePanel !== 'energy') return;
  if (!renderAccessState(container)) return;

  container.innerHTML = '<p class="loading" role="status">Lade Energiedaten…</p>';
  const canWriteSettings = hasPermission('settings:write');

  let nodes = [];
  let trend = [];
  let rankings = {};
  let greenHours = {};
  let config = {};

  try {
    [nodes, trend, rankings, greenHours, config] = await Promise.all([
      request('/energy/nodes').then((d) => Array.isArray(d) ? d : (d.nodes ?? [])),
      request('/energy/trend').then((d) => Array.isArray(d) ? d : (d.trend ?? [])).catch(() => []),
      request('/energy/rankings').then((d) => d?.rankings ?? {}).catch(() => ({})),
      request('/energy/green-hours').then((d) => d?.green_hours ?? {}).catch(() => ({})),
      request('/energy/config').catch(() => ({ carbon_config: {}, scheduler: {} }))
    ]);
  } catch (err) {
    container.innerHTML = `<p class="banner warn" role="status">Fehler: ${escapeHtml(String(err.message ?? err))}</p>`;
    return;
  }

  const powersHtml = nodes.length > 0
    ? `<div class="power-bars">${nodes.map(powerBar).join('')}</div>`
    : '<div class="empty-card">Keine Node-Daten.</div>';

  const totalKwh = Array.isArray(trend) ? trend.reduce((sum, item) => sum + (Number(item.total_kwh ?? item.energy_kwh ?? item.month_kwh ?? 0) || 0), 0) : 0;
  const totalCost = Array.isArray(trend) ? trend.reduce((sum, item) => sum + (Number(item.total_cost_eur ?? item.energy_cost_eur ?? 0) || 0), 0) : 0;
  const highestNode = nodes.slice().sort((left, right) => Number(right.current_power_w ?? 0) - Number(left.current_power_w ?? 0))[0] || null;
  const greenHourRows = Array.isArray(greenHours?.hourly) ? greenHours.hourly : [];
  const metrics = `
      <div class="ops-summary-grid">
        <div class="ops-summary-metric"><span>Nodes</span><strong>${escapeHtml(String(nodes.length))}</strong></div>
        <div class="ops-summary-metric"><span>Verbrauch im Verlauf (kWh)</span><strong>${escapeHtml(totalKwh.toFixed(1))}</strong></div>
        <div class="ops-summary-metric"><span>Kosten</span><strong>${escapeHtml(totalCost.toFixed(2))} €</strong></div>
        <div class="ops-summary-metric"><span>Grüne Stunden pro Tag</span><strong>${escapeHtml(String(greenHourRows.filter(row => row.is_green_hour).length))}</strong></div>
      </div>`;
  if (compactMode) {
    container.innerHTML = `${metrics}
      <div class="ops-summary-foot">
        <span class="muted-text">${highestNode ? `Peak: ${escapeHtml(String(highestNode.node_id || highestNode.name || '-'))}` : 'Noch keine verwertbaren Energie-Daten.'}</span>
        <button class="button ghost small" type="button" data-open-panel="energy">Energie öffnen</button>
      </div>`;
    return;
  }

  const trendRows = Array.isArray(trend) ? trend.map(co2TrendRow).join('') : '';
  const trendHtml = trendRows
    ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Monat</th><th>kWh</th><th>CO₂ (kg)</th><th>Kosten</th></tr></thead>
        <tbody>${trendRows}</tbody>
      </table></div>`
    : '<div class="empty-card">Kein CO₂-Verlauf verfügbar.</div>';
  const highestNodes = Array.isArray(rankings?.highest_nodes) ? rankings.highest_nodes : [];
  const lowestNodes = Array.isArray(rankings?.lowest_nodes) ? rankings.lowest_nodes : [];
  const mostIntensiveVms = Array.isArray(rankings?.most_intensive_vms) ? rankings.most_intensive_vms : [];
  const mostEfficientVms = Array.isArray(rankings?.most_efficient_vms) ? rankings.most_efficient_vms : [];
  const rankingTable = (title, rows, unitLabel) => `<section class="report-card">
      <h3>${title}</h3>
      ${rows.length > 0 ? `<div class="table-wrap"><table class="data-table">
        <thead><tr><th>Objekt</th><th>Kontext</th><th>Verbrauch</th><th>Kosten</th></tr></thead>
        <tbody>${rows.map((row) => rankingRow(row, unitLabel)).join('')}</tbody>
      </table></div>` : '<div class="empty-card">Keine Ranking-Daten.</div>'}
    </section>`;

  const csrdBtn = `<button class="button ghost" id="csrd-export-btn">
    CSRD-Report exportieren
  </button>`;
  const carbon = config?.carbon_config || {};
  const scheduler = config?.scheduler || {};
  const hourlyProfile = config?.hourly_profile || {};
  const co2Csv = Array.isArray(hourlyProfile?.co2_grams_per_kwh) ? hourlyProfile.co2_grams_per_kwh.join(',') : '';
  const priceCsv = Array.isArray(hourlyProfile?.electricity_price_per_kwh) ? hourlyProfile.electricity_price_per_kwh.join(',') : '';

  container.innerHTML = `${metrics}
    <section class="report-card">
      <h3>Node-Leistungsaufnahme</h3>
      ${powersHtml}
    </section>
    <section class="report-card">
      <h3>CO₂-Verlauf</h3>
      ${trendHtml}
      <div class="panel-actions">${csrdBtn}</div>
    </section>
    <section class="report-card">
      <h3>Grüne Stunden Heatmap</h3>
      <div class="muted-text">Die Stundenwerte zeigen CO₂ in g/kWh und den Strompreis in €/kWh. Grüne Felder markieren bevorzugte Betriebszeiten.</div>
      <div class="green-hours-grid">
        ${greenHourRows.length ? greenHourRows.map(greenHourTile).join('') : '<div class="empty-card">Kein Stundenprofil vorhanden.</div>'}
      </div>
    </section>
    ${rankingTable('Höchster Node-Verbrauch', highestNodes, 'kWh')}
    ${rankingTable('Niedrigster Node-Verbrauch', lowestNodes, 'kWh')}
    ${rankingTable('Energieintensivste VMs', mostIntensiveVms, 'kWh')}
    ${rankingTable('Effizienteste VMs', mostEfficientVms, 'kWh')}
    <section class="report-card">
      <h3>Strommix und Betriebszeiten</h3>
      <div class="detail-grid">
        <label>CO₂ g/kWh<input id="energy-co2" type="number" step="0.1" value="${escapeHtml(String(carbon.co2_grams_per_kwh ?? 400))}"></label>
        <label>Strom €/kWh<input id="energy-price" type="number" step="0.0001" value="${escapeHtml(String(carbon.electricity_price_per_kwh ?? 0.3))}"></label>
        <label>Vorlaufzeit zum Vorwärmen (Minuten)<input id="scheduler-prewarm-minutes" type="number" step="1" min="5" max="180" value="${escapeHtml(String(scheduler.prewarm_minutes_ahead ?? 15))}"></label>
        <label class="checkbox-row"><input id="scheduler-green-enabled" type="checkbox" ${scheduler.green_scheduling_enabled ? 'checked' : ''}> Green Scheduling aktiv</label>
        <label class="detail-grid-wide">CO₂ je Stunde (24 Werte, g/kWh)<input id="energy-hourly-co2" type="text" value="${escapeHtml(co2Csv)}" placeholder="400,390,380,..."></label>
        <label class="detail-grid-wide">Strompreis je Stunde (24 Werte, €/kWh)<input id="energy-hourly-price" type="text" value="${escapeHtml(priceCsv)}" placeholder="0.30,0.29,0.28,..."></label>
      </div>
      <div class="panel-actions">
        <button class="button primary" id="energy-config-save-btn" ${canWriteSettings ? '' : 'disabled'}>Konfiguration speichern</button>
        <button class="button ghost" id="energy-hourly-import-btn" ${canWriteSettings ? '' : 'disabled'}>Stundenprofil importieren</button>
      </div>
    </section>`;

  const csrdButton = container.querySelector('#csrd-export-btn');
  if (csrdButton) {
    csrdButton.addEventListener('click', async () => {
      csrdButton.disabled = true;
      const now = new Date();
      const year = now.getUTCFullYear();
      const quarter = Math.ceil((now.getUTCMonth() + 1) / 3);
      try {
        const response = await request(`/energy/csrd?year=${year}&quarter=${quarter}`);
        const report = response?.csrd ?? response;
        const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `csrd_${year}_Q${quarter}.json`;
        a.click();
        URL.revokeObjectURL(url);
      } catch (err) {
        energyHooks.setBanner(`CSRD-Export Fehler: ${err.message ?? err}`);
      } finally {
        csrdButton.disabled = false;
      }
    });
  }

  const saveButton = container.querySelector('#energy-config-save-btn');
  if (saveButton) {
    saveButton.addEventListener('click', async () => {
      saveButton.disabled = true;
      try {
        await request('/energy/config', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            co2_grams_per_kwh: Number(container.querySelector('#energy-co2')?.value || 0),
            electricity_price_per_kwh: Number(container.querySelector('#energy-price')?.value || 0),
            hourly_profile: {
              co2_grams_per_kwh: String(container.querySelector('#energy-hourly-co2')?.value || '').split(',').map((value) => Number(String(value).trim())).filter((value) => Number.isFinite(value)),
              electricity_price_per_kwh: String(container.querySelector('#energy-hourly-price')?.value || '').split(',').map((value) => Number(String(value).trim())).filter((value) => Number.isFinite(value)),
            },
            scheduler: {
              prewarm_minutes_ahead: Number(container.querySelector('#scheduler-prewarm-minutes')?.value || 15),
              green_scheduling_enabled: Boolean(container.querySelector('#scheduler-green-enabled')?.checked),
            },
          }),
        });
        energyHooks.setBanner('Carbon- und Scheduler-Konfiguration gespeichert.');
        renderEnergyDashboard();
      } catch (err) {
        energyHooks.setBanner(`Energy-Konfiguration Fehler: ${err.message ?? err}`);
        saveButton.disabled = false;
      }
    });
  }

  const importButton = container.querySelector('#energy-hourly-import-btn');
  if (importButton) {
    importButton.addEventListener('click', async () => {
      importButton.disabled = true;
      try {
        await request('/energy/hourly-profile/import', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            co2_csv: String(container.querySelector('#energy-hourly-co2')?.value || ''),
            price_csv: String(container.querySelector('#energy-hourly-price')?.value || ''),
          }),
        });
        energyHooks.setBanner('Stundenprofil importiert.');
        renderEnergyDashboard();
      } catch (err) {
        energyHooks.setBanner(`Import Fehler: ${err.message ?? err}`);
        importButton.disabled = false;
      }
    });
  }
}
