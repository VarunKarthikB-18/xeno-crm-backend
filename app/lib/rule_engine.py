from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, false, func, or_, true

from app.models.customer import Customer
from app.schemas.segment import Condition, RuleGroup

_OP = {
    ">=": lambda col, v: col >= v,
    "<=": lambda col, v: col <= v,
    ">":  lambda col, v: col > v,
    "<":  lambda col, v: col < v,
    "=":  lambda col, v: col == v,
    "!=": lambda col, v: col != v,
}


# ── SQL filter builder ───────────────────────────────────────────────────────

def _sql_condition(cond: Condition):
    op, val = cond.operator, cond.value

    if cond.field == "days_since_last_order":
        col = Customer.last_order_at
        days = func.datediff(func.now(), col)
        # NULL last_order_at = never ordered = infinite days elapsed
        if op in (">=", ">"):
            return or_(col.is_(None), _OP[op](days, val))
        return and_(col.is_not(None), _OP[op](days, val))

    if cond.field == "days_since_created":
        return _OP[op](func.datediff(func.now(), Customer.created_at), val)

    col_map = {
        "total_spend": Customer.total_spend,
        "visit_count": Customer.visit_count,
        "city":        Customer.city,
    }
    return _OP[op](col_map[cond.field], val)


def build_filter(rule_group: RuleGroup):
    """Return a SQLAlchemy WHERE clause element for the given RuleGroup."""
    if not rule_group.rules:
        return true() if rule_group.operator == "AND" else false()

    clauses = [
        build_filter(r) if isinstance(r, RuleGroup) else _sql_condition(r)
        for r in rule_group.rules
    ]
    return (and_ if rule_group.operator == "AND" else or_)(*clauses)


# ── Pure-Python evaluator (unit tests + debugging) ───────────────────────────

def _compare(actual, operator: str, value) -> bool:
    if actual is None:
        return False
    if operator == ">=": return actual >= value
    if operator == "<=": return actual <= value
    if operator == ">":  return actual > value
    if operator == "<":  return actual < value
    if operator == "=":  return actual == value
    if operator == "!=": return actual != value
    return False


def _eval_condition(customer: dict, cond: Condition, now: datetime) -> bool:
    op, val = cond.operator, cond.value

    if cond.field == "total_spend":
        return _compare(float(customer.get("total_spend") or 0), op, val)

    if cond.field == "visit_count":
        return _compare(int(customer.get("visit_count") or 0), op, val)

    if cond.field == "city":
        return _compare(customer.get("city"), op, val)

    if cond.field == "days_since_last_order":
        lo = customer.get("last_order_at")
        if lo is None:
            # Never ordered → infinite days — matches >= and > conditions only
            return op in (">=", ">")
        if isinstance(lo, str):
            lo = datetime.fromisoformat(lo)
        return _compare((now - lo).days, op, val)

    if cond.field == "days_since_created":
        ca = customer.get("created_at", now)
        if isinstance(ca, str):
            ca = datetime.fromisoformat(ca)
        return _compare((now - ca).days, op, val)

    return False


def evaluate(customer: dict, rule_group: RuleGroup, now: datetime | None = None) -> bool:
    """Pure-Python rule evaluation — no database connection required."""
    if now is None:
        now = datetime.utcnow()

    if not rule_group.rules:
        return rule_group.operator == "AND"  # AND∅ = True, OR∅ = False

    results = [
        evaluate(customer, r, now) if isinstance(r, RuleGroup)
        else _eval_condition(customer, r, now)
        for r in rule_group.rules
    ]
    return all(results) if rule_group.operator == "AND" else any(results)
