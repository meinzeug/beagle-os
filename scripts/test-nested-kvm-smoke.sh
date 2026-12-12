#!/usr/bin/env bash
# Run as root on a Debian x86-64 KVM host. Requires the running kernel and
# modules, qemu-system-x86, seabios, busybox, cpio, and the module decompressor.
# Both guests boot from temporary initramfs images with networking disabled.
set -euo pipefail

kernel="/boot/vmlinuz-$(uname -r)"
[[ $EUID -eq 0 ]] || { echo "Run as root to create the guest console device." >&2; exit 1; }
[[ -c /dev/kvm && -r "$kernel" ]] || { echo "A KVM host and its readable boot kernel are required." >&2; exit 1; }
if grep -qw svm /proc/cpuinfo; then driver=kvm_amd
elif grep -qw vmx /proc/cpuinfo; then driver=kvm_intel
else echo "No x86 virtualization extension available." >&2; exit 1
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
base="$work/root"
mkdir -p "$base"/{bin,dev,sys,proc}
binary() {
  local executable="$1" lib
  cp -L --parents "$executable" "$base"
  while read -r lib; do
    cp -L --parents "$lib" "$base"
  done < <(ldd "$executable" | awk '/=> \// {print $3} /^[[:space:]]*\// {print $1}')
}
pack() {
  (cd "$base" && find . -print0 | cpio --quiet --null -o -H newc | gzip -1) >"$1"
}
bb=$(command -v busybox)
binary "$bb"
for app in sh mount insmod poweroff; do ln -s "$bb" "$base/bin/$app"; done
mknod "$base/dev/console" c 5 1
cat > "$base/init" <<'INNER'
#!/bin/sh
echo BEAGLE_NESTED_L2_BOOT_OK
poweroff -f
INNER
chmod +x "$base/init"
pack "$work/l2.cpio.gz"
cp "$work/l2.cpio.gz" "$base/l2.cpio.gz"
cp "$kernel" "$base/kernel"
qemu=$(command -v qemu-system-x86_64)
binary "$qemu"
mkdir -p "$base/firmware"
cp /usr/share/seabios/bios-256k.bin /usr/share/qemu/{linuxboot_dma,kvmvapic}.bin "$base/firmware/"
cat > "$base/init" <<'OUTER'
#!/bin/sh
export PATH=/bin:/usr/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
OUTER
while read -r op module _; do
  [[ "$op" == insmod ]] || continue
  name=$(basename "$module"); name=${name%%.ko*}.ko
  case "$module" in
    *.xz) xz -dc "$module" > "$base/$name";;
    *.zst) zstd -qdco "$base/$name" "$module";;
    *.gz) gzip -dc "$module" > "$base/$name";;
    *.ko) cp "$module" "$base/$name";;
    *) echo "Unsupported module $module" >&2; exit 1;;
  esac
  printf 'insmod /%s || poweroff -f\n' "$name" >> "$base/init"
done < <(modprobe --show-depends "$driver")
cat >> "$base/init" <<'OUTER'
test -c /dev/kvm || poweroff -f
echo BEAGLE_NESTED_L1_KVM_READY
qemu-system-x86_64 -accel kvm -cpu host -smp 1 -m 256 -no-reboot \
  -nodefaults -display none -serial stdio -monitor none -nic none \
  -L /firmware -bios /firmware/bios-256k.bin -kernel /kernel -initrd /l2.cpio.gz \
  -append 'console=ttyS0 quiet panic=-1 rdinit=/init'
poweroff -f
OUTER
pack "$work/l1.cpio.gz"
timeout 120 "$qemu" -accel kvm -cpu host -smp 1 -m 768 -no-reboot \
  -nodefaults -display none -serial stdio -monitor none -nic none \
  -kernel "$kernel" -initrd "$work/l1.cpio.gz" \
  -append 'console=ttyS0 quiet panic=-1 rdinit=/init' </dev/null 2>&1 | tee "$work/serial.log"
grep -q '^BEAGLE_NESTED_L1_KVM_READY' "$work/serial.log"
grep -q '^BEAGLE_NESTED_L2_BOOT_OK' "$work/serial.log"
echo "NESTED_KVM_SMOKE=PASS driver=$driver kernel=$(uname -r)"
