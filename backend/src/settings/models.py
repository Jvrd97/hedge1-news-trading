# [review:need-review] apikeys-01
# summary: added api_credentials — one row, one encrypted column per provider
# credential, empty string meaning "this deployment runs on the env value".
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

# Both settings tables hold exactly one row; the id is pinned so an UPDATE can
# never create a second configuration that nothing reads.
SINGLETON_ID = 1

# A provider model name: an OpenRouter slug, a CLI alias, an OpenAI model id.
# One width for every column that stores one.
MODEL_NAME_MAX_LENGTH = 128

# A Fernet token is base64 and grows with the plaintext: a 200-character API
# key encrypts to roughly 330 characters. 1024 leaves room for any credential a
# provider is plausibly going to issue without reaching for TEXT.
ENCRYPTED_VALUE_MAX_LENGTH = 1024

# Column widths for `job_schedules`. `job_name` is an identifier we choose, a
# cron expression stays far below its bound even with names and ranges, and
# the longest IANA zone name is well inside 64 characters.
JOB_NAME_MAX_LENGTH = 64
CRON_EXPR_MAX_LENGTH = 128
TIMEZONE_MAX_LENGTH = 64


class ConsiliumSettings(Base):
    """Runtime consilium configuration — one row, edited from the UI.

    Env (`CONSILIUM_*_MODEL`) still supplies the defaults: the row is created
    from them the first time it is read, and overrides them afterwards.
    """

    __tablename__ = "consilium_settings"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_ID}", name="ck_consilium_settings_singleton"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    coordinator_model: Mapped[str] = mapped_column(
        String(MODEL_NAME_MAX_LENGTH), nullable=False
    )
    analyst_model: Mapped[str] = mapped_column(String(MODEL_NAME_MAX_LENGTH), nullable=False)
    critic_model: Mapped[str] = mapped_column(String(MODEL_NAME_MAX_LENGTH), nullable=False)
    optimist_model: Mapped[str] = mapped_column(
        String(MODEL_NAME_MAX_LENGTH), nullable=False
    )
    # NULL effort = leave the flag off and let the CLI pick its own default.
    coordinator_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    analyst_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    critic_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    optimist_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ReportSettings(Base):
    """Which model writes the narrative over a report — one row, edited in the UI.

    Separate from `consilium_settings` on purpose: the seats decide trades and
    the narrator only reads what already happened, so the two are changed for
    different reasons and must be changeable without touching each other.

    Env (`REPORT_NARRATOR_MODEL`) supplies the default the same way: the row is
    created from it on first read and overrides it afterwards.
    """

    __tablename__ = "report_settings"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_ID}", name="ck_report_settings_singleton"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    narrator_model: Mapped[str] = mapped_column(String(MODEL_NAME_MAX_LENGTH), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class RiskSettings(Base):
    """Share of equity each trade may commit — one row, edited on the dashboard.

    A fraction, not a percent: 0.02 is 2%, the same unit `_compute_size`
    multiplies by. Env (`MAX_POSITION_PCT`) seeds the row on first read.
    """

    __tablename__ = "risk_settings"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_ID}", name="ck_risk_settings_singleton"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    position_pct: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ApiCredentials(Base):
    """Provider credentials entered in the UI — one row, every value encrypted.

    A column per credential rather than a key/value table: the set is fixed by
    the code that consumes it, so a row of named columns is what the schema
    actually describes, and a typo cannot invent a credential nothing reads.

    The empty string means "not stored here", which is what makes an existing
    deployment keep working: the resolution in `settings/credentials.py` falls
    back to the env value, and a fresh install has an empty row and behaves
    exactly as it did before this table existed. NULL would say the same thing
    twice, so the columns are NOT NULL with an empty default.

    Ciphertext only. `shared/crypto.py` holds the key handling; nothing writes
    a plaintext into these columns.
    """

    __tablename__ = "api_credentials"
    __table_args__ = (
        CheckConstraint(f"id = {SINGLETON_ID}", name="ck_api_credentials_singleton"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    capital_com_api_key: Mapped[str] = mapped_column(
        String(ENCRYPTED_VALUE_MAX_LENGTH), nullable=False, server_default=text("''")
    )
    capital_com_password: Mapped[str] = mapped_column(
        String(ENCRYPTED_VALUE_MAX_LENGTH), nullable=False, server_default=text("''")
    )
    openai_api_key: Mapped[str] = mapped_column(
        String(ENCRYPTED_VALUE_MAX_LENGTH), nullable=False, server_default=text("''")
    )
    openrouter_api_key: Mapped[str] = mapped_column(
        String(ENCRYPTED_VALUE_MAX_LENGTH), nullable=False, server_default=text("''")
    )
    current_api_key: Mapped[str] = mapped_column(
        String(ENCRYPTED_VALUE_MAX_LENGTH), nullable=False, server_default=text("''")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class JobScheduleRow(Base):
    """When one named scheduled job runs — edited from the UI.

    One row per job. The scheduler re-reads the whole table every iteration,
    so an edit takes effect within a poll interval and never needs a restart.
    A disabled row is kept, not deleted: it carries the expression the operator
    will switch back on.
    """

    __tablename__ = "job_schedules"

    job_name: Mapped[str] = mapped_column(String(JOB_NAME_MAX_LENGTH), primary_key=True)
    cron_expr: Mapped[str] = mapped_column(String(CRON_EXPR_MAX_LENGTH), nullable=False)
    # IANA name, read by zoneinfo — "UTC" keeps a job on absolute time.
    timezone: Mapped[str] = mapped_column(String(TIMEZONE_MAX_LENGTH), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # The cron slot the job last fired for, not when that run finished.
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
