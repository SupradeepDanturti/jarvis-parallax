# AetherDeck — Owner Monetization & Launch Playbook

An end-to-end, execution-ready playbook for shipping **AetherDeck Pro ($29 one-time)** and **Harness Cloud Pro ($19/mo)** — powered by Jarvis & Personal Agent Harness.

---

## 1. Generate the Production Ed25519 License Signing Keypair

AetherDeck Pro verifies license keys **100% offline** using Ed25519 asymmetric signatures. Only the **public key** ships inside the app; the **private key** stays strictly in your password manager and webhook secret store.

```powershell
# Run once on a trusted, offline-capable machine
.\.venv\Scripts\python.exe scripts/generate-license-key.py keygen
```

### Operational Rules
1. **Never commit the private key** (`ED25519_PRIVATE_KEY_B64`) to Git, CI logs, or PyInstaller artifacts.
2. Store the private key in:
   - Your password manager (1Password / Bitwarden) as a backup.
   - Your Cloudflare Worker / webhook secret store (`wrangler secret put AETHERDECK_ED25519_PRIVATE_KEY`).
3. Embed the **public key** (`ED25519_PUBLIC_KEY_B64`) into the app's license verification module before building release binaries.
4. Test minting and verifying a sample key locally before opening checkout:

```powershell
.\.venv\Scripts\python.exe scripts/generate-license-key.py issue --private-key-env AETHERDECK_ED25519_PRIVATE_KEY --email "test@example.com" --tier pro
```

---

## 2. Configure Payments & Webhook License Minting (Lemon Squeezy or Polar.sh)

Both **Lemon Squeezy** and **Polar.sh** act as Merchant of Record (they handle global VAT/sales tax, invoices, chargebacks, and refunds automatically).

### Products to Create
| Product | Price | Billing | Fulfillment |
| --- | --- | --- | --- |
| **AetherDeck Pro** | **$29 USD** | One-time | Signed Ed25519 offline license key + `AetherDeckSetup.exe` link |
| **Harness Cloud Pro** | **$19 USD** | Monthly recurring | Includes Pro desktop key + activates cloud harness seat |

### Webhook License Minting Flow
1. Deploy a tiny HTTPS webhook endpoint (Cloudflare Worker, Fly.io, or Railway) with environment secrets:
   - `WEBHOOK_SIGNING_SECRET` (from Lemon Squeezy / Polar dashboard)
   - `AETHERDECK_ED25519_PRIVATE_KEY` (base64 PKCS8/raw private key)
   - `RESEND_API_KEY` or `POSTMARK_API_KEY` (for transactional license delivery)
2. Subscribe to events:
   - **Lemon Squeezy:** `order_created`, `subscription_created`, `subscription_cancelled`, `order_refunded`
   - **Polar.sh:** `order.paid`, `subscription.active`, `subscription.revoked`
3. On each verified webhook (verify HMAC-SHA256 header first!):
   - Extract `order_id`, `customer_email`, and `variant_id`.
   - Mint a signed Ed25519 key payload `{ "product": "aetherdeck", "tier": "pro", "licenseId": order_id, "email": email, "issuedAt": iso_ts, "seats": 1 }` encoded as `ADPRO1.<payload_b64>.<sig_b64>`. (Legacy `JPPRO1` keys with `"product": "jarvis-parallax"` remain accepted for backward compatibility.)
   - Email the customer immediately with:
     - Their signed license key (`ADPRO1....`)
     - Direct download link to signed `AetherDeckSetup.exe`
     - 60-second Quick Start link (`https://supradeep.dev/aetherdeck#setup`)
     - Reply-to support address for the 30-day guarantee.
4. Enable the built-in **Affiliate Program** (set to **30% commission** on Pro and recurring 30% on Cloud) inside Lemon Squeezy / Polar so tech YouTubers and setup creators can sign up in one click.

---

## 3. Build & Code-Sign `AetherDeckSetup.exe`

Use the reproducible Windows build script to test, bundle, package, and Authenticode-sign the installer:

```powershell
# 1. Unsigned local verification build
.\scripts\build-installer.ps1 -Version "1.0.0"

# 2. Production signed build (EV/OV cert or Azure Trusted Signing thumbprint)
$env:AETHERDECK_SIGN_CERT = "YOUR_CERT_SHA1_THUMBPRINT"
.\scripts\build-installer.ps1 -Version "1.0.0"
```

### Code-Signing & SmartScreen Checklist
- **Recommended signing path:** **Azure Trusted Signing** ($9.99/mo for individual/org developers, instant SmartScreen reputation without waiting months or buying a $400 hardware USB token) or an OV/EV code-signing cert from DigiCert / Sectigo.
- Both `dist\AetherDeck\AetherDeck.exe` AND `dist\installer\AetherDeckSetup.exe` are signed with SHA-256 + RFC 3161 timestamp (`http://timestamp.digicert.com`).
- Verify signature before uploading:
  ```powershell
  Get-AuthenticodeSignature .\dist\installer\AetherDeckSetup.exe | Format-List Status, SignerCertificate, TimeStamperCertificate
  ```
- Publish `AetherDeckSetup.exe` and its `SHA256SUMS.txt` to **GitHub Releases** (and mirror on Cloudflare R2 for fast global downloads).

---

## 4. Deploy `docs/launch-site/` to Cloudflare Pages (`supradeep.dev`)

The landing page lives in `docs/launch-site/` and references real screenshots via `../screenshots/*.jpg`.

