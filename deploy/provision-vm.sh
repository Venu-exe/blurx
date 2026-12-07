#!/usr/bin/env bash
# Turn a fresh Ubuntu VM into a 24/7 BlurX server at https://<name>.duckdns.org
#
# No domain is bought. DuckDNS supplies a free hostname, Caddy obtains a free
# Let's Encrypt certificate for it, and systemd keeps everything running.
#
# Usage (as root on the VM):
#
#   sudo ./deploy/provision-vm.sh
#
# It prompts for the DuckDNS name/token and your UPI details. Everything is
# idempotent: re-running it updates the code and restarts the service without
# overwriting an existing /etc/blurx/blurx.env.
#
# Tested paths: Ubuntu 22.04/24.04 (x86_64 and aarch64).

set -euo pipefail

APP_DIR="${BLURX_APP_DIR:-/opt/blurx}"
DATA_DIR="${BLURX_DATA_DIR:-/var/lib/blurx}"
ENV_DIR="/etc/blurx"
STATE_MARK="# installed by deploy/provision-vm.sh"

step() { printf '\n==> %s\n' "$*"; }
die()  { printf '\nerror: %s\n' "$*" >&2; exit 1; }

[[ ${EUID} -eq 0 ]] || die "run this with sudo (it installs packages and services)"
command -v systemctl >/dev/null || die "this needs a systemd host"

# ---------------------------------------------------------------- questions --
ask() {                       # ask <prompt> <default> [prefilled]
    local prompt="$1" default="${2:-}" prefilled="${3:-}" answer=""
    if [[ -n "$prefilled" ]]; then printf '%s' "$prefilled"; return; fi
    if [[ ! -t 0 ]]; then die "$prompt must be supplied through the environment"; fi
    read -r -p "$prompt${default:+ [$default]}: " answer
    printf '%s' "${answer:-$default}"
}

step "Configuration"
DUCKDNS_SUB="$(ask 'DuckDNS subdomain (blurx → blurx.duckdns.org)' 'blurx' "${DUCKDNS_SUB:-}")"
DUCKDNS_SUB="${DUCKDNS_SUB%.duckdns.org}"
DUCKDNS_TOKEN="$(ask 'DuckDNS token (from duckdns.org, hidden)' '' "${DUCKDNS_TOKEN:-}")"
[[ -n "$DUCKDNS_TOKEN" ]] || die "a DuckDNS token is required: sign in at https://www.duckdns.org"

UPI_ID="$(ask 'UPI ID to receive payments (blank to skip)' '' "${BLURX_BILLING_UPI_ID:-}")"
PAYEE_NAME="$(ask 'Payee name shown with the QR (blank to skip)' '' "${BLURX_BILLING_PAYEE_NAME:-}")"
CONTACT_EMAIL="$(ask 'Contact email for buyers (blank to skip)' '' "${BLURX_BILLING_CONTACT_EMAIL:-}")"
PRICE_INR="$(ask 'Pro price in rupees' '499' "${BLURX_BILLING_PRICE_INR:-}")"

DOMAIN="${DUCKDNS_SUB}.duckdns.org"
echo
echo "  URL:     https://${DOMAIN}"
echo "  app dir: ${APP_DIR}"
echo "  data:    ${DATA_DIR}"

# ----------------------------------------------------------------- packages --
step "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq \
    ca-certificates curl git python3 python3-venv python3-pip \
    tesseract-ocr tesseract-ocr-eng \
    debian-keyring debian-archive-keyring apt-transport-https ufw >/dev/null

if ! command -v caddy >/dev/null; then
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
        | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
        > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -qq
    apt-get install -y -qq caddy >/dev/null
fi

# ---------------------------------------------------------------------- user --
step "Creating the service account"
if ! id -u blurx >/dev/null 2>&1; then
    useradd --system --create-home --home-dir /var/lib/blurx \
        --shell /usr/sbin/nologin blurx
