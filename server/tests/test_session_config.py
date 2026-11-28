import pytest
from pydantic import ValidationError

from mockint.domain.session import SessionConfig


@pytest.mark.parametrize("minutes", [5, 15, 45, 50, 55, 60])
def test_duration_accepts_five_minute_steps_up_to_an_hour(minutes: int) -> None:
    config = SessionConfig(
        scope=["postgres"], tech_level="middle", language_level="B1", duration_min=minutes
    )
    assert config.snapshot().duration_min == minutes


@pytest.mark.parametrize("minutes", [0, 4, 7, 61, 65])
def test_duration_rejects_out_of_range_or_non_step_values(minutes: int) -> None:
    with pytest.raises(ValidationError, match="duration_min"):
        SessionConfig(
            scope=["postgres"], tech_level="middle", language_level="B1", duration_min=minutes
        )