### Pre-Deploy Wiring
1. Open `docs/launch-site/app.js` and populate `CHECKOUT_CONFIG`:
   - `freeDownloadUrl` → GitHub Releases latest installer URL
   - `proCheckoutUrl` → Lemon Squeezy / Polar `$29` checkout URL
   - `cloudCheckoutUrl` → Lemon Squeezy / Polar `$19/mo` checkout URL
   - `waitlistEndpoint` → optional Cloudflare Worker capture endpoint
2. Verify JavaScript syntax:
   ```powershell
   node --check docs/launch-site/app.js
   ```

### Cloudflare Pages Deployment
Because `docs/launch-site/index.html` references `../screenshots/`, serve from `docs/` as the static root (or copy `docs/screenshots/` alongside during your build step):

- **Option A — Clean Cloudflare Pages build command (recommended for apex `aetherdeck.supradeep.dev` or `supradeep.dev`):**
  - Build command:
    ```bash
    mkdir -p _site/screenshots && cp -r docs/launch-site/* _site/ && cp -r docs/screenshots/* _site/screenshots/ && sed -i 's|\.\./screenshots/|./screenshots/|g' _site/index.html _site/app.js
    ```
  - Build output directory: `_site`
- **Option B — Serve `docs/` directly:**
  - Site lives at `https://supradeep.dev/launch-site/` and `../screenshots/` resolves natively with zero build step.
- Bind custom domain (`aetherdeck.supradeep.dev` or `supradeep.dev`) via Cloudflare DNS CNAME + Automatic HTTPS.

---

## 5. 30-Second Viral Demo Script

Shoot vertically (9:16 for YouTube Shorts / TikTok / Reels) AND horizontally (16:9 for Reddit / X / Product Hunt) in a dimly lit desk setup so the glowing black-hole UI pops off the tablet glass.

| Time | Visual Shot | Voiceover / On-Screen Caption |
| --- | --- | --- |
| **0:00–0:03** | Pick up a dusty old tablet on your desk; drop a red ✕ over a "$250 Stream Deck" price tag. | *"Stop paying $250 for a Stream Deck when you have an old tablet in a drawer."* |
| **0:03–0:09** | Double-click `AetherDeckSetup.exe` → scan the QR code on the tablet → tap **Approve** on PC. | *"Run one Windows installer, scan one QR code, and in 60 seconds it's a local HTTPS cockpit."* |
| **0:09–0:17** | Fast cuts on tablet: live CPU/GPU telemetry reacting, tap a Steam game poster to launch on PC, swipe to Split-Flap Clock & Spotify Now Playing. | *"Live NVIDIA thermals, your entire Steam & Epic library, split-flap clock, and tactile volume."* |
| **0:17–0:24** | Speak aloud: *"Jarvis, enter rest mode."* Desk monitors snap dark via DDC/CI; tablet fades into dim night clock. | *"Say 'Jarvis, enter rest mode' — your monitors sleep automatically, with a local AI voice alarm to wake you up."* |
| **0:24–0:30** | Pan back showing the full glowing battlestation + overlay `FREE / $29 PRO (ONE-TIME)` + URL. | *"100% local, zero telemetry, Free to try or $29 once forever. Link in bio."* |

---

## 6. Launch Distribution Checklist

### Day -3 to Day -1 (Pre-Launch Prep)
- [ ] Run full test suite (`pytest -q`) and `node --check docs/launch-site/app.js`.
- [ ] Build, sign, and test `AetherDeckSetup.exe` on a clean Windows 11 VM (verify zero-UAC install, tray launch, first-run `#setup`, and upgrade preserving `.state`).
- [ ] Complete a $1 live test transaction on Lemon Squeezy / Polar to confirm webhook minting + license email + offline activation inside the app.
- [ ] Record the 30-second demo video + 3 crisp desk photos showing the tablet beside your monitor.

### Launch Day Blitz
- [ ] **r/battlestations** — High-res evening desk photo showcasing the split-flap clock / Home HUD on your tablet; mention AetherDeck organically in the top comment with the free link.
- [ ] **r/pcgaming** — Focus on the auto-detected Steam/Epic/GOG/Riot game launcher + live NVIDIA GPU temperature cockpit without alt-tabbing.
- [ ] **r/selfhosted** — Highlight the architecture: local RSA-3072 HTTPS CA, Windows DPAPI secret sealing, zero cloud telemetry, and open-source Free core.
- [ ] **YouTube Shorts / TikTok / Instagram Reels** — Publish the 30-second viral demo clip with pinned comment linking to the landing page.
- [ ] **Product Hunt** — Launch at 12:01 AM PT with the 30-second video as gallery item #1, live screenshots from `docs/screenshots/`, and a founder comment offering a 20% launch-day code (`LAUNCH20`).

### Week 1–4 Growth Loop (30% Creator Affiliates)
- [ ] DM 25 desk-setup & PC-building creators (10k–250k subs on YouTube Shorts / TikTok / Instagram) with:
  1. A free complimentary Pro license key (`ADPRO1....`).
  2. Their direct **30% affiliate link** ($8.70 per $29 Pro sale + $5.70/mo recurring per Cloud Pro subscriber).
  3. A 2-sentence pitch: *"Your audience already owns an old iPad/Android tablet — turn it into a $29 AI Stream Deck killer."*
- [ ] Collect early buyer testimonials and embed top 3 desk photos onto `docs/launch-site/index.html`.
