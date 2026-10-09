#!/usr/bin/env bash
# [review:need-review] security-hardening
# summary: firewall no longer opens 8000/3000 — the app is reached over the tailnet / reverse proxy.
# Run ONCE on a fresh Hetzner server, as root.
# Installs docker, creates deploy user, sets up SSH, opens firewall.
#
# Usage (from your laptop):
#   scp deploy/bootstrap.sh root@SERVER_IP:/tmp/
#   ssh root@SERVER_IP 'bash /tmp/bootstrap.sh'
set -euo pipefail

# ─── Configuration ───────────────────────────────────────────────
DEPLOY_USER="deploy"
APP_DIR="/opt/hedge1"
REPO_URL="https://github.com/Jvrd97/hedge1.git"   # ← заполни перед запуском
# ─────────────────────────────────────────────────────────────────

if [ "$EUID" -ne 0 ]; then
  echo "Run as root."
  exit 1
fi

echo "→ [1/7] System update"
apt-get update
apt-get upgrade -y
apt-get install -y curl git ufw ca-certificates gnupg

echo "→ [2/7] Installing Docker"
install -m 0755 -d /etc/apt/keyrings
if [ ! -f /etc/apt/keyrings/docker.gpg ]; then
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
fi
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

echo "→ [3/7] Docker log rotation"
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<EOF
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "50m", "max-file": "3" }
}
EOF
systemctl restart docker

echo "→ [4/7] Creating $DEPLOY_USER user"
if ! id "$DEPLOY_USER" &>/dev/null; then
  adduser --disabled-password --gecos "" "$DEPLOY_USER"
fi
usermod -aG docker,sudo "$DEPLOY_USER"
echo "$DEPLOY_USER ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/$DEPLOY_USER
chmod 440 /etc/sudoers.d/$DEPLOY_USER

echo "→ [5/7] Copying SSH keys to $DEPLOY_USER"
mkdir -p /home/$DEPLOY_USER/.ssh
if [ -f /root/.ssh/authorized_keys ]; then
  cp /root/.ssh/authorized_keys /home/$DEPLOY_USER/.ssh/authorized_keys
fi
chown -R $DEPLOY_USER:$DEPLOY_USER /home/$DEPLOY_USER/.ssh
chmod 700 /home/$DEPLOY_USER/.ssh
chmod 600 /home/$DEPLOY_USER/.ssh/authorized_keys 2>/dev/null || true

echo "→ [6/7] App directory + first clone"
mkdir -p "$APP_DIR"
chown $DEPLOY_USER:$DEPLOY_USER "$APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
  echo "  Cloning $REPO_URL into $APP_DIR (as $DEPLOY_USER)"
  sudo -u $DEPLOY_USER git clone "$REPO_URL" "$APP_DIR" || {
    echo "  ⚠ Clone failed. SSH-in as $DEPLOY_USER and clone manually:"
    echo "     git clone $REPO_URL $APP_DIR"
  }
fi

echo "→ [7/7] Firewall + SSH hardening"
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

sed -i 's/^#*PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
systemctl restart ssh

cat <<EOF

╔════════════════════════════════════════════════════════════════╗
║  Bootstrap complete.                                            ║
║                                                                  ║
║  Next steps (from your laptop):                                 ║
║    1. Test SSH:  ssh ${DEPLOY_USER}@<server-ip>                 ║
║    2. Create .env on the server:                                ║
║         cd ${APP_DIR}                                            ║
║         cp .env.example .env                                     ║
║         nano .env          # fill in real secrets               ║
║         chmod 600 .env                                           ║
║    3. First deploy:                                              ║
║         ./deploy/server-deploy.sh                                ║
║                                                                  ║
║  Root SSH and password auth are now DISABLED.                   ║
╚════════════════════════════════════════════════════════════════╝
EOF
