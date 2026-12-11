#!/usr/bin/env bash
# Vis installer for Debian / Ubuntu servers.
# Run it from inside the vis folder:   bash deploy/install.sh
# It installs Python packages into ./venv, adds swap if the server is small, and registers two systemd services:
#   vis               - the bot (NOT started here: start it after your keys pass the tests)
#   vis-retrain.timer - quarterly model retraining (enabled here)
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
ME="$(id -un)"
echo "==> Installing Vis in $DIR for user $ME"

sudo apt-get update -y -qq
sudo apt-get install -y -qq python3 python3-venv python3-pip
[ -d "$DIR/venv" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q --upgrade pip
"$DIR/venv/bin/pip" install -q -r "$DIR/requirements.txt"
echo "==> Python packages installed"

# Retraining needs ~600 MB for about an hour every quarter. Small servers get a 2 GB swap file.
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
SWAP_MB=$(awk '/SwapTotal/ {print int($2/1024)}' /proc/meminfo)
if [ $((MEM_MB + SWAP_MB)) -lt 2500 ] && [ ! -f /swapfile_vis ]; then
  echo "==> Small server (${MEM_MB} MB RAM, ${SWAP_MB} MB swap): adding a 2 GB swap file"
  sudo fallocate -l 2G /swapfile_vis
  sudo chmod 600 /swapfile_vis
  sudo mkswap /swapfile_vis >/dev/null
  sudo swapon /swapfile_vis
  grep -q '^/swapfile_vis ' /etc/fstab || echo '/swapfile_vis none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

for u in vis.service vis-retrain.service vis-retrain.timer; do
  sed -e "s#__USER__#$ME#g" -e "s#__DIR__#$DIR#g" "$DIR/deploy/$u" | sudo tee "/etc/systemd/system/$u" >/dev/null
done
sudo systemctl daemon-reload
sudo systemctl enable --now vis-retrain.timer >/dev/null

echo "==> Services installed. Retraining timer:"
systemctl list-timers vis-retrain.timer --no-pager | head -3

for f in bybit_keys.txt telegram_keys.txt lighter_keys.txt; do
  [ -f "$DIR/$f" ] && chmod 600 "$DIR/$f"
done
cat <<MSG

Done. Next steps (see docs/SETUP.md):
  1. Create your key files:   nano bybit_keys.txt     nano telegram_keys.txt
  2. Test:                    ./venv/bin/python vis.py check
                              ./venv/bin/python vis.py selftest
                              ./venv/bin/python vis.py telegram
  3. Start the bot:           sudo systemctl enable --now vis
  4. Watch it:                journalctl -u vis -f
MSG
