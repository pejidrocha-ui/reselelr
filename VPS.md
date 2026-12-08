# Reseller VPS

No Android SDK. Python + PM2 only. Port **5050**.

---

## 1. PC — zip and upload

Zip the `Reller` folder. Include `.env`. Do not include `.venv`.

PowerShell:

```
scp "D:\path\Reseller.zip" root@RELLER_IP:/root/Reseller.zip
```

Then PuTTY: `root@REseLLER_IP`

---

## 2. Install packages

```
apt update && apt upgrade -y
apt install -y python3 python3-venv python3-pip unzip ufw nodejs npm
npm install -g pm2
```

---

## 3. Unzip

```
mkdir -p /root/reller
cd /root/reller
unzip -o /root/Reseller.zip 
ls
```

scp "D:\path\[newre.zip](http://newre.zip)" root@162.35.163.143:/root/[Resellzip](http://Reseller.zip)

If you see a `Reller` folder inside:

```
mv /root/reller/Reller/* /root/reller/
ls app.py .env
```

---



## 4. Edit `.env`

```
nano /root/reller/.env
```

Must have:

```
FLASK_HOST=0.0.0.0
FLASK_PORT=5050
CREEPER_API_BASE=http://BUILDER_IP:5001
CREEPER_API_KEY=sk_YOUR_KEY
BOT_TOKEN=YOUR_BOT_TOKEN
ADMIN_USERNAME=admin
ADMIN_PASSWORD=YOUR_PASSWORD
SECRET_KEY=YOUR_SECRET
# Official api.telegram.org getFile max is 20 MB.
# For APKs up to 50 MB, run telegram-bot-api --local on this VPS and set:
# TELEGRAM_BOT_API_URL=http://127.0.0.1:8081
# PUBLIC_BASE_URL=http://THIS_VPS_IP:5050
```

Save: `Ctrl+O` Enter `Ctrl+X`

Make a secret:

```
python3 -c "import secrets; print(secrets.token_hex(32))"
```

---



## 5. Python

```
cd /root/reller
python3 -m venv .venv
source .venv/bin/activate


pip install -r requirements.txt
```

---



## 6. Firewall

```
ufw allow OpenSSH
ufw allow 5050/tcp
ufw --force enable
```

---



## 7. PM2

```
cd /root/reller
nano ecosystem.config.cjs
```

Paste:

```
module.exports = {
  apps: [{
    name: "reller",
    script: "app.py",
    interpreter: "/root/reller/.venv/bin/python",
    cwd: "/root/reller"
  }]
}
```

Save, then:

```
pm2 start ecosystem.config.cjs
pm2 save
pm2 startup systemd -u root --hp /root
pm2 save
pm2 status
```

---



## 8. Open

Panel: `http://RESELLER_IP:5050`

On the **builder** proadmin (`/proadmin`):

1. Whitelist this VPS IP (the Reller IP).
2. Tick the Normal UIs this reseller can use.
3. To give them Server Side (install links): tick **ALLOW SERVER SIDE**.
4. Force Install is a separate checkbox group. With Force on, the Reseller bot asks **Normal APK** vs **Dynamic APK** (build or update payload by id).

This VPS IP:

```
curl -s ifconfig.me
```

Server Side links are served from the **builder** (Tailscale Funnel on that machine), not from this reseller VPS.

---



## 50 MB APKs (local Bot API)

Official `api.telegram.org` refuses `getFile` over **20 MB**. Run these **one command at a time**. Wait until each finishes.

Do not type `telegram-bot-api` by itself (not on PATH). Do not create an app on my.telegram.org. Download to `/tmp` first — overwriting a running binary gives `Text file busy` and no progress bar. `${BOT_TOKEN}` is empty until you source `.env`.

**1**

```
apt install -y wget file
```

**2**

```
mkdir -p /opt/telegram-bot-api /var/lib/telegram-bot-api /tmp/telegram-bot-api
```

**3** Ignore “process not found”.

```
pm2 stop tg-bot-api
```

**4** Ignore “process not found”.

```
pm2 delete tg-bot-api
```

**5** Ignore “no process found”.

```
killall telegram-bot-api
```

**6** Wait for the progress bar (~44 MB).

```
wget --show-progress -O /tmp/telegram-bot-api.bin https://github.com/jakbin/telegram-bot-api-binary/releases/download/2026-08-05/telegram-bot-api
```

**7**

```
mv -f /tmp/telegram-bot-api.bin /opt/telegram-bot-api/telegram-bot-api
```

**8**

```
chmod +x /opt/telegram-bot-api/telegram-bot-api
```

**9**

```
ls -lh /opt/telegram-bot-api/telegram-bot-api
```

**10** Must say `ELF` and about 44M.

```
file /opt/telegram-bot-api/telegram-bot-api
```

**11** Copy this IP for step 13.

```
curl -s ifconfig.me; echo
```

**12**

```
sed -i 's/\r$//' /root/reller/.env
```

**13**

```
nano /root/reller/.env
```

Add or edit these two lines. Use the IP from step 11, not `127.0.0.1`:

```
TELEGRAM_BOT_API_URL=http://127.0.0.1:8081
PUBLIC_BASE_URL=http://PASTE_IP_HERE:5050
```

Save: `Ctrl+O` Enter `Ctrl+X`

**14**

```
pm2 start /opt/telegram-bot-api/telegram-bot-api --name tg-bot-api --interpreter none -- --api-id=6 --api-hash=eb06d4abfb49dc3eeb1aeb98ae0f581e --local --http-port=8081 --http-ip-address=127.0.0.1 --dir=/var/lib/telegram-bot-api --temp-dir=/tmp/telegram-bot-api
```

**15**

```
pm2 save
```

**16**

```
pm2 restart reller
```

**17** `tg-bot-api` and `reller` must be **online**.

```
pm2 status
```

**18**

```
set -a
```

**19**

```
. /root/reller/.env
```

**20**

```
set +a
```

**21** Must not be `len=0`. About `46` is normal.

```
echo "len=${#BOT_TOKEN}"
```

**22** Must return `"ok":true`. Do not type the word TOKEN.

```
curl -sS -m 8 "http://127.0.0.1:8081/bot${BOT_TOKEN}/getMe"
```

`PUBLIC_BASE_URL` is this Reseller VPS so the builder can fetch the APK. Do not change the main builder.

---



## Later

```
pm2 restart reller
pm2 logs reller
pm2 status
```

---



## Update code (keep `.env`)

On the VPS, **always back up `.env` before unzip**. Overlay must not wipe secrets.

### PC — zip + SCP

PowerShell (from your PC):

```powershell
# Zip Reseller folder WITHOUT .venv / .env if you want (or include .env and still restore backup on VPS)
Compress-Archive -Path "D:\creeperfud\Reseller\*" -DestinationPath "D:\creeperfud\backup\Reseller.zip" -Force

scp "D:\creeperfud\backup\Reseller.zip" root@162.35.163.143:/root/Reseller.zip
```

Use your real Reseller IP if different from `162.35.163.143`.

### VPS — backup `.env`, unzip, restore

```bash
# 1) Backup live secrets (do this every update)
cp -a /root/reller/.env /root/reller.env.bak
# optional dated copy:
cp -a /root/reller/.env /root/reller.env.bak.$(date +%Y%m%d_%H%M%S)

# 2) Unzip over the app (keeps .venv if you don't overwrite it)
cd /root
unzip -o /root/Reseller.zip -d /root/reller_new
# if zip contains a Reseller/ folder:
#   rsync -a --exclude '.venv' --exclude '.env' /root/reller_new/Reseller/ /root/reller/
# if zip is flat files:
rsync -a --exclude '.venv' --exclude '.env' /root/reller_new/ /root/reller/

# 3) Restore .env (never lose bot token / API key)
cp -a /root/reller.env.bak /root/reller/.env
sed -i 's/\r$//' /root/reller/.env

# 4) Restart
cd /root/reller
pm2 restart reller
pm2 status
```

### Restore `.env` only (if something overwrote it)

```bash
cp -a /root/reller.env.bak /root/reller/.env
sed -i 's/\r$//' /root/reller/.env
pm2 restart reller
```

### Pull `.env` backup to PC (optional)

```powershell
scp root@162.35.163.143:/root/reller.env.bak "D:\creeperfud\backup\reller.env.bak"
```

### Push a known-good `.env` from PC

```powershell
scp "D:\creeperfud\backup\reller.env.bak" root@162.35.163.143:/root/reller/.env
```

Then on VPS:

```bash
sed -i 's/\r$//' /root/reller/.env
pm2 restart reller
```

**UI selector image** lives at `/root/reller/assets/ui_preview.jpg` (or `.png` / `.webp`). Upload it in the admin **Settings** panel, or SCP the file:

```powershell
scp "D:\path\to\ui.jpg" root@162.35.163.143:/root/reller/assets/ui_preview.jpg
```
No PM2 restart needed for the image file (bot reads it on each UI picker send).
