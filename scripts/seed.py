"""
Seed the database with realistic demo data using Faker.

Usage:
    python -m scripts.seed              # default: 200 customers
    python -m scripts.seed --customers 500
"""

import argparse
import hashlib
import os
import random
import sys
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

# Ensure project root is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from faker import Faker
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models import (  # noqa: F401 — registers all tables on Base.metadata
    AIConversation,
    Campaign,
    CommunicationLog,
    Customer,
    Order,
    Segment,
    User,
)
from app.models.enums import CampaignChannel, CampaignStatus, CommStatus, OrderChannel

fake = Faker("en_IN")
random.seed(42)
Faker.seed(42)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _uuid() -> str:
    return str(uuid.uuid4())


def _hash_password(password: str) -> str:
    """PBKDF2-SHA256 with a random salt; format: <salt_hex>:<hash_hex>."""
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 260_000)
    return f"{salt.hex()}:{key.hex()}"


def _past_dt(days_back_max: int = 730, days_back_min: int = 1) -> datetime:
    delta = random.randint(days_back_min, days_back_max)
    return datetime.utcnow() - timedelta(days=delta)


# ---------------------------------------------------------------------------
# Demo users
# ---------------------------------------------------------------------------

DEMO_USERS = [
    {"name": "Alice Admin", "email": "alice@xenocrm.demo", "password": "demo1234"},
    {"name": "Bob Marketer", "email": "bob@xenocrm.demo", "password": "demo1234"},
]


def seed_users(session: Session) -> list[User]:
    users = []
    for u in DEMO_USERS:
        obj = User(
            id=_uuid(),
            email=u["email"],
            name=u["name"],
            password_hash=_hash_password(u["password"]),
        )
        session.add(obj)
        users.append(obj)
    session.flush()
    return users


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------

INDIAN_CITIES = [
    "Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai",
    "Kolkata", "Pune", "Ahmedabad", "Jaipur", "Surat",
    "Lucknow", "Kanpur", "Nagpur", "Indore", "Bhopal",
]


def seed_customers(session: Session, n: int) -> list[Customer]:
    customers = []
    for _ in range(n):
        obj = Customer(
            id=_uuid(),
            name=fake.name(),
            email=fake.unique.email(),
            phone=fake.numerify("+91 ##########"),
            city=random.choice(INDIAN_CITIES),
            total_spend=Decimal("0.00"),
            visit_count=0,
            created_at=_past_dt(days_back_max=730),
        )
        session.add(obj)
        customers.append(obj)
    session.flush()
    return customers


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------

PRODUCT_CATALOG = [
    {"name": "Classic Kurta", "price": 799},
    {"name": "Denim Jacket", "price": 2499},
    {"name": "Ethnic Saree", "price": 3999},
    {"name": "Sports Shoes", "price": 1899},
    {"name": "Cotton T-Shirt", "price": 499},
    {"name": "Formal Trousers", "price": 1299},
    {"name": "Silk Dupatta", "price": 699},
    {"name": "Winter Shawl", "price": 1499},
    {"name": "Leather Wallet", "price": 899},
    {"name": "Sunglasses", "price": 599},
]


def _random_items() -> list[dict]:
    picks = random.sample(PRODUCT_CATALOG, k=random.randint(1, 4))
    return [{"name": p["name"], "qty": random.randint(1, 3), "unit_price": p["price"]} for p in picks]


def seed_orders(session: Session, customers: list[Customer]) -> None:
    for customer in customers:
        num_orders = random.choices(
            [1, 2, 3, 4, 5, 6, 7],
            weights=[20, 25, 20, 15, 10, 6, 4],
        )[0]

        total_spend = Decimal("0.00")
        last_order_at: datetime | None = None

        for _ in range(num_orders):
            items = _random_items()
            amount = Decimal(str(sum(i["qty"] * i["unit_price"] for i in items)))
            order_dt = _past_dt(days_back_max=365)

            order = Order(
                id=_uuid(),
                customer_id=customer.id,
                amount=amount,
                items=items,
                channel=random.choice(list(OrderChannel)),
                created_at=order_dt,
            )
            session.add(order)

            total_spend += amount
            if last_order_at is None or order_dt > last_order_at:
                last_order_at = order_dt

        customer.total_spend = total_spend
        customer.visit_count = num_orders
        customer.last_order_at = last_order_at

    session.flush()


# ---------------------------------------------------------------------------
# Segments  (pre-defined with realistic condition trees)
# ---------------------------------------------------------------------------

