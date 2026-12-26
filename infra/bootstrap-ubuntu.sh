#!/usr/bin/env bash
# =============================================================================
# One-time Ubuntu 22.04/24.04 Host Bootstrap for DeepReviewer
# Installs: 4GB swap (if <4GB RAM & no swap), Docker CE, Caddy, Node.js 22, uv, psql
# =============================================================================

set -euo pipefail

echo "==> [1/6] Checking memory & swap"
TOTAL_MEM_MB="$(free -m | awk '/^Mem:/ {print $2}')"
TOTAL_SWAP_MB="$(free -m | awk '/^Swap:/ {print $2}')"
if [[ "${TOTAL_MEM_MB}" -lt 4096 && "${TOTAL_SWAP_MB}" -lt 2048 && ! -f /swapfile ]]; then
  echo "    Host has ${TOTAL_MEM_MB}MB RAM and ${TOTAL_SWAP_MB}MB swap — creating 4GB /swapfile"
  sudo fallocate -l 4G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
  echo 'vm.swappiness=20' | sudo tee /etc/sysctl.d/99-deepreviewer-swap.conf >/dev/null
  sudo sysctl -p /etc/sysctl.d/99-deepreviewer-swap.conf >/dev/null
else
  echo "    Memory/swap OK (${TOTAL_MEM_MB}MB RAM, ${TOTAL_SWAP_MB}MB swap)."
fi

echo "==> [2/6] Installing base packages & PostgreSQL client"
sudo apt-get update -y
sudo apt-get install -y --no-install-recommends \
  ca-certificates curl gnupg lsb-release git debian-keyring debian-archive-keyring \
  apt-transport-https postgresql-client

echo "==> [3/6] Installing Docker Engine (if missing)"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo systemctl enable --now docker
sudo usermod -aG docker "${USER}" || true

echo "==> [4/6] Installing Caddy (if missing)"
if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y caddy
fi
sudo systemctl enable --now caddy

echo "==> [5/6] Installing Node.js 22 LTS (if missing)"
if ! command -v node >/dev/null 2>&1 || [[ "$(node -v | sed 's/v//' | cut -d. -f1)" -lt 20 ]]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
  sudo apt-get install -y nodejs
fi

echo "==> [6/6] Installing uv (manages Python 3.12 automatically)"
if ! command -v uv >/dev/null 2>&1 && [[ ! -x "${HOME}/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "Bootstrap complete! Versions:"
docker --version
caddy version
node -v
npm -v
"${HOME}/.local/bin/uv" --version || uv --version
