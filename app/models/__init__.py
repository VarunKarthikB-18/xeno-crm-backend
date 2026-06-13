# Import all models so Alembic's autogenerate and Base.metadata see every table.
from app.models.user import User
from app.models.customer import Customer
from app.models.order import Order
from app.models.segment import Segment
from app.models.campaign import Campaign
from app.models.communication_log import CommunicationLog
from app.models.ai_conversation import AIConversation

__all__ = [
    "User",
    "Customer",
    "Order",
    "Segment",
    "Campaign",
    "CommunicationLog",
    "AIConversation",
]