SEGMENT_DEFINITIONS = [
    {
        "name": "High-Value Customers",
        "description": "Customers who have spent ₹10,000 or more in total.",
        "conditions": {
            "operator": "AND",
            "rules": [
                {"field": "total_spend", "operator": ">=", "value": 10000},
            ],
        },
    },
    {
        "name": "Lapsed Customers",
        "description": "Customers who haven't ordered in the last 90 days.",
        "conditions": {
            "operator": "AND",
            "rules": [
                {"field": "days_since_last_order", "operator": ">=", "value": 90},
            ],
        },
    },
    {
        "name": "Frequent Buyers in Metro",
        "description": "Customers in metro cities with 3+ orders.",
        "conditions": {
            "operator": "AND",
            "rules": [
                {"field": "visit_count", "operator": ">=", "value": 3},
                {
                    "operator": "OR",
                    "rules": [
                        {"field": "city", "operator": "=", "value": "Mumbai"},
                        {"field": "city", "operator": "=", "value": "Delhi"},
                        {"field": "city", "operator": "=", "value": "Bengaluru"},
                        {"field": "city", "operator": "=", "value": "Hyderabad"},
                        {"field": "city", "operator": "=", "value": "Chennai"},
                    ],
                },
            ],
        },
    },
    {
        "name": "New Customers (Last 30 Days)",
        "description": "Customers who joined within the last 30 days.",
        "conditions": {
            "operator": "AND",
            "rules": [
                {"field": "days_since_created", "operator": "<=", "value": 30},
            ],
        },
    },
]


def _match_customer(customer: Customer, conditions: dict) -> bool:
    """Evaluate a condition tree against a customer (for preview_count)."""
    op = conditions.get("operator", "AND")
    results = []
    for rule in conditions.get("rules", []):
        if "operator" in rule and "rules" in rule:
            results.append(_match_customer(customer, rule))
        else:
            results.append(_eval_condition(customer, rule))
    if op == "AND":
        return all(results)
    return any(results)


def _eval_condition(customer: Customer, rule: dict) -> bool:
    field = rule["field"]
    op = rule["operator"]
    value = rule["value"]
    now = datetime.utcnow()

    if field == "total_spend":
        actual = float(customer.total_spend)
    elif field == "visit_count":
        actual = customer.visit_count
    elif field == "city":
        return (customer.city == value) if op == "=" else (customer.city != value)
    elif field == "days_since_last_order":
        if customer.last_order_at is None:
            return True
        actual = (now - customer.last_order_at).days
    elif field == "days_since_created":
        actual = (now - customer.created_at).days
    else:
        return False

    if op == ">=":
        return actual >= value
    if op == "<=":
        return actual <= value
    if op == ">":
        return actual > value
    if op == "<":
        return actual < value
    if op == "=":
        return actual == value
    return False


def seed_segments(
    session: Session, users: list[User], customers: list[Customer]
) -> list[tuple[Segment, list[Customer]]]:
    owner = users[0]
    result = []
    for defn in SEGMENT_DEFINITIONS:
        matched = [c for c in customers if _match_customer(c, defn["conditions"])]
        seg = Segment(
            id=_uuid(),
            name=defn["name"],
            description=defn["description"],
            conditions=defn["conditions"],
            preview_count=len(matched),
            created_by=owner.id,
            created_at=_past_dt(days_back_max=180),
        )
        session.add(seg)
        result.append((seg, matched))
    session.flush()
    return result


# ---------------------------------------------------------------------------
# Campaigns + Communication Logs
# ---------------------------------------------------------------------------

CAMPAIGN_CONFIGS = [
    {
        "name": "VIP Rewards Launch",
        "channel": CampaignChannel.email,
        "status": CampaignStatus.completed,
        "template": "Hi {name}, as one of our top customers you've unlocked exclusive VIP rewards. Use code VIP20 for 20% off your next order!",
    },
    {
        "name": "Win-Back Campaign",
        "channel": CampaignChannel.sms,
        "status": CampaignStatus.completed,
        "template": "Hi {name}, we miss you! It's been a while since your last order. Here's 15% off to welcome you back: COMEBACK15",
    },
    {
        "name": "Metro Flash Sale",
        "channel": CampaignChannel.whatsapp,
        "status": CampaignStatus.running,
        "template": "Hi {name}, 24-hour flash sale is LIVE in your city! Shop now and get free delivery on all orders above ₹999.",
    },
    {
        "name": "New Member Welcome",
        "channel": CampaignChannel.email,
        "status": CampaignStatus.draft,
        "template": "Welcome to Xeno, {name}! Your journey starts here. Enjoy 10% off your first order with code WELCOME10.",
    },
]

