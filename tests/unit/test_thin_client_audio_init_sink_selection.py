from __future__ import annotations

import copy
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
AUDIO_INIT = (
    ROOT_DIR
    / "thin-client-assistant"
    / "live-build"
    / "config"
    / "includes.chroot"
    / "usr"
    / "local"
    / "bin"
    / "pve-thin-client-audio-init"
)


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _run_select_sink(tmp_path: Path, mock_sinks: str) -> str:
    bindir = tmp_path / "bin"
    bindir.mkdir(parents=True, exist_ok=True)

    _write_executable(
        bindir / "pactl",
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [[ "${1:-}" == "list" && "${2:-}" == "short" && "${3:-}" == "sinks" ]]; then\n'
        "  printf '%b' \"${MOCK_SINKS:-}\"\n"
        "  exit 0\n"
        "fi\n"
        'if [[ "${1:-}" == "info" ]]; then\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n",
    )

    script_copy = tmp_path / "audio-init-no-main.sh"
    content = AUDIO_INIT.read_text(encoding="utf-8")
    script_copy.write_text(content.replace('\nmain "$@"\n', "\n"), encoding="utf-8")

    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    env["MOCK_SINKS"] = mock_sinks

    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{script_copy}"; select_sink',
        ],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return result.stdout.strip()


def test_select_sink_prefers_pci_over_usb_when_both_exist(tmp_path: Path) -> None:
    selected = _run_select_sink(
        tmp_path,
        "56 alsa_output.usb-SC420.analog-stereo PipeWire s16le 2ch 48000Hz SUSPENDED\n"
        "59 alsa_output.pci-0000_03_00.6.analog-stereo PipeWire s32le 2ch 48000Hz SUSPENDED\n",
    )
    assert selected == "alsa_output.pci-0000_03_00.6.analog-stereo"


def test_select_sink_falls_back_to_usb_when_only_usb_exists(tmp_path: Path) -> None:
    selected = _run_select_sink(
        tmp_path,
        "56 alsa_output.usb-SC420_USB_Microphone_SC420_USB_Microphone_20220325-00.analog-stereo PipeWire s16le 2ch 48000Hz SUSPENDED\n",
    )
    assert (
        selected
        == "alsa_output.usb-SC420_USB_Microphone_SC420_USB_Microphone_20220325-00.analog-stereo"
    )


def test_audio_background_processes_do_not_inherit_guard_locks() -> None:
    content = AUDIO_INIT.read_text(encoding="utf-8")

    assert 'nohup "$@" 8>&- 9>&-' in content
    assert '8>&- 9>&- >>"$log_file"' in content
    assert 'flock -w "$lock_wait" 8' in content
    assert '} 8>"$lock_file"' in content


def test_running_card_wins_and_filter_is_never_a_physical_target(
    tmp_path: Path,
) -> None:
    assert (
        _run_select_sink(
            tmp_path,
            "4 beagle_external_speakers PipeWire float32le 2ch 48000Hz RUNNING\n"
            "5 alsa_output.pci-first.analog-stereo PipeWire s32le 2ch 48000Hz SUSPENDED\n"
            "6 alsa_output.pci-second.analog-stereo PipeWire s32le 2ch 48000Hz RUNNING\n",
        )
        == "alsa_output.pci-second.analog-stereo"
    )
    assert not _run_select_sink(
        tmp_path, "4 beagle_external_speakers PipeWire float32le 2ch 48000Hz RUNNING\n"
    )


@pytest.fixture
def audio(tmp_path, monkeypatch):
    path = ROOT_DIR / "thin-client-assistant/runtime/beagle_audio_output.py"
    spec = importlib.util.spec_from_file_location("audio_output", path)
    output = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(output)
    monkeypatch.delenv("PVE_THIN_CLIENT_AUDIO_PORT", raising=False)
    monkeypatch.setattr(output.time, "sleep", lambda _: None)
    output.RUNTIME = tmp_path
    output.EXTERNAL = tmp_path / "external-speakers"
    output.LIMITER = tmp_path / "limiter.so"
    output.LIMITER.touch()
    card = {
        "index": 60,
        "name": "alsa_output.pci-board.analog-stereo",
        "active_port": output.SPEAKER,
        "ports": [
            {"name": output.SPEAKER, "availability": "not available"},
            {"name": output.JACK, "availability": "available"},
        ],
        "volume": {
            "left": {"value_percent": "100%"},
            "right": {"value_percent": "100%"},
        },
        "mute": False,
    }
    state = {
        "sinks": [card],
        "modules": [],
        "sink_inputs": [
            {
                "index": 8,
                "sink": 60,
                "properties": {"application.name": "BeagleStream"},
            },
            {"index": 9, "sink": 58, "properties": {"application.name": "Other"}},
        ],
    }
    calls = []

    def pactl(*args):
        if args == ("-f", "json", "list"):
            return json.dumps(state)
        if args == ("get-default-sink",):
            return card["name"]
        calls.append(args)
        if args[0] == "set-sink-port":
            card["active_port"] = args[2]
            for value in card["volume"].values():
                value["value_percent"] = "40%"
        elif args[0] == "load-module":
            state["sinks"].append(
                {"name": output.FILTER, "index": 70, "owner_module": 52}
            )
            state["modules"].append({"name": args[1], "argument": " ".join(args[2:])})
            state["sink_inputs"].append(
                {"index": 10, "sink": 60, "owner_module": "52", "properties": {}}
            )
            return "52"
        elif args[0] == "unload-module":
            state["sinks"].pop()
            state["modules"].pop()
            state["sink_inputs"].pop()
        elif args[0] == "move-sink-input":
            stream = next(s for s in state["sink_inputs"] if s["index"] == int(args[1]))
            stream["sink"] = output.find_sink(state, args[2])["index"]
        return ""

    output.pactl = pactl
    return output, card, state, calls


