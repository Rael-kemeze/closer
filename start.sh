#!/usr/bin/env bash
# Démarrage sur Render : dossiers de données, pont WhatsApp (arrière-plan), puis Flask.
set -e
cd "$(dirname "$(readlink -f "$0")")"
DATA="${DATA_DIR:-/var/data}"
mkdir -p "$DATA/auth_info" "$DATA/products" "$DATA/uploads/chat"

# Tout ce qui doit survivre aux redémarrages vit sur le disque persistant
mkdir -p static/uploads
rm -rf static/uploads/products uploads
ln -sfn "$DATA/products" static/uploads/products
ln -sfn "$DATA/uploads" uploads
# Si les photos et la session WhatsApp sont dans Supabase (recommandé sur Render gratuit), rien d'important n'est sur le disque
if [ "${STORAGE_BACKEND:-}" = "supabase" ]; then export AUTH_STORE="${AUTH_STORE:-supabase}"; fi
export SIGNUP_STATE_FILE="${SIGNUP_STATE_FILE:-$DATA/signup_state.json}"

WEB_PORT="${PORT:-10000}"
export WHATSAPP_PROVIDER="${WHATSAPP_PROVIDER:-bridge}"
export WHATSAPP_BRIDGE_URL="http://127.0.0.1:3001"

# Pont WhatsApp : visible seulement depuis le service (jamais depuis internet)
( cd whatsapp-bridge && PORT=3001 HOST=127.0.0.1 AUTH_DIR="$DATA/auth_info" \
  FLASK_WEBHOOK_URL="http://127.0.0.1:${WEB_PORT}/webhook/whatsapp" \
  exec node index.js ) &
BRIDGE_PID=$!

# Si le pont s'arrête, on arrête tout : Render redémarre le service proprement
( while kill -0 "$BRIDGE_PID" 2>/dev/null; do sleep 5; done; echo "Le pont WhatsApp s'est arrete : redemarrage."; kill -TERM $$ ) &

# 1 seul processus (les essais de connexion sont comptés en mémoire) avec plusieurs fils
exec gunicorn app:app --bind "0.0.0.0:${WEB_PORT}" --workers 1 --threads 8 --timeout 120 --access-logfile -
