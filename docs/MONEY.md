# Making money with BlurX

This is a practical, honest plan. It assumes you have **no money to spend
right now** and **no domain**, because both can wait until customers pay you.

## What you are actually selling

BlurX is a hosted workbench that restores text and source code from damaged
screenshots, and — crucially — it never fakes content. That honesty is the
differentiator: people restoring code from blurry screenshots will pay to avoid
fabricated characters.

Two products, both implemented in this repository:

| Product | What the customer gets | Your cost |
| --- | --- | --- |
| **Free tier** | Shared hosted instance, small uploads, rate limited | $0 on a free host |
| **Pro license** | Bigger uploads, more files per run, 5× the rate limit | ≈ $0–7/month of hosting |

The Pro license is a signed token (`blurx/billing.py`). It raises limits in the
web app. No database, no per-user accounts, no domain needed.

## The MIT licence and what Pro actually gates

BlurX itself is **MIT licensed** (see [`LICENSE`](../LICENSE)). That means
anyone may use, modify, self-host and even sell it, provided they keep the
copyright and permission notice. The paid product is not a different binary and
not a DRM scheme: it is a convenience licence for **your hosted instance**.

A valid Pro token only changes these per-request limits in the web app:

| Limit | Free tier | Pro |
| --- | --- | --- |
| Upload size per file | `web.max_upload_mb` (default 25 MB) | `web.pro_max_upload_mb` (default 60 MB) |
| Files per analysis | `web.max_files` (default 12) | `web.pro_max_files` (default 40) |
| Analysis rate limit | `web.rate_limit_per_minute` (default 20/min) | 5× that (default 100/min) |

Everything else is identical. The CLI (`blurx analyze`, `batch`, `doctor`) is
**not** gated at all: someone who clones the repository gets the full pipeline.
Pro is therefore a "pay for the hosted convenience" product, not a lock on the
OCR engine. Do not market it as feature-locked.

Two practical consequences:

- **You cannot technically stop someone from removing the gate.** The code is
  MIT and the license check is in Python. That is fine: the customer is paying
  for a running service, support and higher quotas, not for obfuscated code.
- **Keep the signing secret private.** `BLURX_BILLING_LICENSE_SECRET` (or the
  generated `license.secret` in the data directory) is all that stands between
  a user and a self-minted key. Rotating it invalidates every key already sold,
  so treat it like a database backup.

License keys are HMAC-SHA256 signed, carry an `issued` and `expires` timestamp,
and are rejected after expiry with a five-minute clock-skew allowance. They are
validated locally, so no network call is needed at request time.

## Path 1 — sell manually first (no Stripe, no setup, works today)

This is the fastest way to get your first rupee/dollar and needs nothing but
a payment method your customer already trusts.

### Built-in UPI QR (no Stripe, no company, no domain)

The web app can render a real UPI payment QR on `/pricing`. Add four lines to
`~/.config/blurx/blurx.env` and restart the service:

```
BLURX_BILLING_UPI_ID=yourname@okhdfcbank
BLURX_BILLING_PAYEE_NAME=Your Name
BLURX_BILLING_PRICE_INR=499
BLURX_BILLING_CONTACT_EMAIL=you@example.com
```

```bash
systemctl --user restart blurx
```

Open `/pricing`: the buyer scans the QR with GPay/PhonePe/Paytm, pays ₹499, and
sees your contact address. You receive the money directly in your bank account.
No gateway, no KYC-driven merchant account, no domain.

Then issue the key and store it so the buyer can self-claim:

```bash
.venv/bin/blurx license create \
    --email customer@example.com --days 30 --store
```

`--store` saves the key for that email. The buyer opens `/pricing`, enters the
same email under **Claim your license**, and copies the `BLRX1…` key into the
workbench. You can also just send the printed key yourself.

1. Customer pays you by **UPI / bank transfer** (or a PayPal/other link).
2. Mint a license with `--store` (above). Copy the printed key if you prefer to
   send it manually.
3. The customer pastes it into the **Pro license** field in the web UI. The
   badge flips to `PRO · 30 DAY(S) LEFT` and their limits increase.
4. Keep a copy of the key and the payment reference in your own records.

