from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INDEX_HTML = ROOT / "website" / "index.html"
DASHBOARD_JS = ROOT / "website" / "ui" / "dashboard.js"
MAIN_JS = ROOT / "website" / "main.js"
FLEET_JS = ROOT / "website" / "ui" / "fleet_health.js"
REQUEST_HANDLER_MIXIN = ROOT / "beagle-host" / "services" / "request_handler_mixin.py"


def test_dashboard_wires_fleet_health_panel() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")
    dashboard = DASHBOARD_JS.read_text(encoding="utf-8")
    main = MAIN_JS.read_text(encoding="utf-8")

    assert 'id="fleet-health-panel"' in html
    assert 'id="scheduler-insights-panel"' in html
    assert 'id="cost-dashboard-panel"' in html
    assert 'id="energy-dashboard-panel"' in html
    assert "renderFleetHealth() {}" in dashboard
    assert "renderSchedulerInsights() {}" in dashboard
    assert "renderCostDashboard() {}" in dashboard
    assert "renderEnergyDashboard() {}" in dashboard
    assert "dashboardHooks.renderFleetHealth();" in dashboard
    assert "dashboardHooks.renderSchedulerInsights();" in dashboard
    assert "dashboardHooks.renderCostDashboard();" in dashboard
    assert "dashboardHooks.renderEnergyDashboard();" in dashboard
    assert "configureFleetHealth" in main
    assert "renderFleetHealth" in main
    assert "configureSchedulerInsights" in main
    assert "renderSchedulerInsights" in main
    assert "configureCostDashboard" in main
    assert "renderCostDashboard" in main
    assert "configureEnergyDashboard" in main
    assert "renderEnergyDashboard" in main
    assert "updateFleetHealthAlert" in main


def test_fleet_health_uses_fleet_registry_api_surface() -> None:
    js = FLEET_JS.read_text(encoding="utf-8")

    assert "hasPermission('settings:read')" in js
    assert "Keine Berechtigung für Fleet-Status. Erforderlich: settings:read." in js
    assert "request('/fleet/devices')" in js
    assert "request('/fleet/policies')" in js
    assert "request('/fleet/policies/assignments')" in js
    assert "/fleet/devices/${encodeURIComponent(deviceId)}/effective-policy" in js
    assert "request('/fleet/anomalies')" in js
    assert "request('/fleet/maintenance')" in js
    assert "request('/fleet/alerts')" in js
    assert "request('/fleet/alerts/rules')" in js
    assert "data-fleet-action" in js
    assert "data-fleet-alert-action" in js
    assert "data-mdm-action" in js
    assert "triggerDeviceAction" in js
    assert "savePolicy" in js
    assert "data-device-logs" in js
    assert "assignPolicy" in js
    assert "assignBulkDevices" in js
    assert "submitBulkDeviceAction" in js
    assert "locationTreeSection" in js
    assert "policyValidationMarkup" in js
    assert "policyDiffMarkup" in js
    assert "remediationActionsMarkup" in js
    assert "remediationDriftMarkup" in js
    assert "applyRemediationAction" in js
    assert "wipeStatusMarkup" in js
    assert "loadRemediationControlState" in js
    assert "saveRemediationConfig" in js
    assert "requestConfirm" in js
    assert "fleetDeviceIconButton" in js
    assert "fleet-device-action" in js
    assert "Remote-Wipe anfordern" in js
    assert "Launcher neu starten" in js
    assert "ThinClient neu starten" in js
    assert "ThinClient ausschalten" in js
    assert "restart-launcher" in js
    assert "reboot" in js
    assert "shutdown" in js
    assert "MDM Policies" in js
    assert "Policy Editor" in js
    assert "Policy Validierung" in js
    assert "Effective Policy Preview" in js
    assert "Keine Konflikte." in js
    assert "Keine Remediation-Hinweise." in js
    assert "Keine automatischen Vorschläge." in js
    assert "Vorschlag anwenden" in js
    assert "/remediation/execute" in js
    assert "/fleet/remediation/drift" in js
    assert "/fleet/remediation/run" in js
    assert "/fleet/remediation/config" in js
    assert "/fleet/remediation/history" in js
    assert "Runtime Telemetrie" in js
    assert "Predictive Alerts" in js
    assert "Alert-Regeln" in js
    assert "Alert quittieren" in js
    assert "Alert-Regel gespeichert." in js
    assert "last_runtime_report" in js
    assert "Sichere Remediation anwenden" in js
    assert "Sichere Remediation simulieren" in js
    assert "Auto-Remediation" in js
    assert "Remediation History" in js
    assert "Wipe Status" in js
    assert "ThinClient Logs" in js
    assert "Logs konnten nicht geladen werden" in js
    assert "fleet-device-logs-modal" in js
    assert "fleet-log-pre" in js
    assert "fleet-device-usb-modal" in js
    assert "data-device-usb-manager" in js
    assert "USB Manager pro ThinClient" in js
    assert "request(`/fleet/devices/${encodeURIComponent(cleanDeviceId)}/usb`)" in js
    assert "data-usb-manager-action=\"bind\"" in js
    assert "data-usb-manager-action=\"unbind\"" in js
    assert "request(endpoint, {" in js
    assert "https://wiki.archlinux.org/title/USB/IP" in js
    assert "https://openprinting.github.io/cups/doc/admin.html" in js
    assert "https://developer.android.com/tools/adb" in js
    assert "CUPS Webadmin (:631)" in js
    assert "Effektiv vs Default" in js
    assert "Bulk Device IDs" in js
    assert "Bulk Standort" in js
    assert "Bulk sperren" in js
    assert "Bulk entsperren" in js
    assert "Bulk wipe" in js
    assert "Bulk Gruppe setzen" in js
    assert "Bulk Standort setzen" in js
    assert "Standort- und Gruppenansicht" in js
    assert "Unbekannter Standort" in js
    assert "ohne Gruppe" in js
    assert "Keine Geräte erfasst." in js
    assert "Standort / Gruppe" in js
    assert "Lade Fleet-Status" in js
    assert "function deviceGroups()" in js
    assert "function normalizeGroupNames" in js
    assert "function updateDeviceGroupOptions" in js
    assert "data-device-group-select" in js
    assert "editingDeviceId" in js
    assert "create-device-group-btn" in js
    assert "Neue Gruppe erstellen" in js
    assert "fleet-group-plus" in js
    assert "function openGroupCreateModal" in js
    assert "function createPersistentGroup" in js
    assert "request('/fleet/devices/groups'" in js
    assert "function groupFilterBar" in js
    assert "function filteredDevicesByGroup" in js
    assert "function fleetRegistryLiveShellMarkup" in js
    assert "export function applyFleetLiveSnapshot(snapshot)" in js
    assert "id=\"fleet-registry-live-shell\"" in js
    assert "data-fleet-group-filter" in js
    assert "Keine ThinClients in dieser Gruppe." in js
    assert "Gruppe ${group} gespeichert und ausgewählt." in js
    assert "body: JSON.stringify({ group: clean })" in js
    assert "groupInput.oninput = () => updateDeviceGroupOptions(groupInput.value);" in js


