#!/usr/bin/env bash
# Install the fixed mcp.rtb.cat Nginx vhost on the Hetzner app host.
# This script does not create DNS records or issue TLS certificates.

set -euo pipefail

CONFIRM=""
HOSTNAME="mcp.rtb.cat"
SITE_AVAILABLE="/etc/nginx/sites-available/rtbcat-mcp"
SITE_ENABLED="/etc/nginx/sites-enabled/rtbcat-mcp"
LIMITS_CONF="/etc/nginx/conf.d/rtbcat-mcp-limits.conf"
CERT_DIR="/etc/letsencrypt/live/rtbcat-production"

usage() {
  cat <<'EOF'
Usage: sudo scripts/hetzner/apply_mcp_ingress.sh \
  --confirm APPLY_MCP_RTB_CAT_INGRESS

Installs and reloads the mcp.rtb.cat Nginx vhost. The MCP container must be
healthy on 127.0.0.1:8010 and the production certificate must already cover
mcp.rtb.cat. The webroot ACME challenge remains available on port 80.

This command never changes DNS, obtains a certificate, or enables MCP.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --confirm) CONFIRM="${2:?missing confirmation}"; shift 2 ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ${EUID} -ne 0 ]]; then
  echo "Run this script as root on the Hetzner app host." >&2
  exit 1
fi
if [[ "$CONFIRM" != "APPLY_MCP_RTB_CAT_INGRESS" ]]; then
  echo "Exact ingress confirmation is required." >&2
  exit 1
fi
for required_path in \
  /etc/rtbcat/app-host.env \
  "${CERT_DIR}/fullchain.pem" \
  "${CERT_DIR}/privkey.pem"; do
  if [[ ! -s "$required_path" ]]; then
    echo "Required host or certificate file is absent: ${required_path}." >&2
    exit 1
  fi
done
for command_name in certbot curl docker install nginx python3 systemctl; do
  if ! command -v "$command_name" >/dev/null; then
    echo "Missing required command: ${command_name}." >&2
    exit 1
  fi
done
if [[ "$(docker inspect --format '{{.State.Running}}' rtbcat-mcp 2>/dev/null || true)" != "true" ]] || \
   [[ "$(docker inspect --format '{{.State.Health.Status}}' rtbcat-mcp 2>/dev/null || true)" != "healthy" ]]; then
  echo "rtbcat-mcp is not running and healthy." >&2
  exit 1
fi
curl -fsS --max-time 10 http://127.0.0.1:8010/health >/dev/null
if ! certbot certificates 2>/dev/null | grep -Eq 'Domains:.*mcp\.rtb\.cat'; then
  echo "The installed certificate does not cover mcp.rtb.cat." >&2
  exit 1
fi

install -d -o root -g root -m 0755 \
  "$(dirname "$SITE_AVAILABLE")" "$(dirname "$SITE_ENABLED")" "$(dirname "$LIMITS_CONF")"
site_tmp="$(mktemp)"
limits_tmp="$(mktemp)"
backup_dir="$(mktemp -d)"
cleanup() {
  rm -f -- "$site_tmp" "$limits_tmp"
  rm -rf -- "$backup_dir"
}
trap cleanup EXIT
site_existed=false
limits_existed=false
if [[ -f "$SITE_AVAILABLE" ]]; then
  cp -p "$SITE_AVAILABLE" "$backup_dir/site"
  site_existed=true
fi
if [[ -f "$LIMITS_CONF" ]]; then
  cp -p "$LIMITS_CONF" "$backup_dir/limits"
  limits_existed=true
fi
rollback() {
  trap - ERR
  if [[ "$site_existed" == true ]]; then
    cp -p "$backup_dir/site" "$SITE_AVAILABLE"
  else
    rm -f -- "$SITE_AVAILABLE" "$SITE_ENABLED"
  fi
  if [[ "$limits_existed" == true ]]; then
    cp -p "$backup_dir/limits" "$LIMITS_CONF"
  else
    rm -f -- "$LIMITS_CONF"
  fi
  nginx -t && systemctl reload nginx
}
trap rollback ERR

cat >"$limits_tmp" <<'EOF'
# Shared HTTP zones for the MCP vhost. Generous IP limits protect the edge;
# the API still enforces the stricter per-token 60 tool calls/minute limit.
limit_req_zone $binary_remote_addr zone=rtbcat_mcp_ip:10m rate=10r/s;
limit_conn_zone $binary_remote_addr zone=rtbcat_mcp_conn:10m;
EOF

python3 - "$HOSTNAME" "$site_tmp" "$CERT_DIR" <<'PY'
from pathlib import Path
import sys

hostname, output_path, cert_dir = sys.argv[1:]
config = f"""# Managed by scripts/hetzner/apply_mcp_ingress.sh
server {{
    listen 80;
    listen [::]:80;
    server_name {hostname};
    location ^~ /.well-known/acme-challenge/ {{
        root /var/www/html;
        try_files $uri =404;
    }}
    location / {{ return 308 https://$host$request_uri; }}
}}

server {{
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name {hostname};

    ssl_certificate {cert_dir}/fullchain.pem;
    ssl_certificate_key {cert_dir}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:RTBCAT_MCP_TLS:10m;
    ssl_session_timeout 1d;
    ssl_session_tickets off;

    client_max_body_size 1m;
    limit_req zone=rtbcat_mcp_ip burst=120 nodelay;
    limit_req_status 429;
    limit_conn rtbcat_mcp_conn 64;
    limit_conn_status 429;

    location / {{
        proxy_pass http://127.0.0.1:8010;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header Authorization $http_authorization;
        proxy_connect_timeout 15s;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
        proxy_buffering off;
        proxy_request_buffering off;
    }}

    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    add_header Strict-Transport-Security "max-age=86400" always;
}}
"""
Path(output_path).write_text(config)
PY

install -o root -g root -m 0644 "$limits_tmp" "$LIMITS_CONF"
install -o root -g root -m 0644 "$site_tmp" "$SITE_AVAILABLE"
ln -sfn "$SITE_AVAILABLE" "$SITE_ENABLED"
nginx -t
systemctl reload nginx

for attempt in 1 2 3 4 5; do
  if curl -fsS --max-time 15 --resolve "${HOSTNAME}:443:127.0.0.1" \
    "https://${HOSTNAME}/health" >/dev/null; then
    break
  fi
  if (( attempt == 5 )); then
    echo "MCP HTTPS health check did not settle after Nginx reload." >&2
    exit 1
  fi
  sleep 2
done

echo "Installed mcp.rtb.cat ingress to loopback port 8010; DNS and MCP enablement were unchanged."
trap - ERR
