# Hosting BlurX 24/7 without buying a domain

Short answer: **you never need to buy a domain.** Every option here gives you a
public HTTPS URL for free. What differs is *who keeps the server awake*.

| Option | URL | Cost | Always on? | Account needed |
| --- | --- | --- | --- | --- |
| **Cloudflare quick tunnel** (installed here) | random `*.trycloudflare.com` | ₹0 | only while this machine is on | no |
| **ngrok free static domain** | fixed `*.ngrok-free.app` | ₹0 | only while this machine is on | free signup |
| **Oracle Cloud Always Free VM + DuckDNS** | `https://blurx.duckdns.org` | ₹0 | **yes, 24/7** | free signups + card for identity check |
| **Google Cloud Run** | `https://blurx-….run.app` | free tier, card required | yes (scales to zero) | Google account + billing |
| **Render free + keepalive** | `https://blurx.onrender.com` | free plan sleeps after 15 min, a 10-minute ping keeps it awake | **effectively yes** inside 750 h/month | free GitHub signup, **no card** |

## Option 0 — Render free + keepalive (no card, no domain, no VM)

This is the only option that needs **no payment method at all**. Render's free
plan spins a service down after 15 minutes of silence; the repository ships
`.github/workflows/keepalive.yml`, which requests `/healthz` every 10 minutes
and keeps it warm. One service running around the clock needs 730 of the 750
free instance-hours per month, so it fits.

1. <https://dashboard.render.com/> → **Sign in with GitHub**. No card.
2. **New → Blueprint** → pick `Venu-exe/blurx` → **Apply**. `render.yaml`
   builds the Dockerfile and creates `https://blurx.onrender.com`
   (if the name is taken, Render appends a suffix — update `BLURX_URL` in the
   keepalive workflow to match).
3. **Blueprint → Sync** (or the service's **Environment** tab) and fill in the
   payment values Render asks for: `BLURX_BILLING_UPI_ID` (e.g.
   `yourname@okhdfcbank`), `BLURX_BILLING_PAYEE_NAME`, and
   `BLURX_BILLING_CONTACT_EMAIL`. They are prompted rather than committed so a
   fork cannot collect money to someone else's UPI ID. Without them `/pricing`
   still works but shows *"no payment method configured"* and no QR.
4. Copy `BLURX_WEB_ACCESS_KEY` from the same page — that is the key you paste
   into the workbench and send to buyers.
5. Enable the keepalive: the workflow runs on a schedule, but GitHub disables
   scheduled workflows in repositories with no activity for 60 days. If the
   pings stop, run it once from the Actions tab to re-arm it.

Trade-offs, stated plainly: the first request after a real restart still takes
~30–60 seconds, uploads and the license secret live in environment variables
rather than a disk, and Render can restart the service at any time. For a
paying customer the safe move is still a VM (Option 3).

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

## Option 3 — Oracle Cloud Always Free + DuckDNS (true 24/7, named URL)

This is the only free option that gives you **both** a permanent `blurx`-style
URL and a server that stays on when your laptop is asleep. It needs two free
signups and about 20 minutes; after that `deploy/provision-vm.sh` does all the
work on the server.

**1. Claim the name (2 minutes, free).**

Go to <https://www.duckdns.org>, sign in with GitHub/Google, type `blurx` under
*add domain*, and copy the **token** at the top of the page. You now own
`blurx.duckdns.org` forever, for ₹0, with no domain purchase and no card.

**2. Create the server (10 minutes, free).**

Sign up at <https://www.oracle.com/cloud/free/>, then create an **Always Free**
Ampere A1 instance: Ubuntu 24.04, 1 OCPU / 6 GB is ample (BlurX needs ~1 GB).
Save the SSH key Oracle offers you. Oracle asks for a card for identity
verification; Always Free resources are not charged.

Two firewall layers must be opened, and this trips almost everyone up:

- **Cloud side:** Networking → VCN → Security Lists → Default Security List →
  add ingress rules for TCP **80** and TCP **443** from `0.0.0.0/0`.
- **Host side:** handled by the script below (it opens ufw and removes Oracle's
  default REJECT rule).

**3. Provision (one command, 10 minutes).**

```bash
ssh ubuntu@<your-vm-public-ip>
git clone https://github.com/Venu-exe/blurx.git
cd blurx
sudo ./deploy/provision-vm.sh
```

It prompts for the DuckDNS subdomain (`blurx`), the token, and your UPI details,
then installs tesseract, Python, Caddy and two systemd services, issues a real
Let's Encrypt certificate, and prints the access key. Re-running it later is
safe: it updates the code and leaves `/etc/blurx/blurx.env` alone.

You end up with:

```
https://blurx.duckdns.org/           workbench
https://blurx.duckdns.org/pricing    UPI checkout
systemctl status blurx              the app
journalctl -u blurx -f              logs
```

**If you would rather not use DuckDNS**, `sslip.io` needs no signup at all: the
hostname is derived from the VM's IP, e.g. `140-238-1-2.sslip.io` for
`140.238.1.2`. Put that in `/etc/caddy/Caddyfile` instead and reload Caddy —
you get the same HTTPS, just a less memorable name.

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
- **Stable URL, ₹0, no domain:** Option 3 (Oracle + DuckDNS) gives
  `https://blurx.duckdns.org` and real 24/7 uptime.
- **Managed, no server admin:** Render Starter once you have paying customers.
