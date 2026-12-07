# Running BlurX online 24/7 (without buying a domain)

You do **not** need a domain to run BlurX. Every host below gives you a free
subdomain (`https://blurx-xxxx.onrender.com`, `https://blurx.fly.dev`,
`https://yourname-blurx.hf.space`) on day one. Add a custom domain later only
if you want a nicer name — and only if the business starts paying for it.

## What you need

1. A GitHub account (you already have one).
2. A free hosting account (Render, Fly.io, Hugging Face Spaces, or any VPS).
3. This repository pushed to GitHub.
4. Nothing else. No domain, no credit card on the free tiers, no paid API.

> **No domain and no account at all?** Run it from the machine you already own:
> `./deploy/install-user-services.sh` publishes it through a free Cloudflare
> HTTPS tunnel and starts both services at boot. The URL changes when the
> tunnel restarts. See [`FREE-HOSTING.md`](FREE-HOSTING.md) for that option, an
> ngrok free static domain, and Oracle Cloud Always Free with `sslip.io` HTTPS
> (true 24/7, still no domain purchase).

## Option A — Render (easiest, recommended first)
`render.yaml` in this repository is a ready-made Blueprint.

1. Push the code to GitHub (see below).
2. Sign in at <https://render.com> with GitHub.
3. **New → Blueprint → select your `blurx` repository → Apply.**
4. Render builds the `Dockerfile` (Tesseract + OpenCV + app) and gives you
   `https://blurx-xxxx.onrender.com`.
5. Open **Environment** on the service and set:
   - `BLURX_WEB_ACCESS_KEY` – a long random string. The workbench stays
     private: users must paste this key in the UI. Use the same value in the
     "Access key" field of the app.
   - `BLURX_WEB_RATE_LIMIT_PER_MINUTE` – e.g. `20`.
   - `BLURX_DATA_DIR=/data` (already set by the blueprint; add a disk so jobs
     survive restarts).
6. Deploy. Check `https://your-url/healthz` – it must return `"status":"ok"`.

**Free vs paid:** the free plan sleeps after 15 minutes idle and wakes on the
next request (that first request can take ~1 minute). When real customers start
using it, move the service to the **Starter** plan (~$7/month) to keep it
always-on. That $7 is the price of "24/7" — charge your users more than that.

## Option B — Fly.io

```bash
curl -L https://fly.io/install.sh | sh
fly auth login
fly launch --no-deploy --copy-config
fly volumes create blurx_data --size 1
fly secrets set BLURX_WEB_ACCESS_KEY="your-long-random-key"
fly deploy
```

You get `https://blurx.fly.dev`. Fly's free allowances change often — check the
current pricing before relying on it.

## Option C — Hugging Face Spaces (free CPU, good for demos)

1. Create a Space: **Docker → Blank**.
2. Copy this repository's `Dockerfile`, `blurx/`, `pyproject.toml`, `README.md`
   and `LICENSE` into the Space.
3. Set the Space variables: `BLURX_DATA_DIR=/data`, `BLURX_WEB_ACCESS_KEY=...`,
   `PORT=7860`.
4. The Space is served at `https://<user>-<space>.hf.space`.

## Option D — Any VPS (cheapest at scale)

The fastest route on a fresh Ubuntu box with no domain at all:

```bash
# Ubuntu 24.04, as root. Installs tesseract, Python, Caddy and two services,
# then obtains a free HTTPS certificate for <name>.duckdns.org.
git clone https://github.com/Venu-exe/blurx.git && cd blurx
sudo ./deploy/provision-vm.sh
```

Docker is an alternative if you prefer containers:

```bash
apt-get update && apt-get install -y docker.io
git clone https://github.com/Venu-exe/blurx.git && cd blurx
docker build -t blurx .
docker run -d --restart unless-stopped --name blurx \
  -p 8000:8000 -v blurx-data:/data \
  -e BLURX_WEB_ACCESS_KEY="your-long-random-key" \
  -e BLURX_WEB_HOST=0.0.0.0 \
  blurx
```

Put Caddy or nginx in front for TLS:

