#!/usr/bin/env bash
# Connect to the prod server via SSH.
# Usage: ./deploy/connect.sh
#
# After connecting: cd /opt/hedge1 && ./deploy/server-deploy.sh
set -euo pipefail

# ─── Configuration ───────────────────────────────────────────────
SERVER_IP="203.0.113.10"
SERVER_USER="deploy"
SSH_KEY="$HOME/.ssh/id_ed25519_hedge"   # path to your SSH private key
# ─────────────────────────────────────────────────────────────────

exec ssh -i "$SSH_KEY" -o StrictHostKeyChecking=accept-new "$SERVER_USER@$SERVER_IP"
