#!/usr/bin/env bash
# Read-only Linux L1/L2/L4 pre-flight collector
set -u

echo "=== OS ==="
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release 2>/dev/null || uname -a
uname -r

echo "=== VIRT / DMI ==="
systemd-detect-virt 2>/dev/null || echo "virt=unknown"
for f in sys_vendor product_name bios_vendor bios_version; do
  [ -r "/sys/class/dmi/id/$f" ] && printf "%s=%s\n" "$f" "$(cat "/sys/class/dmi/id/$f")"
done

echo "=== CPU ==="
lscpu 2>/dev/null | grep -E 'Architecture|Model name|CPU\(s\)|Thread|Core|Socket|Hypervisor|Virtualization|NUMA' || true
echo "Key ISA flags:"
grep -m1 '^flags' /proc/cpuinfo 2>/dev/null | tr ' ' '\n' | grep -E '^(ssse3|sse4_1|sse4_2|avx|avx2|fma|f16c|bmi1|bmi2|avx512f|avx512dq|avx512bw|avx512vl|avx512vbmi|sha_ni)$' | sort -u | tr '\n' ' '; echo

echo "=== MEMORY / DISK ==="
free -h 2>/dev/null | head -n 2 || true
df -h / /data 2>/dev/null || df -h /

echo "=== GPU / DRI ==="
lspci 2>/dev/null | grep -iE 'vga|3d|display|video' || echo "no lspci gpu"
ls -la /dev/dri 2>/dev/null || echo "no /dev/dri"
