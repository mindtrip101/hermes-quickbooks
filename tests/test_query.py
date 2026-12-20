from datetime import date

import pytest

from hermes_qbo.periods import resolve_period
from hermes_qbo.query import QueryError, compile_query


def test_compile_query_allowlists_entity_and_fields():
    sql = compile_query("Customer", filters=[("DisplayName", "LIKE", "%Acme%")], maxresults=10)
    assert sql == "SELECT * FROM Customer WHERE DisplayName LIKE '%Acme%' MAXRESULTS 10"


def test_compile_query_rejects_unknown_entity_and_raw_sql_field():
    with pytest.raises(QueryError):
        compile_query("Invoice;DROP", maxresults=5)
    with pytest.raises(QueryError):
        compile_query("Customer", filters=[("DisplayName;delete", "=", "x")])


def test_compile_query_rejects_quotes_in_values():
    with pytest.raises(QueryError):
        compile_query("Customer", filters=[("DisplayName", "=", "O'Reilly")])


def test_period_this_month_uses_injected_today():
    start, end, label = resolve_period({"period": "this_month"}, date(2026, 9, 17))
    assert start.isoformat() == "2026-09-01"
    assert end.isoformat() == "2026-09-17"
    assert label == "this_month"


def test_explicit_dates_override_period():
    start, end, label = resolve_period(
        {"period": "this_year", "start_date": "2026-01-15", "end_date": "2026-01-31"},
        date(2026, 9, 17),
    )
    assert start.isoformat() == "2026-01-15"
    assert end.isoformat() == "2026-01-31"
    assert label == "explicit"
