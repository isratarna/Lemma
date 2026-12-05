"""Supabase token auth (AUTH_MODE=supabase), the dev mode, and the read-only public demo.

Keys are generated here and served through an injected JWKS fetcher, so nothing touches
the network.
"""

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

from app.auth.router import router as auth_router
from app.auth.tokens import AuthError, AuthUnavailable, JwksCache, TokenVerifier
from app.auth.users import PLACEHOLDER_DOMAIN
from app.config import Settings
from app.models import Course, User
from app.papers.verifying import assert_safe_verifier_sandbox, sandbox_for
from app.verifier import SandboxError
from app.verifier.config import get_verifier_settings

from . import pdfgen

SUPABASE_URL = "https://abcd1234.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
HS_SECRET = "legacy-jwt-secret-that-is-at-least-32-bytes-long"  # noqa: S105 - test key
ORIGIN = "http://localhost:3000"


# -- keys, JWKS and tokens -----------------------------------------------------------------


@dataclass
class SigningKey:
    kid: str
    alg: str
    private: Any
    jwk: dict[str, Any]


def rsa_key(kid: str) -> SigningKey:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = RSAAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk |= {"kid": kid, "alg": "RS256", "use": "sig"}
    return SigningKey(kid, "RS256", private, jwk)


def ec_key(kid: str) -> SigningKey:
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = ECAlgorithm.to_jwk(private.public_key(), as_dict=True)
    jwk |= {"kid": kid, "alg": "ES256", "use": "sig"}
    return SigningKey(kid, "ES256", private, jwk)


@pytest.fixture(scope="module")
def key1() -> SigningKey:
    return rsa_key("key-1")


@pytest.fixture(scope="module")
def key2() -> SigningKey:
    return rsa_key("key-2")


@pytest.fixture(scope="module")
def eckey() -> SigningKey:
    return ec_key("ec-1")


def make_token(
    key: SigningKey | None,
    *,
    sub: uuid.UUID | str | None = None,
    email: str | None = "student@example.com",
    aud: str = "authenticated",
    iss: str = ISSUER,
    expires_in: float = 3600,
    kid: str | None = None,
    secret: str | None = None,
    extra: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": str(sub or uuid.uuid4()),
        "aud": aud,
        "iss": iss,
        "iat": now,
        "exp": now + int(expires_in),
        "role": "authenticated",
    }
    if email is not None:
        claims["email"] = email
    claims |= extra or {}
    if secret is not None:
        return jwt.encode(claims, secret, algorithm="HS256")
    assert key is not None
    return jwt.encode(claims, key.private, algorithm=key.alg, headers={"kid": kid or key.kid})


@dataclass
class FakeJwks:
    """Serves whatever keys are set; counts fetches; can be made to fail."""

    keys: list[SigningKey]
    fail: bool = False
    urls: list[str] = field(default_factory=list)

    def __call__(self, url: str, timeout: float) -> Any:
        self.urls.append(url)
        if self.fail:
            raise OSError("network down")
        return {"keys": [k.jwk for k in self.keys]}


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# -- app fixtures --------------------------------------------------------------------------


@dataclass
class AuthApp:
    client: TestClient
    settings: Settings
    jwks: FakeJwks
    clock: Clock

    def session(self) -> Any:
        return self.client.app.state.sessionmaker()


def mount_auth_router(client: TestClient) -> None:
    """main.py mounts it once Agent A wires it in; until then add it here."""
    app = client.app
    if not any(getattr(r, "path", None) == "/me" for r in app.routes):
        app.include_router(auth_router)


@pytest.fixture
def supabase_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"auth_mode": "supabase", "supabase_url": SUPABASE_URL})


@pytest.fixture
def make_auth_app(
    make_client: Callable[[Settings], TestClient], key1: SigningKey
) -> Callable[..., AuthApp]:
    def _make(settings: Settings, keys: list[SigningKey] | None = None) -> AuthApp:
        client = make_client(settings)
        mount_auth_router(client)
        jwks = FakeJwks(keys if keys is not None else [key1])
        clock = Clock()
        client.app.state.token_verifier = TokenVerifier(settings, fetch=jwks, clock=clock)
        return AuthApp(client, settings, jwks, clock)

    return _make


