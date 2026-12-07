#!/usr/bin/env bash
# Point a DuckDNS name at this machine's current public IP.
#
# DuckDNS names are free and need no domain purchase: https://www.duckdns.org
# The token is read from /etc/blurx/duckdns.env (mode 0600) and is never
# printed, so it cannot leak into the journal.
#
#   DUCKDNS_URL  override the endpoint (used by the tests)

set -euo pipefail

ENV_FILE="${DUCKDNS_ENV_FILE:-/etc/blurx/duckdns.env}"
if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  source "$ENV_FILE"
fi

DOMAIN="${DUCKDNS_DOMAIN:-}"
TOKEN="${DUCKDNS_TOKEN:-}"

if [[ -z "$DOMAIN" || -z "$TOKEN" ]]; then
  echo "duckdns: DUCKDNS_DOMAIN/DUCKDNS_TOKEN missing in $ENV_FILE" >&2
  exit 1
fi

ENDPOINT="${DUCKDNS_URL:-https://www.duckdns.org/update}"
OUT="$(curl -fsS --max-time 25 \
  "$ENDPOINT?domains=${DOMAIN}&token=${TOKEN}&ip=" 2>&1)" || {
  echo "duckdns: request failed: $OUT" >&2
  exit 1
}

if [[ "$OUT" == "OK" ]]; then
  echo "duckdns: ${DOMAIN}.duckdns.org points at this machine"
else
  echo "duckdns: update rejected (${OUT%%$'\n'*})" >&2
  exit 1
fi
