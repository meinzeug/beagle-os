# Projectleader State

Last updated: 2026-12-12

## Role

The active agent acts as project lead for Beagle OS. The job is not only to fix
the immediate symptom, but to keep release quality, live validation and the
LastHope/Diamond gates moving forward.

## Current Direction

- Beagle OS is a standalone KVM/libvirt virtualization platform.
- Proxmox is being removed; new provider coupling is forbidden.
- Live validation targets are `srv1.beagle-os.com` first and `srv2.beagle-os.com`
  when a second host is needed.
- User expectation is code-first: fix in repo, validate on live host, then give a
  short operational summary.

## Recent Runtime And Release Memory

- `v8.3.9` is published but contains a VM provisioning regression for Ubuntu
  autoinstall media permissions.
- Fix commit on `main`: `f05e4b7 Fix Ubuntu autoinstall media permissions`.
- `f05e4b7` fixes:
  - writable extracted autoinstall `grub.cfg`;
  - libvirt-readable ISO/kernel/initrd/seed assets;
  - idempotent deletion of skeleton VMs;
  - cleanup for seed ISOs, seed dirs and VM secret locks.
- Local verification for that fix passed:
  `python3 -m pytest tests/unit/test_runtime_cleanup.py tests/unit/test_ubuntu_beagle_autoinstall_iso.py tests/unit/test_beagle_host_provider_contract_extensions.py tests/unit/test_vm_api_regressions.py -q`
  with `25 passed`.
- `srv1` was updated to rolling `f05e4b7` and validated:
  - `beagle-control-plane`, `nginx`, `libvirtd` active;
  - `systemctl --failed` empty;
  - `/opt/beagle/scripts/check-beagle-host.sh` passed;
  - VM create smoke returned HTTP 201, libvirt domain reached running, delete
    returned HTTP 200, cleanup left no domains/seed ISOs/provider VMs.
- The already released `v8.3.9` server image is still broken for fresh installs
  until a new release is built from `f05e4b7` or newer.

## Release Process Memory

- The user asked for `8.3.9.1`, then interrupted and changed the requirement to a
  release versioning model with alpha/beta/rc instead of every build becoming a
  stable release.
- Existing scripts currently primarily assume stable `x.y.z` release versions.
- The next release-system change should support SemVer prereleases such as
  `8.3.10-alpha.1`, `8.3.10-beta.1`, and `8.3.10-rc.1`.
- Prereleases must not become GitHub `latest` or overwrite public stable
  artifacts on `beagle-os.com`.
- Browser extension metadata cannot directly use arbitrary prerelease strings as
  manifest `version`; keep a compatible numeric `version` and put the full
  product version in `version_name`.

## Active Risks

- Fresh-install confidence is currently below the required R1 gate because the
  stable published image is known-bad.
- Release workflow changes can accidentally promote prerelease artifacts to the
  public stable mirror; guard this explicitly.
- Live hotfixes on `srv1` must never remain only on the host.
- Heavy artifact builds on live hosts can overload the machine; stop unintended
  refresh jobs before starting new release work.
- Public host `beagle-os.com` (`212.227.63.45`) serves an expired Let's Encrypt
  certificate (`notAfter=2026-06-28`). The repository deploys artifacts there
  but does not manage that host's ACME lifecycle, and the available operator key
  has no SSH access. Public downloads remain blocked until the external
  certificate is renewed.
- Local thinclient `192.168.178.30` is reachable and currently streams VM100
  successfully. The current launcher, runtime USB configuration and audio
  bridge fixes are deployed at runtime; a fresh image validation is still
  required.
- `srv1` has repeated historical SATA NCQ timeouts on both RAID1 members.
  RAID remains `[UU]` and SMART reports no pending or offline-uncorrectable
  sectors, but the high reallocated-sector counters and 48-51 C temperatures
  require scheduled disk/cable/controller inspection and likely disk
  replacement. `smartd` is now enabled for continuous monitoring.
- A corrected local thinclient payload exists, but the Streaming Gate remains
  open until a fresh image containing all 2026-07-30 fixes boots without
  runtime deployment and reaches a working VM desktop stream.

## Operator Notes

- Do not record passwords or tokens here.
- If a password is needed for `srv1`, load it from the local operator file
  specified by the user instead of printing it.
- `AGENTS.md` is local policy and must not be committed.

## Runtime Validation 2026-06-23

- Local thinclient evidence:
  - Device `192.168.178.30`, user `thinclient`, live runtime boot.
  - Current installed/runtime version reported by update status: `8.3.17`.
  - Public/update feed seen on device advertises `latest_version=8.3.18`.
