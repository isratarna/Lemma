# Deploying Lemma

```
browser ──► Vercel (web/, Next.js) ──HTTPS + Bearer token──► Fly.io app "lemma-api"
                │                                              ├─ web:    uvicorn (stops when idle)
                └── Supabase Auth (sign-in, tokens)             └─ worker: python -m app.worker
                                                                      (LibreOffice, OCR, AI jobs)
Supabase: Postgres + pgvector (data, job queue) · Storage bucket (uploads) · Auth (JWKS)
Optional: a separate sandbox host running Docker + gVisor for the answer verifier
```

The API and the worker are the same image (`api/Dockerfile`) with different commands.
They share nothing but Postgres and the storage bucket, so each can be scaled or
restarted on its own.

## Why Fly.io rather than Render

`api/fly.toml` was chosen over a `render.yaml`:

- **Web and worker in one config.** Fly process groups run both from one image and one
  deploy. On Render the worker is a separate service.
- **Cost of the worker.** Render has no free background workers (the cheapest is a paid
  instance), and free Render web services sleep and can't run the worker. On Fly a
  1 GB worker costs a few dollars a month, and the web machine stops when idle, so it
  costs almost nothing at low traffic.
- **Migrations on release.** `release_command = "alembic upgrade head"` runs once per
  deploy, before new machines take traffic. Render's equivalent pre-deploy command is
  only on paid plans.
- **Memory for LibreOffice.** The worker gets 1 GB while the web process stays at 512 MB.