fi
install -d -o blurx -g blurx -m 0750 "$DATA_DIR" "$ENV_DIR"

# ---------------------------------------------------------------------- code --
step "Fetching the application"
REPO_URL="${BLURX_REPO_URL:-https://github.com/Venu-exe/blurx.git}"
if [[ -d "$APP_DIR/.git" ]]; then
    git -C "$APP_DIR" fetch --depth 1 origin main
    git -C "$APP_DIR" reset --hard FETCH_HEAD
else
    git clone --depth 1 "$REPO_URL" "$APP_DIR"
fi
chown -R blurx:blurx "$APP_DIR"

step "Creating the Python environment"
if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
    sudo -u blurx python3 -m venv "$APP_DIR/.venv"
fi
sudo -u blurx "$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
sudo -u blurx "$APP_DIR/.venv/bin/pip" install --quiet -e "$APP_DIR[serve]"

# --------------------------------------------------------------------- config --
step "Writing ${ENV_DIR}/blurx.env"
ENV_FILE="$ENV_DIR/blurx.env"
if [[ -f "$ENV_FILE" ]]; then
    echo "keeping the existing $ENV_FILE"
    ACCESS_KEY="$(sed -n 's/^BLURX_WEB_ACCESS_KEY=//p' "$ENV_FILE" | head -1)"
else
    ACCESS_KEY="${BLURX_WEB_ACCESS_KEY:-$(openssl rand -hex 24)}"
    {
        echo "$STATE_MARK"
        echo "BLURX_DATA_DIR=$DATA_DIR"
        echo "BLURX_LOG_LEVEL=INFO"
        echo "BLURX_WEB_HOST=127.0.0.1"
        echo "BLURX_WEB_PORT=8000"
        echo "BLURX_WEB_TRUST_PROXY=true"
        echo "BLURX_WEB_RATE_LIMIT_PER_MINUTE=20"
        echo "BLURX_WEB_JOB_TTL_HOURS=24"
        echo "BLURX_WEB_MAX_UPLOAD_MB=25"
        echo
        echo "# Shared secret for the workbench. Remove this line to make the"
        echo "# instance public (anyone may then burn CPU on the free tier)."
        echo "BLURX_WEB_ACCESS_KEY=$ACCESS_KEY"
        if [[ -n "$UPI_ID" ]]; then
            echo
            echo "# Payments shown on /pricing"
            echo "BLURX_BILLING_UPI_ID=$UPI_ID"
            [[ -n "$PAYEE_NAME" ]] && echo "BLURX_BILLING_PAYEE_NAME=$PAYEE_NAME"
            echo "BLURX_BILLING_PRICE_INR=$PRICE_INR"
            [[ -n "$CONTACT_EMAIL" ]] && echo "BLURX_BILLING_CONTACT_EMAIL=$CONTACT_EMAIL"
        fi
    } > "$ENV_FILE"
fi
chown root:blurx "$ENV_FILE"
chmod 0640 "$ENV_FILE"

# -------------------------------------------------------------------- systemd --
step "Installing the BlurX service"
sed -e "s|__APP_DIR__|$APP_DIR|g" \
    -e "s|__DATA_DIR__|$DATA_DIR|g" \
    -e "s|__SERVICE_USER__|blurx|g" \
    "$APP_DIR/deploy/blurx-system.service" > /etc/systemd/system/blurx.service
systemctl daemon-reload
systemctl enable --now blurx.service >/dev/null
for _ in $(seq 1 30); do
    curl -fsS --max-time 2 http://127.0.0.1:8000/healthz >/dev/null 2>&1 && break
    sleep 1
done
curl -fsS --max-time 5 http://127.0.0.1:8000/healthz >/dev/null \
    || die "the app did not start; check: journalctl -u blurx -n 60"

