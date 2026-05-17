"""Capital.com REST client — session, account, preferences, quotes, market
details, market orders, and order confirmations.
"""

from src.shared.clients.capital_com.client import CapitalClient
from src.shared.clients.capital_com.errors import (
    CapitalAuthError,
    CapitalError,
    CapitalRejectedError,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.clients.capital_com.models import CapitalComEpic
from src.shared.clients.capital_com.schemas import (
    Account,
    AccountPreferences,
    ConfirmsResponse,
    DealingRules,
    MarketDetails,
    PlaceOrderResponse,
    PriceBarRaw,
)

__all__ = [
    "Account",
    "AccountPreferences",
    "CapitalAuthError",
    "CapitalClient",
    "CapitalComEpic",
    "CapitalError",
    "CapitalRejectedError",
    "CapitalTransportError",
    "ConfirmsResponse",
    "DealingRules",
    "IncompatibleAccountConfig",
    "MarketDetails",
    "PlaceOrderResponse",
    "PriceBarRaw",
]
