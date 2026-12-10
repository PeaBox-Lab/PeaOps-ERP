#!/usr/bin/env sh
# PeaOps VM installer (Ubuntu). Production-ready defaults.
# Usage (from any directory):
#   sudo SITE_DOMAIN=erp.clientcorp.com /path/to/repo/deployment/server/install.sh
#   sudo SEED_DEMO=true SITE_DOMAIN=erp.clientcorp.com ./install.sh
# All generated secrets live in .env.production (the file used by Compose and the Makefile).

set -eu
umask 077

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SERVER_DIR="$SCRIPT_DIR"
ENV_FILE="$SERVER_DIR/.env.production"
cd "$SERVER_DIR"

SITE_DOMAIN="${SITE_DOMAIN:-localhost}"
SEED_DEMO="${SEED_DEMO:-false}"
CDN_ORIGIN="${PEAOPS_ALLOWED_ORIGINS:-https://$SITE_DOMAIN}"
SUPERADMIN_USERNAME="${PEAOPS_SUPERADMIN_USERNAME:-superadmin}"
GENERATED_SUPERADMIN_PASSWORD=""
if [ -z "${PEAOPS_SUPERADMIN_PASSWORD:-}" ]; then
  GENERATED_SUPERADMIN_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=')aA9!"
  PEAOPS_SUPERADMIN_PASSWORD="$GENERATED_SUPERADMIN_PASSWORD"
fi

compose() { docker compose --env-file "$ENV_FILE" -f "$SERVER_DIR/docker-compose.production.yml" "$@"; }

echo "==> [1/8] Docker"
if ! command -v docker >/dev/null 2>&1; then
  apt-get update
  apt-get install -y docker.io docker-compose-v2 curl openssl certbot
fi
systemctl enable --now docker || true

echo "==> [2/8] $ENV_FILE"
if [ ! -f "$ENV_FILE" ] && [ -f "$SERVER_DIR/.env" ]; then
  # Migrate installs created before .env.production became the canonical file.
  cp "$SERVER_DIR/.env" "$ENV_FILE"
  echo "Migrated legacy .env to .env.production."
fi
if [ ! -f "$ENV_FILE" ]; then
  # Hex strings contain no '=' padding, shell metacharacters or quotes.
  POSTGRES_PASSWORD=$(openssl rand -hex 32)
  PEAOPS_SECRET_KEY=$(openssl rand -hex 48)
  cat > "$ENV_FILE" <<EOF
POSTGRES_DB=peaops
POSTGRES_USER=peaops
POSTGRES_PASSWORD=$POSTGRES_PASSWORD
PEAOPS_SECRET_KEY=$PEAOPS_SECRET_KEY
PEAOPS_ALLOWED_ORIGINS=$CDN_ORIGIN
PEAOPS_ACCESS_TOKEN_MINUTES=15
PEAOPS_SUPERADMIN_USERNAME=$SUPERADMIN_USERNAME
PEAOPS_SUPERADMIN_PASSWORD=$PEAOPS_SUPERADMIN_PASSWORD
HTTP_PORT=80
HTTPS_PORT=443
EOF
  echo "Written $ENV_FILE (secrets are git-ignored)."
  if [ -n "$GENERATED_SUPERADMIN_PASSWORD" ]; then
    echo "Generated SUPERADMIN credentials (shown once): $SUPERADMIN_USERNAME / $GENERATED_SUPERADMIN_PASSWORD"
  fi
else
  if ! grep -q '^PEAOPS_SUPERADMIN_USERNAME=' "$ENV_FILE"; then echo "PEAOPS_SUPERADMIN_USERNAME=$SUPERADMIN_USERNAME" >> "$ENV_FILE"; fi
  if ! grep -q '^PEAOPS_SUPERADMIN_PASSWORD=' "$ENV_FILE"; then
    echo "PEAOPS_SUPERADMIN_PASSWORD=$PEAOPS_SUPERADMIN_PASSWORD" >> "$ENV_FILE"
    if [ -n "$GENERATED_SUPERADMIN_PASSWORD" ]; then
      echo "Generated SUPERADMIN credentials (shown once): $SUPERADMIN_USERNAME / $GENERATED_SUPERADMIN_PASSWORD"
    fi
  fi
