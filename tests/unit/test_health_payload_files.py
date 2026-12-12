from pathlib import Path
from unittest.mock import Mock

from beagle_host.services.health_payload import HealthPayloadService


def test_inaccessible_download_directory_does_not_hide_host_health():
    inaccessible = Mock(spec=Path)
    inaccessible.exists.side_effect = PermissionError("test download directory")
    health = HealthPayloadService(
        build_profile=Mock(), data_dir=Path("/var/lib/beagle"),
        downloads_status_file=inaccessible, host_provider_kind="beagle",
        list_endpoint_reports=list, list_policies=list, list_providers=list, list_vms=list,
        load_action_queue=Mock(), load_endpoint_report=Mock(), load_json_file=Mock(),
        service_name="beagle-control-plane", stale_endpoint_seconds=60,
        summarize_endpoint_report=Mock(), utcnow=lambda: "today", version="test",
        vm_installers_file=inaccessible,
    )
    payload = health.build_payload()
    assert payload["ok"]
    assert not payload["downloads_status_present"]
    assert not payload["vm_installer_inventory_present"]
    assert len(payload["warnings"]) == 2
    assert payload["vm_count"] == 0
