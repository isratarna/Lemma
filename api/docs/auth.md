# Auth and the public demo

Code: `app/auth/` (token checks, user upsert, access context, `GET /me`) and `app/deps.py`
(the FastAPI dependency and the access-checked lookups). Tests: `tests/test_auth.py`.

## Modes (`AUTH_MODE`)

| Mode | What a request needs | Who it is |
|---|---|---|
| `dev` (default) | nothing; any `Authorization` header is ignored | the single dev user `DEV_USER_EMAIL`, created at startup |
| `supabase` | `Authorization: Bearer <Supabase access token>` | the `users` row whose `id` is the token's `sub`, created on first sight |

`ENVIRONMENT=production` refuses to start with `AUTH_MODE=dev` or a SQLite database.

### Token checks (`app/auth/tokens.py`)

- Asymmetric tokens (RS256, ES256, EdDSA) are checked against the project's JWKS at
  `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`. The token's `kid` picks the key, and the
  token's `alg` must match that key's algorithm.
- HS256 tokens are accepted only when `SUPABASE_JWT_SECRET` is set (older projects that
  still use the shared secret). `alg: none` and anything else is rejected.
- `aud` must be `SUPABASE_JWT_AUDIENCE` (`authenticated`). `iss` must be
  `SUPABASE_JWT_ISSUER`, or `{SUPABASE_URL}/auth/v1` by default. `exp` is required, with
  `AUTH_LEEWAY_SECONDS` (10) of clock skew. `sub` must be a UUID.
- The JWKS is cached for `AUTH_JWKS_CACHE_SECONDS` (600). An unknown `kid` (key rotation)
  refetches it, but at most once per `AUTH_JWKS_MIN_REFRESH_SECONDS` (30), so random kids
  can't flood Supabase. A failed refresh keeps the cached keys.

### Responses

| Situation | Status | Body / headers |
|---|---|---|
| No `Authorization` header | 401 | `{"detail": "Not authenticated"}`, `WWW-Authenticate: Bearer realm="lemma"` |
| Not `Bearer <token>` | 401 | `error="invalid_request"` in `WWW-Authenticate` |
| Bad, expired, wrong `aud`/`iss`, unknown key | 401 | `error="invalid_token", error_description="<detail>"` |
| JWKS unreachable and nothing cached | 503 | `{"detail": "Sign-in is temporarily unavailable; try again shortly."}` |
| Write to a demo course | 403 | `{"detail": "This is a read-only demo course. ..."}` |
| Someone else's resource | 404 (401 for an anonymous visitor) | never revealed |

Every one of these keeps its CORS headers: they are raised from dependencies, inside
`CORSMiddleware`. Preflight `OPTIONS` requests never need a token.

The frontend should send `Authorization: Bearer ${session.access_token}` from
`supabase.auth.getSession()` on every API call, including the PDF fetch from
`GET /documents/{id}/file` (pdf.js `httpHeaders`). On a 401 it should refresh the session
once and retry, then send the user to sign in.

### Users (`app/auth/users.py`)

`users.id` is the token's `sub`, so no mapping table is needed. The email comes from the
token, lowercased. When the token has no email (phone sign-in), or the email already
belongs to another row, the row gets the placeholder `<sub>@users.lemma.invalid`. A new
identity is never merged into an existing row, since that would hand one person's courses
to another. A later email change in Supabase is followed unless the new address is taken.

## Public demo (`DEMO_COURSE_IDS`)

A comma-separated or JSON list of course UUIDs.

- **Reads:** any GET or HEAD may read a demo course and everything in it, with or without
  a token. That covers the course, its documents and PDFs, slides, margin notes, topics,
  study notes, coverage and search.
- **Writes:** every other method on a demo course is 403, for everyone, the owner
  included. That covers uploads, note saves, re-ingest, topic rebuilds and study-note
  generation, so nobody can spend AI budget on the demo. To change the demo, remove its
  id from `DEMO_COURSE_IDS`, edit it, then add it back.
- **Anonymous visitors** (no header, at least one demo id set) get a transient user that
  owns nothing and is never stored. `GET /courses` is `[]` for them, so the frontend
  should take the demo ids from `GET /me`. Any other course or document is 401 (whether or
  not it exists), and so is a write that isn't aimed at a demo course. Jobs are only
  visible to the user who started them.