def test_thin_client_config_modal_uses_interactive_group_picker() -> None:
    html = INDEX_HTML.read_text(encoding="utf-8")

    assert 'id="edit-device-group"' in html
    assert 'list="fleet-device-group-options"' in html
    assert 'id="fleet-device-group-options"' in html
    assert 'id="edit-device-group-picker"' in html
    assert 'fleet-group-picker' in html
    assert 'id="fleet-group-create-modal"' in html
    assert 'id="new-device-group-name"' in html
    assert 'id="confirm-create-group-btn"' in html
    assert 'Erstellen und auswählen' in html
    assert 'id="edit-device-log-capture-enabled"' in html
    assert 'id="edit-device-log-retention-seconds"' in html
    assert 'ThinClient Logging' in html


def test_group_create_modal_stacks_above_config_modal() -> None:
    css = (ROOT / "website" / "styles" / "panels" / "_policies.css").read_text(encoding="utf-8")

    assert ".fleet-group-create-modal" in css
    assert "z-index: 10030;" in css


def test_fleet_registry_table_and_log_modal_allow_horizontal_overflow_and_fit_viewport() -> None:
    css = (ROOT / "website" / "styles" / "panels" / "_policies.css").read_text(encoding="utf-8")

    assert ".fleet-table-wrap" in css
    assert "overflow-x: auto;" in css
    assert "table-layout: fixed;" in css
    assert ".fleet-device-logs-dialog" in css
    assert "calc(100vw - 32px)" in css
    assert "flex-wrap: wrap;" in css
    assert ".fleet-registry-modal" in css
    assert "z-index: 10020;" in css
    assert ".fleet-device-usb-dialog" in css
    assert ".fleet-usb-device-grid" in css
    assert ".fleet-usb-guides" in css


