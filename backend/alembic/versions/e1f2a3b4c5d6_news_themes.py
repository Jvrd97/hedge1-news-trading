# [review:need-review] news-themes
# summary: create news_themes (theme -> Currents queries + basket of epics) and
# seed a starter set of sector/macro shocks.
"""news_themes — sector and macro shocks mapped to baskets of epics

A thematic shock ("someone rebuilt the Adobe suite with an AI agent") rarely
names a tradeable instrument, so neither the per-epic keyword search nor the
filter prompt ever saw it. A theme carries its own Currents search terms and
the basket of epics it moves; the basket is intersected with the tradeable set
at runtime, so codes the broker does not list are harmless.

Revision ID: e1f2a3b4c5d6
Revises: 7b3e9c2d4f18
Create Date: 2026-10-09 10:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "7b3e9c2d4f18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

THEME_NAME_MAX_LENGTH = 128
DIRECTION_MAX_LENGTH = 4

# (name, description, search_terms, epics, direction_hint)
SEED_THEMES: tuple[tuple[str, str, str, tuple[str, ...], str | None], ...] = (
    (
        "AI disrupts proprietary software",
        "AI coding agents and open-source rewrites erode the moat of incumbent"
        " proprietary software vendors (creative suites, CRM, ERP, databases)."
        " News that AI rebuilt, cloned or replaced an established commercial"
        " product, or that customers cut SaaS seats in favour of AI agents, is"
        " negative for the incumbents even when no ticker is named.",
        "AI rewrite software, open source alternative Adobe,"
        " AI coding agents replace SaaS, AI disrupts software stocks,"
        " SaaS seat cuts AI agents",
        ("ADBE", "CRM", "ORCL", "NOW", "INTU", "WDAY", "SAP", "MSFT"),
        "SELL",
    ),
    (
        "AI capex and semiconductors",
        "Hyperscaler and sovereign spending on AI data centres drives demand for"
        " accelerators, memory and foundry capacity. Capex raises, large GPU"
        " orders and new data-centre builds are positive for chip makers;"
        " capex cuts, export controls or an AI-demand scare are negative.",
        "AI capex, data center spending, AI chip demand,"
        " hyperscaler capital expenditure, chip export controls",
        ("NVDA", "AMD", "AVGO", "TSM", "ASML", "MU", "MSFT", "GOOGL", "META", "AMZN"),
        None,
    ),
    (
        "Oil supply shock",
        "Physical supply disruptions and producer policy move crude prices:"
        " OPEC+ cuts, sanctions, tanker attacks, chokepoint closures and"
        " refinery outages lift oil; quota increases and demand scares push"
        " it down. Integrated majors follow the crude price.",
        "OPEC production cut, oil supply disruption, Strait of Hormuz,"
        " oil sanctions, refinery outage",
        ("OIL_CRUDE", "OIL_BRENT", "XOM", "CVX"),
        None,
    ),
    (
        "Fed rates and US inflation",
        "Federal Reserve policy expectations reprice the whole US market: a"
        " hotter inflation print or hawkish Fed guidance pressures equity"
        " indices and gold and lifts the dollar; a dovish surprise does the"
        " opposite.",
        "Federal Reserve rate decision, FOMC, US CPI inflation,"
        " Powell rates, Treasury yields surge",
        ("US500", "US100", "GOLD", "EURUSD"),
        None,
    ),
    (
        "Crypto regulation",
        "Regulatory action decides the access of capital to crypto: ETF"
        " approvals, stablecoin legislation and friendly rulings are positive,"
        " enforcement actions, exchange bans and tax crackdowns negative.",
        "crypto regulation, SEC crypto, stablecoin bill,"
        " bitcoin ETF flows, crypto exchange ban",
        ("BTCUSD", "ETHUSD", "COIN", "MSTR"),
        None,
    ),
)


def upgrade() -> None:
    themes = op.create_table(
        "news_themes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=THEME_NAME_MAX_LENGTH), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("search_terms", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "epics",
            postgresql.ARRAY(sa.String()),
            server_default=sa.text("'{}'::varchar[]"),
            nullable=False,
        ),
        sa.Column("direction_hint", sa.String(length=DIRECTION_MAX_LENGTH), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_news_themes_name"),
        sa.CheckConstraint(
            "direction_hint IS NULL OR direction_hint IN ('BUY', 'SELL')",
            name="ck_news_themes_direction_hint",
        ),
    )
    op.bulk_insert(
        themes,
        [
            {
                "name": name,
                "description": description,
                "search_terms": search_terms,
                "epics": list(epics),
                "direction_hint": direction_hint,
                "enabled": True,
            }
            for name, description, search_terms, epics, direction_hint in SEED_THEMES
        ],
    )


def downgrade() -> None:
    op.drop_table("news_themes")