- With no demo ids set, a request without a token is 401, as usual.
- `GET /me` returns `{id, email, anonymous, auth_mode, demo_course_ids}`, with `id` and
  `email` null for an anonymous visitor.

This also works in `AUTH_MODE=dev`: the dev user can read a demo course owned by someone
else, but can't change it.

## How routers use the access helpers

Every rule lives in `app/deps.py`, so a new router gets auth, per-user scoping, demo reads
and the demo write ban by following four rules.

1. **Take `user: CurrentUser`.** It is a `User` with an access context attached: who
   is asking, whether the method is a read, and the demo ids. Never read the
   `Authorization` header yourself.

2. **Load the course or document with `get_owned_course(db, user, course_id)` or
   `get_owned_document(db, user, document_id)`.** They return the row, or raise 404 for
   someone else's (401 for an anonymous visitor), or 403 for a write on a demo course.
   Whether a request is a write comes from the HTTP method:

   ```python
   @router.get("/courses/{course_id}/quizzes")
   def list_quizzes(course_id: uuid.UUID, db: DbSession, user: CurrentUser):
       course = get_owned_course(db, user, course_id)          # demo: readable
       ...

   @router.post("/courses/{course_id}/quizzes")
   def create_quiz(course_id: uuid.UUID, db: DbSession, user: CurrentUser):
       course = get_owned_course(db, user, course_id)          # demo: 403
       ...
   ```

   Override it with `write=` only when the method says the wrong thing. Use
   `write=False` for a POST that stores nothing about the course, such as checking an
   answer without saving it. Use `write=True` for a GET with side effects.

3. **Rows reached by their own id** (a quiz, a paper, a question): load the row, then
   check its course. Either call `get_owned_course(db, user, row.course_id)`, or join to
   `Course` and filter with `course_filter(user)`, then call
   `check_course_access(user, course)`:

   ```python
   row = db.execute(
       select(Quiz, Course).join(Course, Quiz.course_id == Course.id)
       .where(Quiz.id == quiz_id, course_filter(user))
   ).first()
   if row is None:
       raise not_found("Quiz")
   quiz, course = row
   check_course_access(user, course)      # 403 for a write on a demo course
   ```

   `course_filter` lets demo courses through only for reads. For writes it is plain
   ownership, which is why `check_course_access` still runs to turn a demo write into
   403 rather than 404.

4. **Per-user data inside a course** (quiz attempts, review cards, mastery, exam
   settings) belongs to `user.id`, not the course owner. On a demo course a signed-in
   visitor reads the shared course content, but their own attempts are theirs. An
   anonymous visitor has `user.id == ANONYMOUS_USER_ID` (all zeros). Use
   `is_anonymous(user)` and don't store rows for it, because that user is not in the
   `users` table.

Lists of "my courses" filter on `Course.user_id == user.id` and stay that way, so demo
courses don't show up in everyone's list. Never use that filter for a single-resource
lookup, because it skips the demo rule.

An anonymous write gets 403 instead of 401 only when its path has a `course_id` or
`document_id` that belongs to a demo course. That check (`deps._targets_demo_course`)
only chooses the error; it never grants access.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `AUTH_MODE` | `dev` | `supabase` in production |
| `SUPABASE_URL` | unset | `https://<ref>.supabase.co`; required for `supabase` |
| `SUPABASE_JWT_SECRET` | unset | legacy HS256 secret; leave unset on projects with signing keys |
| `SUPABASE_JWT_AUDIENCE` | `authenticated` | |
| `SUPABASE_JWT_ISSUER` | `{SUPABASE_URL}/auth/v1` | override for a custom auth domain |
| `AUTH_LEEWAY_SECONDS` | 10 | |
| `AUTH_JWKS_CACHE_SECONDS` / `AUTH_JWKS_MIN_REFRESH_SECONDS` / `AUTH_JWKS_TIMEOUT_SECONDS` | 600 / 30 / 5 | |
| `DEMO_COURSE_IDS` | empty | course UUIDs, comma-separated or JSON |
| `DEV_USER_EMAIL` | `dev@lemma.local` | dev mode only |
| `ENVIRONMENT` | `development` | `production` enforces `AUTH_MODE=supabase` and Postgres |
