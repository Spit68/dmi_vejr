"""MeteoAlarm binary sensors."""
from homeassistant.components.binary_sensor import BinarySensorEntity

from .meteoalarm import DmiMeteoAlarmEntity
from .lightning_entities import BINARY_SENSORS, setup_lightning

async def async_setup_entry(hass, entry, async_add_entities):
    data = entry.runtime_data
    coordinator = data["meteoalarm_coordinator"]
    cities = data["cities"]
    regions = data["meteoalarm_regions"]

    def add_meteoalarm_binary_sensor(code):
        async_add_entities([
            DmiMeteoAlarm(
                coordinator,
                cities[code],
                regions.get(code)
            )
        ])
        
    setup_lightning(entry, "binary_sensor", BINARY_SENSORS, async_add_entities)        

    coordinator.register_entity_adder(
        "binary_sensor", add_meteoalarm_binary_sensor
    )

    for code in cities:
        if coordinator.city_enabled(code):
            add_meteoalarm_binary_sensor(code)

class DmiMeteoAlarm(DmiMeteoAlarmEntity, BinarySensorEntity):
    _attr_name = "MeteoAlarm"
    _attr_icon = "mdi:alert"

    def __init__(self, coordinator, city, region):
        super().__init__(
            coordinator, city, region, "meteoalarm"
        )

    @property
    def is_on(self):
        return bool(self.active_warnings)

    @property
    def extra_state_attributes(self):
        if self.region is None:
            return None

        return {
            "region_id": self.region["emma_id"],
            "region_name": self.region["name"],
            "warnings": self.active_warnings if self.available else None
        }
