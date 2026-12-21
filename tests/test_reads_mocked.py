from hermes_qbo.catalog import TOOLS


def test_search_and_get_customer(fake):
    connector, _, _ = fake
    search = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_customers", arguments={"query": "North"})
    assert search["ok"] is True
    names = {row["DisplayName"] for row in search["data"]["entities"]}
    assert names == {"Northwind"}
    got = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_customer", arguments={"customer_id": "2"})
    assert got["data"]["DisplayName"] == "Northwind"


def test_customer_balance_and_invoices(fake):
    connector, _, _ = fake
    balance = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_customer_balance", arguments={"customer_id": "1"})
    assert balance["ok"] is True
    assert balance["data"]["balance"] == 1200.5
    assert balance["data"]["source_field"] == "Customer.Balance"
    invoices = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_get_customer_invoices",
        arguments={"customer_id": "1"},
    )
    assert invoices["ok"] is True
    assert {row["Id"] for row in invoices["data"]["entities"]} == {"10", "11"}


def test_open_and_overdue_invoices(fake):
    connector, _, _ = fake
    opened = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_open_invoices", arguments={})
    assert {row["Id"] for row in opened["data"]["entities"]} == {"10", "12"}
    overdue = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_overdue_invoices", arguments={})
    assert overdue["data"]["entities"][0]["Id"] == "10"
    assert overdue["data"]["entities"][0]["days_overdue"] == 47
    assert overdue["data"]["as_of"] == "2026-09-17"


def test_vendors_bills_and_payments(fake):
    connector, _, _ = fake
    vendors = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_vendors", arguments={"query": "Acme"})
    assert vendors["data"]["entities"][0]["DisplayName"] == "Acme"
    unpaid = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_unpaid_bills", arguments={})
    assert [row["Id"] for row in unpaid["data"]["entities"]] == ["40"]
    upcoming = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_upcoming_bills", arguments={"days": 14})
    assert upcoming["ok"] is True
    assert upcoming["data"]["window_days"] == 14
    payments = connector.dispatch(agent_id="hermes-operator", tool="qbo_search_payments", arguments={})
    assert payments["data"]["entities"][0]["Id"] == "50"


def test_accounts_and_balances(fake):
    connector, _, _ = fake
    accounts = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_accounts", arguments={})
    assert accounts["data"]["entities"][0]["Name"] == "Checking"
    balances = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_account_balances", arguments={})
    assert balances["value_kind"] == "calculated"
    assert balances["data"]["accounts"][0]["balance"] == 9000
    assert balances["data"]["accounts"][0]["source_field"] == "Account.CurrentBalance"


def test_reports_use_official_names(fake):
    connector, backend, _ = fake
    mapping = {
        "qbo_balance_sheet": "BalanceSheet",
        "qbo_cash_flow": "CashFlow",
        "qbo_accounts_receivable_aging": "AgedReceivables",
        "qbo_accounts_payable_aging": "AgedPayables",
        "qbo_sales_report": "SalesByCustomer",
    }
    for tool, report in mapping.items():
        result = connector.dispatch(agent_id="hermes-operator", tool=tool, arguments={"period": "this_month"})
        assert result["ok"] is True
        assert result["data"]["report"] == report
    urls = [str(call.url) for call in backend.calls]
    assert any("/reports/BalanceSheet" in url for url in urls)
    assert any("/reports/AgedReceivables" in url for url in urls)


def test_invalid_query_and_id_are_rejected_without_api_call(fake):
    connector, backend, _ = fake
    bad_query = connector.dispatch(
        agent_id="hermes-operator",
        tool="qbo_search_customers",
        arguments={"query": "Acme'; DROP TABLE Customer;--"},
    )
    assert bad_query["ok"] is False
    assert "invalid_query" in bad_query["errors"]
    bad_id = connector.dispatch(agent_id="hermes-operator", tool="qbo_get_invoice", arguments={"invoice_id": "10;delete"})
    assert bad_id["ok"] is False
    assert "invalid_id" in bad_id["errors"]
    assert backend.calls == []


def test_unknown_tool_is_rejected(fake):
    connector, backend, _ = fake
    result = connector.dispatch(agent_id="hermes-operator", tool="qbo_drop_company", arguments={})
    assert result["ok"] is False
    assert "unknown_tool" in result["errors"]
    assert backend.calls == []


def test_health_never_returns_tokens(fake):
    connector, _, _ = fake
    health = connector.dispatch(agent_id="hermes-operator", tool="qbo_health", arguments={})
    dumped = str(health)
    assert health["ok"] is True
    assert "access-aaa" not in dumped
    assert "refresh-aaa" not in dumped
    assert "csecret" not in dumped
    assert health["data"]["oauth"] == "valid"


def test_read_tools_are_classified_read():
    for name, spec in TOOLS.items():
        if name.startswith("qbo_create_"):
            assert spec["risk"] == "draft"
        elif name != "qbo_list_approvals":
            assert spec["risk"] in {"read", "draft"}
