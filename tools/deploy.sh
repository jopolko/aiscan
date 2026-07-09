#!/bin/bash
# Deploy aiscan to prod VPS.
# Rsyncs source; web/ goes under Apache docroot.
# Run from /home/josh/aiscan or anywhere.
set -e

VPS="nowservingto"
REMOTE_SRC="/home/john/aiscan"
REMOTE_WEB="/var/www/html/aiscan"
LOCAL="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> Syncing source to $VPS:$REMOTE_SRC"
rsync -avz --exclude='data/reports/' --exclude='__pycache__' --exclude='*.pyc' \
  "$LOCAL/" "$VPS:$REMOTE_SRC/"

echo "==> Syncing web files to $VPS:$REMOTE_WEB"
ssh "$VPS" "sudo mkdir -p $REMOTE_WEB && sudo rsync -a $REMOTE_SRC/web/ $REMOTE_WEB/"

echo "==> Installing dependencies on VPS"
ssh "$VPS" "cd $REMOTE_SRC && source $REMOTE_SRC/.venv/bin/activate && pip install -r requirements.txt -q"

echo "==> Restarting API service"
ssh "$VPS" "sudo systemctl restart aiscan || true"

echo "==> Done. Check https://joshuaopolko.com/aiscan/"
