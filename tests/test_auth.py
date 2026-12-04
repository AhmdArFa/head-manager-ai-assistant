"""Login, sessions and the API-key fallback.

The primary flow is username + password -> bearer token -> per-request role
resolution. Passwords are stored hashed; a session's role drives the same
RBAC as an API key. With neither users nor keys configured the app stays in
open demo mode.
"""
import sqlite3

from fastapi.testclient import TestClient

from app.auth import DEMO_PASSWORD, UserStore, seed_demo_users
from app.main import create_app


def client_with_users(tmp_path):
    users = UserStore(tmp_path / "users.db")
    users.create_user("mona", "s3cret-pass", "hr", "منى")
    users.create_user("khaled", "0ther-pass", "employee_affairs", "خالد")
    app = create_app(tmp_path / "app.db", api_keys={"k-fin": "finance"}, users_path=tmp_path / "users.db", use_llm=False)
    return TestClient(app), users


def login(client, username, password):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password})


def test_login_returns_a_session_token_and_user(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        body = login(client, "mona", "s3cret-pass").json()
    assert body["token"]
    assert body["user"]["username"] == "mona"
    assert body["user"]["role"] == "hr"
    assert body["user"]["role_label"] == "الموارد البشرية"
    assert "password" not in str(body).lower()


def test_login_rejects_a_wrong_password(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        assert login(client, "mona", "wrong").status_code == 401
        assert login(client, "nobody", "s3cret-pass").status_code == 401


def test_passwords_are_stored_hashed(tmp_path):
    _, users = client_with_users(tmp_path)
    with sqlite3.connect(users.path) as conn:
        row = conn.execute("SELECT password_hash, salt FROM users WHERE username = 'mona'").fetchone()
    assert row[0] != "s3cret-pass"
    assert "s3cret-pass" not in row[0] and len(row[0]) == 64  # hex digest, salted


def test_session_drives_rbac_like_a_key(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        token = login(client, "mona", "s3cret-pass").json()["token"]
        auth = {"Authorization": f"Bearer {token}"}

        me = client.get("/api/v1/auth/me", headers=auth).json()
        assert me["auth"] == "session" and me["role"] == "hr" and me["display_name"] == "منى"

        panel = client.get("/api/v1/dashboard", headers=auth).json()
        assert panel["role"] == "hr" and panel["panel"]["title"] == "لوحة الموارد البشرية"

        # employee_affairs login is refused salary data, exactly like its API key
        aff_token = login(client, "khaled", "0ther-pass").json()["token"]
        denied = client.post("/api/v1/ask", json={"question": "إجمالي الرواتب كام؟"},
                             headers={"Authorization": f"Bearer {aff_token}"}).json()
        assert denied["intent"] == "access_denied"
        aff_panel = client.get("/api/v1/dashboard",
                               headers={"Authorization": f"Bearer {aff_token}"}).json()
        assert [s["key"] for s in aff_panel["sections"]] == ["headcount"]


def test_logout_invalidates_the_session(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        token = login(client, "mona", "s3cret-pass").json()["token"]
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/v1/auth/me", headers=auth).status_code == 200
        assert client.post("/api/v1/auth/logout", headers=auth).json()["logged_out"] is True
        assert client.get("/api/v1/auth/me", headers=auth).status_code == 401


def test_api_key_still_works_as_a_fallback(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        me = client.get("/api/v1/auth/me", headers={"X-API-Key": "k-fin"}).json()
        assert me["auth"] == "api_key" and me["role"] == "finance"
        assert client.get("/api/v1/dashboard", headers={"X-API-Key": "k-fin"}).json()["role"] == "finance"


def test_unknown_token_is_rejected_even_with_keys_configured(tmp_path):
    with client_with_users(tmp_path)[0] as client:
        assert client.get("/api/v1/auth/me",
                          headers={"Authorization": "Bearer nope"}).status_code == 401


def test_no_users_and_no_keys_keeps_open_demo_mode(tmp_path):
    app = create_app(tmp_path / "open.db", use_llm=False)
    with TestClient(app) as client:
        me = client.get("/api/v1/auth/me").json()
        assert me["auth"] == "open" and me["role"] == "executive"


def test_users_without_keys_require_login(tmp_path):
    users = UserStore(tmp_path / "users.db")
    users.create_user("mona", "s3cret-pass", "hr")
    app = create_app(tmp_path / "app.db", users_path=tmp_path / "users.db", use_llm=False)
    with TestClient(app) as client:
        assert client.get("/api/v1/dashboard").status_code == 401
        token = login(client, "mona", "s3cret-pass").json()["token"]
        assert client.get("/api/v1/dashboard",
                          headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_demo_users_seed_the_four_roles(tmp_path):
    store = UserStore(tmp_path / "demo-users.db")
    seed_demo_users(store)
    for username, role in (("exec", "executive"), ("hr", "hr"),
                           ("finance", "finance"), ("affairs", "employee_affairs")):
        user = store.verify(username, DEMO_PASSWORD)
        assert user is not None and user["role"] == role
    assert store.verify("exec", "wrong") is None
