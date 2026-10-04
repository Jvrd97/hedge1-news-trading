# [review:need-review] selfreview-05
# summary: turn the env-backed Settings into the ConsiliumConfig and
# ReportConfig used to seed and fall back on the stored rows.
"""Bridge between env configuration and the stored runtime settings.

Keeping the translation here means `Settings` stays a plain env reader and the
repo stays free of env knowledge.
"""

from __future__ import annotations

from src.settings.repo import ConsiliumConfig, ReportConfig, RiskConfig, SeatConfig
from src.shared.config import Settings


def consilium_defaults(settings: Settings) -> ConsiliumConfig:
    """Seat configuration implied by the CONSILIUM_* env values.

    Effort has no env knob: an unset level means the CLI decides, which is the
    behaviour every deployment had before the settings UI existed.
    """
    return ConsiliumConfig(
        coordinator=SeatConfig(settings.consilium_coordinator_model),
        analyst=SeatConfig(settings.consilium_analyst_model),
        critic=SeatConfig(settings.consilium_critic_model),
        optimist=SeatConfig(settings.consilium_optimist_model),
    )


def report_defaults(settings: Settings) -> ReportConfig:
    """Report configuration implied by the REPORT_* env values."""
    return ReportConfig(narrator_model=settings.report_narrator_model)


def risk_defaults(settings: Settings) -> RiskConfig:
    """Per-trade share of equity implied by the MAX_POSITION_PCT env value."""
    return RiskConfig(position_pct=settings.max_position_pct)
