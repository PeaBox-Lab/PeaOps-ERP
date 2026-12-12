"""Login to a nonexistent company must be a clean 401, never a 500.

Regression: the denied-login SecurityEvent insert violated the
security_events.company_id FK for unknown companies, turning the 401 into a 500.
"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_login_unknown_company_is_401_not_500():
    r = client.post("/api/v1/auth/login", json={
        "company_id": 999999, "username": "admin", "password": "whatever12345",
    })
    assert r.status_code == 401, r.text


def test_login_unknown_user_is_401_not_500():
    r = client.post("/api/v1/auth/login", json={
        "company_id": 999999, "username": "nobody", "password": "whatever12345",
    })
    assert r.status_code == 401, r.text
