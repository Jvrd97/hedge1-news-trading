"""initial consolidated schema

Single initial migration: creates the full schema as defined by the current
SQLAlchemy models (account_snapshots, news, url_whitelist, llm_calls, signals,
trade_intents, trades). The `prices` table is created by its own migration
`b7f2a1c9d3e4`, which chains directly off this one.

Revision ID: 9da53960bba1
Revises:
Create Date: 2026-05-14 22:03:30.563294

"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "9da53960bba1"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE _meta (
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (key)
        )
        """
    )
    op.execute(
        "INSERT INTO _meta (key, value) VALUES ('schema_version', '0001_initial')"
    )
    op.execute(
        """
        CREATE TABLE account_snapshots (
            id BIGSERIAL NOT NULL,
            account_id VARCHAR(64) NOT NULL,
            currency VARCHAR(3) NOT NULL,
            balance NUMERIC(18, 4) NOT NULL,
            available NUMERIC(18, 4) NOT NULL,
            profit_loss NUMERIC(18, 4) NOT NULL,
            synced_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_account_snapshots_account_id "
        "ON account_snapshots (account_id)"
    )
    op.execute(
        """
        CREATE TABLE news (
            id SERIAL NOT NULL,
            uuid_from_elements VARCHAR(64) NOT NULL,
            url_hash VARCHAR(64) NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            snippet TEXT NOT NULL,
            source TEXT NOT NULL,
            published_at TIMESTAMP WITH TIME ZONE NOT NULL,
            fetched_at TIMESTAMP WITH TIME ZONE NOT NULL,
            full_text TEXT,
            ai_estimated_relevance FLOAT,
            ai_estimated BOOLEAN,
            PRIMARY KEY (id),
            UNIQUE (uuid_from_elements),
            UNIQUE (url_hash)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE url_whitelist (
            id SERIAL NOT NULL,
            url_hash VARCHAR(64) NOT NULL,
            url TEXT NOT NULL,
            block_score INTEGER DEFAULT '0' NOT NULL,
            block_scraper BOOLEAN
                GENERATED ALWAYS AS (block_score > 3) STORED NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (url_hash)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE llm_calls (
            id SERIAL NOT NULL,
            news_id INTEGER NOT NULL,
            model VARCHAR(100) NOT NULL,
            decision VARCHAR(50) NOT NULL,
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            cost_usd NUMERIC(10, 6) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            run_id UUID,
            qwen_confidence NUMERIC(5, 4),
            raw_response JSONB,
            PRIMARY KEY (id),
            FOREIGN KEY(news_id) REFERENCES news (id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE signals (
            id SERIAL NOT NULL,
            news_id INTEGER NOT NULL,
            asset VARCHAR(50) NOT NULL,
            direction VARCHAR(10) NOT NULL,
            confidence NUMERIC(5, 4) NOT NULL,
            entry_offset_pct NUMERIC(8, 4) NOT NULL,
            take_profit_pct NUMERIC(8, 4) NOT NULL,
            stop_loss_pct NUMERIC(8, 4) NOT NULL,
            take_profit_price NUMERIC(18, 4),
            stop_loss_price NUMERIC(18, 4),
            entry_price_estimate NUMERIC(18, 4),
            quote_fetched_at TIMESTAMP WITH TIME ZONE,
            reasoning TEXT NOT NULL,
            clamped BOOLEAN NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            processed_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (id),
            FOREIGN KEY(news_id) REFERENCES news (id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE trade_intents (
            id BIGSERIAL NOT NULL,
            signal_id INTEGER NOT NULL,
            asset VARCHAR(8) NOT NULL,
            direction VARCHAR(8) NOT NULL,
            size NUMERIC(18, 6) NOT NULL,
            take_profit_price NUMERIC(18, 4) NOT NULL,
            stop_loss_price NUMERIC(18, 4) NOT NULL,
            entry_price_estimate NUMERIC(18, 4) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (signal_id),
            FOREIGN KEY(signal_id) REFERENCES signals (id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE trades (
            id BIGSERIAL NOT NULL,
            intent_id BIGINT NOT NULL,
            asset VARCHAR(8) NOT NULL,
            direction VARCHAR(8) NOT NULL,
            size NUMERIC(18, 6) NOT NULL,
            entry_price_estimate NUMERIC(18, 4) NOT NULL,
            take_profit_price NUMERIC(18, 4) NOT NULL,
            stop_loss_price NUMERIC(18, 4) NOT NULL,
            status VARCHAR(16) NOT NULL,
            broker_deal_reference VARCHAR(64),
            broker_order_id VARCHAR(64),
            failure_reason TEXT,
            closed_at TIMESTAMP WITH TIME ZONE,
            closed_price NUMERIC(18, 4),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (id),
            UNIQUE (intent_id),
            FOREIGN KEY(intent_id) REFERENCES trade_intents (id)
        )
        """
    )


def downgrade() -> None:
    for table in (
        "trades",
        "trade_intents",
        "signals",
        "llm_calls",
        "url_whitelist",
        "news",
        "account_snapshots",
        "_meta",
    ):
        op.execute(f"DROP TABLE {table}")