@pytest.fixture
def sb(make_auth_app: Callable[..., AuthApp], supabase_settings: Settings) -> AuthApp:
    return make_auth_app(supabase_settings)


# -- token verification over HTTP ----------------------------------------------------------


def test_valid_token_creates_the_user_from_sub_and_email(sb: AuthApp, key1: SigningKey) -> None:
    sub = uuid.uuid4()
    token = make_token(key1, sub=sub, email="Student@Example.COM ")
    res = sb.client.get("/me", headers=auth(token))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {
        "id": str(sub),
        "email": "student@example.com",
        "anonymous": False,
        "auth_mode": "supabase",
        "demo_course_ids": [],
    }
    with sb.session() as s:
        user = s.get(User, sub)
        assert user is not None
        assert user.email == "student@example.com"
    assert sb.jwks.urls == [JWKS_URL]

    # Second request: same row, no second JWKS fetch (cached).
    assert (
        sb.client.post("/courses", json={"title": "Mine"}, headers=auth(token)).status_code == 201
    )
    assert len(sb.jwks.urls) == 1
    with sb.session() as s:
        assert s.query(User).filter(User.id == sub).count() == 1
        course = s.query(Course).one()
        assert course.user_id == sub


def test_email_change_in_supabase_is_followed(sb: AuthApp, key1: SigningKey) -> None:
    sub = uuid.uuid4()
    sb.client.get("/me", headers=auth(make_token(key1, sub=sub, email="old@example.com")))
    res = sb.client.get("/me", headers=auth(make_token(key1, sub=sub, email="new@example.com")))
    assert res.json()["email"] == "new@example.com"
    with sb.session() as s:
        assert s.get(User, sub).email == "new@example.com"


def test_missing_or_taken_email_gets_a_placeholder(
    sb: AuthApp, key1: SigningKey, supabase_settings: Settings
) -> None:
    no_email = uuid.uuid4()
    res = sb.client.get("/me", headers=auth(make_token(key1, sub=no_email, email=None)))
    assert res.json()["email"] == f"{no_email}@{PLACEHOLDER_DOMAIN}"

    # The dev user (created at startup) already owns this email: the new identity is never
    # merged into that row, it starts empty under a placeholder.
    taken = uuid.uuid4()
    token = make_token(key1, sub=taken, email=supabase_settings.dev_user_email)
    res = sb.client.get("/me", headers=auth(token))
    assert res.status_code == 200
    assert res.json()["email"] == f"{taken}@{PLACEHOLDER_DOMAIN}"


def test_es256_tokens_are_accepted(make_auth_app, supabase_settings, eckey) -> None:
    app = make_auth_app(supabase_settings, keys=[eckey])
    res = app.client.get("/me", headers=auth(make_token(eckey)))
    assert res.status_code == 200, res.text


def _assert_401(res: Any, detail: str, error: str | None = "invalid_token") -> None:
    assert res.status_code == 401, res.text
    assert res.json()["detail"] == detail
    challenge = res.headers["www-authenticate"]
    assert challenge.startswith('Bearer realm="lemma"')
    if error is None:
        assert "error=" not in challenge
    else:
        assert f'error="{error}"' in challenge
    # 401s come from a dependency, inside CORSMiddleware, so the browser can read them.
    assert res.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize(
    ("kwargs", "detail"),
    [
        ({"expires_in": -3600}, "Token has expired"),
        ({"aud": "anon"}, "Token audience is not accepted"),
        ({"iss": "https://other.supabase.co/auth/v1"}, "Token issuer is not accepted"),
        ({"sub": "not-a-uuid"}, "Token subject is not a user id"),
    ],
    ids=["expired", "wrong-aud", "wrong-iss", "bad-sub"],
)
def test_rejected_claims(sb: AuthApp, key1: SigningKey, kwargs: dict, detail: str) -> None:
    res = sb.client.get("/me", headers=auth(make_token(key1, **kwargs)) | {"Origin": ORIGIN})
    _assert_401(res, detail)


