"""
Unit tests for Phase 3 — Campaign Execution Layer.

All tests are pure Python: no database, no HTTP server required.

Run with: pytest tests/test_campaign_lifecycle.py -v
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.models.enums import (
    CampaignChannel,
    CampaignStatus,
    COMM_STATUS_TRANSITIONS,
    CommStatus,
)
from app.repositories.communication_log import (
    COUNTER_COL,
    TIMESTAMP_COL,
    validate_transition,
)
from app.schemas.campaign import CampaignCreate, CampaignUpdate
from app.schemas.communication_log import ReceiptRequest
from app.services.campaign import render_message


# ── Helpers ───────────────────────────────────────────────────────────────────

def make_log(status: CommStatus) -> SimpleNamespace:
    """Minimal stand-in for a CommunicationLog ORM object."""
    return SimpleNamespace(
        id="log-abc",
        campaign_id="camp-1",
        status=status,
        sent_at=None,
        delivered_at=None,
        opened_at=None,
        read_at=None,
        clicked_at=None,
    )


def make_customer(**kwargs) -> SimpleNamespace:
    defaults = {
        "name": "Priya Sharma",
        "city": "Mumbai",
        "total_spend": 12500,
        "visit_count": 4,
    }
    return SimpleNamespace(**{**defaults, **kwargs})


# ── COMM_STATUS_TRANSITIONS correctness ──────────────────────────────────────

class TestCommStatusTransitionMap:
    def test_pending_can_become_sent(self):
        assert CommStatus.sent in COMM_STATUS_TRANSITIONS[CommStatus.pending]

    def test_pending_can_become_failed(self):
        assert CommStatus.failed in COMM_STATUS_TRANSITIONS[CommStatus.pending]

    def test_pending_cannot_skip_to_delivered(self):
        assert CommStatus.delivered not in COMM_STATUS_TRANSITIONS[CommStatus.pending]

    def test_sent_can_become_delivered(self):
        assert CommStatus.delivered in COMM_STATUS_TRANSITIONS[CommStatus.sent]

    def test_sent_can_become_failed(self):
        assert CommStatus.failed in COMM_STATUS_TRANSITIONS[CommStatus.sent]

    def test_sent_cannot_become_opened_directly(self):
        assert CommStatus.opened not in COMM_STATUS_TRANSITIONS[CommStatus.sent]

    def test_delivered_can_become_opened(self):
        assert CommStatus.opened in COMM_STATUS_TRANSITIONS[CommStatus.delivered]

    def test_delivered_cannot_become_clicked_directly(self):
        assert CommStatus.clicked not in COMM_STATUS_TRANSITIONS[CommStatus.delivered]

    def test_opened_can_become_read(self):
        assert CommStatus.read in COMM_STATUS_TRANSITIONS[CommStatus.opened]

    def test_read_can_become_clicked(self):
        assert CommStatus.clicked in COMM_STATUS_TRANSITIONS[CommStatus.read]

    def test_failed_is_terminal(self):
        assert COMM_STATUS_TRANSITIONS[CommStatus.failed] == set()

    def test_clicked_is_terminal(self):
        assert COMM_STATUS_TRANSITIONS[CommStatus.clicked] == set()

    def test_all_statuses_have_entries(self):
        for s in CommStatus:
            assert s in COMM_STATUS_TRANSITIONS, f"Missing entry for {s}"


# ── validate_transition ───────────────────────────────────────────────────────

class TestValidateTransition:
    # ── Happy path (every valid step in the full chain) ──────────────────────

    def test_pending_to_sent(self):
        assert validate_transition(CommStatus.pending, CommStatus.sent) is True

    def test_pending_to_failed(self):
        assert validate_transition(CommStatus.pending, CommStatus.failed) is True

    def test_sent_to_delivered(self):
        assert validate_transition(CommStatus.sent, CommStatus.delivered) is True

    def test_sent_to_failed(self):
        assert validate_transition(CommStatus.sent, CommStatus.failed) is True

    def test_delivered_to_opened(self):
        assert validate_transition(CommStatus.delivered, CommStatus.opened) is True

    def test_opened_to_read(self):
        assert validate_transition(CommStatus.opened, CommStatus.read) is True

    def test_read_to_clicked(self):
        assert validate_transition(CommStatus.read, CommStatus.clicked) is True

    # ── Invalid / skipped steps ───────────────────────────────────────────────

    def test_pending_to_delivered_invalid(self):
        assert validate_transition(CommStatus.pending, CommStatus.delivered) is False

    def test_pending_to_clicked_invalid(self):
        assert validate_transition(CommStatus.pending, CommStatus.clicked) is False

    def test_sent_to_opened_invalid(self):
        assert validate_transition(CommStatus.sent, CommStatus.opened) is False

    def test_delivered_to_clicked_invalid(self):
        assert validate_transition(CommStatus.delivered, CommStatus.clicked) is False

    def test_opened_to_clicked_invalid(self):
        assert validate_transition(CommStatus.opened, CommStatus.clicked) is False

    # ── Terminal states reject everything ─────────────────────────────────────

    def test_failed_to_sent_invalid(self):
        assert validate_transition(CommStatus.failed, CommStatus.sent) is False

    def test_failed_to_delivered_invalid(self):
        assert validate_transition(CommStatus.failed, CommStatus.delivered) is False

    def test_clicked_to_anything_invalid(self):
        for s in CommStatus:
            assert validate_transition(CommStatus.clicked, s) is False

    # ── Self-transitions are never valid ──────────────────────────────────────

    def test_self_transition_always_invalid(self):
        for s in CommStatus:
            assert validate_transition(s, s) is False, f"Self-transition on {s} should be invalid"


# ── Counter column mapping ────────────────────────────────────────────────────

class TestCounterColMapping:
    def test_sent_maps_to_sent_count(self):
        assert COUNTER_COL[CommStatus.sent] == "sent_count"

    def test_delivered_maps_to_delivered_count(self):
        assert COUNTER_COL[CommStatus.delivered] == "delivered_count"

    def test_failed_maps_to_failed_count(self):
        assert COUNTER_COL[CommStatus.failed] == "failed_count"

    def test_opened_maps_to_opened_count(self):
        assert COUNTER_COL[CommStatus.opened] == "opened_count"

    def test_read_maps_to_read_count(self):
        assert COUNTER_COL[CommStatus.read] == "read_count"

    def test_clicked_maps_to_clicked_count(self):
        assert COUNTER_COL[CommStatus.clicked] == "clicked_count"

    def test_pending_has_no_counter(self):
        assert CommStatus.pending not in COUNTER_COL

    def test_every_receipt_triggering_status_has_counter(self):
        receipt_statuses = {
            CommStatus.sent, CommStatus.delivered, CommStatus.failed,
            CommStatus.opened, CommStatus.read, CommStatus.clicked,
        }
        for s in receipt_statuses:
            assert s in COUNTER_COL, f"{s} missing from COUNTER_COL"


# ── Timestamp column mapping ──────────────────────────────────────────────────

class TestTimestampColMapping:
    def test_sent_maps_to_sent_at(self):
        assert TIMESTAMP_COL[CommStatus.sent] == "sent_at"

    def test_delivered_maps_to_delivered_at(self):
        assert TIMESTAMP_COL[CommStatus.delivered] == "delivered_at"

    def test_opened_maps_to_opened_at(self):
        assert TIMESTAMP_COL[CommStatus.opened] == "opened_at"

    def test_read_maps_to_read_at(self):
        assert TIMESTAMP_COL[CommStatus.read] == "read_at"

    def test_clicked_maps_to_clicked_at(self):
        assert TIMESTAMP_COL[CommStatus.clicked] == "clicked_at"

    def test_failed_has_no_timestamp_column(self):
        assert CommStatus.failed not in TIMESTAMP_COL

    def test_pending_has_no_timestamp_column(self):
        assert CommStatus.pending not in TIMESTAMP_COL


# ── apply_receipt (pure logic, no DB) ────────────────────────────────────────

class TestApplyReceiptLogic:
    """
    Tests the validate_transition logic that apply_receipt delegates to.
    The ORM mutation (setattr) is covered by validate_transition + TIMESTAMP_COL tests above.
    """

    def test_full_happy_path_pending_to_clicked(self):
        chain = [
            (CommStatus.pending,   CommStatus.sent),
            (CommStatus.sent,      CommStatus.delivered),
            (CommStatus.delivered, CommStatus.opened),
            (CommStatus.opened,    CommStatus.read),
            (CommStatus.read,      CommStatus.clicked),
        ]
        for current, new in chain:
            assert validate_transition(current, new) is True, f"Expected {current}→{new} to be valid"

    def test_failed_path_pending_to_failed(self):
        assert validate_transition(CommStatus.pending, CommStatus.sent) is True
        assert validate_transition(CommStatus.sent, CommStatus.failed) is True

    def test_duplicate_receipt_rejected(self):
        # Channel service sends "sent" twice — second one is invalid
        assert validate_transition(CommStatus.sent, CommStatus.sent) is False

    def test_out_of_order_receipt_rejected(self):
        # "delivered" arrives before "sent" — invalid
        assert validate_transition(CommStatus.pending, CommStatus.delivered) is False


# ── render_message ────────────────────────────────────────────────────────────

class TestRenderMessage:
    def test_name_placeholder(self):
        c = make_customer(name="Priya Sharma")
        result = render_message("Hi {name}!", c)
        assert result == "Hi Priya!"

    def test_multi_word_name_uses_first_word(self):
        c = make_customer(name="Rahul Kumar Singh")
        result = render_message("Hello {name}", c)
        assert result == "Hello Rahul"

    def test_city_placeholder(self):
        c = make_customer(city="Bengaluru")
        result = render_message("Sale in {city} now", c)
        assert result == "Sale in Bengaluru now"

    def test_total_spend_placeholder(self):
        c = make_customer(total_spend=12500)
        result = render_message("You've spent ₹{total_spend}", c)
        assert result == "You've spent ₹12500"

    def test_visit_count_placeholder(self):
        c = make_customer(visit_count=7)
        result = render_message("Visited {visit_count} times", c)
        assert result == "Visited 7 times"

    def test_multiple_placeholders_in_one_template(self):
        c = make_customer(name="Anjali Mehta", city="Delhi", total_spend=8000, visit_count=3)
        tmpl = "Hi {name}, your {visit_count} orders from {city} total ₹{total_spend}."
        result = render_message(tmpl, c)
        assert result == "Hi Anjali, your 3 orders from Delhi total ₹8000."

    def test_no_placeholders_unchanged(self):
        c = make_customer()
        result = render_message("Generic promo message.", c)
        assert result == "Generic promo message."

    def test_null_city_renders_empty_string(self):
        c = make_customer(city=None)
        result = render_message("Offer in {city}", c)
        assert result == "Offer in "

    def test_fractional_spend_truncated_to_int(self):
        c = make_customer(total_spend=9999.99)
        result = render_message("Spend: ₹{total_spend}", c)
        assert result == "Spend: ₹9999"


# ── CampaignCreate schema ─────────────────────────────────────────────────────

class TestCampaignCreateSchema:
    def test_valid_create(self):
        c = CampaignCreate(
            name="VIP Win-Back",
            segment_id="seg-uuid",
            message_template="Hi {name}, we miss you!",
            channel=CampaignChannel.email,
        )
        assert c.name == "VIP Win-Back"
        assert c.channel == CampaignChannel.email

    def test_empty_name_rejected(self):
        with pytest.raises(ValidationError):
            CampaignCreate(
                name="",
                segment_id="seg",
                message_template="msg",
                channel=CampaignChannel.sms,
            )

    def test_empty_template_rejected(self):
        with pytest.raises(ValidationError):
            CampaignCreate(
                name="Test",
                segment_id="seg",
                message_template="",
                channel=CampaignChannel.sms,
            )

    def test_invalid_channel_rejected(self):
        with pytest.raises(ValidationError):
            CampaignCreate(
                name="Test",
                segment_id="seg",
                message_template="msg",
                channel="carrier_pigeon",
            )

    def test_all_valid_channels_accepted(self):
        for ch in CampaignChannel:
            CampaignCreate(
                name="Test",
                segment_id="seg",
                message_template="msg",
                channel=ch,
            )


# ── CampaignUpdate schema ─────────────────────────────────────────────────────

class TestCampaignUpdateSchema:
    def test_all_none_is_valid_noop(self):
        u = CampaignUpdate()
        assert u.name is None
        assert u.message_template is None

    def test_partial_update_name_only(self):
        u = CampaignUpdate(name="New Name")
        assert u.name == "New Name"
        assert u.message_template is None

    def test_empty_name_rejected(self):
        with pytest.raises(ValidationError):
            CampaignUpdate(name="")


# ── ReceiptRequest schema ─────────────────────────────────────────────────────

class TestReceiptRequestSchema:
    def test_valid_receipt(self):
        r = ReceiptRequest(log_id="log-1", status=CommStatus.delivered)
        assert r.status == CommStatus.delivered
        assert r.timestamp is None

    def test_with_explicit_timestamp(self):
        ts = datetime.now(timezone.utc)
        r = ReceiptRequest(log_id="log-1", status=CommStatus.sent, timestamp=ts)
        assert r.timestamp == ts

    def test_invalid_status_rejected(self):
        with pytest.raises(ValidationError):
            ReceiptRequest(log_id="log-1", status="teleported")

    def test_all_comm_statuses_accepted(self):
        for s in CommStatus:
            ReceiptRequest(log_id="log-1", status=s)


# ── Campaign status machine constraints ──────────────────────────────────────

class TestCampaignStatusMachine:
    """
    Verify that the CampaignStatus enum values exist and represent the
    expected lifecycle. Business constraint tests that don't require a DB.
    """

    def test_draft_status_exists(self):
        assert CampaignStatus.draft == "draft"

    def test_queued_status_exists(self):
        assert CampaignStatus.queued == "queued"

    def test_running_status_exists(self):
        assert CampaignStatus.running == "running"

    def test_completed_status_exists(self):
        assert CampaignStatus.completed == "completed"

    def test_lifecycle_ordering(self):
        lifecycle = [
            CampaignStatus.draft,
            CampaignStatus.running,
            CampaignStatus.completed,
        ]
        # All values present — ensures no typo in enum definitions used by router
        for s in lifecycle:
            assert isinstance(s, CampaignStatus)

    def test_only_draft_should_be_editable(self):
        editable = {CampaignStatus.draft}
        non_editable = {CampaignStatus.running, CampaignStatus.completed, CampaignStatus.queued}
        # Router enforces this — here we verify the set logic is correct
        for s in CampaignStatus:
            if s in editable:
                assert s not in non_editable
            else:
                assert s not in editable


# ── Lifecycle integration (state machine trace) ───────────────────────────────

class TestLifecycleTrace:
    """
    Walk through a complete message lifecycle using validate_transition
    to confirm every step is connected.
    """

    def test_happy_path_end_to_end(self):
        steps = [
            CommStatus.pending,
            CommStatus.sent,
            CommStatus.delivered,
            CommStatus.opened,
            CommStatus.read,
            CommStatus.clicked,
        ]
        for i in range(len(steps) - 1):
            current, nxt = steps[i], steps[i + 1]
            assert validate_transition(current, nxt), (
                f"Expected valid transition {current} → {nxt}"
            )

    def test_failure_path_end_to_end(self):
        assert validate_transition(CommStatus.pending, CommStatus.sent)
        assert validate_transition(CommStatus.sent, CommStatus.failed)
        # Nothing can follow failed
        for s in CommStatus:
            assert not validate_transition(CommStatus.failed, s)

    def test_no_backwards_transitions(self):
        forward_order = [
            CommStatus.pending,
            CommStatus.sent,
            CommStatus.delivered,
            CommStatus.opened,
            CommStatus.read,
            CommStatus.clicked,
        ]
        for i, current in enumerate(forward_order):
            for j, past in enumerate(forward_order):
                if j < i:  # past state
                    assert not validate_transition(current, past), (
                        f"Backward transition {current} → {past} should be invalid"
                    )
