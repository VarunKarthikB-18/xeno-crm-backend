from enum import Enum as PyEnum


class OrderChannel(str, PyEnum):
    online = "online"
    offline = "offline"
    app = "app"


class CampaignChannel(str, PyEnum):
    whatsapp = "whatsapp"
    sms = "sms"
    email = "email"
    rcs = "rcs"


class CampaignStatus(str, PyEnum):
    draft = "draft"
    queued = "queued"
    running = "running"
    completed = "completed"


class CommStatus(str, PyEnum):
    pending = "pending"
    sent = "sent"
    delivered = "delivered"
    failed = "failed"
    opened = "opened"
    read = "read"
    clicked = "clicked"


# Valid forward transitions for the communication lifecycle state machine
COMM_STATUS_TRANSITIONS: dict[CommStatus, set[CommStatus]] = {
    CommStatus.pending:   {CommStatus.sent, CommStatus.failed},
    CommStatus.sent:      {CommStatus.delivered, CommStatus.failed},
    CommStatus.delivered: {CommStatus.opened},
    CommStatus.opened:    {CommStatus.read},
    CommStatus.read:      {CommStatus.clicked},
    CommStatus.failed:    set(),
    CommStatus.clicked:   set(),
}
