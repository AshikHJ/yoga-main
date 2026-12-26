# Cloudflare WAF, DNS, HTTPS & Origin Protection Blueprint for KI.AI

> **Deployment Status:** **EXTERNAL CONFIGURATION REQUIRED (NOT YET ACTIVE)**. Do not claim Cloudflare WAF protection is active until DNS, TLS, and WAF rules are applied and verified in your Cloudflare dashboard.

## 1. Domain, DNS & HTTPS Setup
1. Add your custom domain (e.g. `app.ki-ai.yoga`) in Cloudflare DNS pointing via **Proxied (`Orange Cloud`)** `CNAME` to your Render service hostname (`ki-ai-yoga-coach.onrender.com`).
2. Set SSL/TLS encryption mode to **Full (Strict)** with **Always Use HTTPS**, **Automatic HTTPS Rewrites**, and **Minimum TLS Version = TLS 1.2** (prefer TLS 1.3).
3. In Render Environment Variables, set `FORCE_HTTPS=true`, `CSRF_STRICT=true`, and `ALLOWED_ORIGINS=https://app.ki-ai.yoga`.

## 2. Managed WAF & Security Rules
- Enable **Cloudflare Managed Ruleset** and **Cloudflare OWASP Core Ruleset** (blocking SQLi, XSS, path traversal, and protocol attacks at the edge before traffic reaches Gunicorn).
- Enable **Bot Fight Mode** / Super Bot Fight Mode on high-risk endpoints (`/api/login`, `/api/register`, `/api/auth/*`, `/api/teachers/apply`).

## 3. Edge Rate-Limiting Rules (Complements Backend DB-Backed RateLimiter)
| Scope / Path | Method | Threshold | Action |
| :--- | :--- | :--- | :--- |
| `/api/login`, `/api/auth/forgot-password`, `/api/auth/reset-password` | `POST` | 10 req / 1 min per IP | Managed Challenge / Block 5m |
| `/api/register`, `/api/teachers/apply` | `POST` | 5 req / 5 min per IP | Block 15m |
| `/api/kiki/chat/stream` | `POST` | 25 req / 1 min per IP | Block 2m |
| `/api/uploads/image`, `/api/teachers/certification` | `POST` | 10 req / 5 min per IP | Block 10m |

## 4. Origin Protection (Prevent Bypass of Cloudflare)
- Restrict direct traffic to Render origin where supported using **Authenticated Origin Pulls** (mTLS client certificates) or Render private networking / custom shared origin header verified at reverse proxy.
- Note: `security/middleware.py` extracts `CF-Connecting-IP` safely when proxied through Cloudflare.

## 5. Verification Checklist Before Marking Active
- [ ] DNS CNAME resolves to Cloudflare edge IPs (`dig +short app.ki-ai.yoga`).
- [ ] Direct `curl -I https://app.ki-ai.yoga/healthz` returns `server: cloudflare`, `strict-transport-security`, and `content-security-policy`.
- [ ] Trigger test WAF block rule cleanly on staging subdomain and confirm Cloudflare Security Events log displays blocked trace.