def test_external_speakers_restore_port_before_volume_and_only_route_stream(
    audio,
) -> None:
    output, card, state, calls = audio
    output.EXTERNAL.touch()
    output.configure(card["name"])
    assert calls[:2] == [
        ("set-sink-port", card["name"], output.JACK),
        ("set-sink-volume", card["name"], "100%"),
    ]
    assert "control=8,-1,0.2" in calls[2]
    assert f"sink_master={card['name']}" in calls[2]
    assert calls[-1] == ("move-sink-input", "8", output.FILTER)
    assert [s["sink"] for s in state["sink_inputs"]] == [70, 58, 60]
    calls.clear()
    output.configure(card["name"])
    assert not calls  # A later manual 40% must survive the watcher.

    card["ports"][0]["availability"] = "available"
    card["ports"][1]["availability"] = "not available"
    output.configure(card["name"])
    assert card["active_port"] == output.SPEAKER
    assert ("move-sink-input", "8", card["name"]) in calls
    assert calls[-1] == ("unload-module", "52")
    calls.clear()
    card["ports"][1]["availability"] = "available"
    output.configure(card["name"])
    assert calls == [("set-sink-port", card["name"], output.JACK)]


def test_headphones_remain_unboosted_without_speaker_opt_in(audio) -> None:
    output, card, _, calls = audio
    output.configure(card["name"])
    assert calls == [("set-sink-port", card["name"], output.JACK)]


@pytest.mark.parametrize(
    "levels, muted",
    [(("25%", "25%"), False), (("40%", "39%"), False), (("40%", "40%"), True)],
)
def test_respects_manual_volume_balance_and_mute(audio, levels, muted) -> None:
    output, card, _, calls = audio
    card["ports"][0]["availability"] = "available"
    card["ports"][1]["availability"] = "not available"
    card["mute"] = muted
    for channel, level in zip(card["volume"].values(), levels):
        channel["value_percent"] = level
    output.configure(card["name"])
    assert not calls


def test_no_volume_or_filter_on_usb_microphone(audio) -> None:
    output, card, _, calls = audio
    output.EXTERNAL.touch()
    card["name"] = "alsa_output.usb-Microphone.analog-stereo"
    card["ports"] = [{"name": output.SPEAKER, "availability": "availability unknown"}]
    for channel in card["volume"].values():
        channel["value_percent"] = "40%"
    output.configure(card["name"])
    assert not calls


def test_stale_route_and_missing_limiter_do_not_break_direct_playback(
    audio, monkeypatch
) -> None:
    output, card, state, calls = audio
    output.EXTERNAL.touch()
    output.LIMITER.unlink()
    state["sink_inputs"][0]["sink"] = 58
    delayed = copy.deepcopy(state)
    with monkeypatch.context() as patch:
        patch.setattr(output, "snapshot", lambda: delayed)
        output.configure(card["name"])
    assert calls == [("set-sink-port", card["name"], output.JACK)]
    output.configure(card["name"])
    assert calls[-2:] == [
        ("set-sink-volume", card["name"], "100%"),
        ("move-sink-input", "8", card["name"]),
    ]


def test_configured_port_and_available_line_out(audio, monkeypatch) -> None:
    output, card, _, _ = audio
    card["ports"] = [
        {"name": output.LINE, "availability": "available"},
        {"name": output.SPEAKER, "availability": "available"},
    ]
    assert output.select_port(card) == output.LINE
    monkeypatch.setenv("PVE_THIN_CLIENT_AUDIO_PORT", output.SPEAKER)
    assert output.select_port(card) == output.SPEAKER


def test_unlinked_filter_falls_back_to_card_instead_of_silencing_stream(audio) -> None:
    output, card, state, calls = audio
    output.EXTERNAL.touch()
    output.configure(card["name"])
    state["sink_inputs"][-1]["sink"] = 4294967295
    calls.clear()
    output.configure(card["name"])
    output.configure(card["name"])
    assert calls == [
        ("move-sink-input", "8", card["name"]),
        ("unload-module", "52"),
    ]


def test_filter_load_failure_does_not_retry_every_second(audio) -> None:
    output, card, state, calls = audio
    output.EXTERNAL.touch()
    state["sink_inputs"][0]["sink"] = 58
    pactl = output.pactl

    def failed_load(*args):
        if args[0] == "load-module":
            calls.append(args)
            raise subprocess.CalledProcessError(1, args)
        return pactl(*args)

    output.pactl = failed_load
    output.configure(card["name"])
    output.configure(card["name"])
    assert [c[0] for c in calls].count("load-module") == 1
    assert calls[-1] == ("move-sink-input", "8", card["name"])


def test_live_image_supplies_the_speaker_limiter() -> None:
    package_list = (
        ROOT_DIR
        / "thin-client-assistant/live-build/config/package-lists/pve-thin-client.list.chroot"
    )
    assert "swh-plugins" in package_list.read_text(encoding="utf-8").splitlines()
