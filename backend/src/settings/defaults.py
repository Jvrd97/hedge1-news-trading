# [review:need-review] consilium-runtime-settings
# summary: turn the env-backed Settings into the ConsiliumConfig used to seed
# and fall back on the stored row.
"""Bridge between env configuration and the stored consilium settings.

Keeping the translation here means `Settings` stays a plain env reader and the
repo stays free of env knowledge.
"""

from __future__ import annotations

from src.settings.repo import ConsiliumConfig, SeatConfig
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
    )
