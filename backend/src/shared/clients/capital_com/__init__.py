"""Capital.com REST client — session, account, preferences, quotes, market details.

`place_order` / `confirms` land in slice 4c.
"""

from src.shared.clients.capital_com.client import CapitalClient
from src.shared.clients.capital_com.errors import (
    CapitalAuthError,
    CapitalError,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.clients.capital_com.schemas import (
    Account,
    AccountPreferences,
    DealingRules,
    MarketDetails,
)

__all__ = [
    "Account",
    "AccountPreferences",
    "CapitalAuthError",
    "CapitalClient",
    "CapitalError",
    "CapitalTransportError",
    "DealingRules",
    "IncompatibleAccountConfig",
    "MarketDetails",
]
