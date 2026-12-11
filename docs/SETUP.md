# Set up Vis from zero

Time needed: about an hour. No programming. Everything here uses a **Bybit demo** account, so no real money is involved.
Real money on Lighter comes later ([LIGHTER.md](LIGHTER.md)).

## Step 1: Bybit demo API key

1. Make an account at bybit.com (identity checks may apply in your country).
2. Switch to **Demo Trading** (the page header then shows "Demo Trading").
3. Profile icon → **API** → **Create New Key** → **System-generated**.
4. Permissions: **Read-Write**, tick **Contracts** (Orders, Positions). Leave IP restriction empty.
5. Copy the **API key** and **secret** into a private note on your computer. Never paste them into a chat, an AI or a screenshot.

## Step 2: Telegram bot

1. In Telegram, open **@BotFather**, send `/newbot`, choose a name, and copy the **token**.
2. Open your new bot and send it any message ("hi").
3. In a browser, open `https://api.telegram.org/bot<TOKEN>/getUpdates` (your token in place of `<TOKEN>`).
   Find `"chat":{"id":123456789`. That number is your **chat id**.
4. Optional command menu: in @BotFather send `/setcommands`, choose your bot and paste the list from [TELEGRAM.md](TELEGRAM.md).

## Step 3: A server

Any always-on Linux server (Debian 12+/Ubuntu 22.04+) works. 1 GB RAM is enough. Example with Google Cloud:

1. console.cloud.google.com → **Compute Engine → VM instances → Create instance**.
2. Region: e.g. **asia-south1 (Mumbai)** or **asia-southeast1 (Singapore)**. **Avoid US regions**, because Lighter blocks US servers.
3. Machine type **e2-small** (or e2-micro). Boot disk Debian or Ubuntu, 20 GB. Create.
4. Click **SSH** to open a terminal in your browser.

Cost tip: delete unused static IP addresses and snapshots, because they are billed even when nothing uses them.

## Step 4: Download and install Vis

In the server terminal:

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/9177756097tvs/Vis.git
cd Vis
bash deploy/install.sh
```

(No git? On the GitHub page click **Code → Download ZIP**, upload it with the SSH window's **UPLOAD FILE** button, then run
`sudo apt-get install -y unzip && unzip Vis-main.zip && mv Vis-main Vis && cd Vis && bash deploy/install.sh`.)

The installer sets up Python packages, the retraining timer, and swap space on small servers. It does **not** start the bot yet.

## Step 5: Key files

```bash
nano bybit_keys.txt
```
Paste 2 lines: the API key, then the secret. Save with **Ctrl+O, Enter, Ctrl+X**.

```bash
nano telegram_keys.txt
```
Paste 2 lines: the bot token, then the chat id. Save the same way. Then protect both files:

```bash
chmod 600 *_keys.txt
```

## Step 6: Test

```bash
./venv/bin/python vis.py check       # 25 coins with live scores (no keys needed)
./venv/bin/python vis.py selftest    # places and cancels one far-away demo order
./venv/bin/python vis.py telegram    # sends a test message to your phone
```

You should see "25 of 25" coins, `OK` lines ending in "All tests passed.", and a Telegram message. If Bybit refuses
because of your server's region, try a Singapore server.

## Step 7: Start it, 24/7

```bash
sudo systemctl enable --now vis
journalctl -u vis -f
```

Telegram says **"Vis v2 started"**. Press Ctrl+C to leave the log; the bot keeps running and restarts by itself after a reboot.

## Daily use

| Where | What |
|---|---|
| Telegram | `/status`, `/scan`, `/report`, `/trades`, `/pause`, `/resume`, `/closeall YES`. A daily report with the day's trades file arrives at 09:00 IST |
| Server log | `journalctl -u vis -n 50 --no-pager` (last 50 lines) |
| Restart | `sudo systemctl restart vis` |
| Results file | `vis_data/trades.csv` (download it with the SSH window's DOWNLOAD FILE) |
| Retraining | `systemctl list-timers vis-retrain.timer` shows the next run |

## Updating Vis

```bash
cd ~/Vis && git pull && sudo systemctl restart vis
```

Open trades survive restarts: the bot keeps its memory in `vis_data/state.json`.

## Settings you may change (top of `vis.py`)

`START_BALANCE` (virtual demo size, 2000), `RISK_FRAC` (0.005 = 0.5%), `REPORT_HOUR_IST` (9), `MAX_OPEN` (10).
Do not change the strategy numbers (box, stop, trail, threshold) without a new backtest that supports the change.
The daily report time is in India time (IST); change `IST = ZoneInfo("Asia/Kolkata")` for another time zone, and the time zone in `deploy/vis-retrain.timer` too.
