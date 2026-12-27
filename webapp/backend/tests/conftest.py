import secrets

import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet

from webapp.backend.main import create_app
from webapp.backend.settings import WebSettings


@pytest.fixture
def bootstrap_password():
    return secrets.token_urlsafe(24)


@pytest.fixture(autouse=True)
def fast_test_hash(monkeypatch):
    # Only tests use reduced hashing cost.
    monkeypatch.setattr("webapp.backend.auth.PasswordHasher",
                        lambda: PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1))


@pytest.fixture
def auth_app(tmp_path, bootstrap_password, monkeypatch):
    monkeypatch.setenv("NB_WEB_CONFIG_ENCRYPTION_KEY", Fernet.generate_key().decode())
    settings = WebSettings(tmp_path / "web-data", cookie_secure=False,
                           allowed_origins=("http://testserver",))
    return create_app(settings, frontend_dir=tmp_path / "no-build", bootstrap_password=bootstrap_password)
