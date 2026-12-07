#!/usr/bin/env bash
# Move BlurX from the tunnel on this machine to the free VM at
# https://<name>.duckdns.org — one command, after you have the VM's IP.
#
#   ./deploy/cutover-to-vm.sh ubuntu@140.238.1.2 --dry-run   # show the plan
#   ./deploy/cutover-to-vm.sh ubuntu@140.238.1.2             # do it
#
# It reads the DuckDNS token and payment settings from ~/.config/blurx/, so
# no secrets are typed or stored in this repository. Add --stop-local at the
# end to shut the local Cloudflare tunnel down once the VM answers.

set -euo pipefail

step() { printf '\n==> %s\n' "$*"; }
die()  { printf '\nerror: %s\n' "$*" >&2; exit 1; }

TARGET="${1:-}"
[[ -n "$TARGET" && "$TARGET" == *@* ]] || \
    die "usage: $0 <user@host> [--dry-run] [--stop-local]"
shift

DRY_RUN=""
STOP_LOCAL=""
for arg in "$@"; do
    case "$arg" in
        --dry-run)    DRY_RUN=1 ;;
        --stop-local) STOP_LOCAL=1 ;;
        *) die "unknown option: $arg" ;;
    esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_ENV="$HOME/.config/blurx/blurx.env"
DUCK_ENV="$HOME/.config/blurx/duckdns.env"
SECRET="$HOME/.local/share/blurx/license.secret"
SSH_KEY="$HOME/.ssh/blurx_vm"
REPO_URL="https://github.com/Venu-exe/blurx.git"
REMOTE_CHECKOUT="/tmp/blurx-setup"

# Read one KEY=value without executing the file.
get() {
    local key="$1" file="$2"
    [[ -f "$file" ]] || { printf ''; return; }
    sed -n "s/^${key}=//p" "$file" | head -1 | sed -e 's/^"//' -e 's/"$//'
}

DUCKDNS_SUB="$(get DUCKDNS_DOMAIN "$DUCK_ENV")"
DUCKDNS_TOKEN="$(get DUCKDNS_TOKEN "$DUCK_ENV")"
UPI_ID="$(get BLURX_BILLING_UPI_ID "$LOCAL_ENV")"
PAYEE="$(get BLURX_BILLING_PAYEE_NAME "$LOCAL_ENV")"
PRICE="$(get BLURX_BILLING_PRICE_INR "$LOCAL_ENV")"
CONTACT="$(get BLURX_BILLING_CONTACT_EMAIL "$LOCAL_ENV")"

[[ -n "$DUCKDNS_SUB" && -n "$DUCKDNS_TOKEN" ]] || \
    die "missing the DuckDNS name/token in $DUCK_ENV"
DOMAIN="${DUCKDNS_SUB}.duckdns.org"

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new)
[[ -f "$SSH_KEY" ]] && SSH_OPTS+=(-i "$SSH_KEY" -o IdentitiesOnly=yes)

# The installer prefers these over prompting, so this runs unattended.
REMOTE_ENV=(
    "DUCKDNS_SUB=$DUCKDNS_SUB"
    "DUCKDNS_TOKEN=$DUCKDNS_TOKEN"
    "BLURX_BILLING_PRICE_INR=${PRICE:-499}"
)
[[ -n "$UPI_ID"  ]] && REMOTE_ENV+=("BLURX_BILLING_UPI_ID=$UPI_ID")
[[ -n "$PAYEE"   ]] && REMOTE_ENV+=("BLURX_BILLING_PAYEE_NAME=$PAYEE")
[[ -n "$CONTACT" ]] && REMOTE_ENV+=("BLURX_BILLING_CONTACT_EMAIL=$CONTACT")

redact() {
    local text="$1"
    [[ -n "$DUCKDNS_TOKEN" ]] && text="${text//$DUCKDNS_TOKEN/***redacted***}"
    printf '%s' "$text"
}

run_remote() {                       # run_remote <description> <command>
    local description="$1" command="$2"
    if [[ -n "$DRY_RUN" ]]; then
        printf '\n[dry run] %s\n  ssh %s\n  %s\n' \
            "$description" "${TARGET}" "$(redact "$command")"
        return 0
    fi
    step "$description"
    ssh "${SSH_OPTS[@]}" "$TARGET" "$command"
}

step "Target: ${TARGET} → https://${DOMAIN}"
[[ -n "$DRY_RUN" ]] && echo "(dry run: nothing is executed, nothing is changed)"

run_remote "Checking SSH access" "true"

run_remote "Fetching the repository on the VM" \
    "rm -rf $REMOTE_CHECKOUT && git clone --depth 1 $REPO_URL $REMOTE_CHECKOUT"

run_remote "Provisioning (packages, service, HTTPS, DNS)" \
    "sudo env $(printf '%q ' "${REMOTE_ENV[@]}")bash $REMOTE_CHECKOUT/deploy/provision-vm.sh"

if [[ -f "$SECRET" ]]; then
    # Copied over stdin so the secret never appears in a process list.
    SECRET_CMD="sudo install -d -o blurx -g blurx -m 0750 /var/lib/blurx && \
sudo tee /var/lib/blurx/license.secret >/dev/null && \
sudo chown blurx:blurx /var/lib/blurx/license.secret && \
sudo chmod 0600 /var/lib/blurx/license.secret && \
sudo systemctl restart blurx"
    if [[ -n "$DRY_RUN" ]]; then
        printf '\n[dry run] Copying the license signing secret\n  ssh %s < %s\n' \
            "$TARGET" "$SECRET"
    else
        step "Copying the existing license signing secret"
        if ssh "${SSH_OPTS[@]}" "$TARGET" "$SECRET_CMD" < "$SECRET"; then
            echo "keys minted on this laptop will keep working"
        else
            echo "warning: could not copy the license secret; keys minted on" \
                 "this laptop will not verify on the VM" >&2
        fi
    fi
else
    echo "(no local license secret yet — the VM will create its own)"
fi

step "Verifying https://${DOMAIN}"
if [[ -n "$DRY_RUN" ]]; then
    echo "[dry run] curl -fsS https://${DOMAIN}/healthz"
else
    ok=""
    for _ in $(seq 1 24); do
        if curl -fsS --max-time 8 "https://${DOMAIN}/healthz" >/dev/null 2>&1; then
            ok=1; break
        fi
        sleep 5
    done
    if [[ -n "$ok" ]]; then
        echo "live: https://${DOMAIN}"
    else
        echo "not answering yet. Check, in order:" >&2
        echo "  1. Oracle security list has ingress TCP 80 and 443 from 0.0.0.0/0" >&2
        echo "  2. ssh $TARGET 'journalctl -u caddy -n 50'" >&2
        echo "  3. ssh $TARGET 'curl -s http://127.0.0.1:8000/healthz'" >&2
        exit 1
    fi
fi

if [[ -n "$STOP_LOCAL" ]]; then
    if [[ -n "$DRY_RUN" ]]; then
        echo "[dry run] systemctl --user disable --now blurx blurx-tunnel"
    else
        step "Stopping the local tunnel"
        systemctl --user disable --now blurx.service blurx-tunnel.service || true
        echo "the laptop is no longer serving BlurX"
    fi
fi

echo
echo "  workbench: https://${DOMAIN}/"
echo "  pricing:   https://${DOMAIN}/pricing"
echo "  access key: ssh ${TARGET} 'sudo sed -n s/^BLURX_WEB_ACCESS_KEY=//p /etc/blurx/blurx.env'"
