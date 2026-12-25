#!/usr/bin/env bash
# Copies this computer's data to the server over SSH. Nothing is deleted on either side.
#   bash deploy/move.sh <server ip> <key file> settings     backend/.env, it holds the API keys
#   bash deploy/move.sh <server ip> <key file> recordings   fine while the app still runs here
#   bash deploy/move.sh <server ip> <key file> databases    only after the app here is stopped
# WhatsApp links are not copied: scan the QR again on the new site.
set -euo pipefail
cd "$(dirname "$0")/../backend"
ip=$1 key=$2
compose="cd voiceflow && sudo docker compose -f compose.pilot.yml"
remote() { ssh -i "$key" -o StrictHostKeyChecking=accept-new "ubuntu@$ip" "$1"; }
in_data() { remote "$compose run --rm -T --no-deps --user root backend sh -ec '$1'"; }

case "$3" in
settings)
  remote 'cd voiceflow; test ! -e .env || { echo "The server already has its settings."; exit 1; }; umask 077; cat > .env.new; mv .env.new .env' < .env
  ;;
recordings)
  tar czf - recordings | in_data 'tar xzf - -C /data; chown -R appuser:appuser /data/recordings'
  ;;
databases)
  if (exec 3<>/dev/tcp/127.0.0.1/8000) 2>/dev/null; then
    echo "The app still runs here (port 8000). Stop it first, or its newest messages are lost."; exit 1
  fi
  remote "$compose stop backend wa-bridge"
  # Unpacked completely before the swap; what the server had is kept in backups/.
  tar czf - --exclude='*-shm' voiceflow.db* platform.db* tenants | in_data '
    cd /data; rm -rf incoming; mkdir incoming; tar xzf - -C incoming
    old=backups/before-move-$(date +%Y%m%d-%H%M%S); mkdir -p $old
    for f in voiceflow.db* platform.db* tenants; do if [ -e $f ]; then mv $f $old/; fi; done
    mv incoming/* .; rmdir incoming; chown -R appuser:appuser /data'
  remote "$compose up -d --wait --wait-timeout 600"
  remote "$compose exec -T backend python -c 'import db; print(len(db.tenant_ids()), \"shops on the server\")'"
  ;;
*) echo "Last word must be settings, recordings or databases."; exit 1 ;;
esac
