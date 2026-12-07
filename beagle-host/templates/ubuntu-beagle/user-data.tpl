#cloud-config
autoinstall:
  version: 1
  shutdown: poweroff
  # Skip downloading updates during autoinstall (handled in firstboot)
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
  late-commands:
    # Refuse existing system identities before cloud-init creates the customer.
    - [curtin, in-target, --target=/target, --, sh, -ec, "if getent passwd \"$1\" || getent group \"$1\"; then exit 1; fi", sh, "__GUEST_USER__"]
    - sh -c 'for attempt in $(seq 1 20); do if command -v curl >/dev/null 2>&1; then curl -fsS __PREPARE_FIRSTBOOT_CURL_ARGS__ --connect-timeout 5 --max-time 20 --retry 2 --retry-delay 2 -X POST "__PREPARE_FIRSTBOOT_URL__" >/dev/null && exit 0; elif command -v wget >/dev/null 2>&1; then wget -qO- --no-check-certificate --timeout=20 --post-data="" "__PREPARE_FIRSTBOOT_URL__" >/dev/null && exit 0; elif command -v python3 >/dev/null 2>&1; then python3 -c "import ssl,urllib.request; ctx=ssl._create_unverified_context(); req=urllib.request.Request(\"__PREPARE_FIRSTBOOT_URL__\", data=b\"\", method=\"POST\"); urllib.request.urlopen(req, timeout=20, context=ctx).read()" >/dev/null 2>&1 && exit 0; fi; sleep 5; done; exit 0'
    - curtin in-target --target=/target -- sh -c 'for attempt in $(seq 1 20); do if command -v curl >/dev/null 2>&1; then curl -fsS __PREPARE_FIRSTBOOT_CURL_ARGS__ --connect-timeout 5 --max-time 20 --retry 2 --retry-delay 2 -X POST "__PREPARE_FIRSTBOOT_URL__" >/dev/null && exit 0; elif command -v wget >/dev/null 2>&1; then wget -qO- --no-check-certificate --timeout=20 --post-data="" "__PREPARE_FIRSTBOOT_URL__" >/dev/null && exit 0; elif command -v python3 >/dev/null 2>&1; then python3 -c "import ssl,urllib.request; ctx=ssl._create_unverified_context(); req=urllib.request.Request(\"__PREPARE_FIRSTBOOT_URL__\", data=b\"\", method=\"POST\"); urllib.request.urlopen(req, timeout=20, context=ctx).read()" >/dev/null 2>&1 && exit 0; fi; sleep 5; done; exit 0'