def test_expiry_leeway(sb: AuthApp, key1: SigningKey) -> None:
    # AUTH_LEEWAY_SECONDS (10 s) absorbs small clock skew.
    res = sb.client.get("/me", headers=auth(make_token(key1, expires_in=-3)))
    assert res.status_code == 200


def test_bad_signature_is_401(sb: AuthApp, key1: SigningKey, key2: SigningKey) -> None:
    # Signed by key2 but claims to be key1.
    forged = make_token(key2, kid=key1.kid)
    res = sb.client.get("/me", headers=auth(forged) | {"Origin": ORIGIN})
    _assert_401(res, "Invalid token")


@pytest.mark.parametrize(
    ("header", "detail", "error"),
    [
        (None, "Not authenticated", None),
        ("Basic dXNlcjpwYXNz", "Authorization header must be 'Bearer <token>'", "invalid_request"),
        ("Bearer", "Authorization header must be 'Bearer <token>'", "invalid_request"),
        ("Bearer not.a.jwt", "Malformed token", "invalid_token"),
        ("Bearer garbage", "Malformed token", "invalid_token"),
    ],
    ids=["missing", "basic", "empty-bearer", "garbage-jwt", "garbage"],
)
def test_missing_or_garbage_header(
    sb: AuthApp, header: str | None, detail: str, error: str | None
) -> None:
    headers = {"Origin": ORIGIN}
    if header is not None:
        headers["Authorization"] = header
    _assert_401(sb.client.get("/courses", headers=headers), detail, error)
    # Writes too, and the CORS preflight itself is never blocked by auth.
    _assert_401(sb.client.post("/courses", json={"title": "x"}, headers=headers), detail, error)
    pre = sb.client.options(
        "/courses",
        headers={
            "Origin": ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == ORIGIN


def test_unaccepted_algorithms(sb: AuthApp, key1: SigningKey) -> None:
    # HS256 without a configured secret, and alg=none.
    hs = make_token(None, secret=HS_SECRET)
    _assert_401(
        sb.client.get("/me", headers=auth(hs) | {"Origin": ORIGIN}),
        "Token algorithm is not accepted",
    )
    claims = {
        "sub": str(uuid.uuid4()),
        "aud": "authenticated",
        "iss": ISSUER,
        "exp": int(time.time()) + 60,
    }
    none = jwt.encode(claims, key=None, algorithm="none")
    _assert_401(
        sb.client.get("/me", headers=auth(none) | {"Origin": ORIGIN}),
        "Token algorithm is not accepted",
    )


def test_algorithm_must_match_the_jwks_key(make_auth_app, supabase_settings, key1, eckey) -> None:
    app = make_auth_app(supabase_settings, keys=[key1, eckey])
    # An RS256 token whose kid names the EC key.
    token = make_token(key1, kid=eckey.kid)
    res = app.client.get("/me", headers=auth(token) | {"Origin": ORIGIN})
    _assert_401(res, "Token algorithm does not match its signing key")


def test_hs256_legacy_secret_fallback(
    make_auth_app: Callable[..., AuthApp], supabase_settings: Settings, key1: SigningKey
) -> None:
    settings = supabase_settings.model_copy(update={"supabase_jwt_secret": HS_SECRET})
    app = make_auth_app(settings)
    sub = uuid.uuid4()
    res = app.client.get("/me", headers=auth(make_token(None, sub=sub, secret=HS_SECRET)))
    assert res.status_code == 200, res.text
    assert res.json()["id"] == str(sub)
    assert app.jwks.urls == []  # HS256 never needs the JWKS
    # Asymmetric tokens still work alongside it.
    assert app.client.get("/me", headers=auth(make_token(key1))).status_code == 200
    # A wrong secret is just an invalid signature.
    bad = make_token(None, secret="another-secret-that-is-also-32-bytes-long!")  # noqa: S106
    res = app.client.get("/me", headers=auth(bad) | {"Origin": ORIGIN})
    _assert_401(res, "Invalid token")


def test_unknown_kid_refreshes_the_jwks(sb: AuthApp, key1: SigningKey, key2: SigningKey) -> None:
    assert sb.client.get("/me", headers=auth(make_token(key1))).status_code == 200
    assert len(sb.jwks.urls) == 1

    # Supabase rotates to key2. The first key2 token arrives within the min-refresh
    # window of the first fetch: no refetch yet, so it is rejected.
    sb.jwks.keys = [key1, key2]
    res = sb.client.get("/me", headers=auth(make_token(key2)) | {"Origin": ORIGIN})
    _assert_401(res, "Token is signed with an unknown key")
    assert len(sb.jwks.urls) == 1

    # Past the window, an unknown kid triggers one refresh and then verifies.
    sb.clock.now += sb.settings.auth_jwks_min_refresh_seconds
    assert sb.client.get("/me", headers=auth(make_token(key2))).status_code == 200
    assert len(sb.jwks.urls) == 2
    # Now both kids are cached.
    assert sb.client.get("/me", headers=auth(make_token(key1))).status_code == 200
    assert sb.client.get("/me", headers=auth(make_token(key2))).status_code == 200
    assert len(sb.jwks.urls) == 2

    # Random kids can't force a fetch per request.
    for _ in range(5):
        sb.client.get("/me", headers=auth(make_token(key1, kid=uuid.uuid4().hex)))
    assert len(sb.jwks.urls) == 2


def test_jwks_unreachable_is_503(sb: AuthApp, key1: SigningKey) -> None:
    sb.jwks.fail = True
    res = sb.client.get("/me", headers=auth(make_token(key1)))
    assert res.status_code == 503
    assert "temporarily unavailable" in res.json()["detail"]


# -- JwksCache unit tests ------------------------------------------------------------------


def test_jwks_cache_ttl_and_failed_refresh_keeps_keys(key1: SigningKey) -> None:
    jwks = FakeJwks([key1])
    clock = Clock()
    cache = JwksCache(JWKS_URL, fetch=jwks, ttl=600, min_refresh=30, clock=clock)
    assert cache.get(key1.kid).key_id == key1.kid
    clock.now += 599
    cache.get(key1.kid)
    assert cache.fetches == 1
    clock.now += 1  # stale: refetch, and the fetch fails -> old keys stay usable
    jwks.fail = True
    assert cache.get(key1.kid).key_id == key1.kid
    assert cache.fetches == 2


def test_jwks_cache_without_keys(key1: SigningKey) -> None:
    clock = Clock()
    cache = JwksCache(JWKS_URL, fetch=FakeJwks([key1], fail=True), clock=clock)
    with pytest.raises(AuthUnavailable):
        cache.get(key1.kid)

    # Unusable entries (symmetric, encryption keys, no kid) are skipped.
    junk = {
        "keys": [
            {"kty": "oct", "k": "c2VjcmV0", "kid": "hs", "alg": "HS256"},
            key1.jwk | {"use": "enc", "kid": "enc"},
            {k: v for k, v in key1.jwk.items() if k != "kid"},
            "not-a-dict",
        ]
    }
    cache = JwksCache(JWKS_URL, fetch=lambda _u, _t: junk, clock=clock)
    with pytest.raises(AuthUnavailable):
        cache.get("hs")


def test_verifier_needs_supabase_url(settings: Settings) -> None:
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        TokenVerifier(settings)
    with pytest.raises(ValueError, match="SUPABASE_URL"):
        Settings(auth_mode="supabase", supabase_url=None)


def test_verifier_raises_auth_error_directly(supabase_settings: Settings, key1) -> None:
    verifier = TokenVerifier(supabase_settings, fetch=FakeJwks([key1]))
    claims = verifier.verify(make_token(key1, email=None))
    assert claims.email is None
    with pytest.raises(AuthError):
        verifier.verify(make_token(key1, aud="anon"))


# -- per-user scoping ----------------------------------------------------------------------


def test_one_users_token_cannot_read_another_users_course(sb: AuthApp, key1: SigningKey) -> None:
    alice = auth(make_token(key1, sub=uuid.uuid4(), email="alice@example.com"))
    bob = auth(make_token(key1, sub=uuid.uuid4(), email="bob@example.com"))
    course = sb.client.post("/courses", json={"title": "Alice's"}, headers=alice).json()
    doc = sb.client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("a.pdf", pdfgen.deck([("Intro", ["hello"])]), "application/pdf")},
        data={"kind": "slides"},
        headers=alice,
    ).json()

    assert sb.client.get("/courses", headers=bob).json() == []
    for path in (
        f"/courses/{course['id']}",
        f"/courses/{course['id']}/documents",
        f"/courses/{course['id']}/topics",
        f"/documents/{doc['id']}",
        f"/documents/{doc['id']}/file",
        f"/documents/{doc['id']}/slides",
        f"/documents/{doc['id']}/notes",
    ):
        assert sb.client.get(path, headers=bob).status_code == 404, path
        assert sb.client.get(path, headers=alice).status_code == 200, path
    res = sb.client.put(
        f"/documents/{doc['id']}/pages/1/notes/left", json={"text": "x"}, headers=bob
    )
    assert res.status_code == 404
    assert [c["id"] for c in sb.client.get("/courses", headers=alice).json()] == [course["id"]]


