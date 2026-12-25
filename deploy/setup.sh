#!/usr/bin/env bash
# Sets up or updates the app on an Ubuntu server. Safe to run again.
#   first time:  bash deploy/setup.sh            (after deploy/move.sh ... settings)
#   update:      git pull && bash deploy/setup.sh
#   own domain:  bash deploy/setup.sh app.example.com   (its DNS must already point here)
set -euo pipefail
cd "$(dirname "$0")/.."

# A new key here could never open the databases that move.sh brings later.
grep -q '^DB_ENCRYPTION_KEY=.' .env 2>/dev/null || { echo "No .env with DB_ENCRYPTION_KEY here. Run deploy/move.sh ... settings on the old computer first."; exit 1; }

chmod 600 .env
sed -i -e 's/\r$//' -e '$a\' .env   # Windows line ends, missing last line end
if [ -n "${1:-}" ]; then sed -i '/^DOMAIN=/d' .env; fi
need() { grep -q "^$1=." .env || { sed -i "/^$1=/d" .env; printf '%s=%s\n' "$1" "$2" >> .env; }; }
need DOMAIN "${1:-voiceflow.$(curl -fsS https://checkip.amazonaws.com | tr . -).sslip.io}"
need API_TOKEN "$(openssl rand -hex 32)"
need WA_BRIDGE_TOKEN "$(openssl rand -hex 32)"
need SECRETS_KEY "$(openssl rand -base64 32 | tr '+/' '-_')"

if ! command -v docker >/dev/null; then
  sudo apt-get update -q
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -yq docker.io docker-compose-v2 docker-buildx
fi
# Three WhatsApp browsers and the backend together come close to 4 GB.
if ! swapon --show | grep -q .; then
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

sudo docker compose -f compose.pilot.yml up -d --build --wait --wait-timeout 600
sudo docker image prune -f >/dev/null
echo "Ready: https://$(sed -n 's/^DOMAIN=//p' .env)"
