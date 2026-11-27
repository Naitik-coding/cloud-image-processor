#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
chmod -R u+w "$APP_DIR" || true
echo ">> Project directory: $APP_DIR"

echo ">> Installing system packages (python3, venv, pip, nginx - NO ffmpeg required)…"
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv python3-pip nginx

echo ">> Creating Python virtual environment…"
cd "$APP_DIR"
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

if [ ! -f "$APP_DIR/.env" ]; then
  echo ">> No .env found — copying the example."
  cp .env.example .env
fi

echo ">> Installing the systemd service…"
sudo cp deploy/imageproc.service /etc/systemd/system/imageproc.service
sudo systemctl daemon-reload
sudo systemctl enable imageproc

echo ">> Configuring Nginx…"
sudo cp deploy/nginx.conf /etc/nginx/sites-available/imageproc
sudo ln -sf /etc/nginx/sites-available/imageproc /etc/nginx/sites-enabled/imageproc
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t

echo ""
echo "============================================================"
echo " Setup complete."
echo " 1. Configure your bucket & queue: nano $APP_DIR/.env"
echo " 2. Start the image processor:    sudo systemctl restart imageproc"
echo " 3. Reload Nginx:                 sudo systemctl restart nginx"
echo " 4. Open:                         http://<your-EC2-public-IP>"
echo "============================================================"