# -- AUTH_MODE=dev -------------------------------------------------------------------------


def test_dev_mode_is_unchanged(client: TestClient, settings: Settings) -> None:
    assert settings.auth_mode == "dev"
    mount_auth_router(client)
    me = client.get("/me").json()
    assert (me["email"], me["anonymous"], me["auth_mode"]) == (
        settings.dev_user_email,
        False,
        "dev",
    )
    # No header needed, and any Authorization header is ignored.
    assert client.post("/courses", json={"title": "A"}).status_code == 201
    res = client.get("/courses", headers={"Authorization": "Bearer garbage"})
    assert res.status_code == 200
    assert [c["title"] for c in res.json()] == ["A"]


def test_production_refuses_dev_auth() -> None:
    with pytest.raises(ValueError, match="AUTH_MODE=supabase"):
        Settings(environment="production", auth_mode="dev", database_url="postgresql://x/y")
    with pytest.raises(ValueError, match="Postgres"):
        Settings(
            environment="production",
            auth_mode="supabase",
            supabase_url=SUPABASE_URL,
            database_url="sqlite:///x.db",
        )


def test_demo_course_ids_parse_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    monkeypatch.setenv("DEMO_COURSE_IDS", f" {a}, {b} ")
    assert Settings().demo_course_ids == [a, b]
    monkeypatch.setenv("DEMO_COURSE_IDS", f'["{a}"]')
    assert Settings().demo_course_ids == [a]
    monkeypatch.setenv("DEMO_COURSE_IDS", "")
    assert Settings().demo_course_ids == []


