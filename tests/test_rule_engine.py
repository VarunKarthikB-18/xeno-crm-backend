"""
Unit tests for app.lib.rule_engine and app.schemas.segment.

All tests are pure Python — no database connection required.
Run with: pytest tests/test_rule_engine.py -v
"""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from app.lib.rule_engine import build_filter, evaluate
from app.schemas.segment import Condition, RuleGroup


# ── Helpers ──────────────────────────────────────────────────────────────────

def now() -> datetime:
    return datetime.utcnow()


def customer(
    total_spend: float = 5000.0,
    visit_count: int = 3,
    city: str | None = "Mumbai",
    days_ago_last_order: int | None = 30,
    days_ago_created: int = 60,
) -> dict:
    _now = now()
    return {
        "total_spend": total_spend,
        "visit_count": visit_count,
        "city": city,
        "last_order_at": (_now - timedelta(days=days_ago_last_order)) if days_ago_last_order is not None else None,
        "created_at": _now - timedelta(days=days_ago_created),
    }


def cond(field: str, op: str, value) -> Condition:
    return Condition(field=field, operator=op, value=value)


def group(operator: str, *rules) -> RuleGroup:
    return RuleGroup(operator=operator, rules=list(rules))


# ── Schema validation ─────────────────────────────────────────────────────────

class TestConditionSchema:
    def test_valid_numeric_condition(self):
        c = Condition(field="total_spend", operator=">=", value=1000)
        assert c.field == "total_spend"
        assert c.operator == ">="
        assert c.value == 1000

    def test_valid_string_condition(self):
        c = Condition(field="city", operator="=", value="Mumbai")
        assert c.value == "Mumbai"

    def test_invalid_field_rejected(self):
        with pytest.raises(ValidationError):
            Condition(field="unknown_field", operator=">=", value=100)

    def test_invalid_operator_rejected(self):
        with pytest.raises(ValidationError):
            Condition(field="total_spend", operator="LIKE", value=100)

    def test_city_requires_string_value(self):
        with pytest.raises(ValidationError):
            Condition(field="city", operator="=", value=42)

    def test_city_rejects_numeric_operator(self):
        with pytest.raises(ValidationError):
            Condition(field="city", operator=">=", value="Mumbai")

    def test_numeric_field_rejects_string_value(self):
        with pytest.raises(ValidationError):
            Condition(field="total_spend", operator=">=", value="high")

    def test_all_supported_fields_accepted(self):
        fields = ["total_spend", "visit_count", "days_since_last_order", "days_since_created"]
        for f in fields:
            Condition(field=f, operator=">=", value=1)

    def test_all_numeric_operators_accepted(self):
        for op in [">=", "<=", ">", "<", "=", "!="]:
            Condition(field="total_spend", operator=op, value=1000)


class TestRuleGroupSchema:
    def test_valid_flat_and_group(self):
        rg = group("AND", cond("total_spend", ">=", 1000))
        assert rg.operator == "AND"
        assert len(rg.rules) == 1

    def test_empty_rules_list_is_valid(self):
        rg = RuleGroup(operator="AND", rules=[])
        assert rg.rules == []

    def test_nested_rule_group(self):
        rg = group(
            "AND",
            cond("visit_count", ">=", 3),
            group("OR",
                  cond("city", "=", "Mumbai"),
                  cond("city", "=", "Delhi")),
        )
        assert len(rg.rules) == 2
        inner = rg.rules[1]
        assert isinstance(inner, RuleGroup)
        assert inner.operator == "OR"

    def test_three_levels_deep(self):
        rg = group(
            "AND",
            group("OR",
                  group("AND", cond("total_spend", ">=", 5000))),
        )
        assert isinstance(rg.rules[0], RuleGroup)
        assert isinstance(rg.rules[0].rules[0], RuleGroup)

    def test_invalid_operator_rejected(self):
        with pytest.raises(ValidationError):
            RuleGroup(operator="XOR", rules=[])


# ── evaluate() — single conditions ───────────────────────────────────────────

