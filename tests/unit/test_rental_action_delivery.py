import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import sys
import time
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "beagle-host/services"))
from action_queue import ActionQueueService


def test_desktop_and_device_claim_only_their_own_actions(tmp_path):
    vm = SimpleNamespace(node="lab", vmid=321)
    queue = ActionQueueService(actions_dir=lambda: tmp_path, find_vm=lambda _: vm,
                               load_json_file=lambda p, default: json.loads(p.read_text()) if p.exists() else default,
                               safe_slug=lambda n, _: n, time_now_epoch=time.time, utcnow=lambda: "now")
    with ThreadPoolExecutor(4) as threads:
        generated = list(threads.map(lambda _: queue.queue_action(vm, "os-update-scan", "operator"), range(12)))
    assert len({item["action_id"] for item in generated}) == 12
    usb = queue.queue_action(vm, "usb-refresh", "operator", target_id="tc1")
    assert not queue.dequeue_actions("lab", 321, "thin-client", "tc2")
    with ThreadPoolExecutor(4) as threads:
        pulls = list(threads.map(lambda _: queue.dequeue_actions("lab", 321, "desktop-guest", "vm321"), range(4)))
    assert sum(map(len, pulls)) == 12
    assert queue.dequeue_actions("lab", 321, "thin-client", "tc1") == [usb]
    result = {**usb, "ok": True, "reporter_role": "thin-client", "reporter_id": "tc1"}
    with pytest.raises(PermissionError):
        queue.store_result("lab", 321, {**result, "reporter_role": "desktop-guest", "reporter_id": "vm321"})
    queue.store_result("lab", 321, result)
    queue.store_result("lab", 321, {**result, "ok": False})
    assert queue.wait_for_result("lab", 321, usb["action_id"], timeout_seconds=1)["ok"] is True