# ---------------------------------------------------------------- duckdns --
step "Wiring ${DOMAIN} to this machine"
{
    echo "$STATE_MARK"
    echo "DUCKDNS_DOMAIN=$DUCKDNS_SUB"
    echo "DUCKDNS_TOKEN=$DUCKDNS_TOKEN"
} > "$ENV_DIR/duckdns.env"
chown root:root "$ENV_DIR/duckdns.env"
chmod 0600 "$ENV_DIR/duckdns.env"

install -m 0755 "$APP_DIR/deploy/duckdns-update.sh" /usr/local/bin/blurx-duckdns

cat > /etc/systemd/system/blurx-duckdns.service <<'UNIT'
[Unit]
Description=Keep the DuckDNS name pointed at this server
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/blurx-duckdns
# The token lives in the environment file, never on the command line.
EnvironmentFile=/etc/blurx/duckdns.env
UNIT

cat > /etc/systemd/system/blurx-duckdns.timer <<'UNIT'
[Unit]
Description=Refresh the DuckDNS record periodically

[Timer]
OnBootSec=30s
OnUnitActiveSec=5min
AccuracySec=30s

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now blurx-duckdns.timer >/dev/null
systemctl start blurx-duckdns.service || \
    echo "warning: the first DuckDNS update failed; the timer will retry"

# --------------------------------------------------------------------- caddy --
step "Configuring HTTPS for ${DOMAIN}"
install -d -o caddy -g caddy -m 0750 /var/log/caddy
cat > /etc/caddy/Caddyfile <<CADDY
# Managed by deploy/provision-vm.sh
${DOMAIN} {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
	log {
		output file /var/log/caddy/blurx.log
		format json
	}
}
CADDY
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
systemctl enable --now caddy >/dev/null
systemctl reload caddy 2>/dev/null || systemctl restart caddy

# ------------------------------------------------------------------- firewall --
step "Opening 80/443"
ufw allow 22/tcp   >/dev/null 2>&1 || true
ufw allow 80/tcp   >/dev/null 2>&1 || true
ufw allow 443/tcp  >/dev/null 2>&1 || true
ufw --force enable >/dev/null 2>&1 || true

# Oracle's Ubuntu images ship a blanket REJECT that survives a Caddy install.
while iptables -C INPUT -j REJECT --reject-with icmp-host-prohibited 2>/dev/null; do
    iptables -D INPUT -j REJECT --reject-with icmp-host-prohibited
done
command -v netfilter-persistent >/dev/null && netfilter-persistent save >/dev/null 2>&1 || true

# ------------------------------------------------------------------- verify --
step "Checking https://${DOMAIN}"
ok=""
for _ in $(seq 1 20); do
    if curl -fsS --max-time 8 "https://${DOMAIN}/healthz" >/dev/null 2>&1; then
        ok="yes"; break
    fi
    sleep 5
done

echo
if [[ -n "$ok" ]]; then
    echo "BlurX is live:  https://${DOMAIN}"
    curl -fsS --max-time 8 "https://${DOMAIN}/healthz" | head -c 200; echo
else
    cat <<EOF
The app is running locally but https://${DOMAIN} did not answer yet.

Most likely cause: the cloud firewall. In the Oracle console open
  Networking → VCN → Security Lists → Default Security List
and add ingress rules for TCP 80 and TCP 443 from 0.0.0.0/0.
DNS can also take a minute. Re-check with:
  curl -I https://${DOMAIN}/healthz
  journalctl -u caddy -n 50
EOF
fi

echo
echo "  workbench:  https://${DOMAIN}/"
echo "  pricing:    https://${DOMAIN}/pricing"
echo "  access key: $(sed -n 's/^BLURX_WEB_ACCESS_KEY=//p' "$ENV_FILE" | head -1)"
echo
echo "  logs:       journalctl -u blurx -f"
echo "  restart:    systemctl restart blurx"
echo "  sell a key: ${APP_DIR}/.venv/bin/blurx license create --email buyer@example.com --days 365 --store"
