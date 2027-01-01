#!/usr/bin/env bash
# Přihlásí Docker do DigitalOcean registry jen pro čtení a na hodinu.
# Bez doctl: ten by hlavní token, který umí z registry i mazat, nechal uložený
# na runneru, kde potom běží kód projektu.
set -euo pipefail

fail() {
  echo "::error title=Registry::$1"
  exit 1
}

[ -n "${DO_TOKEN:-}" ] || fail "Chybí DigitalOcean token (vstup token). Má repo přístup k secretu DIGITAL_OCEAN_TOKEN?"

api="${DO_API_URL:-https://api.digitalocean.com}"
directory="${DOCKER_CONFIG:-$HOME/.docker}"
config="$directory/config.json"
umask 077
answer="$(mktemp)"
merged="$(mktemp)"
trap 'rm -f "$answer" "$merged"' EXIT

# Token jde přes standardní vstup, aby nebyl vidět mezi procesy.
status="$(curl --silent --show-error --max-time 20 --retry 3 --output "$answer" --write-out '%{http_code}' --config - \
  "$api/v2/registry/docker-credentials?expiry_seconds=3600&read_write=false" \
  <<< "header = \"Authorization: Bearer $DO_TOKEN\"")" || fail "DigitalOcean API neodpovídá."
case "$status" in
  200) ;;
  401 | 403) fail "DigitalOcean token neplatí nebo nemá přístup k registry (HTTP $status)." ;;
  *) fail "DigitalOcean API vrátilo HTTP $status." ;;
esac

auth="$(jq -r '.auths["registry.digitalocean.com"].auth // empty' "$answer" 2> /dev/null || true)"
[ -n "$auth" ] || fail "V odpovědi DigitalOcean API chybí přihlášení do registry."
echo "::add-mask::$auth"

mkdir -p "$directory"
[ -s "$config" ] || echo '{}' > "$config"
jq -s '.[0] as $config | .[1] as $new | $config | .auths = (($config.auths // {}) + $new.auths)' "$config" "$answer" > "$merged" \
  || fail "Nastavení Dockeru ($config) není platný JSON."
cat "$merged" > "$config"
chmod 600 "$config"
echo "Docker je přihlášený do registry.digitalocean.com (jen čtení, 1 hodina)."
