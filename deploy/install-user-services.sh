#!/usr/bin/env bash
# Install BlurX as a user service that starts at boot and survives logouts.
#
#   ./deploy/install-user-services.sh
#
# No root, no domain, no hosting account. It:
#   * writes ~/.config/blurx/blurx.env (random access key on first run)
#   * installs blurx.service + blurx-tunnel.service for the current user
#   * enables lingering so the services start without you logging in
#   * downloads cloudflared into ~/.local/bin if it is missing
#
# The public URL is a free *.trycloudflare.com name. It changes whenever the
# tunnel restarts; run deploy/show-url.sh to print the current one. For a
# stable URL see docs/FREE-HOSTING.md (ngrok static domain or a free VM).

set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
ENV_DIR="$HOME/.config/blurx"
ENV_FILE="$ENV_DIR/blurx.env"
STATE_DIR="$HOME/.local/state/blurx"
BIN_DIR="$HOME/.local/bin"

mkdir -p "$UNIT_DIR" "$ENV_DIR" "$STATE_DIR" "$BIN_DIR"

if [[ ! -x "$PROJECT/.venv/bin/gunicorn" ]]; then
  echo "error: $PROJECT/.venv/bin/gunicorn is missing." >&2
  echo "Install first:  $PROJECT/.venv/bin/pip install -e '$PROJECT[serve]'" >&2
  exit 1
fi

# A random access key keeps a public tunnel private. Change it if you want
# customers to reach the workbench: remove BLURX_WEB_ACCESS_KEY from the file.
if [[ ! -f "$ENV_FILE" ]]; then
  KEY="$("$PROJECT/.venv/bin/python" -c 'import secrets; print(secrets.token_hex(24))')"
  cat > "$ENV_FILE" <<EOF
# BlurX runtime configuration (chmod 600). Edit and restart the service after changes.
BLURX_DATA_DIR=$HOME/.local/share/blurx
BLURX_LOG_LEVEL=INFO
BLURX_WEB_HOST=127.0.0.1
BLURX_WEB_PORT=8000
BLURX_WEB_TRUST_PROXY=true
BLURX_WEB_RATE_LIMIT_PER_MINUTE=20
BLURX_WEB_JOB_TTL_HOURS=24

# Generated on first install. Delete this line to make the workbench public.
BLURX_WEB_ACCESS_KEY=$KEY

# Sell Pro licenses without Stripe or a company (see docs/MONEY.md):
#BLURX_BILLING_UPI_ID=yourname@okhdfcbank
#BLURX_BILLING_PAYEE_NAME=Your Name
#BLURX_BILLING_PRICE_INR=499
#BLURX_BILLING_CONTACT_EMAIL=you@example.com
#BLURX_BILLING_PAYMENT_LINK=https://your-payment-link.example
#BLURX_BILLING_SUPPORT_URL=https://github.com/sponsors/Venu-exe
EOF
  chmod 600 "$ENV_FILE"
  echo "wrote $ENV_FILE (access key included)"
else
  echo "keeping existing $ENV_FILE"
fi

# cloudflared is a single static binary; download it without root if missing.
if [[ ! -x "$BIN_DIR/cloudflared" ]]; then
  echo "downloading cloudflared…"
  ARCH="amd64"
  case "$(uname -m)" in
    aarch64|arm64) ARCH="arm64" ;;
    armv7l|armv7) ARCH="arm" ;;
  esac
  curl -fL --retry 3 -o "$BIN_DIR/cloudflared" \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$ARCH"
  chmod +x "$BIN_DIR/cloudflared"
fi

for unit in blurx.service blurx-tunnel.service; do
  sed "s|__PROJECT__|$PROJECT|g" "$PROJECT/deploy/$unit" > "$UNIT_DIR/$unit"
done

systemctl --user daemon-reload
systemctl --user enable --now blurx.service
systemctl --user enable --now blurx-tunnel.service || {
  echo "warning: the tunnel unit failed to start; check: journalctl --user -u blurx-tunnel -n 50" >&2
}

# Start the services at boot even when the user is not logged in.
loginctl enable-linger "$USER" >/dev/null 2>&1 || \
  echo "warning: could not enable lingering; the service will stop when you log out." >&2

# Best-effort: stop GNOME from suspending an idle machine. Closing the lid can
# still suspend a laptop; see docs/FREE-HOSTING.md.
if command -v gsettings >/dev/null 2>&1; then
  gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing' 2>/dev/null || true
  gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing' 2>/dev/null || true
fi

echo
echo "BlurX is running:"
echo "  local:   http://127.0.0.1:8000"
sleep 1
"$PROJECT/deploy/show-url.sh" || true
echo
echo "Access key: $(grep -E '^BLURX_WEB_ACCESS_KEY=' "$ENV_FILE" | cut -d= -f2-)"
echo "Logs:       journalctl --user -u blurx -f"
echo "Stop:       systemctl --user disable --now blurx blurx-tunnel"
