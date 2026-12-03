from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum


class PropertyField(StrEnum):
    PREMISES = "premises"
    COOKING_EQUIPMENT = "cooking_equipment"
    FIRE_CONTROLS = "fire_controls"
    INSPECTION_TEST = "inspection_test"
    EXHAUST_SERVICE = "exhaust_service"
    LOSS_HISTORY = "loss_history"
    LOSS_PERIOD = "loss_period"
    POST_REPAIR_TEST = "post_repair_test"


@dataclass(frozen=True)
class Application:
    restaurant: str
    reported_repair: date | None = None
    incidents: tuple[str, ...] = ()
    property_details: dict[PropertyField, str] = field(default_factory=dict)
