"""Route the thin client's stream after WirePlumber has selected a physical port."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

JACK = "analog-output-headphones"
LINE = "analog-output-lineout"
SPEAKER = "analog-output-speaker"
FILTER = "beagle_external_speakers"
PLUGIN = "fast_lookahead_limiter_1913"
EXTERNAL = Path("/run/live/medium/pve-thin-client/state/external-speakers")
LIMITER = Path(f"/usr/lib/ladspa/{PLUGIN}.so")
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def pactl(*args: str) -> str:
    return subprocess.check_output(
        ["pactl", *args],
        env={**os.environ, "LC_ALL": "C"},
        timeout=float(os.environ.get("PVE_THIN_CLIENT_AUDIO_PACTL_TIMEOUT_SECS", "3")),
        text=True,
    ).strip()


def snapshot() -> dict:
    return json.loads(pactl("-f", "json", "list"))


def find_sink(state: dict, name: str) -> dict | None:
    return next((s for s in state["sinks"] if s["name"] == name), None)


def select_port(sink: dict) -> str | None:
    ports = {p["name"]: p["availability"] for p in sink["ports"]}
    configured = os.environ.get("PVE_THIN_CLIENT_AUDIO_PORT")
    if configured in ports:
        return configured
    for port in (JACK, LINE, SPEAKER):
        if ports.get(port) == "available":
            return port
    for port in (sink.get("active_port"), SPEAKER, LINE, JACK):
        if port in ports and ports[port] != "not available":
            return port
    return None


def initialize_volume(sink: dict, port: str) -> None:
    # Live images start new routes at 40% (WirePlumber 0.064). Only correct
    # that preset once per route, preserving mute, balance and later edits.
    marker = RUNTIME / f"beagle-volume-{sink['index']}-{port}"
    if marker.exists():
        return
    levels = {v["value_percent"] for v in sink["volume"].values()}
    if not sink["mute"] and levels == {"40%"}:
        pactl("set-sink-volume", sink["name"], "100%")
    marker.touch()


def filter_linked(state: dict, output: dict, device: dict) -> bool:
    # The filter's playback stream must already terminate at the selected card.
    return output.get("owner_module") is not None and any(
        str(stream.get("owner_module")) == str(output["owner_module"])
        and stream["sink"] == device["index"]
        for stream in state["sink_inputs"]
    )


def configure_streams(state: dict, device: dict, external: bool, disarmed: Path) -> None:
    output = find_sink(state, FILTER)
    if external and not output and LIMITER.is_file():
        try:
            module = pactl(
                "load-module",
                "module-ladspa-sink",
                f"sink_name={FILTER}",
                f"sink_master={device['name']}",
                f"plugin={PLUGIN}",
                "label=fastLookaheadLimiter",
                "control=8,-1,0.2",
                "channels=2",
            )
            time.sleep(0.3)
            state = snapshot()
            output = find_sink(state, FILTER)
            if not output or str(output["owner_module"]) != module:
                pactl("unload-module", module)
                disarmed.touch()
                output = None
            else:
                pactl("set-sink-volume", FILTER, "100%")
        except subprocess.SubprocessError:
            # Older images may lack module-ladspa-sink. Keep direct playback.
            disarmed.touch()
            external = False

    target = device
    if external and output and filter_linked(state, output, device):
        target = output
    for stream in state["sink_inputs"]:
        if stream["properties"].get("application.name") != "BeagleStream":
            continue
        if stream["sink"] != target["index"]:
            pactl("move-sink-input", str(stream["index"]), target["name"])

    if (
        output
        and target is device
        and any(
            mod["name"] == "module-ladspa-sink"
            and f"sink_name={FILTER}" in mod["argument"].split()
            for mod in state["modules"]
        )
    ):
        disarmed.touch()
        pactl("unload-module", str(output["owner_module"]))


def configure(name: str) -> None:
    state = snapshot()
    device = find_sink(state, name)
    if not device:
        return
    port = select_port(device)
    if port and device.get("active_port") != port:
        pactl("set-sink-port", name, port)
        # A port switch restores that port's saved volume asynchronously.
        time.sleep(0.25)
        state = snapshot()
        device = find_sink(state, name)
        if (
            not device
            or device.get("active_port") != port
            or select_port(device) != port
        ):
            return

    if pactl("get-default-sink") != name:
        pactl("set-default-sink", name)

    onboard = name.startswith(("alsa_output.pci-", "alsa_output.platform-"))
    connected = (
        onboard
        and port in (JACK, LINE)
        and any(
            p["name"] == port and p["availability"] == "available"
            for p in device["ports"]
        )
    )
    # A headphone plug is electrically indistinguishable from powered speakers.
    # Require explicit provisioning and disarm the boost on observed unplug.
    disarmed = RUNTIME / "beagle-external-speakers-disarmed"
    if EXTERNAL.is_file() and not connected and not disarmed.exists() and any(
        p["name"] in (JACK, LINE) and p["availability"] == "not available"
        for p in device["ports"]
    ):
        disarmed.touch()
    external = connected and EXTERNAL.is_file() and not disarmed.exists()
    if onboard and (port in (LINE, SPEAKER) or external):
        initialize_volume(device, port)
    configure_streams(state, device, external, disarmed)


if __name__ == "__main__":
    try:
        configure(sys.argv[1])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        # A hot-plug or audio restart may invalidate a snapshot between commands.
        print(f"Audio output setup deferred: {error}", file=sys.stderr)
