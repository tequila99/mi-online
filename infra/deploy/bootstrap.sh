#!/usr/bin/env bash
# One-time preparation of a fresh Ubuntu 24.04 server, run with sudo (docs/deploy.md):
#   scp infra/deploy/bootstrap.sh admin@<ip>:/tmp/
#   ssh -t admin@<ip> "sudo bash /tmp/bootstrap.sh '<public ssh key for GitHub Actions>'"
# SSH_PORT=<port> keeps a non-standard SSH port open in ufw.
# Installs Docker, creates the `deploy` user, opens the firewall and schedules backups.
set -euo pipefail

DEPLOY_KEY="${1:?usage: bootstrap.sh \"<ssh public key for deploys>\"}"
APP_DIR=/opt/mockint
SSH_PORT="${SSH_PORT:-22}"
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq ca-certificates curl ufw unattended-upgrades

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi

# Deploy user: owns the app directory and runs docker; GitHub Actions logs in with this key.
id deploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash deploy
usermod -aG docker deploy
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
touch /home/deploy/.ssh/authorized_keys
grep -qxF "$DEPLOY_KEY" /home/deploy/.ssh/authorized_keys || echo "$DEPLOY_KEY" >> /home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys
chmod 600 /home/deploy/.ssh/authorized_keys
install -d -m 750 -o deploy -g deploy "$APP_DIR"

# Firewall: SSH, HTTP(S) for Caddy, LiveKit media. Docker publishes its ports past ufw anyway,
# so nothing else is published in compose.yml (Postgres and the API stay internal).
ufw allow "${SSH_PORT}/tcp"
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw allow 7881/tcp
ufw allow 7882/udp
ufw --force enable

# Larger UDP buffers for WebRTC media (LiveKit recommendation).
cat > /etc/sysctl.d/90-livekit.conf <<'EOF'
net.core.rmem_max=5000000
net.core.wmem_max=5000000
EOF
sysctl --system >/dev/null

# Swap as a cushion for agent memory spikes.
if ! swapon --show | grep -q .; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Nightly backup at 03:30 server time.
echo "30 3 * * * deploy $APP_DIR/backup.sh >> $APP_DIR/backups.log 2>&1" > /etc/cron.d/mockint-backup

echo "bootstrap done: put $APP_DIR/.env in place (docs/deploy.md), then run the GitHub deploy"