def test_enterprise_dashboard_modules_use_operator_routes() -> None:
    scheduler_js = (ROOT / "website" / "ui" / "scheduler_insights.js").read_text(encoding="utf-8")
    cost_js = (ROOT / "website" / "ui" / "cost_dashboard.js").read_text(encoding="utf-8")
    energy_js = (ROOT / "website" / "ui" / "energy_dashboard.js").read_text(encoding="utf-8")

    for report_module in (scheduler_js, cost_js, energy_js):
        assert '<section class="report-card">' in report_module
        assert '<section class="panel-section">' not in report_module

    assert "/scheduler/insights" in scheduler_js
    assert "/scheduler/config" in scheduler_js
    assert "Prewarm und Green Scheduling" in scheduler_js
    assert "Scheduler-Konfiguration speichern" in scheduler_js
    assert "Keine historischen Scheduler-Metriken vorhanden." in scheduler_js
    assert "Stündliche Heatmap der letzten 7 Tage" in scheduler_js
    assert "mini-heat-tile" in scheduler_js
    assert "Saved CPU-Hours nach Pool" in scheduler_js
    assert "Saved CPU-Hours nach User" in scheduler_js
    assert "Prewarm Hit Rate" in scheduler_js
    assert "/scheduler/warm-pools/apply" in scheduler_js
    assert "Warm-Pool Empfehlungen" in scheduler_js
    assert "Warm-Pool Auto-Apply aktiv" in scheduler_js
    assert "Maximale Pools je Durchlauf" in scheduler_js
    assert "Maximale Erhöhung je Pool" in scheduler_js
    assert "Minimale Fehlquote (0–1)" in scheduler_js
    assert "Wartezeit zwischen Durchläufen (Minuten)" in scheduler_js
    assert "warm_pool_auto_apply_enabled" in scheduler_js
    assert "warm_pool_auto_apply_max_pools_per_run" in scheduler_js
    assert "warm_pool_auto_apply_max_increase" in scheduler_js
    assert "warm_pool_auto_apply_min_miss_rate" in scheduler_js
    assert "warm_pool_auto_apply_cooldown_minutes" in scheduler_js
    assert "Nächste 8 Stunden CPU-Prognose" in scheduler_js
    assert "/costs/model" in cost_js
    assert "Kostenmodell speichern" in cost_js
    assert "Budget-Regel speichern" in cost_js
    assert "Top-10 kostenintensive VMs" in cost_js
    assert "Forecast Monatsende" in cost_js
    assert "Energiekosten gesamt" in cost_js
    assert "Drilldown Abteilung → User → Session" in cost_js
    assert "/energy/config" in energy_js
    assert "/energy/rankings" in energy_js
    assert "/energy/green-hours" in energy_js
    assert "Strommix und Betriebszeiten" in energy_js
    assert "Grüne Stunden Heatmap" in energy_js
    assert "CO₂ je Stunde (24 Werte, g/kWh)" in energy_js
    assert "Strompreis je Stunde (24 Werte, €/kWh)" in energy_js
    assert "/energy/hourly-profile/import" in energy_js
    assert "Stundenprofil importieren" in energy_js
    assert "Energieintensivste VMs" in energy_js
    assert "Effizienteste VMs" in energy_js
    assert "Konfiguration speichern" in energy_js
    assert "Green Window aktuell" in scheduler_js
    assert "Grüne Stunden (0–23, kommagetrennt)" in scheduler_js


def test_live_snapshots_do_not_rerender_interactive_panels_every_five_seconds() -> None:
    main = MAIN_JS.read_text(encoding="utf-8")

    assert "Full panel rerenders on every 5s SSE snapshot" in main
    assert "applyFleetLiveSnapshot(snapshot);" in main
    assert "if (String(state.activePanel || 'overview') === 'overview')" in main
    assert "renderActivePanel('overview');" in main
    assert "updateFleetHealthAlert();" in main


def test_silent_dashboard_refresh_keeps_interactive_panels_stable() -> None:
    dashboard = DASHBOARD_JS.read_text(encoding="utf-8")

    assert "if (!silent) {" in dashboard
    assert "} else if (String(state.activePanel || 'overview') === 'overview') {" in dashboard
    assert "renderActivePanelWidgets();" in dashboard
    assert "dashboardHooks.updateFleetHealthAlert();" in dashboard


def test_live_snapshot_includes_fleet_registry_payloads() -> None:
    mixin = REQUEST_HANDLER_MIXIN.read_text(encoding="utf-8")

    assert 'fleet_http_surface_service().route_get("/api/v1/fleet/devices", query={})' in mixin
    assert 'snapshot["fleet_devices"]' in mixin
    assert 'snapshot["fleet_groups"]' in mixin
    assert 'fleet_http_surface_service().route_get("/api/v1/fleet/anomalies", query={})' in mixin
    assert 'snapshot["fleet_anomalies"]' in mixin
    assert 'fleet_http_surface_service().route_get("/api/v1/fleet/maintenance", query={})' in mixin
    assert 'snapshot["fleet_maintenance"]' in mixin