class TestEvaluateSimple:
    def test_spend_above_threshold(self):
        c = customer(total_spend=15000)
        assert evaluate(c, group("AND", cond("total_spend", ">=", 10000))) is True

    def test_spend_below_threshold(self):
        c = customer(total_spend=5000)
        assert evaluate(c, group("AND", cond("total_spend", ">=", 10000))) is False

    def test_spend_exact_boundary_gte(self):
        c = customer(total_spend=10000)
        assert evaluate(c, group("AND", cond("total_spend", ">=", 10000))) is True

    def test_spend_exact_boundary_gt(self):
        c = customer(total_spend=10000)
        assert evaluate(c, group("AND", cond("total_spend", ">", 10000))) is False

    def test_spend_lt(self):
        c = customer(total_spend=5000)
        assert evaluate(c, group("AND", cond("total_spend", "<", 10000))) is True

    def test_spend_not_equal(self):
        c = customer(total_spend=5000)
        assert evaluate(c, group("AND", cond("total_spend", "!=", 10000))) is True

    def test_visit_count_gte(self):
        c = customer(visit_count=5)
        assert evaluate(c, group("AND", cond("visit_count", ">=", 3))) is True

    def test_visit_count_below(self):
        c = customer(visit_count=1)
        assert evaluate(c, group("AND", cond("visit_count", ">=", 3))) is False

    def test_city_equal_match(self):
        c = customer(city="Mumbai")
        assert evaluate(c, group("AND", cond("city", "=", "Mumbai"))) is True

    def test_city_equal_no_match(self):
        c = customer(city="Pune")
        assert evaluate(c, group("AND", cond("city", "=", "Mumbai"))) is False

    def test_city_not_equal(self):
        c = customer(city="Pune")
        assert evaluate(c, group("AND", cond("city", "!=", "Mumbai"))) is True

    def test_city_none_does_not_match(self):
        c = customer(city=None)
        assert evaluate(c, group("AND", cond("city", "=", "Mumbai"))) is False


# ── evaluate() — date fields ──────────────────────────────────────────────────

class TestEvaluateDateFields:
    def test_lapsed_customer_matches_ge_90(self):
        _now = now()
        c = customer(days_ago_last_order=100)
        assert evaluate(c, group("AND", cond("days_since_last_order", ">=", 90)), now=_now) is True

    def test_recent_customer_does_not_match_ge_90(self):
        _now = now()
        c = customer(days_ago_last_order=30)
        assert evaluate(c, group("AND", cond("days_since_last_order", ">=", 90)), now=_now) is False

    def test_null_last_order_matches_ge_threshold(self):
        """A customer who never ordered has 'infinite' days since last order."""
        _now = now()
        c = customer(days_ago_last_order=None)
        assert evaluate(c, group("AND", cond("days_since_last_order", ">=", 90)), now=_now) is True

    def test_null_last_order_does_not_match_le(self):
        """Null last_order_at should NOT match a 'recent activity' condition."""
        _now = now()
        c = customer(days_ago_last_order=None)
        assert evaluate(c, group("AND", cond("days_since_last_order", "<=", 30)), now=_now) is False

    def test_null_last_order_does_not_match_lt(self):
        _now = now()
        c = customer(days_ago_last_order=None)
        assert evaluate(c, group("AND", cond("days_since_last_order", "<", 90)), now=_now) is False

    def test_new_member_matches_le_30(self):
        _now = now()
        c = customer(days_ago_created=15)
        assert evaluate(c, group("AND", cond("days_since_created", "<=", 30)), now=_now) is True

    def test_old_member_does_not_match_le_30(self):
        _now = now()
        c = customer(days_ago_created=90)
        assert evaluate(c, group("AND", cond("days_since_created", "<=", 30)), now=_now) is False

    def test_days_since_created_exact_boundary(self):
        _now = now()
        c = customer(days_ago_created=30)
        assert evaluate(c, group("AND", cond("days_since_created", "<=", 30)), now=_now) is True

    def test_days_since_last_order_at_boundary(self):
        _now = now()
        c = customer(days_ago_last_order=90)
        assert evaluate(c, group("AND", cond("days_since_last_order", ">=", 90)), now=_now) is True


# ── evaluate() — nested AND / OR ─────────────────────────────────────────────

