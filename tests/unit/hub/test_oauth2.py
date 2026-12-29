# -*- coding: utf-8 -*-
"""Tests for the pure-OAuth2 Hub sign-on integration."""

from pathlib import Path

import pytest

from qwenpaw.hub.auth import (
    HubAuthService,
    HubOAuthIdentityConflictError,
)
from qwenpaw.hub.config import HubConfig, OAuth2Config
from qwenpaw.hub.credentials import TenantCredentialVault
from qwenpaw.hub.oauth2_auth import (
    OAuth2Error,
    build_authorize_url,
    generate_flow,
    pkce_challenge,
    resolve_client_secret,
    username_candidates,
    userinfo_subject,
)


def _auth_service(tmp_path: Path) -> HubAuthService:
    database = tmp_path / "control.db"
    vault = TenantCredentialVault(database, tmp_path / ".vault_key")
    return HubAuthService(database, vault)


def _config(**overrides) -> OAuth2Config:
    values = {
        "enabled": True,
        "authorize_url": "https://idp.example.com/authorize",
        "token_url": "https://idp.example.com/token",
        "userinfo_url": "https://idp.example.com/userinfo",
        "client_id": "client",
        "client_secret_env": "HUB_OAUTH_SECRET",
    }
    values.update(overrides)
    return OAuth2Config.model_validate(values)


def test_default_hub_config_disables_oauth2() -> None:
    config = HubConfig()
    assert config.control_plane.oauth2.enabled is False


def test_oauth2_enabled_requires_public_base_url() -> None:
    with pytest.raises(ValueError, match="public_base_url"):
        HubConfig(
            control_plane={
                "oauth2": {
                    "enabled": True,
                    "authorize_url": "https://idp/a",
                    "token_url": "https://idp/t",
                    "userinfo_url": "https://idp/u",
                    "client_id": "x",
                    "client_secret_env": "S",
                },
            },
        )


def test_oauth2_enabled_requires_endpoints() -> None:
    with pytest.raises(ValueError, match="userinfo_url"):
        _config(userinfo_url=None)


def test_pkce_challenge_is_s256() -> None:
    challenge = pkce_challenge("verifier")
    assert challenge and "=" not in challenge and "+" not in challenge


def test_build_authorize_url_includes_pkce() -> None:
    state, verifier = generate_flow(pkce=True)
    url = build_authorize_url(
        _config(),
        "https://hub.example.com/api/auth/oauth2/callback",
        state,
        verifier,
    )
    assert "response_type=code" in url
    assert "code_challenge_method=S256" in url
    assert "code_challenge=" in url
    assert f"state={state}" in url


def test_resolve_client_secret_reads_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HUB_OAUTH_SECRET", "s3cret")
    assert resolve_client_secret(_config()) == "s3cret"


def test_resolve_client_secret_rejects_missing_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HUB_OAUTH_SECRET", raising=False)
    with pytest.raises(OAuth2Error, match="HUB_OAUTH_SECRET"):
        resolve_client_secret(_config())


def test_username_candidates_orders_and_dedupes() -> None:
    config = _config()
    data = {
        "sub": "s1",
        "username": "Alicia",
        "email": "alice@example.com",
    }
    assert username_candidates(config, data) == [
        "Alicia",
        "alice@example.com",
        "alice",
    ]


def test_username_candidates_without_email_local_part() -> None:
    config = _config(match_email_local_part=False)
    data = {"sub": "s1", "username": "Alice", "email": "alice@example.com"}
    assert username_candidates(config, data) == [
        "Alice",
        "alice@example.com",
    ]


def test_userinfo_subject_missing_raises() -> None:
    with pytest.raises(OAuth2Error, match="subject"):
        userinfo_subject(_config(), {"username": "alice"})


def test_oauth_login_merges_existing_account_by_username(
    tmp_path: Path,
) -> None:
    auth = _auth_service(tmp_path)
    local = auth.create_user(username="alice", password="password123")

    user = auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["alice"],
        admin_subjects=set(),
    )

    assert user.user_id == local.user_id
    # First OAuth login with no enabled admin bootstraps that user as admin.
    assert user.is_admin


def test_oauth_login_reuses_linked_identity(tmp_path: Path) -> None:
    auth = _auth_service(tmp_path)
    first = auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["alice"],
        admin_subjects=set(),
    )
    second = auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["someone-else"],
        admin_subjects=set(),
    )
    assert second.user_id == first.user_id


def test_oauth_login_rejects_already_linked_account(tmp_path: Path) -> None:
    auth = _auth_service(tmp_path)
    auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["alice"],
        admin_subjects=set(),
    )
    with pytest.raises(HubOAuthIdentityConflictError):
        auth.ensure_oauth_user(
            provider_id="oauth2",
            subject="s2",
            username_candidates=["alice"],
            admin_subjects=set(),
        )


def test_oauth_login_admin_subjects_promotes(tmp_path: Path) -> None:
    auth = _auth_service(tmp_path)
    user = auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["bob"],
        admin_subjects={"s1"},
    )
    assert user.is_admin


def test_oauth_login_code_is_single_use(tmp_path: Path) -> None:
    auth = _auth_service(tmp_path)
    user = auth.ensure_oauth_user(
        provider_id="oauth2",
        subject="s1",
        username_candidates=["alice"],
        admin_subjects=set(),
    )
    code = auth.issue_oauth_login_code(user.user_id)
    redeemed = auth.redeem_oauth_login_code(code)
    assert redeemed.user_id == user.user_id
    with pytest.raises(PermissionError, match="already used"):
        auth.redeem_oauth_login_code(code)
