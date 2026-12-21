#!/usr/bin/env bash
# NFR-ISO-6 容器内断言：解析器以非特权用户运行，无多余能力。
#
# 在镜像里跑（CI 容器 job 或本地验收）：
#   docker run --rm --entrypoint /bin/sh pumice:local -c 'sh scripts/assert-nonprivileged.sh'
#
# 断言三件事：
#   1. 进程不是 root（uid != 0）
#   2. 没有 CAP_SYS_ADMIN 等提权能力
#   3. 不能写系统目录（/etc、/usr）
set -eu

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# --- 1. 非 root ---
uid="$(id -u)"
if [ "${uid}" = "0" ]; then
  fail "容器以 root 运行（uid=0），违反 NFR-ISO-6"
fi
echo "OK: uid=${uid} user=$(id -un)"

# --- 2. 能力集不含提权能力 ---
if [ -r /proc/self/status ]; then
  caps="$(awk '/^CapEff:/ {print $2}' /proc/self/status)"
  # CapEff 的位 21 = CAP_SYS_ADMIN。0x200000 是 CAP_SYS_ADMIN 单独置位。
  if [ -n "${caps}" ]; then
    python3 - "${caps}" <<'PY' || fail "能力集含 CAP_SYS_ADMIN：${caps}"
import sys
caps = int(sys.argv[1], 16)
sys.exit(1 if caps & (1 << 21) else 0)
PY
    echo "OK: CapEff=${caps} 不含 CAP_SYS_ADMIN"
  fi
fi

# --- 3. 不能写系统目录 ---
for dir in /etc /usr /opt/pumice/config; do
  if [ -d "${dir}" ] && touch "${dir}/.pumice-write-probe" 2>/dev/null; then
    rm -f "${dir}/.pumice-write-probe"
    fail "可写系统目录 ${dir}，违反 NFR-ISO-6"
  fi
  echo "OK: ${dir} 不可写"
done

# --- 4. 数据目录可写（否则服务起不来）---
data_dir="${PUMICE_DATA_DIR:-/var/lib/pumice}"
if [ -d "${data_dir}" ] && ! touch "${data_dir}/.pumice-write-probe" 2>/dev/null; then
  fail "数据目录 ${data_dir} 不可写，服务无法启动"
fi
rm -f "${data_dir}/.pumice-write-probe" 2>/dev/null || true
echo "OK: 数据目录 ${data_dir} 可写"

echo "PASS: NFR-ISO-6 非特权断言全部通过"
