from urllib.parse import parse_qs, urlparse

ADAPTER = {"X-QBO-Adapter-Token": "adapter-secret", "X-QBO-Agent-Id": "hermes-operator"}
OPERATOR = {"X-QBO-Operator-Token": "operator-secret"}


def test_tool_call_requires_adapter_token(api):
    client, _, _, _ = api
    denied = client.post("/v1/tools/qbo_search_customers", json={"arguments": {}}, headers={"X-QBO-Agent-Id": "hermes-operator"})
    assert denied.status_code == 401
    assert denied.json()["errors"] == ["adapter_unauthorized"]


def test_tool_call_requires_agent_header(api):
    client, _, _, _ = api
    denied = client.post(
        "/v1/tools/qbo_search_customers",
        json={"arguments": {}},
        headers={"X-QBO-Adapter-Token": "adapter-secret"},
    )
    assert denied.status_code == 403
    assert denied.json()["errors"] == ["unknown_agent"]


def test_http_read_uses_mocked_qbo(api):
    client, _, backend, _ = api
    response = client.post("/v1/tools/qbo_get_company_info", json={"arguments": {}}, headers=ADAPTER)
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["CompanyName"] == "Sandbox Co"
    assert any("/companyinfo/" in str(call.url) for call in backend.calls)
    assert "access-aaa" not in response.text


def test_http_strips_spoofed_agent_and_approve_flags(api):
    client, _, backend, _ = api
    response = client.post(
        "/v1/tools/qbo_create_invoice_draft",
        json={"arguments": {"customer_id": "1", "line_amount": 11, "agent_id": "hermes-operator", "approve": True, "write": True}},
        headers={**ADAPTER, "X-QBO-Agent-Id": "buzz-office"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert "draft_denied" in payload["errors"]
    assert backend.post_count == 0


def test_adapter_token_cannot_approve_or_execute(api):
    client, connector, backend, _ = api
    staged = client.post(
        "/v1/tools/qbo_create_invoice_draft",
        json={"arguments": {"customer_id": "1", "line_amount": 10}},
        headers=ADAPTER,
    ).json()
    action_id = staged["data"]["action"]["id"]
    decide = client.post(
        f"/v1/approvals/{action_id}/decision",
        json={"decision": "approved", "user": "operator"},
        headers={"X-QBO-Adapter-Token": "adapter-secret"},
    )
    assert decide.status_code == 403
    execute = client.post(
        f"/v1/approvals/{action_id}/execute",
        json={"user": "operator"},
        headers={"X-QBO-Adapter-Token": "adapter-secret"},
    )
    assert execute.status_code == 403
    assert connector.approvals.get(action_id)["status"] == "pending"
    assert backend.post_count == 0


def test_operator_http_approve_does_not_post_until_execute(api):
    client, _, backend, _ = api
    staged = client.post(
        "/v1/tools/qbo_create_invoice_draft",
        json={"arguments": {"customer_id": "1", "line_amount": 10}},
        headers=ADAPTER,
    ).json()
    action_id = staged["data"]["action"]["id"]
    decided = client.post(
        f"/v1/approvals/{action_id}/decision",
        json={"decision": "approve", "user": "operator"},
        headers=OPERATOR,
    )
    assert decided.status_code == 200
    assert decided.json()["status"] == "approved"
    assert backend.post_count == 0
    executed = client.post(f"/v1/approvals/{action_id}/execute", json={"user": "operator"}, headers=OPERATOR)
    assert executed.status_code == 200
    assert executed.json()["status"] == "executed"
    assert backend.post_count == 1


def test_oauth_start_requires_operator_token(api):
    client, _, _, _ = api
    denied = client.get("/v1/oauth/start", headers={"X-QBO-Adapter-Token": "adapter-secret"})
    assert denied.status_code == 401
    started = client.get("/v1/oauth/start?tenant_id=company_a", headers=OPERATOR)
    assert started.status_code == 200
    payload = started.json()
    assert "com.intuit.quickbooks.accounting" in payload["authorize_url"]
    assert "csecret" not in started.text


def test_oauth_callback_exchanges_code_against_mock(api):
    client, connector, backend, _ = api
    started = client.get("/v1/oauth/start?tenant_id=company_a", headers=OPERATOR).json()
    state = parse_qs(urlparse(started["authorize_url"]).query)["state"][0]
    callback = client.get(f"/oauth/callback?code=auth-code&state={state}&realmId=realm-http")
    assert callback.status_code == 200
    stored = connector.tokens.load("company_a")
    assert stored is not None
    assert stored.realm_id == "realm-http"
    assert stored.access_token == "access-bbb"
    assert any(call.url.host == "oauth.platform.intuit.com" for call in backend.calls)


def test_oauth_callback_rejects_missing_params(api):
    client, _, _, _ = api
    response = client.get("/oauth/callback?error=access_denied")
    assert response.status_code == 400


def test_health_and_schemas_do_not_leak_secrets(api):
    client, _, _, _ = api
    health = client.get("/health")
    assert health.status_code == 200
    assert "access-aaa" not in health.text
    assert "refresh-aaa" not in health.text
    assert "csecret" not in health.text
    schemas = client.get("/v1/tool-schemas", headers={"X-QBO-Adapter-Token": "adapter-secret"})
    assert schemas.status_code == 200
    assert "qbo_create_invoice_draft" in schemas.json()["tools"]
    assert "qbo_approve" not in schemas.json()["tools"]
