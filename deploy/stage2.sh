#!/usr/bin/env bash
# Temporary, loopback-only systemd service for server acceptance tests.
set -euo pipefail
umask 077
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
stage="${STAGE:-$HOME/.local/share/apirouter-stage2}"
if [[ -n "${2:-}" ]]; then
    # CLI calls always target the same configuration as apirouter status.
    stage="$HOME/.local/share/apirouter-stage2"
fi
export APIROUTER_CONFIG_DIR="$stage/config"
runtime="${2:-${CONDA_PREFIX:-$stage/venv}}"
cli="$runtime/bin/apirouter"
unit=apirouter-stage2.service

case "${1:-}" in
  start|restart)
    cd "$repo"
    test -x "$cli" && test -f "$APIROUTER_CONFIG_DIR/config.yaml" || {
      echo 'Missing test environment or config.yaml' >&2
      exit 1
    }
    # Refuse direct egress, production paths and non-loopback proxies even on config errors.
    base="$("$runtime/bin/python" - "$stage" <<'PY'
import sys
from pathlib import Path

import httpx
from apirouter.core.config import config_at

root = Path(sys.argv[1]).resolve()
cfg = config_at(root / "config")
if not cfg.proxy.enabled or httpx.URL(cfg.proxy.url).host not in ("127.0.0.1", "::1"):
    raise SystemExit("Expected a loopback proxy")
if cfg.server.host != "127.0.0.1" or cfg.server.port != 18000:
    raise SystemExit("Expected stage2 listener 127.0.0.1:18000")
if cfg.sync.enabled or cfg.backup.enabled:
    raise SystemExit("Disable reporting and backups for the isolated stage2 service")
if not cfg.database.path.is_relative_to(root / "data") or not cfg.security.master_key_file.is_relative_to(root / "secrets"):
    raise SystemExit("Expected isolated database and key under the stage2 directory")
print(sys.base_prefix)
PY
)"
    "$cli" status --json >/dev/null
    if systemctl is-active --quiet "$unit"; then
      if [[ "$1" == start ]]; then
        echo "Stage2 already running"
        curl -fsS --noproxy '*' --max-time 3 http://127.0.0.1:18000/health/ready
        echo
        exit 0
      fi
      systemctl stop "$unit"
    fi
    readonly_paths="$repo $base $stage/secrets"
    if [[ "$runtime" != "$base" ]]; then
      readonly_paths+=" $runtime"
    fi
    systemd-run --unit="$unit" --collect --working-directory="$repo" \
      --setenv="APIROUTER_CONFIG_DIR=$APIROUTER_CONFIG_DIR" --setenv=PYTHONDONTWRITEBYTECODE=1 \
      -p UMask=0077 -p NoNewPrivileges=yes -p PrivateTmp=yes -p ProtectSystem=strict \
      -p ProtectHome=tmpfs -p "BindReadOnlyPaths=$readonly_paths" \
      -p "BindPaths=$stage/config $stage/data" -p "ReadWritePaths=$stage/config $stage/data" \
      -p CapabilityBoundingSet= -p MemoryHigh=180M -p MemoryMax=256M -p MemorySwapMax=64M \
      -p LimitCORE=0 -p IPAddressDeny=any -p IPAddressAllow=localhost \
      "$cli" serve
    for _ in {1..20}; do
      if systemctl is-active --quiet "$unit" && curl -fs --noproxy '*' --max-time 2 http://127.0.0.1:18000/health/ready; then
        echo
        exit 0
      fi
      sleep 0.5
    done
    echo 'Stage2 failed to become ready. Inspect journalctl -u apirouter-stage2.' >&2
    exit 1
    ;;
  status)
    "$cli" status --json
    systemctl is-active "$unit"
    curl -fsS --noproxy '*' --max-time 3 http://127.0.0.1:18000/health/ready
    echo
    ;;
  stop)
    systemctl stop "$unit"
    echo "Stage2 stopped"
    ;;
  *) echo 'Usage: bash deploy/stage2.sh {start|restart|status|stop}' >&2; exit 2 ;;
esac
