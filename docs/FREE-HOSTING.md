# Hosting BlurX 24/7 without buying a domain

Short answer: **you never need to buy a domain.** Every option here gives you a
public HTTPS URL for free. What differs is *who keeps the server awake*.

| Option | URL | Cost | Always on? | Account needed |
| --- | --- | --- | --- | --- |
| **Cloudflare quick tunnel** (installed here) | random `*.trycloudflare.com` | ₹0 | only while this machine is on | no |
| **ngrok free static domain** | fixed `*.ngrok-free.app` | ₹0 | only while this machine is on | free signup |
| **Oracle Cloud Always Free VM** | `https://<ip>.sslip.io` | ₹0 | **yes, 24/7** | free signup + card for identity check |
| **Google Cloud Run** | `https://blurx-….run.app` | free tier, card required | yes (scales to zero) | Google account + billing |
| **Render** | `https://….onrender.com` | free plan sleeps after 15 min | no on free plan | free signup |

## Option 1 — this machine + Cloudflare quick tunnel (already set up)

`deploy/install-user-services.sh` installs two user services:

- `blurx.service` — gunicorn on `127.0.0.1:8000`
- `blurx-tunnel.service` — `cloudflared` publishing it over HTTPS

```bash
./deploy/install-user-services.sh    # once
./deploy/show-url.sh                 # print the current public URL
```

The URL looks like `https://random-words-here.trycloudflare.com` and **changes
every time the tunnel restarts**. Use `show-url.sh` after a reboot. The services
restart automatically and start at boot (`loginctl enable-linger`).

This is genuinely free and needs no domain, but it is only online while:

1. the machine is powered on and awake,
2. the internet connection is up,
3. the machine is not suspended.

A laptop will suspend when the lid closes or when it is idle on battery. The
installer disables GNOME's idle suspend, but **closing the lid still suspends**
unless you change logind (root) or keep the lid open. Plug it in, set “Blank
screen: never”, and keep the lid open, or use Option 3 for real 24/7.

If you want the URL to stay the same after a reboot, use Option 2 or 3.

## Option 2 — ngrok free static domain (stable URL, still this machine)

ngrok's free plan includes one static domain, so the URL does not change.

1. Create a free account at <https://dashboard.ngrok.com/signup>.
2. Copy your authtoken and claim the free static domain shown on the dashboard.
3. Install the binary (no root):

   ```bash
   curl -fL -o ~/.local/bin/ngrok https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-linux-amd64.tgz
   # (or download the .zip for your architecture from ngrok.com/download)
   tar -xzf ~/.local/bin/ngrok -C ~/.local/bin 2>/dev/null || true
   chmod +x ~/.local/bin/ngrok
   ngrok config add-authtoken <YOUR_TOKEN>
   ```

4. Stop the Cloudflare tunnel, then run:

   ```bash
   systemctl --user disable --now blurx-tunnel
   ngrok http 8000 --url=https://your-name.ngrok-free.app --log=stdout
   ```

The free plan shows a one-time browser warning page before the app; API calls
with the `ngrok-skip-browser-warning` header bypass it. For a customer-facing
site, Option 3 avoids that.

## Option 3 — Oracle Cloud Always Free (true 24/7, no domain)

Oracle's Always Free tier includes an ARM VM that stays up permanently. It
requires a card for identity verification (not charged), so it is the best
“free forever” option if you can pass signup.

1. Sign up at <https://www.oracle.com/cloud/free/> and create an **Always Free**
   Ampere A1 instance (Ubuntu 24.04, 1 OCPU / 6 GB is plenty).
2. Open ingress for ports **80** and **443** in the subnet's security list.
3. Install Docker and run BlurX:

   ```bash
   sudo apt-get update && sudo apt-get install -y docker.io
   git clone https://github.com/Venu-exe/blurx.git && cd blurx
   sudo docker build -t blurx .
   sudo docker run -d --restart unless-stopped --name blurx \
     -p 8000:8000 -v blurx-data:/data \
     -e BLURX_WEB_ACCESS_KEY='a-long-random-string' \
     -e BLURX_WEB_HOST=0.0.0.0 \
     -e BLURX_WEB_TRUST_PROXY=true \
     blurx
   ```

4. Get HTTPS **without buying a domain** using `sslip.io`, a free wildcard DNS
   service that maps an IP to a hostname. If your VM IP is `140.238.1.2`, the
   hostname is `140-238-1-2.sslip.io`.

   Install Caddy (it obtains a Let's Encrypt certificate automatically):

   ```bash
   sudo apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
   curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
     | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
   curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
     | sudo tee /etc/apt/sources.list.d/caddy-stable.list
   sudo apt-get update && sudo apt-get install -y caddy
   ```

   `/etc/caddy/Caddyfile`:

   ```
   140-238-1-2.sslip.io {
       reverse_proxy 127.0.0.1:8000
   }
   ```

   ```bash
   sudo systemctl reload caddy
   ```

You now have `https://140-238-1-2.sslip.io` — HTTPS, no domain purchase, and the
VM stays up 24/7. Keep the instance's public IP (reserve it if Oracle offers
that), or update the Caddyfile and DNS name if the IP changes.

## Option 4 — Google Cloud Run

`gcloud` is installed on this machine, but its login has expired
(`invalid_grant`). Run `gcloud auth login`, enable billing, then follow
`docs/DEPLOY.md` → Option E. Cloud Run gives a stable `*.run.app` URL and can
scale to zero. With `--min-instances 0` it is cheap but cold-starts; with
`--min-instances 1` it is always warm and costs a little every minute.

## Option 5 — Render (easiest managed option)

Push the repo, then **New → Blueprint → select the repo**; `render.yaml` builds
the Dockerfile. The free plan sleeps after 15 minutes idle (the next request
takes ~1 minute). The Starter plan (~$7/month) is always on.

## Keep-awake checklist (Options 1 and 2)

```bash
# See what is blocking sleep
systemd-inhibit --list

# Prevent idle/sleep while a command runs (e.g. the tunnel)
systemd-inhibit --what=idle:sleep --why="BlurX is serving" sleep infinity
```

- Plug the laptop in; disable “suspend on idle” in the desktop settings.
- **Lid:** closing it usually suspends regardless of settings. Keep it open, or
  ask someone with root to set `HandleLidSwitch=ignore` in
  `/etc/systemd/logind.conf`.
- Disable Wi-Fi power saving if the connection drops when idle.
- A desktop or a small always-on mini PC is more reliable than a laptop battery.

## Security checklist for a public instance

- Set `BLURX_WEB_ACCESS_KEY` (the installer generates one). Without it the
  workbench is public and anyone can burn your CPU.
- Keep `BLURX_WEB_RATE_LIMIT_PER_MINUTE` at 10–30 for a shared instance.
- Set `BLURX_WEB_JOB_TTL_HOURS` (default 24) so uploads are deleted.
- Back up the data directory: it holds `license.secret` and issued licenses.
  Losing it invalidates every key you sold.
- Serve over HTTPS (all options above do). Do not paste license keys over
  plain HTTP.

## Which one should you pick?

- **Today, ₹0, no signup:** Option 1 (already installed). Accept that the URL
  changes and the laptop must stay on.
- **Stable URL, ₹0, no signup drama:** Option 3 (Oracle). This is the real
  “24/7 with no domain” answer.
- **Managed, no server admin:** Render Starter once you have paying customers.
