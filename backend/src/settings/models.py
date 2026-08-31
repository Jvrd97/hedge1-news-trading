# [review:need-review] selfreview-01
# summary: runtime settings tables — the single consilium row plus job_schedules,
# the one row per scheduled job that the scheduler loop reads every iteration.
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

# The table holds exactly one row; the id is pinned so an UPDATE can never
# create a second configuration that nothing reads.
SINGLETON_ID = 1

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
    coordinator_model: Mapped[str] = mapped_column(String(128), nullable=False)
    analyst_model: Mapped[str] = mapped_column(String(128), nullable=False)
    critic_model: Mapped[str] = mapped_column(String(128), nullable=False)
    # NULL effort = leave the flag off and let the CLI pick its own default.
    coordinator_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    analyst_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    critic_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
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