For repeatable monthly billing, use a **payment link** from a processor your
country supports (Razorpay Payment Links, PayPal.me, Stripe Payment Links,
Wise) and set `BLURX_BILLING_PAYMENT_LINK`. A payment link is a URL — no code,
no domain, no webhook.

## Path 2 — self-serve checkout (Stripe, optional)

When you want customers to buy without talking to you:

1. Create a Stripe account (identity + bank details required; check whether
   Stripe supports your country, and what entity details it needs).
2. Copy the secret key into the host's environment:

   ```
   BLURX_BILLING_ENABLED=true
   BLURX_BILLING_STRIPE_SECRET_KEY=sk_live_...
   BLURX_BILLING_STRIPE_WEBHOOK_SECRET=whsec_...
   BLURX_BILLING_PRO_AMOUNT_CENTS=999
   BLURX_BILLING_CURRENCY=usd
   ```

3. Point a Stripe webhook at `https://your-host/api/billing/webhook` and
   subscribe to `checkout.session.completed`.
4. The app creates a Checkout session, the webhook mints the license, and the
   customer claims it with the email they paid with (`claim a license` link in
   the footer).

Stripe is optional: BlurX never calls Stripe unless you enable it, and the
code path is a no-op without a secret key.

## Path 3 — tips without any payment account

- **GitHub Sponsors** — add the link to `BLURX_BILLING_SUPPORT_URL` (it
  defaults to `https://github.com/sponsors/Venu-exe`). GitHub handles payouts
  where the program is available; no domain, no code.
- **Buy-me-a-coffee / Ko-fi style links** — same idea, a URL in the footer.
- **Free users stay free.** The public instance is your demo and your funnel.

## Pricing that works with zero capital

Start with prices that cover hosting and leave margin:

| Plan | Price | Rationale |
| --- | --- | --- |
| Free | ₹0 | Acquisition. Limited uploads and rate limit. |
| Pro 30 days | ₹199–₹499 (or $9–$15) | One-off, no subscription friction. |
| Pro 1 year | ₹1,499–₹2,499 | Best cash-flow-per-sale; customers hate subscriptions more than price. |
| Team / API | ₹2,999+/month | Only when you have an actual API consumer. |

Also consider selling **offline**: run BlurX as a desktop tool for teams and
charge for a commercial licence. The code runs fully offline with no hosted
dependency, so a "BlurX for Teams" licence (gitignored private fork + support)
is a real product line.

## Costs you can avoid today

| Item | Free option | Paid option (only when revenue exists) |
| --- | --- | --- |
| Hosting | Render/Fly/HF free tier (sleeps when idle) | Render Starter ≈ $7/month |
| Domain | `*.onrender.com` / `*.fly.dev` / `*.hf.space` | ≈ $10/year, optional |
| Database | None needed (file-based licenses) | — |
| Payment processing | Manual UPI + payment link | Stripe (2.9% + 30¢ per transaction) |
| Email | Customer sends you the key manually | Any SMTP provider (~$0–5/month) |
| OCR engine | Tesseract, installed in the image | — |
| AI suggestions | Local heuristics / local Ollama | Paid APIs would break the "no paid API" promise |

## Practical checklist for week one

1. Deploy the free instance (see `docs/DEPLOY.md`).
2. Set `BLURX_WEB_ACCESS_KEY` so strangers cannot burn your CPU.
3. Put your GitHub Sponsors or payment link in `BLURX_BILLING_SUPPORT_URL`.
4. Post the link on LinkedIn, X/Twitter, Reddit (r/forhire, r/devops) and in
   the communities where people post blurry screenshots of code.
5. When someone says "how much?", quote the Pro price above and mint the key
   by hand.
6. Only after the first few sales: move to a paid always-on host, buy a domain
   if you want it, and automate checkout with Stripe.

## Legal and tax reality check

- Selling software as an individual is possible in most countries, but you
  normally need to register a business (or use a sole proprietorship) and
  declare the income. Rules differ per country — talk to a local accountant
  before handling real money.
- Keep invoices/receipts for every payment and a record of the license you
  issued (the email plus expiry is enough).
- The software is MIT licensed, so you may sell it and even modify it. If you
  offer hosted service, the MIT licence does not require you to share your
  hosting account or keys.
- Never claim BlurX "recovers deleted text". It recovers what is in the
  pixels; that honesty is also what makes the product sellable.
