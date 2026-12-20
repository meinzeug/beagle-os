#cloud-config
autoinstall:
  version: 1
  shutdown: poweroff
  # The host creates one dedicated VM disk. Subiquity otherwise leaves up
  # to half the volume group unallocated even on a 32 GiB desktop.
  storage:
    layout:
      name: lvm
      sizing-policy: all
  # Install the base and kernel from the verified ISO. Keep DHCP for the
  # manager callback. Firstboot refreshes APT and installs linux-generic.
  apt:
    geoip: false
    mirror-selection:
      primary: []
    fallback: offline-install
  locale: __IDENTITY_LOCALE__
  network:
    version: 2
    ethernets:
      primary:
        match:
          macaddress: "__NETWORK_MAC__"
        dhcp4: true
        dhcp6: false
  keyboard:
    layout: __IDENTITY_KEYMAP__
  ssh:
    install-server: true
    allow-pw: true
  user-data:
    hostname: "__HOSTNAME__"
    disable_root: true
    users:
      - name: "__GUEST_USER__"
        groups: [__GUEST_GROUPS__]
        shell: /bin/bash
        lock_passwd: false
        passwd: "__GUEST_PASSWORD_HASH__"
        sudo: null
    write_files:
      - path: /usr/local/sbin/beagle-ubuntu-firstboot.sh
        owner: root:root
        permissions: '0700'
        content: |
__FIRSTBOOT_SCRIPT__
      - path: /usr/local/bin/beagle-usb-attach
        owner: root:root
        permissions: '0755'
        encoding: b64
        content: __USB_ATTACH_SCRIPT_B64__
      - path: /etc/systemd/system/beagle-usb-attach.service
        owner: root:root
        permissions: '0644'
        encoding: b64
        content: __USB_ATTACH_UNIT_B64__
      - path: /usr/local/bin/beagle-tc-mic-bridge
        owner: root:root
        permissions: '0755'
        encoding: b64
        content: __MIC_BRIDGE_SCRIPT_B64__
      - path: /usr/local/bin/beagle-camera-receive
        owner: root:root
        permissions: '0755'
        encoding: b64
        content: __CAMERA_RECEIVE_SCRIPT_B64__
      - path: /etc/systemd/system/beagle-camera-receive.service
        owner: root:root
        permissions: '0644'
        encoding: b64
        content: __CAMERA_RECEIVE_UNIT_B64__
      - path: /etc/beagle/camera-receive.env
        owner: root:root
        permissions: '0644'
        content: |
          BEAGLE_CAMERA_STREAM_HOST=__USB_ATTACH_HOST__
          BEAGLE_CAMERA_STREAM_PORT=__CAMERA_STREAM_PORT__
          BEAGLE_CAMERA_LOOPBACK_DEV=auto
      - path: /etc/beagle/usb-attach.env
        owner: root:root
        permissions: '0644'
        content: |
          BEAGLE_USB_ATTACH_HOST=__USB_ATTACH_HOST__
          BEAGLE_USB_ATTACH_PORT=__USB_ATTACH_PORT__
      - path: /etc/systemd/system/beagle-ubuntu-firstboot.service
        owner: root:root
        permissions: '0644'
        content: |
          [Unit]
          Description=Beagle Ubuntu Desktop First Boot Provisioning
          After=network-online.target systemd-resolved.service
          Wants=network-online.target systemd-resolved.service
          StartLimitIntervalSec=0
          # Keep rerunning until callback+reboot handoff completed, even if
          # package/setup phase already finished and wrote ubuntu-firstboot.done.
          ConditionPathExists=!/var/lib/beagle/ubuntu-firstboot-callback.done

          [Service]
          Type=oneshot
          ExecStart=/usr/local/sbin/beagle-ubuntu-firstboot.sh
          Restart=on-failure
          RestartSec=15
          RemainAfterExit=yes

          [Install]
          WantedBy=multi-user.target
__DESKTOP_WALLPAPER_WRITE_FILE__
    runcmd:
      - [ systemctl, enable, --now, beagle-ubuntu-firstboot.service ]
  error-commands:
    - |
      # Report a bounded diagnostic, never installer logs or the seed.
      url="__CALLBACK_URL__"
      url="${url%/complete}/failed"
      body='{"phase":"autoinstall","error":"ubuntu_autoinstall_failed","message":"Ubuntu-Installation fehlgeschlagen. Details stehen in der VM-Konsole und in /var/log/installer/curtin-install.log."}'
      if grep -qi 'Hash Sum mismatch' /var/log/installer/curtin-install.log 2>/dev/null; then
        body='{"phase":"autoinstall","error":"apt_checksum_mismatch","message":"Ubuntu hat ein Paket mit falscher Prüfsumme abgelehnt. Bitte Paketquelle und Netzwerk prüfen."}'
      fi
      for attempt in 1 2 3; do
        if command -v curl >/dev/null 2>&1; then
          curl -fsS __PREPARE_FIRSTBOOT_CURL_ARGS__ --connect-timeout 5 --max-time 15 -H 'Content-Type: application/json' --data "$body" "$url" >/dev/null 2>&1 && exit 0
        elif [ "__PREPARE_FIRSTBOOT_PINNED__" = 0 ]; then
          python3 -c 'import sys,urllib.request; req=urllib.request.Request(sys.argv[1],data=sys.argv[2].encode(),headers={"Content-Type":"application/json"}); urllib.request.urlopen(req,timeout=15).close()' "$url" "$body" >/dev/null 2>&1 && exit 0
        else
          exit 1
        fi
        sleep 2
      done
      exit 1
  late-commands:
    # Refuse existing system identities before cloud-init creates the customer.
    - [curtin, in-target, --target=/target, --, sh, -ec, "if getent passwd \"$1\" || getent group \"$1\"; then exit 1; fi", sh, "__GUEST_USER__"]
    - |
      set -eu
      cat > /run/beagle-firstboot-callback.sh <<'CALLBACK'
      if command -v curl >/dev/null 2>&1; then
        exec curl -fsS __PREPARE_FIRSTBOOT_CURL_ARGS__ --connect-timeout 5 --max-time 20 -X POST "__PREPARE_FIRSTBOOT_URL__"
      fi
      # An endpoint with a public-key pin requires a client that enforces it.
      if [ "__PREPARE_FIRSTBOOT_PINNED__" = 1 ]; then exit 1; fi
      if command -v wget >/dev/null 2>&1; then
        exec wget -qO- --no-check-certificate --timeout=20 --post-data="" "__PREPARE_FIRSTBOOT_URL__"
      fi
      exec python3 -c 'import ssl,urllib.request; req=urllib.request.Request("__PREPARE_FIRSTBOOT_URL__",data=b"",method="POST"); urllib.request.urlopen(req,timeout=20,context=ssl._create_unverified_context()).close()'
      CALLBACK
      for attempt in $(seq 1 20); do
        if sh /run/beagle-firstboot-callback.sh >/dev/null ||
           curtin in-target --target=/target -- sh -s </run/beagle-firstboot-callback.sh >/dev/null; then
          exit 0
        fi
        sleep 5
      done
      echo "Beagle host did not confirm the first boot. Check connectivity to the manager." >&2
      exit 1
