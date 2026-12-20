import pytest

from hermes_qbo.intuit import IntuitError
from hermes_qbo.oauth import TokenSet


def test_query_sends_minorversion_bearer_and_sandbox_host(fake):
    connector, backend, _ = fake
    rows = connector.intuit.query("company_a", "SELECT * FROM Customer MAXRESULTS 50")
    assert rows[0]["Id"] == "1"
    request = next(call for call in backend.calls if "/query" in str(call.url))
    assert request.url.host == "sandbox-quickbooks.api.intuit.com"
    assert request.url.params.get("minorversion") == "75"
    assert request.headers["Authorization"] == "Bearer access-aaa"
    assert "/v3/company/realm-1/query" in str(request.url)


def test_query_response_pagination_metadata_is_ignored(fake):
    connector, backend, _ = fake
    backend.paginate = True
    backend.page_size = 2
    rows = connector.intuit.query("company_a", "SELECT * FROM Customer MAXRESULTS 50")
    assert [row["Id"] for row in rows] == ["1", "2"]
    request = next(call for call in backend.calls if "/query" in str(call.url))
    assert "MAXRESULTS 50" in request.url.params.get("query", "")


def test_search_customers_honors_maxresults(fake):
    connector, backend, _ = fake
    result = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_search_customers",
        arguments={"maxresults": 1},
    )
    assert result["ok"] is True
    assert len(result["data"]["entities"]) == 1
    sql = result["data"]["qbo_query"]
    assert sql.endswith("MAXRESULTS 1")
    request = next(call for call in backend.calls if "/query" in str(call.url))
    assert "MAXRESULTS 1" in request.url.params.get("query", "")


def test_maxresults_is_capped_at_100(fake):
    connector, _, _ = fake
    result = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_search_customers",
        arguments={"maxresults": 500},
    )
    assert result["ok"] is True
    assert result["data"]["qbo_query"].endswith("MAXRESULTS 100")


def test_empty_query_response_returns_no_entities(fake):
    connector, backend, _ = fake
    backend.entities["Customer"] = []
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_customers", arguments={})
    assert result["ok"] is True
    assert result["data"]["entities"] == []


def test_not_found_maps_to_error_envelope(fake):
    connector, _, _ = fake
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_customer", arguments={"customer_id": "404"})
    assert result["ok"] is False
    assert "not_found" in result["errors"]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (403, "forbidden"),
        (404, "not_found"),
        (409, "conflict"),
    ],
)
def test_client_maps_http_errors(fake, status, code):
    connector, backend, _ = fake
    backend.force_status["/query"] = status
    with pytest.raises(IntuitError) as exc:
        connector.intuit.query("company_a", "SELECT * FROM Customer MAXRESULTS 5")
    assert exc.value.code == code
    assert exc.value.status == status


def test_fault_code_from_qbo_payload(fake):
    connector, backend, _ = fake
    backend.query_status = 400
    backend.query_fault = {"Fault": {"Error": [{"Message": "Invalid query", "code": "4000"}]}}
    with pytest.raises(IntuitError) as exc:
        connector.intuit.query("company_a", "SELECT * FROM Customer MAXRESULTS 5")
    assert exc.value.code == "4000"


def test_read_retries_after_503(fake, monkeypatch):
    connector, backend, _ = fake
    monkeypatch.setattr("hermes_qbo.intuit.time.sleep", lambda _seconds: None)
    backend.unavailable_reads = 1
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_vendors", arguments={})
    assert result["ok"] is True
    assert len([call for call in backend.calls if "/query" in str(call.url)]) >= 2


def test_write_429_is_not_retried(fake):
    connector, backend, _ = fake
    backend.force_status["/invoice"] = 429
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    result = connector.operator_execute(action_id, user="operator")
    assert result["status"] == "failed"
    assert backend.post_count == 1


def test_create_sends_requestid_and_does_not_retry_writes(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_customer_draft",
        arguments={"display_name": "New Customer"},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    executed = connector.operator_execute(action_id, user="operator")
    assert executed["status"] == "executed"
    post = next(call for call in backend.calls if call.method == "POST" and "/customer" in str(call.url).lower())
    assert post.url.params.get("requestid")
    assert post.url.params.get("minorversion") == "75"


def test_write_retry_flag_is_forbidden(fake):
    connector, _, _ = fake
    with pytest.raises(IntuitError) as exc:
        connector.intuit.request("company_a", "POST", "invoice", json={}, write=True, retry_write=True)
    assert exc.value.code == "write_retry_forbidden"


def test_production_token_environment_uses_production_host(fake):
    connector, backend, settings = fake
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    connector.tokens.save(
        "company_a",
        TokenSet(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            access_expires_at=tokens.access_expires_at,
            refresh_expires_at=tokens.refresh_expires_at,
            realm_id=tokens.realm_id,
            environment="production",
            updated_at=tokens.updated_at,
            company_name=tokens.company_name,
        ),
    )
    connector.intuit.get_entity("company_a", "CompanyInfo", "realm-1")
    request = next(call for call in backend.calls if "/companyinfo/" in str(call.url))
    assert request.url.host == "quickbooks.api.intuit.com"
    assert settings.api_base("production") == "https://quickbooks.api.intuit.com"