```
blurx.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Caddy issues a free HTTPS certificate automatically. You do not need to buy a
domain: DuckDNS (`blurx.duckdns.org`) and `sslip.io` (IP-derived) are both
free, and [`FREE-HOSTING.md`](FREE-HOSTING.md) walks through both.

## Option E — Google Cloud Run (the `gcloud` CLI is already installed here)

If you have a Google Cloud project with billing enabled, Cloud Run gives you a
public `https://blurx-xxxx-uc.a.run.app` URL and scales to zero when idle
(you pay only for requests, and Google has a free tier).

```bash
gcloud auth login                      # the current login on this machine has expired
gcloud projects list
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

export PROJECT=$(gcloud projects list --format="value(projectId)" | head -1)
export IMAGE=gcr.io/$PROJECT/blurx

gcloud builds submit --tag $IMAGE .    # builds the Dockerfile for you
gcloud run deploy blurx \
  --image $IMAGE \
  --region asia-south1 \
  --port 8000 \
  --allow-unauthenticated \
  --min-instances 0 --max-instances 2 \
  --cpu 1 --memory 1Gi \
  --timeout 300 \
  --set-env-vars "BLURX_WEB_ACCESS_KEY=your-long-random-key,BLURX_WEB_HOST=0.0.0.0,BLURX_DATA_DIR=/tmp/blurx,BLURX_LOG_LEVEL=INFO"

gcloud run services describe blurx --region asia-south1 --format="value(status.url)"
```

Notes:

- `--min-instances 1` keeps the service warm 24/7 (it then costs a little every
  minute); `0` is free but the first request of an idle service waits.
- Cloud Run's filesystem is ephemeral — job results disappear on restart.
  Attach a volume (Filestore/GCS) if you want them to survive, and keep the
  license secret in your own configuration.
- `--allow-unauthenticated` makes the URL public; the
  `BLURX_WEB_ACCESS_KEY` still protects the workbench itself.

## Configuration for a hosted instance

| Variable | Purpose |
| --- | --- |
| `PORT` | HTTP port. Read automatically (Render/Fly/Heroku/Cloud Run). |
| `BLURX_DATA_DIR` | Where jobs, licenses and reports are stored (use a disk). |
| `BLURX_WEB_HOST` | `0.0.0.0` inside a container. |
| `BLURX_WEB_ACCESS_KEY` | Shared secret required to use the instance. |
| `BLURX_WEB_RATE_LIMIT_PER_MINUTE` | Per-IP analysis limit (`0` disables). |
| `BLURX_WEB_MAX_FILES` / `BLURX_WEB_MAX_UPLOAD_MB` | Free-tier limits. |
| `BLURX_WEB_PRO_MAX_FILES` / `BLURX_WEB_PRO_MAX_UPLOAD_MB` | Limits for Pro licenses. |
| `BLURX_BILLING_ENABLED` | `true` to enable Stripe Checkout. |
| `BLURX_BILLING_STRIPE_SECRET_KEY` | Stripe secret key (never commit it). |
| `BLURX_BILLING_STRIPE_WEBHOOK_SECRET` | Stripe webhook signing secret. |
| `BLURX_BILLING_PRO_AMOUNT_CENTS` | Price in the smallest currency unit. |
| `BLURX_BILLING_CURRENCY` | `usd`, `inr`, … |
| `BLURX_BILLING_SUPPORT_URL` | Where the "support this project" link points. |
| `BLURX_LOG_LEVEL` | `INFO` in production. |

## Keeping it healthy

- `GET /healthz` returns engine status, data-dir writability and the Tesseract
  version — point your host's health check at it.
- Job results expire after `BLURX_WEB_JOB_TTL_HOURS` (default 24) and are
  cleaned automatically.
- The license signing secret lives in `<data dir>/license.secret`; back up the
  data directory (or licenses stop validating after a wipe).
- Logs are structured; send them wherever you like
  (`BLURX_LOG_FILE=/data/blurx.log`).

## Upgrades

```bash
git pull
docker compose up -d --build   # or: fly deploy / Render redeploy
```

Render and Fly both redeploy automatically when the GitHub branch changes.
