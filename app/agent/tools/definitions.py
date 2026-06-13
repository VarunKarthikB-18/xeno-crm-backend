"""
Gemini function declarations for the CRM agent.

Each FunctionDeclaration describes a tool the model may call.  The parameter
schemas use OpenAPI subset — Gemini enforces the types but not recursive $refs,
so nested condition trees are typed as opaque objects with rich descriptions.
"""

from google.generativeai.types import FunctionDeclaration, Tool

# ── Shared sub-schema ─────────────────────────────────────────────────────────

_CONDITIONS_SCHEMA = {
    "type": "object",
    "description": (
        "A RuleGroup that describes the audience filter. "
        "Structure: {\"operator\": \"AND\"|\"OR\", \"rules\": [...]}. "
        "Each rule in 'rules' is either a Condition or a nested RuleGroup. "
        "\n\nCondition format: "
        "{\"field\": <field_name>, \"operator\": <op>, \"value\": <number|string>}. "
        "\n\nSupported fields and constraints:\n"
        "  total_spend        — numeric (₹); operators: >=, <=, >, <, =, !=\n"
        "  visit_count        — integer; operators: >=, <=, >, <, =, !=\n"
        "  days_since_last_order — integer days; operators: >=, <=, >, <, =, !=; "
        "NULL (never ordered) matches >= and > (treated as infinite days)\n"
        "  days_since_created — integer days since the customer record was created; "
        "operators: >=, <=, >, <, =, !=\n"
        "  city               — string; operators: = and != ONLY; value must be a string\n"
        "\nExample — customers who spent ≥10000 AND haven't ordered in 90+ days:\n"
        "{\"operator\":\"AND\",\"rules\":["
        "{\"field\":\"total_spend\",\"operator\":\">=\",\"value\":10000},"
        "{\"field\":\"days_since_last_order\",\"operator\":\">=\",\"value\":90}"
        "]}"
    ),
    "properties": {
        "operator": {
            "type": "string",
            "enum": ["AND", "OR"],
            "description": "Logical combinator for the rules array.",
        },
        "rules": {
            "type": "array",
            "description": (
                "Array of Condition objects or nested RuleGroup objects. "
                "An empty array means 'match nobody' (OR) or 'match everybody' (AND)."
            ),
            "items": {
                "type": "object",
                "description": (
                    "Either a Condition {field, operator, value} "
                    "or a nested RuleGroup {operator, rules}."
                ),
            },
        },
    },
    "required": ["operator", "rules"],
}

# ── Tool declarations ─────────────────────────────────────────────────────────

_PREVIEW_SEGMENT = FunctionDeclaration(
    name="preview_segment",
    description=(
        "Preview the number of customers who match a set of conditions "
        "WITHOUT saving anything to the database. "
        "Always call this before create_segment so the marketer can confirm the audience size."
    ),
    parameters={
        "type": "object",
        "properties": {
            "conditions": _CONDITIONS_SCHEMA,
        },
        "required": ["conditions"],
    },
)

_CREATE_SEGMENT = FunctionDeclaration(
    name="create_segment",
    description=(
        "Create and persist a named audience segment. "
        "Returns a segment_id required by draft_campaign. "
        "Only call this after the marketer has seen and accepted the preview count."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Short, descriptive segment name (e.g. 'High-Value Dormant Q1').",
            },
            "description": {
                "type": "string",
                "description": "Optional longer description of the segment's purpose.",
            },
            "conditions": _CONDITIONS_SCHEMA,
        },
        "required": ["name", "conditions"],
    },
)

_DRAFT_CAMPAIGN = FunctionDeclaration(
    name="draft_campaign",
    description=(
        "Create a DRAFT campaign linked to a segment. "
        "The campaign will not send any messages until launch_campaign is called. "
        "Returns a campaign_id."
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Campaign name (e.g. 'Win-Back April 2025').",
            },
            "segment_id": {
                "type": "string",
                "description": "ID returned by create_segment.",
            },
            "message_template": {
                "type": "string",
                "description": (
                    "Message body. Supports placeholders: "
                    "{name} (first name), {city}, {total_spend} (₹ integer), "
                    "{visit_count}. "
                    "Example: \"Hi {name}, we miss you! Here's 20%% off your next order.\""
                ),
            },
            "channel": {
                "type": "string",
                "enum": ["email", "sms", "whatsapp", "rcs"],
                "description": "Delivery channel.",
            },
        },
        "required": ["name", "segment_id", "message_template", "channel"],
    },
)

_LAUNCH_CAMPAIGN = FunctionDeclaration(
    name="launch_campaign",
    description=(
        "Launch a DRAFT campaign — transitions it to RUNNING and starts "
        "sending messages immediately. This action CANNOT be undone. "
        "IMPORTANT: Only call this after the user has explicitly confirmed they want to launch. "
        "Never call this speculatively."
    ),
    parameters={
        "type": "object",
        "properties": {
            "campaign_id": {
                "type": "string",
                "description": "ID returned by draft_campaign.",
            },
        },
        "required": ["campaign_id"],
    },
)

_GET_CAMPAIGN_STATS = FunctionDeclaration(
    name="get_campaign_stats",
    description=(
        "Retrieve the current delivery statistics for a campaign: "
        "total audience, sent, delivered, opened, read, clicked, and failed counts. "
        "Use this to report on an in-progress or completed campaign."
    ),
    parameters={
        "type": "object",
        "properties": {
            "campaign_id": {
                "type": "string",
                "description": "Campaign ID to look up.",
            },
        },
        "required": ["campaign_id"],
    },
)

# ── Exported tool bundle ──────────────────────────────────────────────────────

CRM_TOOLS = Tool(
    function_declarations=[
        _PREVIEW_SEGMENT,
        _CREATE_SEGMENT,
        _DRAFT_CAMPAIGN,
        _LAUNCH_CAMPAIGN,
        _GET_CAMPAIGN_STATS,
    ]
)