- Root causes found:
  - BeagleStream was ready but blocked in `beagle-stream-client.register-wait`
    for 30 attempts before launching.
  - Startup indicator browser output was discarded, so UI failures were silent.
  - Runtime heartbeat only checked `beagle-stream-client`, not the actual
    `beagle-stream stream` process.
  - Live-USB update scan treated RAM-backed cache deferral as a failed systemd
    unit.
- Hotfix validation on the device after copying repo scripts:
  - `ready` proceeded to `register-wait-skip` and then stream exec.
  - Chromium startup indicator process was active and logged to
    `beagle-stream-client-startup-ui.log`.
  - `beagle-stream stream 192.168.123.114:50000 Desktop ...` established the
    VM desktop stream and received video/audio packets.
  - `beagle-runtime-heartbeat` reported `beagle-stream-client=1`.
  - `beagle-update-client scan --auto-apply-if-idle` exited 0 with
    `state=deferred`; `systemctl --failed` was empty after reset.
- No-hotpatch Slot-B attempt:
  - First rebuilt Slot `b` booted without copying scripts after boot.
  - Booted medium showed `/run/live/medium/live/current -> b` and the expected
    hotfix markers in the rootfs.
  - Heartbeat/update-scan stayed healthy, but the fresh BeagleStream client had
    no local server certificate (`srvcert`) and hit SSL/app lookup failures.
  - Repo now requires local host config readiness when `PairStatus=1` and forces
    the stream repair loop on live app/TLS errors.
  - A later local 8.3.18 Slot-B boot reached Xorg/Openbox/startup UI with no
    failed units but hung in Pairing step 6 because no local BeagleStream client
    config/certificate existed before manager token exchange.
  - Repo now bootstraps local BeagleStream QSettings credentials before
    register/pair/stream and treats manager `pairing_mode=token` as accepted
    without running the legacy PIN follow-up.
  - Corrected local payload:
    `.tmp-thinclient-fix/20260623/pve-thin-client-usb-payload-v8.3.18-bootstreamfix-20260623.tar.gz`.
    Payload SHA256: `18bb7bfc6c2bb350c01f8fd181f212bf573e546156c5fb78e23975c35001c94c`.
    Live rootfs SHA256: `668fed9d3def1ae57360d4f12b1a16523143caf0eaccd113bd78a8497506776e`.
  - Local verification after the credential/token fix:
    `120 passed` for the focused unit/integration suite covering payload repair,
    pairing runtime, launcher runtime, heartbeat/update deferral and endpoint
    boot-to-stream tests; `git diff --check` and shell syntax checks are clean.

## Runtime Validation 2026-06-24 Thinclient Admin

- VM100 on `srv1` was used as the live desktop VM for the NetBridge tray/admin
  path.
- The Beagle Thinclient Verwaltung was rebuilt as the full Thinclient management
  center launched from `beagle-netbridge`:
  - modern dashboard header, status pills, overview cards and quick actions;
  - clear tabs for updates, stream, services, USB/AV, devices, network and
    diagnostics;
  - overview Live-Details now use explicit `Bereich | Status | Details`
    columns;
  - stream settings now support presets and editable custom profile values.
- Root cause for empty data in the admin view was the tray backend control
  timeout: the full thinclient `status` response can exceed the old 6 second
  generic timeout. The status/action/long-action paths now use dedicated
  configurable timeouts.
- VM100 hot validation:
  - current admin and tray files were deployed through the QEMU guest agent;
  - `/usr/local/bin/beagle-thinclient-admin --selftest` returned
    `agent_status: ok host=10.88.1.1`;
  - `/usr/local/bin/beagle-netbridge-tray --selftest` returned
    `agent_host: 10.88.1.1` and `stream_profile: custom`;
  - VM100 offscreen screenshot was generated as `.tmp-thinclient-admin-smoke.png`
    and showed visible overview statuses.
- Local direct check for `192.168.178.30:47100` returned connection refused;
  the active production path from VM100 through WireGuard to `10.88.1.1:47100`
  is working.
- GitHub already had published `v8.3.19`; the next stable release for this
  admin fix is prepared as `8.3.20`.
- Release run `28087083296` for `2f7f73d5` was cancelled on user request before
  shipping because per-tab screenshots showed the first admin UI pass was still
  too empty and table-like.
- Follow-up VM100 screenshot pass captured all tabs under `.tmp-thinclient-tabs/`.
  The admin now has visible status cards on the operational tabs, unclipped
  update actions, readable USB/AV rows, inline LAN-device creation, explicit
  empty states and row-driven service actions. No new release was started after
  this follow-up.