fi

# Export the file so preflight.sh and Compose see exactly the same values.
set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

echo "==> [3/8] TLS certs"
mkdir -p "$SERVER_DIR/certs"
if [ "$SITE_DOMAIN" != "localhost" ] && [ ! -f "$SERVER_DIR/certs/fullchain.pem" ]; then
  echo "Domain is $SITE_DOMAIN; requesting Let's Encrypt cert"
  apt-get update && apt-get install -y certbot || true
  if command -v certbot >/dev/null 2>&1; then
    if certbot certonly --standalone -d "$SITE_DOMAIN" --agree-tos --non-interactive --email "admin@$SITE_DOMAIN"; then
      LE_dir="/etc/letsencrypt/live/$SITE_DOMAIN"
      if [ -f "$LE_dir/fullchain.pem" ] && [ -f "$LE_dir/privkey.pem" ]; then
        cp "$LE_dir/fullchain.pem" "$SERVER_DIR/certs/fullchain.pem"
        cp "$LE_dir/privkey.pem" "$SERVER_DIR/certs/privkey.pem"
        chmod 600 "$SERVER_DIR/certs/privkey.pem"
        echo "Copied Let's Encrypt certificate into certs/."
      else
        echo "certbot succeeded but certificate files were not found in $LE_dir" >&2
      fi
    else
      echo "WARNING: certbot failed; falling back to a self-signed certificate." >&2
    fi
  fi
fi

if [ ! -f "$SERVER_DIR/certs/fullchain.pem" ]; then
  openssl req -x509 -nodes -newkey rsa:2048 -days 825 \
    -subj "/CN=$SITE_DOMAIN" -addext "subjectAltName=DNS:$SITE_DOMAIN,IP:127.0.0.1" \
    -keyout "$SERVER_DIR/certs/privkey.pem" -out "$SERVER_DIR/certs/fullchain.pem"
  chmod 600 "$SERVER_DIR/certs/privkey.pem"
  echo "Self-signed cert at certs/ (replace with real cert before going live)"
fi

echo "==> [4/8] Preflight"
sh "$SERVER_DIR/scripts/preflight.sh"

echo "==> [5/8] Build & start"
compose build
compose up -d

echo "==> [6/8] Wait for API"
HTTPS_PORT="${HTTPS_PORT:-443}"
for i in $(seq 1 45); do
  code=$(curl -sk -o /dev/null -w '%{http_code}' "https://localhost:${HTTPS_PORT}/api/v1/health/ready" || true)
  [ "$code" = "200" ] && break
  sleep 3
done
code=$(curl -sk -o /dev/null -w '%{http_code}' "https://localhost:${HTTPS_PORT}/api/v1/health/ready" || true)
echo "Health endpoint returned $code"

if [ "$SEED_DEMO" = "true" ]; then
  echo "==> [7/8] Seed demo company + admin"
  compose cp "$SERVER_DIR/scripts/seed_pilot_demo.py" api:/tmp/seed_pilot_demo.py
  compose exec -T -e PYTHONPATH=/app -e PEAOPS_SUPERADMIN_USERNAME="$SUPERADMIN_USERNAME" -e PEAOPS_SUPERADMIN_PASSWORD="$PEAOPS_SUPERADMIN_PASSWORD" api python /tmp/seed_pilot_demo.py
else
  echo "==> [7/8] Bootstrap first company + superadmin"
  compose cp "$SERVER_DIR/scripts/bootstrap_first_admin.py" api:/tmp/bootstrap_first_admin.py
  compose exec -T -e PYTHONPATH=/app -e PEAOPS_SUPERADMIN_USERNAME="$SUPERADMIN_USERNAME" -e PEAOPS_SUPERADMIN_PASSWORD="$PEAOPS_SUPERADMIN_PASSWORD" api python /tmp/bootstrap_first_admin.py
fi

echo "==> [8/8] Done"
echo "PeaOps is up at https://$SITE_DOMAIN/"
echo "Verify: curl -k https://localhost:${HTTPS_PORT}/api/v1/health/ready"
echo "Logs:   docker compose --env-file $ENV_FILE -f docker-compose.production.yml logs -f"
echo "The superadmin account was bootstrapped above; sign in and change its password on first login."
