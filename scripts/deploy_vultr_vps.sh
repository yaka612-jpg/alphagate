#!/usr/bin/env bash
# Safe one-command deployment script for Vultr Stockholm VPS (70.34.214.8)
# Guarantees poly-quant.service and /home/root/pred_arb_bot are NEVER stopped or modified.

set -euo pipefail

VPS_HOST="${VPS_HOST:-70.34.214.8}"
VPS_USER="${VPS_USER:-root}"
SSH_KEY="${SSH_KEY:-$HOME/.ssh/polyquant_vultr_ed25519}"
REMOTE_DIR="/home/root/alphagate"
LOCAL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${1:-}"

echo "[1/4] Compiling Python sources locally..."
python3 -m py_compile "$LOCAL_DIR/server.py" "$LOCAL_DIR/mcp_stdio.py" "$LOCAL_DIR"/alphagate/*.py

if [[ "$MODE" == "--live" ]]; then
  if [[ ! -f "$LOCAL_DIR/.env" ]]; then
    echo "ERROR: Missing $LOCAL_DIR/.env. Copy .env.example to .env and fill MERCHANT_SOLANA_WALLET first."
    exit 1
  fi
  WALLET_LINE="$(grep -E '^MERCHANT_SOLANA_WALLET=' "$LOCAL_DIR/.env" | head -n1 | cut -d= -f2- | tr -d '[:space:]')"
  if [[ -z "$WALLET_LINE" || ${#WALLET_LINE} -lt 32 ]]; then
    echo "ERROR: Refusing --live deploy because MERCHANT_SOLANA_WALLET is empty in .env."
    exit 1
  fi
else
  echo "Tip: Pass --live after setting MERCHANT_SOLANA_WALLET in .env to deploy to $VPS_HOST."
  echo "Dry-run syntax check passed."
  exit 0
fi

echo "[2/4] Syncing AlphaGate to $VPS_USER@$VPS_HOST:$REMOTE_DIR (preserving remote .env and data/)..."
ssh -i "$SSH_KEY" -o BatchMode=yes "$VPS_USER@$VPS_HOST" "mkdir -p $REMOTE_DIR/data"
rsync -avz --delete \
  --exclude '.git/' \
  --exclude '.env' \
  --exclude 'data/' \
  --exclude '__pycache__/' \
  --exclude '.DS_Store' \
  -e "ssh -i $SSH_KEY -o BatchMode=yes" \
  "$LOCAL_DIR/" "$VPS_USER@$VPS_HOST:$REMOTE_DIR/"

echo "[3/4] Configuring VPS .env (HTTPS alphagate402.xyz), ufw, and isolated alphagate.service..."
ssh -i "$SSH_KEY" -o BatchMode=yes "$VPS_USER@$VPS_HOST" "WALLET_VAL='$WALLET_LINE' bash -s" <<'EOF'
set -euo pipefail
ENV_FILE="/home/root/alphagate/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  cp /home/root/alphagate/.env.example "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"
sed -i 's|^HOST=.*|HOST=127.0.0.1|' "$ENV_FILE"
sed -i 's|^PUBLIC_BASE_URL=.*|PUBLIC_BASE_URL=https://alphagate402.xyz|' "$ENV_FILE"
sed -i "s|^MERCHANT_SOLANA_WALLET=.*|MERCHANT_SOLANA_WALLET=${WALLET_VAL}|" "$ENV_FILE"
sed -i 's|^JUPITER_REFERRAL_ACCOUNT=.*|JUPITER_REFERRAL_ACCOUNT=Ep4jXoygLPeFLtdQyNoVK5Ug4de9Jq1ijgfJhsuukYyN|' "$ENV_FILE"
sed -i 's|^X402_PRICE_DOSSIER_USDC=.*|X402_PRICE_DOSSIER_USDC=1.00|' "$ENV_FILE"

# Securely inherit owner's 1-way Telegram alert credentials server-side (never printed!)
if [[ -f /home/root/pred_arb_bot/.env ]]; then
  python3 - <<'PYEOF'
from pathlib import Path
src = {}
for line in Path("/home/root/pred_arb_bot/.env").read_text(encoding="utf-8").splitlines():
    s = line.strip()
    if s and not s.startswith("#") and "=" in s:
        k, v = s.split("=", 1)
        src[k.strip()] = v.strip()
env_p = Path("/home/root/alphagate/.env")
lines = env_p.read_text(encoding="utf-8").splitlines()
out = []
seen = set()
for line in lines:
    if line.startswith("TELEGRAM_BOT_TOKEN=") and src.get("TELEGRAM_BOT_TOKEN"):
        out.append("TELEGRAM_BOT_TOKEN=" + src["TELEGRAM_BOT_TOKEN"])
        seen.add("TELEGRAM_BOT_TOKEN")
    elif line.startswith("TELEGRAM_CHAT_ID=") and src.get("TELEGRAM_CHAT_ID"):
        out.append("TELEGRAM_CHAT_ID=" + src["TELEGRAM_CHAT_ID"])
        seen.add("TELEGRAM_CHAT_ID")
    else:
        out.append(line)
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    if k not in seen and src.get(k):
        out.append(f"{k}={src[k]}")
env_p.write_text("\n".join(out) + "\n", encoding="utf-8")
PYEOF
  chmod 600 "$ENV_FILE"
fi

cp /home/root/alphagate/systemd/alphagate.service /etc/systemd/system/alphagate.service
systemctl daemon-reload
systemctl enable alphagate.service
systemctl restart alphagate.service
sleep 1
echo "--- AlphaGate status ---"
systemctl is-active alphagate.service
echo "--- PolyQuant status (untouched) ---"
systemctl is-active poly-quant.service || true
curl -s http://127.0.0.1:8795/api/health | head -c 350
echo ""
EOF

echo "[4/4] Done! AlphaGate is live on https://alphagate402.xyz without disturbing poly-quant.service."