- A later real X11 desktop check showed the tray-started app opened on the
  overview, not on the improved detail tabs. The overview now exposes direct
  controls for stream profile, LAN-device creation and USB attach/detach, with a
  larger real desktop window. The active VM100 desktop screenshot evidence is
  `.tmp-thinclient-real-desktop.png`; release remains cancelled.

## Runtime Validation 2026-07-30 Stream Self-Healing

- Reproduced the boot stop at step 3 on thinclient `192.168.178.30`.
- Primary root cause in VM100:
  - `systemd-networkd` failed a DHCPv4 renewal on `enp1s0`;
  - VM100 lost `192.168.123.114`, while BeagleStream itself remained active;
  - the launcher displayed step 3 while it was actually waiting for the stream
    target.
- Secondary root cause found after restoring the network:
  - 221 stale `kwallet-query --read-password Chrome Safe Storage` helpers from
    an unattended Chromium workload exhausted the X11 client limit;
  - BeagleStream therefore returned HTTP 503 for video capture/encoding.
- Third root cause found during the final E2E pass:
  - PipeWire background processes inherited the audio initializer lock;
  - the permanent watcher then blocked on that lock and never restored
    WirePlumber, which stalled audio and the client's video event loop.
- Repository fixes:
  - guest network guardian with `networkctl reconfigure` and guarded
    `systemd-networkd` restart fallback;
  - X11-aware stream healthcheck, targeted stale Chrome-KWallet cleanup and
    disabled KWallet for provisioned stream desktops;
  - explicit thinclient stream-target step and controlled retry on capture 503;
  - separate audio lock descriptor plus explicit lock closure for PipeWire and
    WirePlumber background processes.
- Live validation:
  - forced IPv4 removal recovered automatically to `192.168.123.114`;
  - network, healthcheck and stream guardians remained active;
  - X11 stayed reachable with zero stale `kwallet-query` processes;
  - BeagleStream selected `libx264`, opened a new X11 session and streamed the
    actual VM100 desktop;
  - thinclient RTSP reported 1920x1080 video and two-channel audio with zero
    queue overflows after the audio repair;
  - no failed units were present in VM100.
- Local verification: `94 passed` for the consolidated provisioning, firstboot,
  launcher, audio and endpoint suite; shell syntax checks and
  `git diff --check` passed.
- Remaining release requirement: build and boot a fresh thinclient image from
  this commit; the current hardware proof includes runtime deployment.

## Runtime Validation 2026-08-02 USB And Telemetry Recovery

- Thinclient `192.168.178.30` had one orphaned BeagleStream process because the
  launcher terminated only its shell wrapper. The launcher now terminates and
  reaps stale client processes on retry and exit; live validation shows one
  active desktop stream at 1920x1080 with stereo audio.
- Existing installations retained their original VM-scoped installer token and
  never refreshed USB tunnel settings. Device sync now returns only the current
  VM-scoped USB configuration and updates tunnel files without rotating manager
  or stream credentials. Legacy installer identities without endpoint metadata
  remain supported through their authenticated node/VM scope.
- The USB tunnel is active with reverse listeners for USB/IP, microphone audio
  and camera transport. A physical SC420 USB microphone was selected
  automatically as the unmuted default source after hotplug.
- VM100 exposes `beagle_tc_microphone` as its default PipeWire source. An active
  recording smoke test captured 983040 bytes with non-zero input signal and
  transferred 496 frames with zero drops and zero reconnects.
- The VM microphone receiver now opens its TCP stream only while PipeWire marks
  `beagle_tc_microphone` as `RUNNING`. A forced idle/active transition removed
  the idle connection and `parec` process, then reconnected automatically with
  zero drops. This prevents unconsumed PCM from growing to PulseAudio's 96 MB
  allocation limit during long idle periods.
- A malformed telemetry JSONL record caused device sync HTTP 500 responses.
  Telemetry reads now skip malformed records, ingestion is serialized, and
  pruning replaces shards atomically. The live shard was repaired and repeated
  device sync requests now return HTTP 200.
- Thinclient, `srv1` and VM100 have no failed systemd units and no new error
  journal entries after the fixes. RAID1 is healthy, and `smartd` is active.


## 2026-12-12

The installed host runs 8.3.20. The public stable channel still serves 8.3.19. The VM deletion timeout was reproduced from the host logs and the corrected browser flow passed with a delayed response on srv1. Fresh-host R1 and a successful public prerelease deployment remain open. [R1 evidence](../docs/refactor/05-progress.md#2026-12-12--vm-id-nach-dem-löschen-wiederverwenden) · [Release channel evidence](../.agents/backlog.md)
