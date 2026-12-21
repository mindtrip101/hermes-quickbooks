import pytest

from hermes_qbo.approvals import ApprovalError
from hermes_qbo.catalog import TOOLS
from hermes_qbo.service import ConnectorError
from hermes_qbo.tenants import Tenant

DRAFT_CASES = [
    ("qbo_create_invoice_draft", {"customer_id": "1", "line_amount": 10}),
    ("qbo_create_customer_draft", {"display_name": "Pat"}),
    ("qbo_create_vendor_draft", {"display_name": "Supply Co"}),
    ("qbo_create_bill_draft", {"vendor_id": "9", "line_amount": 12}),
    ("qbo_create_estimate_draft", {"customer_id": "1", "line_amount": 15}),
    ("qbo_create_sales_receipt_draft", {"customer_id": "1", "line_amount": 15}),
    ("qbo_create_credit_memo_draft", {"customer_id": "1", "line_amount": 15}),
    ("qbo_create_purchase_draft", {"line_amount": 8}),
    ("qbo_create_payment_draft", {"customer_id": "1", "line_amount": 8}),
    ("qbo_create_item_draft", {"display_name": "Consulting"}),
    ("qbo_create_journal_entry_draft", {"line_amount": 20}),
    ("qbo_create_purchase_order_draft", {"vendor_id": "9", "line_amount": 20}),
]


def test_catalog_has_no_approve_or_execute_tool():
    names = set(TOOLS)
    assert "qbo_approve" not in names
    assert "qbo_execute" not in names
    assert all(spec["risk"] != "write" for spec in TOOLS.values())


@pytest.mark.parametrize(("tool", "arguments"), DRAFT_CASES)
def test_every_draft_tool_stays_local(fake, tool, arguments):
    connector, backend, _ = fake
    result = connector.dispatch(agent_id="hermes-operator", tool=tool, arguments=arguments)
    assert result["ok"] is True
    assert result["posted_to_quickbooks"] is False
    assert backend.post_count == 0
    assert connector.approvals.get(result["data"]["action"]["id"])["status"] == "pending"


def test_execute_without_approval_is_blocked(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10},
    )
    action_id = staged["data"]["action"]["id"]
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="operator")
    assert exc.value.code == "not_approved"
    assert backend.post_count == 0


def test_rejected_draft_cannot_be_executed(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_bill_draft",
        arguments={"vendor_id": "9", "line_amount": 12},
    )
    action_id = staged["data"]["action"]["id"]
    rejected = connector.operator_decide(action_id, decision="rejected", user="operator")
    assert rejected["status"] == "rejected"
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="operator")
    assert exc.value.code == "not_approved"
    assert backend.post_count == 0


def test_self_approval_is_forbidden(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10},
    )
    action_id = staged["data"]["action"]["id"]
    with pytest.raises(ApprovalError) as exc:
        connector.operator_decide(action_id, decision="approved", user="hermes-operator")
    assert exc.value.code == "self_approve_forbidden"
    assert backend.post_count == 0


def test_execute_requires_operator_user(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="")
    assert exc.value.code == "operator_user_required"
    assert backend.post_count == 0


def test_telegram_cannot_execute_even_after_operator_approve(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-telegram",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 25},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="hermes-telegram")
    assert exc.value.code == "self_approve_forbidden"
    assert backend.post_count == 0


def test_model_cannot_approve_via_tool_arguments(fake):
    connector, backend, _ = fake
    result = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10, "approve": True, "write": True},
    )
    assert result["posted_to_quickbooks"] is False
    assert backend.post_count == 0
    listed = connector.dispatch(agent_id="hermes-operator", tool="qbo_list_approvals", arguments={"status": "pending"})
    assert listed["ok"] is True
    assert listed["data"]["approvals"]


def test_production_writes_held_when_token_environment_is_production(fake):
    connector, backend, _ = fake
    tokens = connector.tokens.load("company_a")
    assert tokens is not None
    tokens.environment = "production"
    connector.tokens.save("company_a", tokens)
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="operator")
    assert exc.value.code == "production_writes_held"
    assert backend.post_count == 0


def test_sandbox_execute_posts_invoice_after_approval(fake):
    connector, backend, _ = fake
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_invoice_draft",
        arguments={"customer_id": "1", "line_amount": 10, "description": "sandbox only"},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    executed = connector.operator_execute(action_id, user="operator")
    assert executed["status"] == "executed"
    assert executed["qbo_object_id"] == "99"
    assert backend.post_count == 1
    post = next(call for call in backend.calls if call.method == "POST" and "oauth.platform.intuit.com" not in (call.url.host or ""))
    assert post.url.host == "sandbox-quickbooks.api.intuit.com"


def test_production_tenant_execute_requires_explicit_flag(fake):
    connector, backend, settings = fake
    old = connector.tenants["company_a"]
    connector.tenants["company_a"] = Tenant(
        tenant_id=old.tenant_id,
        display_name=old.display_name,
        environment="production",
        credentials_ref=old.credentials_ref,
        allowed_agents=old.allowed_agents,
    )
    staged = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_create_customer_draft",
        arguments={"display_name": "Live Customer"},
    )
    action_id = staged["data"]["action"]["id"]
    connector.operator_decide(action_id, decision="approved", user="operator")
    with pytest.raises(ConnectorError) as exc:
        connector.operator_execute(action_id, user="operator")
    assert exc.value.code == "production_writes_held"
    settings_enabled = settings.__class__(**{**settings.__dict__, "allow_production_writes": True})
    connector.settings = settings_enabled
    executed = connector.operator_execute(action_id, user="operator")
    assert executed["status"] == "executed"
    assert backend.post_count == 1
