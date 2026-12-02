import time

import jwt

from app.core.config import settings
from app.services.git_service import _git_env, safe_repo_file, workspace_path
from app.services.github_client import valid_full_name
from app.utils.security import create_session_token, decode_session_token, decrypt_secret, encrypt_secret, is_encrypted


def test_token_encryption_roundtrip_and_legacy_plaintext():
    enc = encrypt_secret("gho_example_token_value")
    assert is_encrypted(enc) and "gho_example" not in enc
    assert decrypt_secret(enc) == "gho_example_token_value"
    assert decrypt_secret("legacy-plaintext-token") == "legacy-plaintext-token"
    assert decrypt_secret("enc:v1:not-valid") is None


def test_session_tokens():
    token = create_session_token({"user_id": 7, "sv": 2})
    data = decode_session_token(token)
    assert data["user_id"] == 7 and data["sv"] == 2
    assert decode_session_token(token + "x") is None
    forged = jwt.encode({"user_id": 7, "exp": int(time.time()) + 60}, "wrong-key", algorithm="HS256")
    assert decode_session_token(forged) is None
    expired = create_session_token({"user_id": 7}, exp=-10)
    assert decode_session_token(expired) is None


def test_session_secret_is_not_github_secret_when_configured():
    assert settings.secret_key == "test-secret-key-that-is-long-enough-0123456789"


def test_full_name_validation():
    assert valid_full_name("octo-org/repo.name_1")
    for bad in ("../etc", "a/../b", "a/b/c", "a", "-a/b", "a/b;rm -rf /", "file:///etc/passwd"):
        assert not valid_full_name(bad), bad


def test_git_token_never_in_argv_and_scoped_to_github():
    env = _git_env("secret-token")
    keys = [env[f"GIT_CONFIG_KEY_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
    assert "http.https://github.com/.extraheader" in keys
    assert env["GIT_ALLOW_PROTOCOL"] == "https" and env["GIT_TERMINAL_PROMPT"] == "0"
    assert "secret-token" not in "".join(keys)


def test_safe_repo_file_blocks_traversal_and_symlinks(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "REPOS_STORAGE_PATH", str(tmp_path))
    root = workspace_path(1)
    root.mkdir(parents=True)
    (root / "ok.py").write_text("x = 1")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (root / "link.py").symlink_to(outside)
    assert safe_repo_file(1, "ok.py") is not None
    assert safe_repo_file(1, "../outside.txt") is None
    assert safe_repo_file(1, "/etc/passwd") is None
    assert safe_repo_file(1, "link.py") is None
    assert safe_repo_file(1, ".git/config") is None