# -- the public demo -----------------------------------------------------------------------


@dataclass
class Demo:
    app: AuthApp
    owner: dict[str, str]
    course_id: str
    doc_id: str
    private_course_id: str


@pytest.fixture
def demo(sb: AuthApp, key1: SigningKey) -> Demo:
    owner = auth(make_token(key1, sub=uuid.uuid4(), email="teacher@example.com"))
    client = sb.client
    course = client.post("/courses", json={"title": "MIT 6.041"}, headers=owner).json()
    deck = pdfgen.deck(pdfgen.TOPIC_SLIDES)
    doc = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("week1.pdf", deck, "application/pdf")},
        data={"kind": "slides"},
        headers=owner,
    ).json()
    res = client.put(
        f"/documents/{doc['id']}/pages/1/notes/left",
        json={"text": "remember Bayes"},
        headers=owner,
    )
    assert res.status_code == 200, res.text
    res = client.post(f"/courses/{course['id']}/study-notes/generate", headers=owner)
    assert res.status_code == 202, res.text
    private = client.post("/courses", json={"title": "Private"}, headers=owner).json()
    # Publish the course as the demo (settings are read per request).
    sb.settings.demo_course_ids = [uuid.UUID(course["id"])]
    return Demo(sb, owner, course["id"], doc["id"], private["id"])


def _demo_reads(d: Demo) -> list[str]:
    c, doc = d.course_id, d.doc_id
    return [
        f"/courses/{c}",
        f"/courses/{c}/documents",
        f"/courses/{c}/topics",
        f"/courses/{c}/study-notes",
        f"/courses/{c}/coverage",
        f"/courses/{c}/search?q=probability",
        f"/documents/{doc}",
        f"/documents/{doc}/file",
        f"/documents/{doc}/slides",
        f"/documents/{doc}/notes",
    ]