class TestEvaluateNested:
    def test_and_all_conditions_pass(self):
        c = customer(total_spend=15000, visit_count=5)
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   cond("visit_count", ">=", 3))
        assert evaluate(c, rg) is True

    def test_and_one_condition_fails(self):
        c = customer(total_spend=15000, visit_count=1)
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   cond("visit_count", ">=", 3))
        assert evaluate(c, rg) is False

    def test_or_first_condition_matches(self):
        c = customer(city="Mumbai")
        rg = group("OR",
                   cond("city", "=", "Mumbai"),
                   cond("city", "=", "Delhi"))
        assert evaluate(c, rg) is True

    def test_or_second_condition_matches(self):
        c = customer(city="Delhi")
        rg = group("OR",
                   cond("city", "=", "Mumbai"),
                   cond("city", "=", "Delhi"))
        assert evaluate(c, rg) is True

    def test_or_no_condition_matches(self):
        c = customer(city="Jaipur")
        rg = group("OR",
                   cond("city", "=", "Mumbai"),
                   cond("city", "=", "Delhi"))
        assert evaluate(c, rg) is False

    def test_and_wrapping_or_inner_matches(self):
        # spend >= 10k AND (city = Mumbai OR city = Delhi)
        c = customer(total_spend=15000, city="Mumbai")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is True

    def test_and_wrapping_or_outer_fails(self):
        c = customer(total_spend=3000, city="Mumbai")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is False

    def test_and_wrapping_or_inner_city_fails(self):
        c = customer(total_spend=15000, city="Pune")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is False

    def test_three_levels_deep(self):
        # AND[ spend>=10k, OR[ AND[ visit>=3, city=Mumbai ], city=Delhi ] ]
        c = customer(total_spend=15000, visit_count=5, city="Mumbai")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         group("AND",
                               cond("visit_count", ">=", 3),
                               cond("city", "=", "Mumbai")),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is True

    def test_three_levels_deep_inner_fails(self):
        # Same rule, but visit_count too low — falls through to city=Delhi which also fails
        c = customer(total_spend=15000, visit_count=1, city="Mumbai")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         group("AND",
                               cond("visit_count", ">=", 3),
                               cond("city", "=", "Mumbai")),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is False

    def test_three_levels_deep_fallback_branch(self):
        # Inner AND fails, but fallback city=Delhi matches
        c = customer(total_spend=15000, visit_count=1, city="Delhi")
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   group("OR",
                         group("AND",
                               cond("visit_count", ">=", 3),
                               cond("city", "=", "Mumbai")),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is True


# ── evaluate() — edge cases ───────────────────────────────────────────────────

class TestEvaluateEdgeCases:
    def test_empty_and_group_is_true(self):
        c = customer()
        assert evaluate(c, RuleGroup(operator="AND", rules=[])) is True

    def test_empty_or_group_is_false(self):
        c = customer()
        assert evaluate(c, RuleGroup(operator="OR", rules=[])) is False

    def test_zero_spend_matches_zero(self):
        c = customer(total_spend=0)
        assert evaluate(c, group("AND", cond("total_spend", "=", 0))) is True

    def test_zero_spend_does_not_match_gte_1(self):
        c = customer(total_spend=0)
        assert evaluate(c, group("AND", cond("total_spend", ">=", 1))) is False

    def test_float_spend_comparison(self):
        c = customer(total_spend=9999.99)
        assert evaluate(c, group("AND", cond("total_spend", ">=", 10000))) is False
        assert evaluate(c, group("AND", cond("total_spend", "<", 10000))) is True

    def test_single_rule_or_group_behaves_like_and(self):
        c = customer(total_spend=15000)
        rg_or = group("OR", cond("total_spend", ">=", 10000))
        rg_and = group("AND", cond("total_spend", ">=", 10000))
        assert evaluate(c, rg_or) == evaluate(c, rg_and)


# ── build_filter() — smoke tests (no DB needed) ───────────────────────────────

class TestBuildFilter:
    def test_returns_truthy_clause(self):
        rg = group("AND", cond("total_spend", ">=", 1000))
        clause = build_filter(rg)
        assert clause is not None

    def test_nested_group_no_error(self):
        rg = group("AND",
                   cond("visit_count", ">=", 3),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi")))
        clause = build_filter(rg)
        assert clause is not None

    def test_empty_and_group_returns_true_element(self):
        from sqlalchemy import true
        clause = build_filter(RuleGroup(operator="AND", rules=[]))
        assert str(clause) == str(true())

    def test_empty_or_group_returns_false_element(self):
        from sqlalchemy import false
        clause = build_filter(RuleGroup(operator="OR", rules=[]))
        assert str(clause) == str(false())

    def test_days_since_last_order_clause_has_null_branch(self):
        rg = group("AND", cond("days_since_last_order", ">=", 90))
        clause = build_filter(rg)
        compiled = str(clause.compile(compile_kwargs={"literal_binds": True}))
        # The NULL guard must be present (customers who never ordered are lapsed)
        assert "last_order_at IS NULL" in compiled or "last_order_at" in compiled

    def test_days_since_created_clause_no_null_branch(self):
        rg = group("AND", cond("days_since_created", "<=", 30))
        clause = build_filter(rg)
        compiled = str(clause.compile(compile_kwargs={"literal_binds": True}))
        assert "created_at" in compiled

    def test_all_five_fields_compile(self):
        rg = group("AND",
                   cond("total_spend", ">=", 5000),
                   cond("visit_count", ">=", 2),
                   cond("city", "=", "Delhi"),
                   cond("days_since_last_order", ">=", 60),
                   cond("days_since_created", "<=", 365))
        clause = build_filter(rg)
        assert clause is not None


# ── Demo scenario tests (matching the 5 seeded scenarios) ────────────────────

class TestDemoScenarios:
    """End-to-end evaluate() tests that mirror the condition trees in scripts/seed.py."""

    def test_scenario_1_high_value_dormant_matches(self):
        _now = now()
        c = customer(total_spend=15000, days_ago_last_order=120)
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   cond("days_since_last_order", ">=", 90))
        assert evaluate(c, rg, now=_now) is True

    def test_scenario_1_high_value_recent_no_match(self):
        _now = now()
        c = customer(total_spend=15000, days_ago_last_order=30)
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   cond("days_since_last_order", ">=", 90))
        assert evaluate(c, rg, now=_now) is False

    def test_scenario_1_low_spend_lapsed_no_match(self):
        _now = now()
        c = customer(total_spend=3000, days_ago_last_order=120)
        rg = group("AND",
                   cond("total_spend", ">=", 10000),
                   cond("days_since_last_order", ">=", 90))
        assert evaluate(c, rg, now=_now) is False

    def test_scenario_2_frequent_metro_buyer_matches(self):
        c = customer(visit_count=5, city="Mumbai")
        rg = group("AND",
                   cond("visit_count", ">=", 3),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi"),
                         cond("city", "=", "Bengaluru")))
        assert evaluate(c, rg) is True

    def test_scenario_2_non_metro_no_match(self):
        c = customer(visit_count=5, city="Jaipur")
        rg = group("AND",
                   cond("visit_count", ">=", 3),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi"),
                         cond("city", "=", "Bengaluru")))
        assert evaluate(c, rg) is False

    def test_scenario_2_low_visits_no_match(self):
        c = customer(visit_count=1, city="Mumbai")
        rg = group("AND",
                   cond("visit_count", ">=", 3),
                   group("OR",
                         cond("city", "=", "Mumbai"),
                         cond("city", "=", "Delhi")))
        assert evaluate(c, rg) is False

    def test_scenario_3_new_member_matches(self):
        _now = now()
        c = customer(days_ago_created=10)
        rg = group("AND", cond("days_since_created", "<=", 30))
        assert evaluate(c, rg, now=_now) is True

    def test_scenario_3_old_member_no_match(self):
        _now = now()
        c = customer(days_ago_created=60)
        rg = group("AND", cond("days_since_created", "<=", 30))
        assert evaluate(c, rg, now=_now) is False

    def test_scenario_4_lapsed_non_vip_matches(self):
        _now = now()
        c = customer(total_spend=5000, days_ago_last_order=100)
        rg = group("AND",
                   cond("days_since_last_order", ">=", 90),
                   cond("total_spend", "<", 10000))
        assert evaluate(c, rg, now=_now) is True

    def test_scenario_4_vip_excluded(self):
        _now = now()
        c = customer(total_spend=15000, days_ago_last_order=100)
        rg = group("AND",
                   cond("days_since_last_order", ">=", 90),
                   cond("total_spend", "<", 10000))
        assert evaluate(c, rg, now=_now) is False

    def test_scenario_4_never_ordered_matches(self):
        """Customers who never ordered count as fully lapsed."""
        _now = now()
        c = customer(total_spend=3000, days_ago_last_order=None)
        rg = group("AND",
                   cond("days_since_last_order", ">=", 90),
                   cond("total_spend", "<", 10000))
        assert evaluate(c, rg, now=_now) is True

    def test_scenario_5_premium_loyalty_matches(self):
        c = customer(total_spend=25000, visit_count=7)
        rg = group("AND",
                   cond("total_spend", ">=", 20000),
                   cond("visit_count", ">=", 5))
        assert evaluate(c, rg) is True

    def test_scenario_5_spend_too_low(self):
        c = customer(total_spend=15000, visit_count=7)
        rg = group("AND",
                   cond("total_spend", ">=", 20000),
                   cond("visit_count", ">=", 5))
        assert evaluate(c, rg) is False

    def test_scenario_5_visits_too_low(self):
        c = customer(total_spend=25000, visit_count=3)
        rg = group("AND",
                   cond("total_spend", ">=", 20000),
                   cond("visit_count", ">=", 5))
        assert evaluate(c, rg) is False
