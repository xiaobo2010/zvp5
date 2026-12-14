#!/bin/bash
# 安装 zvp5 Nginx IP 封禁受限 root helper 与 systemd path 单元（幂等，需 root）。
#
# 用法：
#   sudo ./install.sh --role backend    # zvp-backend：启用 target=normal
#   sudo ./install.sh --role frontend   # zvp-frontend：启用 target=edge（本机受控运维，
#                                       # 前端 Agent 不提供生产者）
#
# 注意：
# - 已有 /etc/zvp5/nginx-ip-ban.toml 时不覆盖，避免冲掉线上 protected_ips；
#   但会在 enable 之前校验配置与实际 enabled target；不匹配直接失败并 disable
#   （不再用 || true 掩盖，也不会留下坏配置仍启用的 unit）。
# - 本脚本不自动修改 nginx 主配置或站点 vhost；必须由管理员人工添加 include
#   并验证 nginx -t。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_PATH="/etc/zvp5/nginx-ip-ban.toml"
HELPER_PATH="/usr/local/sbin/zvp5-nginx-ip-ban"
ROLE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --role)
      ROLE="${2:-}"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 --role backend|frontend"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "must run as root" >&2; exit 1; }
[[ "$ROLE" == "backend" || "$ROLE" == "frontend" ]] || {
  echo "must specify --role backend or --role frontend" >&2
  exit 1
}

if [[ "$ROLE" == "backend" ]]; then
  EXPECTED_TARGET="normal"
  OTHER_TARGET="edge"
else
  EXPECTED_TARGET="edge"
  OTHER_TARGET="normal"
fi

install -m 0755 -o root -g root "$HERE/zvp5-nginx-ip-ban" "$HELPER_PATH"
install -d -m 0755 -o root -g root /etc/zvp5

if [[ ! -f "$CONFIG_PATH" ]]; then
  tmp_cfg="$(mktemp)"
  cp "$HERE/nginx-ip-ban.toml.example" "$tmp_cfg"
  if [[ "$ROLE" == "frontend" ]]; then
    # 切换默认启用 target 为 edge，禁用 normal
    python3 - "$tmp_cfg" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
text = p.read_text(encoding="utf-8")
text = text.replace("[targets.normal]\nenabled = true", "[targets.normal]\nenabled = false", 1)
text = text.replace("[targets.edge]\nenabled = false", "[targets.edge]\nenabled = true", 1)
p.write_text(text, encoding="utf-8")
PY
  fi
  install -m 0640 -o root -g root "$tmp_cfg" "$CONFIG_PATH"
  rm -f "$tmp_cfg"
  echo "created $CONFIG_PATH (role=$ROLE)"
else
  echo "kept existing $CONFIG_PATH"
fi

if [[ "$ROLE" == "backend" ]]; then
  install -d -m 0755 -o root -g root /etc/nginx/snippets
  if [[ ! -f /etc/nginx/snippets/zvp5-ip-ban.conf ]]; then
    printf '# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: normal\n# Entries: 0\n' \
      > /etc/nginx/snippets/zvp5-ip-ban.conf
    chmod 0644 /etc/nginx/snippets/zvp5-ip-ban.conf
  fi
else
  install -d -m 0755 -o root -g root /etc/edge/snippets
  if [[ ! -f /etc/edge/snippets/zvp5-ip-ban.conf ]]; then
    printf '# Managed by zvp5-nginx-ip-ban. DO NOT EDIT MANUALLY.\n# Target: edge\n# Entries: 0\n' \
      > /etc/edge/snippets/zvp5-ip-ban.conf
    chmod 0644 /etc/edge/snippets/zvp5-ip-ban.conf
  fi
fi

install -m 0644 -o root -g root "$HERE/zvp5-nginx-ip-ban.tmpfiles.conf" /etc/tmpfiles.d/zvp5-nginx-ip-ban.conf
systemd-tmpfiles --create /etc/tmpfiles.d/zvp5-nginx-ip-ban.conf

install -m 0644 -o root -g root "$HERE/zvp5-nginx-ip-ban.service" /etc/systemd/system/zvp5-nginx-ip-ban.service
install -m 0644 -o root -g root "$HERE/zvp5-nginx-ip-ban.path" /etc/systemd/system/zvp5-nginx-ip-ban.path
systemctl daemon-reload

# 先校验配置与 role，全部通过后才 enable。失败时若该 unit 之前已被启用，主动
# disable --now，避免「坏配置/错 role 的 unit 仍在处理请求」，与文档一致。
fail_install() {
  echo "ERROR: $*" >&2
  if systemctl is-enabled --quiet zvp5-nginx-ip-ban.path 2>/dev/null \
    || systemctl is-active --quiet zvp5-nginx-ip-ban.path 2>/dev/null; then
    echo "disabling zvp5-nginx-ip-ban.path because validation failed" >&2
    systemctl disable --now zvp5-nginx-ip-ban.path >/dev/null 2>&1 \
      || echo "WARNING: failed to disable zvp5-nginx-ip-ban.path; run it manually" >&2
  fi
  exit 1
}

if ! CHECK_JSON="$("$HELPER_PATH" --config "$CONFIG_PATH" --check-config)"; then
  fail_install "helper config validation failed for $CONFIG_PATH; fix or remove it, then rerun: $0 --role $ROLE"
fi

if ! python3 - "$CHECK_JSON" "$EXPECTED_TARGET" "$OTHER_TARGET" <<'PY'
import json
import sys

payload = json.loads(sys.argv[1])
expected, other = sys.argv[2], sys.argv[3]
targets = payload.get("targets") or {}
if expected not in targets:
    print(f"ERROR: role target {expected!r} is not defined in config", file=sys.stderr)
    sys.exit(1)
if targets[expected].get("enabled") is not True:
    print(
        f"ERROR: role expects target {expected!r} enabled, but config has it disabled. "
        f"Edit the config, or remove it and rerun install.sh --role <role>.",
        file=sys.stderr,
    )
    sys.exit(1)
if other in targets and targets[other].get("enabled") is True:
    print(
        f"WARNING: target {other!r} is also enabled on this host; role {expected!r} only "
        "needs one. Disable it unless this is intentional local ops.",
        file=sys.stderr,
    )
if payload.get("protected_ips_ready") is not True:
    print(
        "WARNING: global.protected_ips has no public (is_global) address yet; "
        "ip bans stay fail-closed until you add the host public IP / upstream / admin egress.",
        file=sys.stderr,
    )
PY
then
  fail_install "installed unit does not match --role $ROLE; unit left disabled"
fi

systemctl enable --now zvp5-nginx-ip-ban.path

echo "installed zvp5-nginx-ip-ban (role=$ROLE, target=$EXPECTED_TARGET)"
echo "config check: $CHECK_JSON"
echo "next:"
echo "  1. Edit $CONFIG_PATH to add protected_ips (machine IPs, upstream, admin egress)"
if [[ "$ROLE" == "backend" ]]; then
  echo "  2. Manually add 'include /etc/nginx/snippets/zvp5-ip-ban.conf;' to /etc/nginx/nginx.conf or sites-enabled/zvp & zvpapi"
  echo "  3. Verify with: /usr/sbin/nginx -t"
else
  echo "  2. Manually add 'include /etc/edge/snippets/zvp5-ip-ban.conf;' to /etc/edge/nginx.conf or /etc/edge/sites/zvp.conf"
  echo "  3. Verify with: /usr/sbin/nginx -t -c /etc/edge/nginx.conf"
fi