def _demo_writes(d: Demo) -> list[tuple[str, str, dict[str, Any]]]:
    c, doc = d.course_id, d.doc_id
    pdf = pdfgen.deck([("New", ["slide"])])
    return [
        ("PUT", f"/documents/{doc}/pages/1/notes/left", {"json": {"text": "vandalism"}}),
        (
            "POST",
            f"/courses/{c}/documents",
            {"files": {"file": ("x.pdf", pdf, "application/pdf")}, "data": {"kind": "slides"}},
        ),
        ("POST", f"/documents/{doc}/ingest", {}),
        ("POST", f"/courses/{c}/topics/rebuild", {}),
        ("POST", f"/courses/{c}/study-notes/generate", {}),
    ]


def test_demo_anonymous_reads(demo: Demo) -> None:
    client = demo.app.client
    for path in _demo_reads(demo):
        res = client.get(path, headers={"Origin": ORIGIN})
        assert res.status_code == 200, (path, res.text)
    slides = client.get(f"/documents/{demo.doc_id}/slides").json()
    assert slides
    notes = client.get(f"/documents/{demo.doc_id}/notes").json()
    assert notes[0]["text"] == "remember Bayes"
    assert client.get(f"/courses/{demo.course_id}/study-notes").json()["sections"]

    me = client.get("/me").json()
    assert me == {
        "id": None,
        "email": None,
        "anonymous": True,
        "auth_mode": "supabase",
        "demo_course_ids": [demo.course_id],
    }
    # Anonymous visitors own nothing: their course list is empty, and nothing else is
    # readable (401, whether or not the id exists, so nothing leaks).
    assert client.get("/courses").json() == []
    assert client.get(f"/courses/{demo.private_course_id}").status_code == 401
    assert client.get(f"/courses/{uuid.uuid4()}").status_code == 401
    assert client.get(f"/documents/{uuid.uuid4()}").status_code == 401


def test_demo_writes_are_403_for_everyone(demo: Demo, key1: SigningKey) -> None:
    client = demo.app.client
    stranger = auth(make_token(key1, sub=uuid.uuid4(), email="stranger@example.com"))
    for who, headers in (("anonymous", {}), ("stranger", stranger), ("owner", demo.owner)):
        for method, path, kwargs in _demo_writes(demo):
            res = client.request(method, path, headers=headers | {"Origin": ORIGIN}, **kwargs)
            assert res.status_code == 403, (who, method, path, res.text)
            assert "read-only demo" in res.json()["detail"]
            assert res.headers["access-control-allow-origin"] == ORIGIN
    # Nothing changed.
    notes = client.get(f"/documents/{demo.doc_id}/notes").json()
    assert [n["text"] for n in notes] == ["remember Bayes"]
    assert len(client.get(f"/courses/{demo.course_id}/documents").json()) == 1


def test_demo_signed_in_users_can_read_it_and_still_use_their_own(
    demo: Demo, key1: SigningKey
) -> None:
    client = demo.app.client
    stranger = auth(make_token(key1, sub=uuid.uuid4(), email="stranger@example.com"))
    for path in _demo_reads(demo):
        assert client.get(path, headers=stranger).status_code == 200, path
    # The demo isn't in their own list, and their own writes work.
    assert client.get("/courses", headers=stranger).json() == []
    assert client.post("/courses", json={"title": "Mine"}, headers=stranger).status_code == 201
    # The owner's other courses stay private.
    res = client.get(f"/courses/{demo.private_course_id}", headers=stranger)
    assert res.status_code == 404


def test_anonymous_writes_elsewhere_need_sign_in(demo: Demo) -> None:
    client = demo.app.client
    assert client.post("/courses", json={"title": "x"}).status_code == 401
    res = client.put(f"/documents/{uuid.uuid4()}/pages/1/notes/left", json={"text": "x"})
    assert res.status_code == 401
    res = client.post(f"/courses/{demo.private_course_id}/topics/rebuild")
    assert res.status_code == 401
    assert (
        client.post(
            f"/courses/{demo.private_course_id}/verify-answer",
            json={"question": "q", "answer": "1"},
        ).status_code
        == 401
    )


