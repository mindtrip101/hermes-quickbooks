from urllib.parse import parse_qs, urlparse

import pytest

from hermes_qbo.oauth import OAuthError


def test_authorize_url_uses_accounting_scope_only(fake):
    connector, _, _ = fake
    payload = connector.authorize_url("company_a")
    parsed = urlparse(payload["authorize_url"])
    params = parse_qs(parsed.query)
    assert parsed.netloc == "appcenter.intuit.com"
    assert params["scope"] == ["com.intuit.quickbooks.accounting"]
    assert params["response_type"] == ["code"]
    assert params["redirect_uri"] == ["http://localhost:14112/oauth/callback"]
    assert "client_secret" not in payload["authorize_url"]
    assert payload["scope"] == "com.intuit.quickbooks.accounting"


def test_authorize_url_requires_client_credentials(fake, tmp_path):
    connector, _, settings = fake
    (settings.secrets_dir / "sandbox_client_id").unlink()
    (settings.secrets_dir / "sandbox_client_secret").unlink()
    with pytest.raises(OAuthError) as exc:
        connector.oauth.authorize_url("company_a", "sandbox")
    assert exc.value.code == "credentials_missing"


def test_exchange_code_persists_tokens_without_returning_them_in_health(fake):
    connector, backend, _ = fake
    started = connector.authorize_url("company_a")
    state = parse_qs(urlparse(started["authorize_url"]).query)["state"][0]
    tokens = connector.oauth.exchange_code(code="auth-code", state=state, realm_id="realm-new")
    assert tokens.access_token == "access-bbb"
    stored = connector.tokens.load("company_a")
    assert stored is not None
    assert stored.realm_id == "realm-new"
    health = connector.health()
    dumped = str(health)
    assert "access-bbb" not in dumped
    assert "refresh-bbb" not in dumped
    assert any(call.url.host == "oauth.platform.intuit.com" for call in backend.calls)


def test_expired_state_is_rejected(fake, monkeypatch):
    connector, _, _ = fake
    started = connector.authorize_url("company_a")
    state = parse_qs(urlparse(started["authorize_url"]).query)["state"][0]
    connector.oauth._states[state]["exp"] = 1
    with pytest.raises(OAuthError) as exc:
        connector.oauth.exchange_code(code="abc", state=state, realm_id="realm-1")
    assert exc.value.code == "invalid_state"


def test_token_exchange_http_error(fake):
    connector, backend, _ = fake
    backend.token_status = 400
    started = connector.authorize_url("company_a")
    state = parse_qs(urlparse(started["authorize_url"]).query)["state"][0]
    with pytest.raises(OAuthError) as exc:
        connector.oauth.exchange_code(code="bad", state=state, realm_id="realm-fresh")
    assert exc.value.code == "token_exchange_failed"


def test_incomplete_token_response_is_rejected(fake):
    connector, backend, _ = fake
    backend.token_payload = {"access_token": "only-access"}
    started = connector.authorize_url("company_a")
    state = parse_qs(urlparse(started["authorize_url"]).query)["state"][0]
    with pytest.raises(OAuthError) as exc:
        connector.oauth.exchange_code(code="abc", state=state, realm_id="realm-fresh")
    assert exc.value.code == "token_response_incomplete"


def test_ensure_access_refreshes_expired_token_and_rotates_refresh(fake):
    connector, backend, _ = fake
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    tokens.access_expires_at = 1
    connector.tokens.save("company_a", tokens)
    refreshed = connector.oauth.ensure_access("company_a")
    assert refreshed.access_token == "access-bbb"
    assert refreshed.refresh_token == "refresh-bbb"
    stored = connector.tokens.load("company_a")
    assert stored is not None
    assert stored.refresh_token == "refresh-bbb"
    assert any("grant_type=refresh_token" in call.content.decode() for call in backend.calls if call.url.host == "oauth.platform.intuit.com")


def test_refresh_rejection_requires_reauthorization(fake):
    connector, backend, _ = fake
    backend.token_status = 400
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    with pytest.raises(OAuthError) as exc:
        connector.oauth.refresh("company_a", tokens)
    assert exc.value.code == "reauthorization_required"
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_company_info", arguments={})
    # Access token is still marked valid, so the read uses the stored access token.
    assert result["ok"] is True


def test_expired_access_and_failed_refresh_surfaces_reauthorization(fake):
    connector, backend, _ = fake
    backend.token_status = 400
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    tokens.access_expires_at = 1
    connector.tokens.save("company_a", tokens)
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_customers", arguments={})
    assert result["ok"] is False
    assert "reauthorization_required" in result["errors"]
    assert result["data"]["reauthorization_required"] is True
    message = result["data"]["message"].lower()
    assert "authorize" in message
    assert "password" not in message or "do not send" in message


def test_missing_refresh_token_requires_reauthorization(fake):
    connector, _, _ = fake
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    tokens.access_expires_at = 1
    tokens.refresh_token = ""
    connector.tokens.save("company_a", tokens)
    with pytest.raises(OAuthError) as exc:
        connector.oauth.ensure_access("company_a")
    assert exc.value.code == "reauthorization_required"


def test_import_tokens_rejects_incomplete_payload(fake):
    connector, _, _ = fake
    with pytest.raises(OAuthError) as exc:
        connector.oauth.import_tokens(
            "company_a",
            realm_id="",
            access_token="a",
            refresh_token="b",
            environment="sandbox",
        )
    assert exc.value.code == "token_response_incomplete"


def test_token_file_mode_is_owner_only(fake):
    connector, _, settings = fake
    path = settings.tokens_dir / "company_a" / "tokens.json"
    mode = path.stat().st_mode & 0o777
    assert mode == 0o600
    public = connector.tokens.public_status("company_a")
    assert "access_token" not in public
    assert "refresh_token" not in public
    assert public["oauth"] == "valid"


def test_api_401_refreshes_once_then_succeeds(fake):
    connector, backend, _ = fake
    backend.unauthorized_reads = 1
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_company_info", arguments={})
    assert result["ok"] is True
    stored = connector.tokens.load("company_a")
    assert stored is not None
    assert stored.access_token == "access-bbb"
    assert stored.refresh_token == "refresh-bbb"


def test_second_401_requires_reauthorization(fake):
    connector, backend, _ = fake
    backend.unauthorized_reads = 5
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_company_info", arguments={})
    assert result["ok"] is False
    assert "reauthorization_required" in result["errors"]
