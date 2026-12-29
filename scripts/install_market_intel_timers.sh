#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ "$ROOT_DIR" != "/opt/aat" ]]; then
  echo "This installer expects the repository checkout at /opt/aat (found: $ROOT_DIR)." >&2
  exit 1
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run this installer as root (for example: sudo bash scripts/install_market_intel_timers.sh)." >&2
  exit 1
fi
if [[ ! -f /opt/aat/.env ]]; then
  echo "Expected /opt/aat/.env with DATABASE_URL; refusing to install inactive timers." >&2
  exit 1
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "uv is not on the systemd service PATH; install uv or configure its absolute path first." >&2
  exit 1
fi

install -m 0644 infra/cron/aat-market-news-sync.service /etc/systemd/system/
install -m 0644 infra/cron/aat-market-news-sync.timer /etc/systemd/system/
install -m 0644 infra/cron/aat-market-macro-sync.service /etc/systemd/system/
install -m 0644 infra/cron/aat-market-macro-sync.timer /etc/systemd/system/

systemctl daemon-reload
systemctl enable --now aat-market-news-sync.timer aat-market-macro-sync.timer
systemctl start aat-market-news-sync.service aat-market-macro-sync.service
systemctl --no-pager --full status aat-market-news-sync.service aat-market-macro-sync.service
