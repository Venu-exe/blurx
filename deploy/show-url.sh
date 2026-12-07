#!/usr/bin/env bash
# Print the current public URL of the Cloudflare quick tunnel.
set -euo pipefail

LOG="$HOME/.local/state/blurx/tunnel.log"
UNIT_LOG=""

url=""
if [[ -f "$LOG" ]]; then
  url="$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG" | tail -1 || true)"
fi
if [[ -z "$url" ]] && command -v journalctl >/dev/null 2>&1; then
  url="$(journalctl --user -u blurx-tunnel -n 400 --no-pager 2>/dev/null \
    | grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1 || true)"
fi

if [[ -z "$url" ]]; then
  echo "No public URL yet. Check: journalctl --user -u blurx-tunnel -n 50" >&2
  exit 1
fi

echo "public:  $url"
echo "health:  $url/healthz"
echo "pricing: $url/pricing"