# Realistic delivery distribution for a completed campaign
_COMM_STATUS_WEIGHTS = [
    (CommStatus.clicked, 5),
    (CommStatus.read, 8),
    (CommStatus.opened, 12),
    (CommStatus.delivered, 30),
    (CommStatus.sent, 30),
    (CommStatus.failed, 10),
    (CommStatus.pending, 5),
]
_COMM_STATUSES, _COMM_WEIGHTS = zip(*_COMM_STATUS_WEIGHTS)


def _comm_timestamps(status: CommStatus, base: datetime) -> dict:
    ts: dict = {}
    progression = [
        CommStatus.sent, CommStatus.delivered, CommStatus.opened,
        CommStatus.read, CommStatus.clicked,
    ]
    for i, s in enumerate(progression):
        key = f"{s.value}_at"
        ts[key] = base + timedelta(minutes=random.randint(i * 5 + 1, i * 15 + 10))
        if s == status:
            break
    return ts


def seed_campaigns(
    session: Session,
    users: list[User],
    segments_with_customers: list[tuple[Segment, list[Customer]]],
) -> None:
    owner = users[1]

    for (seg, matched), cfg in zip(segments_with_customers, CAMPAIGN_CONFIGS):
        launched_at = None
        audience = matched

        if cfg["status"] in (CampaignStatus.completed, CampaignStatus.running):
            launched_at = _past_dt(days_back_max=60, days_back_min=3)
            audience = matched  # full matched audience

        campaign = Campaign(
            id=_uuid(),
            name=cfg["name"],
            segment_id=seg.id,
            message_template=cfg["template"],
            channel=cfg["channel"],
            status=cfg["status"],
            total_count=len(audience),
            created_by=owner.id,
            launched_at=launched_at,
            created_at=_past_dt(days_back_max=90, days_back_min=65),
        )
        session.add(campaign)
        session.flush()

        # Only generate comm logs for launched campaigns
        if cfg["status"] not in (CampaignStatus.completed, CampaignStatus.running):
            continue

        sent_count = delivered_count = failed_count = 0
        opened_count = read_count = clicked_count = 0

        logs = []
        for customer in audience:
            status = random.choices(_COMM_STATUSES, weights=_COMM_WEIGHTS)[0]
            message = cfg["template"].replace("{name}", customer.name.split()[0])
            base_dt = launched_at + timedelta(seconds=random.randint(0, 3600))

            log = CommunicationLog(
                id=_uuid(),
                campaign_id=campaign.id,
                customer_id=customer.id,
                message=message,
                channel=cfg["channel"].value,
                status=status,
                created_at=base_dt,
            )

            if status != CommStatus.pending and status != CommStatus.failed:
                ts = _comm_timestamps(status, base_dt)
                for attr, val in ts.items():
                    setattr(log, attr, val)

            logs.append(log)

            if status == CommStatus.failed:
                failed_count += 1
            elif status != CommStatus.pending:
                sent_count += 1
                if status in (CommStatus.delivered, CommStatus.opened,
                               CommStatus.read, CommStatus.clicked):
                    delivered_count += 1
                if status in (CommStatus.opened, CommStatus.read, CommStatus.clicked):
                    opened_count += 1
                if status in (CommStatus.read, CommStatus.clicked):
                    read_count += 1
                if status == CommStatus.clicked:
                    clicked_count += 1

        session.bulk_save_objects(logs)

        campaign.sent_count = sent_count
        campaign.delivered_count = delivered_count
        campaign.failed_count = failed_count
        campaign.opened_count = opened_count
        campaign.read_count = read_count
        campaign.clicked_count = clicked_count

    session.flush()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run(num_customers: int = 200) -> None:
    engine = create_engine(settings.DATABASE_URL_SYNC, echo=False)

    with Session(engine) as session:
        print(f"Seeding {num_customers} customers …")

        users = seed_users(session)
        print(f"  Created {len(users)} demo users")

        customers = seed_customers(session, num_customers)
        print(f"  Created {len(customers)} customers")

        seed_orders(session, customers)
        total_orders = sum(c.visit_count for c in customers)
        print(f"  Created ~{total_orders} orders")

        segs = seed_segments(session, users, customers)
        for seg, matched in segs:
            print(f"  Segment '{seg.name}': {len(matched)} customers")

        seed_campaigns(session, users, segs)
        print("  Created campaigns + communication logs")

        session.commit()
        print("Done. Database seeded successfully.")

    engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed the Xeno CRM database with demo data.")
    parser.add_argument("--customers", type=int, default=200, help="Number of customers to create")
    args = parser.parse_args()
    run(num_customers=args.customers)