The catch is that Fly has no permanent free tier for new accounts, so expect a small
monthly bill (see [Cost](#cost-at-small-scale)). If you need $0, run the API on a free
Render web service with `INLINE_JOBS=true` and no separate worker. That's fine for a
demo, but jobs then die with the instance when it sleeps.

## Accounts you need

| Account | For | Required? |
|---|---|---|
| [Supabase](https://supabase.com) | Postgres + pgvector, file storage, sign-in | yes |
| [Fly.io](https://fly.io) | the API and the worker | yes (or Render, see above) |
| [Vercel](https://vercel.com) | the Next.js frontend | yes |
| [Anthropic](https://console.anthropic.com) | Claude: OCR, topics, notes, quizzes | yes for real output (without it, the free backends or the placeholder fake model) |
| [Voyage AI](https://www.voyageai.com) | better search embeddings | optional (default: local hashed vectors) |
| Free model backends: [Google AI Studio](https://aistudio.google.com) (Gemini), [Groq](https://console.groq.com), [OpenRouter](https://openrouter.ai), [GitHub Models](https://github.com/marketplace/models) | the free tier (`AI_BACKENDS`) | optional |
| A small Linux VM (any provider) | the verifier sandbox host | optional (otherwise `VERIFIER_ENABLED=false`) |

## Step by step

### 0. Before the first deploy (code)

- `app/main.py` must build its storage with `make_storage(settings)` from
  `app.storage_supabase`, not `LocalStorage(...)`. The worker already does this through
  `build_services`. Without it the API writes uploads to its own disk, and the worker
  can't find them.
- `app/main.py` must mount `app.auth.router.router`, which serves `GET /me`.
- Run `pytest` and `ruff check .` in `api/`, and `npm run lint && npm run typecheck &&
  npm test` in `web/`. CI runs the same checks.

### 1. Supabase

1. Create a project. Pick the region closest to where Fly will run. Save the database
   password.
2. **Database URL:** go to *Project Settings → Database → Connection string*. Use the
   **session pooler** (port 5432) or the direct connection, and write it with the psycopg
   driver:
   `postgresql+psycopg://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres?sslmode=require`.
   Don't use the transaction pooler (port 6543). psycopg's prepared statements and the
   worker's `SELECT ... FOR UPDATE SKIP LOCKED` claims need a real session.
3. **pgvector:** the first migration runs `CREATE EXTENSION IF NOT EXISTS vector`. If
   your role can't create extensions, enable `vector` under *Database → Extensions*
   first.
4. **Storage:** create a **private** bucket named `documents` (or set
   `SUPABASE_STORAGE_BUCKET`). The API uses the service-role key server side. The browser
   never talks to the bucket, so no storage policies are needed.
5. **Auth:**
   - *Authentication → Providers:* enable email, plus any OAuth providers you list in
     `NEXT_PUBLIC_SUPABASE_OAUTH_PROVIDERS`.
   - *Authentication → URL configuration:* set the Site URL to your Vercel URL, and add
     redirect URLs for it (and for preview deployments if you use them, e.g.
     `https://*-<team>.vercel.app/**`).
   - Signing keys: new projects sign tokens with asymmetric keys, which the API reads
     from `https://<ref>.supabase.co/auth/v1/.well-known/jwks.json`. Nothing to copy. On
     an older project still using the shared HS256 secret, copy it to
     `SUPABASE_JWT_SECRET`, or migrate the project to signing keys.
6. **Keys:** under *Project Settings → API keys*, copy:
   - the publishable key (`sb_publishable_...`, or the legacy anon key) for the web app;
   - the secret / service-role key for the API (`SUPABASE_SERVICE_ROLE_KEY`). Never put
     the secret key in a `NEXT_PUBLIC_*` variable.

### 2. Fly.io (API + worker)

```bash
cd api
fly auth login
fly apps create lemma-api                 # or edit `app` in fly.toml
fly secrets set \
  DATABASE_URL='postgresql+psycopg://postgres.<ref>:<pw>@aws-0-<region>.pooler.supabase.com:5432/postgres?sslmode=require' \
  SUPABASE_URL='https://<ref>.supabase.co' \
  SUPABASE_SERVICE_ROLE_KEY='<secret key>' \
  CORS_ORIGINS='["https://<your-app>.vercel.app"]' \
  ANTHROPIC_API_KEY='sk-ant-...'
# optional: VOYAGE_API_KEY, AI_BACKENDS + backend keys, DEMO_COURSE_IDS, DOCKER_* (sandbox)
fly deploy --ha=false                     # one web + one worker machine
fly scale count web=1 worker=1            # if a deploy created more
fly logs                                  # watch the release command, web and worker
curl https://lemma-api.fly.dev/health     # {"status":"ok"}
```

- `fly.toml` already sets `ENVIRONMENT=production`, `AUTH_MODE=supabase`,
  `INLINE_JOBS=false`, `STORAGE_BACKEND=supabase` and `VERIFIER_SANDBOX=docker`.
  `ENVIRONMENT=production` refuses to start with dev auth or SQLite.
- Migrations: `release_command` runs `alembic upgrade head` on every deploy. A failed
  migration aborts the deploy, and the old machines keep serving.
- Until a sandbox host exists, also run `fly secrets set VERIFIER_ENABLED=false`. Never
  switch production to `VERIFIER_SANDBOX=local`.
- More workers: `fly scale count worker=2`. Claims are safe with any number of workers.

### 3. Vercel (web)

1. Import the GitHub repo and set **Root Directory** to `web`. Vercel detects Next.js.
   Set the Node.js version to 24 (*Settings → General*).
2. Environment variables (Production, and Preview if you want previews to work):

   | Variable | Value |
   |---|---|
   | `NEXT_PUBLIC_API_URL` | `https://lemma-api.fly.dev` (no trailing slash) |
   | `NEXT_PUBLIC_SUPABASE_URL` | `https://<ref>.supabase.co` |
   | `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | `sb_publishable_...` (or `NEXT_PUBLIC_SUPABASE_ANON_KEY` with the legacy anon key) |
   | `NEXT_PUBLIC_SUPABASE_OAUTH_PROVIDERS` | optional, e.g. `google,github` |

   `NEXT_PUBLIC_*` values are inlined at build time, so redeploy after changing them.
   With no Supabase variables the web app runs in dev mode: no login and no auth header.
   That only works against an API with `AUTH_MODE=dev`, so never in production.
3. Deploy, then put the production URL in the API's `CORS_ORIGINS` (a JSON list) and in
   Supabase's Site URL. Preview URLs change per deployment and aren't in `CORS_ORIGINS`.
   Either add the ones you need, or point previews at a separate staging API.
4. The build runs `scripts/copy-pdfjs-assets.mjs` (the pre-build step) to copy the pdf.js
   worker into `public/`. No extra config is needed.

### 4. Public demo (optional)

1. Sign in, create the demo course and upload its decks. Wait until they're `ready` and
   the study notes are generated.
2. Set `DEMO_COURSE_IDS=<course uuid>` (`fly secrets set ...`). Anyone can now read that
   course without signing in, and nobody can change it, the owner included. To edit it
   later, remove the id, make the change, then add the id back.

### 5. Verifier sandbox (optional, recommended before relying on answer checking)

The answer verifier runs code written by an LLM from untrusted input, so it must run in
`VERIFIER_SANDBOX=docker` mode, one `docker run --rm --network none --read-only ...` per
check. **Never give the API or worker machine the Docker socket**, and never mount
`/var/run/docker.sock` into any container. Docker daemon access is root on that host,
and a prompt-injected program that escaped would own the API, its secrets and the
database credentials. Fly machines can't safely provide this anyway. Instead:

- **Separate sandbox host (recommended):** a small VM that runs only `dockerd`, ideally
  with gVisor (`runsc`) as the runtime. Build the image there:
  `docker build -t lemma-verifier:1 api/sandbox/`. Expose the daemon only over TLS with
  client certificates (`dockerd --tlsverify ...`), only to your Fly organisation's private
  network (Fly WireGuard or another private link), never to the public internet. Then
  set these on the Fly app:
  - `DOCKER_HOST=tcp://<sandbox>:2376`, `DOCKER_TLS_VERIFY=1` and `DOCKER_CERT_PATH` (the
    client cert, key and CA, e.g. written from secrets with fly.toml `[[files]]`);
  - `VERIFIER_DOCKER_RUNTIME=runsc` if the host has gVisor.

  The image ships the docker CLI for exactly this, and the sandbox passes the program on
  stdin, so a remote daemon works. Treat the sandbox host as disposable: no secrets, no
  data, and rebuild it if in doubt.
- **Why gVisor:** with `runsc` each check runs on a user-space kernel, so a container
  escape needs a gVisor bug as well as a Docker one. Use it on the sandbox host whenever
  you can. It does not make it safe to give the API host a Docker socket.
- **Not ready yet:** `VERIFIER_ENABLED=false`. Answers then go unverified, which is the
  "verifier off" arm, rather than running in the best-effort local sandbox.

## Environment variables

API and worker (both read the same settings; `api/.env.production.example` is a
template). Defaults are for local development.

| Variable | Production value | Default / notes |
|---|---|---|
| `ENVIRONMENT` | `production` | `development`. `production` refuses `AUTH_MODE=dev` and SQLite |
| `DATABASE_URL` | Supabase session pooler URL (`postgresql+psycopg://...`) | `sqlite:///api/dev.db` |
| `CORS_ORIGINS` | `["https://<app>.vercel.app"]` (JSON list) | `["http://localhost:3000"]` |
| `INLINE_JOBS` | `false` | `true` (jobs run inside the API process) |
| `JOB_MAX_ATTEMPTS` / `JOB_RETRY_BASE_SECONDS` / `JOB_LEASE_SECONDS` | defaults | 3 / 5 / 600 |
| `AUTH_MODE` | `supabase` | `dev` |
| `SUPABASE_URL` | `https://<ref>.supabase.co` | required for Supabase auth and storage |
| `SUPABASE_JWT_SECRET` | only for legacy HS256 projects | unset |
| `SUPABASE_JWT_AUDIENCE` / `SUPABASE_JWT_ISSUER` | defaults | `authenticated` / `{SUPABASE_URL}/auth/v1` |
| `AUTH_LEEWAY_SECONDS`, `AUTH_JWKS_CACHE_SECONDS`, `AUTH_JWKS_MIN_REFRESH_SECONDS`, `AUTH_JWKS_TIMEOUT_SECONDS` | defaults | 10, 600, 30, 5 |
| `DEMO_COURSE_IDS` | demo course UUIDs | empty |
| `DEMO_ONLY` | `true` for Plan B single-VM locked demo | `false`. Blocks course creation, document uploads and persistent writes even when signed in; keeps reads and stateless `/verify-answer` & `/note-check/preview` active |
| `AI_DAILY_SPEND_CAP_USD` / `AI_DAILY_CALL_CAP` | e.g. `5.0` / `500` | unset (UTC daily caps alongside all-time `AI_SPEND_CAP_USD` / `AI_CALL_CAP`) |
| `AI_RATE_LIMIT_PER_MINUTE` / `AI_RATE_LIMIT_PER_HOUR` | `30` / `200` | per-IP sliding-window limit on AI/token-spending HTTP endpoints (`0` disables) |
| `DEV_USER_EMAIL` | unused in production | `dev@lemma.local` |
| `STORAGE_BACKEND` | `supabase` | `local` |
| `SUPABASE_SERVICE_ROLE_KEY` | secret key (server only) | required for `supabase` storage |
| `SUPABASE_STORAGE_BUCKET` | `documents` | `documents` |
| `STORAGE_DIR` | unused with Supabase storage | `api/storage` (`/data/storage` in the image) |
| `MAX_UPLOAD_BYTES` / `MAX_JSON_BODY_BYTES` | defaults | 50 MB / 2 MB |
| `ANTHROPIC_API_KEY` | your key | unset: free backends if `AI_BACKENDS` is set, else the fake model |
| `AI_PROVIDER` | usually unset | `claude`, `openai_compat` or `fake` |
| `AI_MODEL_SMART` / `AI_MODEL_FAST` | defaults | `claude-sonnet-5-5` / `claude-haiku-5-5` |
| `AI_MAX_RETRIES` / `AI_TIMEOUT_SECONDS` / `AI_SERVER_FALLBACKS` | defaults | 4 / 120 / `false` |
| `AI_BACKENDS` | e.g. `gemini,groq,openrouter` for the free tier | empty. Options: `gemini`, `groq`, `openrouter`, `github`, `ollama` |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GITHUB_TOKEN` | per backend | a backend without its key is skipped |
| `OLLAMA_BASE_URL` | not used in production | `http://localhost:11434/v1` |
| `AI_BACKEND_MODELS` | JSON overrides; check current free model names | `{}` |
| `VOYAGE_API_KEY` / `EMBEDDER` / `VOYAGE_MODEL` | optional | local hashed vectors / `voyage-3.5` |
| `OCR_MIN_CHARS` / `OCR_DPI` | defaults | 12 / 150 |
| `PPTX_CONVERTER` / `SOFFICE_BINARY` / `PPTX_CONVERT_TIMEOUT_SECONDS` | defaults | `soffice` / `soffice` / 180 |
| `VERIFIER_ENABLED` | `false` until a sandbox host exists | `true` |
| `VERIFIER_INDEPENDENT_CHECK` | optional | `false` |
| `VERIFIER_SANDBOX` | `docker` | `local` (development only) |
| `VERIFIER_DOCKER_IMAGE`, `VERIFIER_DOCKER_RUNTIME` (`runsc`), `VERIFIER_DOCKER_CPUS`, `VERIFIER_DOCKER_PIDS_LIMIT`, `VERIFIER_TIMEOUT_S`, `VERIFIER_MEM_MB` | see `api/app/verifier/README.md` | `lemma-verifier:1`, none, 1, 64, 10, 512 |
| `DOCKER_HOST`, `DOCKER_TLS_VERIFY`, `DOCKER_CERT_PATH` | the remote sandbox daemon | unset |
| `PORT` / `WEB_CONCURRENCY` | `8000` / `1` (raise on bigger machines) | uvicorn |

Web (Vercel): `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`,
`NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` (or `NEXT_PUBLIC_SUPABASE_ANON_KEY`),
`NEXT_PUBLIC_SUPABASE_OAUTH_PROVIDERS`.

## Cost at small scale

These are rough monthly estimates for a demo or a class of up to about 100 students. Check
current prices before you rely on them, because free tiers and prices change.

| Item | Plan | About |
|---|---|---|
| Vercel | Hobby (personal, non-commercial use) | $0 (Pro is $20 per seat if this becomes commercial) |
| Supabase | Free: 500 MB database, 1 GB storage, 50k monthly users; pauses after a week without activity | $0 (Pro is $25 when you need no pausing, backups or more space) |
| Fly.io web | shared-cpu-1x, 512 MB, stops when idle | $0–3 |
| Fly.io worker | shared-cpu-1x, 1 GB, always on | about $6 |
| Sandbox host | smallest VM at a budget provider | $4–6 (or $0 with the verifier off) |
| Claude | ingest + topics + notes, cached per slide | about $0.50–3 per course processed, then cents per student for quizzes and grading |
| Voyage | embeddings | usually inside the free token allowance at this size |
| Free backends | Gemini / Groq / OpenRouter / GitHub Models | $0, rate limited |

**Total: about $6–15 a month in infrastructure, plus AI usage.** That's about $10–30 for a
few courses on Claude, or close to $0 on the free backends. Every AI call is in the
`llm_calls` ledger (`GET /courses/{id}/usage`), so actual spend is easy to watch.

## Local full stack

```bash
docker compose up --build    # Postgres + pgvector, migrations, API :8000, worker, web :3000
```

This mirrors production (Postgres, a separate worker, LibreOffice in the image) with dev
login and local file storage on a shared volume. Put AI keys in `api/.env`.

## CI

`.github/workflows/ci.yml` runs three jobs on every push to `main` and every PR:

- **api:** `ruff check`, `ruff format --check` and `pytest` on SQLite.
- **api-postgres:** a `pgvector/pgvector:pg17` service, `alembic upgrade head`,
  `downgrade base` and `upgrade head` again, then `pytest` with
  `DATABASE_URL=postgresql+psycopg://.../lemma_test`. The fixtures rebuild the schema once
  and empty the tables before each test. The database name must contain `test`. This is
  the only job that exercises the SKIP LOCKED claims and pgvector search
  (`tests/test_postgres.py`) and real LibreOffice conversion (`tests/test_pptx.py`).
- **web:** `npm ci`, lint, typecheck, unit tests and a production build.

No job needs secrets or network access beyond installing packages.

To run the Postgres suite locally:

```bash
docker compose up -d db
docker compose exec db createdb -U lemma lemma_test
cd api && TEST_DATABASE_URL=postgresql+psycopg://lemma:lemma@localhost:5432/lemma_test pytest
```

## Launch checklist

- [ ] `app/main.py` uses `make_storage(settings)` and mounts the auth router (step 0).
- [ ] CI is green on all three jobs, including api-postgres.
- [ ] Supabase: the `documents` bucket is **private**, `vector` is enabled, and the Site
      URL and redirect URLs point at the Vercel domain.
- [ ] Fly: `fly secrets list` shows `DATABASE_URL`, `SUPABASE_URL`,
      `SUPABASE_SERVICE_ROLE_KEY`, `CORS_ORIGINS` and the AI key(s).
      `ENVIRONMENT=production` is set, and the app refuses to start with dev auth.
- [ ] The release command ran: `fly logs` shows `alembic upgrade head`, and the worker
      logs `Worker ... started`.
- [ ] `curl https://<api>/health` returns ok. `curl https://<api>/courses` returns 401 with
      `WWW-Authenticate: Bearer`, so dev auth is off.
- [ ] Vercel: `NEXT_PUBLIC_API_URL` and the Supabase variables are set. The secret key is
      not in any `NEXT_PUBLIC_*` variable.
- [ ] Sign up, sign in, create a course, upload a PDF and a `.pptx`, and watch both reach
      `ready`. Open the reader, write a margin note and reload.
- [ ] A second account can't see the first account's course (404).
- [ ] The verifier is either on a separate sandbox host (`VERIFIER_SANDBOX=docker` plus
      `DOCKER_HOST`) or turned off with `VERIFIER_ENABLED=false`. Nothing has the Docker
      socket, and `ENVIRONMENT=production` refuses to boot with `VERIFIER_SANDBOX=local`.
- [ ] Public guardrails set: `AI_DAILY_SPEND_CAP_USD`, `AI_DAILY_CALL_CAP`, and
      `AI_RATE_LIMIT_PER_MINUTE`/`HOUR` are configured (plus `DEMO_ONLY=true` on a Plan B
      single-VM `docker-compose.yml` deployment with uploads blocked).
- [ ] Demo: `DEMO_COURSE_IDS` is set. Logged out, the demo course opens. Any edit attempt
      returns 403.
- [ ] Budget alerts are set in the Anthropic console and on Fly. If you use the free
      backends, students are told their slides go to a free tier that may train on them.
- [ ] Backups: Supabase Pro (daily backups), or a scheduled `pg_dump` while on the free
      plan.
