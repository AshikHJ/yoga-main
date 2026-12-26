# KI.AI — Supabase PostgreSQL Setup Guide

This guide explains how to connect KI.AI to a real free **Supabase PostgreSQL** database for local verification and Render deployment without storing credentials in Git.

## 1. Create a Free Supabase Project
1. Sign in at `https://supabase.com/dashboard` and click **New Project**.
2. Choose an organization, enter a project name (e.g., `ki-ai-yoga`), generate a strong **Database Password** (save it in your password manager), and pick your nearest region.
3. Wait ~1–2 minutes for PostgreSQL provisioning to finish.

## 2. Copy the PostgreSQL Connection String
1. Click **Connect** at the top of your Supabase project dashboard (or go to **Project Settings -> Database**).
2. Select **URI** under **Session Pooler** (port `5432`, IPv4-compatible for Render and local machines) or **Transaction Pooler** (port `6543`).
3. Copy the URI and replace `[YOUR-PASSWORD]` with your database password. Example format:
   ```text
   postgresql://postgres.<PROJECT_REF>:<YOUR_DB_PASSWORD>@aws-0-<REGION>.pooler.supabase.com:5432/postgres?sslmode=require
   ```
   > `database/db_adapter.py` automatically normalizes `postgres://` to `postgresql://` and enforces `?sslmode=require` for all remote hosts. Never place Supabase credentials or `service_role` keys in frontend JavaScript or commit `.env` to Git.

## 3. Configure Environment Variables

### Local Development (`.env`)
Keep `.env` out of Git (`.gitignore` already excludes `.env`, `*.db`, `database/backups/`):
```env
DATABASE_URL=postgresql://postgres.<PROJECT_REF>:<YOUR_DB_PASSWORD>@aws-0-<REGION>.pooler.supabase.com:5432/postgres?sslmode=require
KI_AI_DEMO_MODE=false
SECRET_KEY=<generate with: python3 -c "import secrets; print(secrets.token_urlsafe(48))">
```
Run database schema & migrations against Supabase:
```bash
python3 -m database.migrations
```
Create your real administrator account interactively (no default password exists):
```bash
python3 scripts/create_admin.py
```

### Render Production Dashboard
Set these environment variables inside your Render Web Service (`render.yaml` keeps secrets unsynced intentionally):
- `FLASK_ENV=production`
- `REQUIRE_POSTGRES=true`
- `SHARED_RATE_LIMIT=true`
- `FORCE_HTTPS=true`
- `CSRF_STRICT=true`
- `KI_AI_DEMO_MODE=false`
- `DATABASE_URL=<your Supabase Session Pooler URI with ?sslmode=require>`
- `SECRET_KEY=<cryptographically generated secret>`
- `ALLOWED_ORIGINS=https://your-domain.onrender.com`
- Optional: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` (for real email verification and password reset delivery)
- Optional: `GEMINI_API_KEY` or `OPENAI_API_KEY` (for live Kiki AI streaming)

> In production (`FLASK_ENV=production` or `REQUIRE_POSTGRES=true`), KI.AI fails fast on startup if `DATABASE_URL` is missing or unreachable — it never silently falls back to SQLite.