def test_demo_anonymous_stateless_verify_and_note_preview(demo: Demo) -> None:
    client = demo.app.client
    verify_res = client.post(
        f"/courses/{demo.course_id}/verify-answer",
        json={"question": "What is Bayes rule?", "answer": "by proof"},
        headers={"Origin": ORIGIN},
    )
    assert verify_res.status_code == 200, verify_res.text
    assert verify_res.json()["verdict"] in ("agrees", "disagrees", "unverifiable")
    assert verify_res.headers["access-control-allow-origin"] == ORIGIN

    preview_res = client.post(
        f"/documents/{demo.doc_id}/note-check/preview",
        json={"page": 1, "left_text": "Bayes theorem relates conditionals"},
        headers={"Origin": ORIGIN},
    )
    assert preview_res.status_code == 200, preview_res.text
    assert isinstance(preview_res.json(), list)
    # Neither demo margin_notes nor persistent note_feedback were altered.
    notes = client.get(f"/documents/{demo.doc_id}/notes").json()
    assert [n["text"] for n in notes] == ["remember Bayes"]
    assert client.get(f"/documents/{demo.doc_id}/note-feedback").json() == []


def test_no_demo_means_anonymous_is_401(sb: AuthApp) -> None:
    assert sb.client.get("/me").status_code == 401
    assert sb.client.get("/courses").status_code == 401


def test_demo_in_dev_mode(client: TestClient, settings: Settings) -> None:
    """DEMO_COURSE_IDS also applies in dev mode: the dev user reads it but can't edit it."""
    with client.app.state.sessionmaker() as s:
        owner = User(email="teacher@example.com")
        course = Course(user=owner, title="Demo")
        s.add_all([owner, course])
        s.commit()
        course_id = course.id
    settings.demo_course_ids = [course_id]
    assert client.get(f"/courses/{course_id}").status_code == 200
    assert client.get(f"/courses/{course_id}/documents").json() == []
    res = client.post(f"/courses/{course_id}/topics/rebuild")
    assert res.status_code == 403


def test_demo_only_blocks_uploads_and_course_creation_even_for_owner(
    client: TestClient, settings: Settings
) -> None:
    course = client.post("/courses", json={"title": "Course"}).json()
    cid = course["id"]
    settings.demo_only = True
    assert client.post("/courses", json={"title": "New"}).status_code == 403
    upload = client.post(
        f"/courses/{cid}/documents",
        data={"kind": "slides"},
        files={"file": ("deck.pdf", b"%PDF-1.4\n%%EOF", "application/pdf")},
    )
    assert upload.status_code == 403
    assert client.get(f"/courses/{cid}").status_code == 200
    verify = client.post(f"/courses/{cid}/verify-answer", json={"question": "q", "answer": "prose"})
    assert verify.status_code == 200


def test_production_refuses_local_verifier_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    get_verifier_settings.cache_clear()
    monkeypatch.setenv("VERIFIER_SANDBOX", "local")
    get_verifier_settings.cache_clear()
    prod_on = Settings(
        environment="production",
        auth_mode="supabase",
        supabase_url=SUPABASE_URL,
        database_url="postgresql://x/y",
        verifier_enabled=True,
    )
    with pytest.raises(SandboxError, match="LocalSubprocessSandbox"):
        assert_safe_verifier_sandbox(prod_on)

    # Disabled verifier or docker sandbox is allowed in production.
    assert_safe_verifier_sandbox(prod_on.model_copy(update={"verifier_enabled": False}))
    monkeypatch.setenv("VERIFIER_SANDBOX", "docker")
    get_verifier_settings.cache_clear()
    assert_safe_verifier_sandbox(prod_on)

    monkeypatch.setenv("VERIFIER_SANDBOX", "local")
    get_verifier_settings.cache_clear()
    fake_services = type("S", (), {"settings": prod_on})()
    with pytest.raises(SandboxError, match="LocalSubprocessSandbox"):
        sandbox_for(fake_services)
    get_verifier_settings.cache_clear()
