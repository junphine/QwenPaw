# -*- coding: utf-8 -*-
"""Pure OAuth2 client for the QwenPaw Hub single sign-on provider.

QwenPaw Hub only trusts the server-to-server leg: the Hub exchanges the
authorization code for an access token over TLS, then reads the user's
identity from the userinfo endpoint. No client-side OAuth2 assertions or
JSON Web Tokens are accepted.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx

from .config import OAuth2Config

OAUTH2_STATE_COOKIE = "qwenpaw_oauth_state"
OAUTH2_STATE_PURPOSE = "oauth2-state"
_STATE_TTL_SECONDS = 600


class OAuth2Error(RuntimeError):
    """A user-facing OAuth2 login failure without sensitive details."""


def resolve_client_secret(config: OAuth2Config) -> str:
    """Resolve the client secret from its configured environment variable."""
    env_name = (config.client_secret_env or "").strip()
    if not env_name:
        raise OAuth2Error("OAuth2 client secret is not configured.")
    secret = os.environ.get(env_name, "")
    if not secret:
        raise OAuth2Error(
            f"OAuth2 client secret environment variable {env_name!r} is empty.",
        )
    return secret


def pkce_challenge(verifier: str) -> str:
    """Derive the S256 PKCE challenge for one code verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def generate_flow(pkce: bool) -> tuple[str, str | None]:
    """Return a fresh state value and an optional PKCE code verifier."""
    verifier = secrets.token_urlsafe(64) if pkce else None
    return secrets.token_urlsafe(32), verifier


def build_authorize_url(
    config: OAuth2Config,
    redirect_uri: str,
    state: str,
    verifier: str | None,
) -> str:
    """Build the provider authorization URL for the authorization-code flow."""
    params = {
        "response_type": "code",
        "client_id": config.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "scope": " ".join(config.scopes),
    }
    if verifier:
        params["code_challenge"] = pkce_challenge(verifier)
        params["code_challenge_method"] = "S256"
    separator = "&" if "?" in config.authorize_url else "?"
    return f"{config.authorize_url}{separator}{urlencode(params)}"


async def exchange_code(
    config: OAuth2Config,
    code: str,
    redirect_uri: str,
    verifier: str | None,
) -> dict:
    """Exchange an authorization code for tokens and identity claims."""
    secret = resolve_client_secret(config)
    data: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": config.client_id,
    }
    headers = {"Accept": "application/json"}
    if config.client_auth == "basic":
        token = base64.b64encode(
            f"{config.client_id}:{secret}".encode("utf-8"),
        ).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    else:
        data["client_secret"] = secret
    if verifier:
        data["code_verifier"] = verifier
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            response = await client.post(
                config.token_url,
                data=data,
                headers=headers,
            )
    except httpx.HTTPError as exc:
        raise OAuth2Error(
            "Could not reach the OAuth2 token endpoint.",
        ) from exc
    if response.status_code != 200:
        raise OAuth2Error(
            f"OAuth2 token endpoint rejected the login "
            f"({response.status_code}).",
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise OAuth2Error(
            "OAuth2 token endpoint returned an invalid response.",
        ) from exc
    if not isinstance(payload, dict):
        raise OAuth2Error(
            "OAuth2 token endpoint returned an invalid response.",
        )
    access_token = payload.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise OAuth2Error(
            "OAuth2 token endpoint returned no access token.",
        )
    return payload


async def fetch_userinfo(
    config: OAuth2Config,
    access_token: str,
) -> dict:
    """Return the provider userinfo document for one access token."""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
            response = await client.get(
                config.userinfo_url,
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError as exc:
        raise OAuth2Error(
            "Could not reach the OAuth2 userinfo endpoint.",
        ) from exc
    if response.status_code != 200:
        raise OAuth2Error(
            f"OAuth2 userinfo endpoint rejected the login "
            f"({response.status_code}).",
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise OAuth2Error(
            "OAuth2 userinfo endpoint returned invalid data.",
        ) from exc
    if not isinstance(data, dict):
        raise OAuth2Error(
            "OAuth2 userinfo endpoint returned invalid data.",
        )
    return data


def userinfo_subject(config: OAuth2Config, data: dict) -> str:
    """Return the stable external identity from a userinfo document."""
    field = config.subject_field
    value = data.get(field) if field else None
    if not isinstance(value, str) or not value.strip():
        raise OAuth2Error(
            "OAuth2 userinfo response is missing the configured subject "
            f"field {field!r}.",
        )
    return value.strip()


def username_candidates(config: OAuth2Config, data: dict) -> list[str]:
    """Build the ordered username candidates used to link existing accounts."""
    fields: list[str] = []
    if config.username_field:
        fields.append(config.username_field)
    if config.email_field:
        fields.append(config.email_field)
    candidates: list[str] = []
    for field in fields:
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())
    if config.match_email_local_part and config.email_field:
        email = data.get(config.email_field)
        if isinstance(email, str) and "@" in email:
            local = email.split("@", 1)[0].strip()
            if local:
                candidates.append(local)
    seen: set[str] = set()
    ordered: list[str] = []
    for candidate in candidates:
        key = candidate.casefold()
        if key not in seen:
            seen.add(key)
            ordered.append(candidate)
    return ordered


def state_ttl() -> int:
    """Return the OAuth2 state lifetime in seconds."""
    return _STATE_TTL_SECONDS
