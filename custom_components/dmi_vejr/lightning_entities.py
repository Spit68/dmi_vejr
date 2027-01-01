"""Lightning sensors and binary sensors."""
import math
from datetime import UTC, datetime, timedelta

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import DEGREE, UnitOfLength
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import lightning
from .cities import label
from .const import DOMAIN, source_name

# Time, distance, direction and strength are cleared after this
LAST_KEEP = timedelta(hours=3)
# Binary sensors stay on this long after the latest strike
NEAR_KEEP = timedelta(minutes=30)
DIRECTIONS = ["n", "ne", "e", "se", "s", "sw", "w", "nw"]

def bearing(lat1, lon1, lat2, lon2):
    """Compass bearing in degrees from point 1 to point 2."""
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    x = math.sin(lon2 - lon1) * math.cos(lat2)
    y = (
        math.cos(lat1) * math.sin(lat2)
        - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    )
    return math.degrees(math.atan2(x, y)) % 360

class DmiLightningEntity(CoordinatorEntity):
    _attr_has_entity_name = True
    source = "measured"

    def __init__(self, coordinator, city, key, area="area"):
        super().__init__(coordinator)

        self.code = city["id"]
        self.area = area

        self._attr_translation_key = f"lightning_{key}"
        self._attr_unique_id = f"{self.code}_lightning_{key}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def name(self):
        suffix = source_name(self.coordinator.hass, self.source)
        return f"{super().name} ({suffix})"

    @property
    def suggested_object_id(self):
        # Keep the source out of the entity_id
        return super().name

    @property
    def available(self):
        return super().available and self.coordinator.city_enabled(self.code)

    @property
    def extra_state_attributes(self):
        return {
            "source": self.source,
            "centre": self.coordinator.centre(self.code) or "city_centre"
        }

    def now(self):
        # TEMPORARY: in test mode "now" is the latest strike in this radius
        if lightning.TEST_DAY:
            strikes = self.coordinator.strikes_for(self.code, self.area)

            if strikes:
                return strikes[-1][0]["time"]

        return datetime.now(UTC)

    def latest(self, keep=LAST_KEEP):
        """Return (strike, km) for the latest strike, or None."""
        strikes = self.coordinator.strikes_for(self.code, self.area)

        if strikes and strikes[-1][0]["time"] >= self.now() - keep:
            return strikes[-1]

        return None

class DmiLightningCount(DmiLightningEntity, SensorEntity):
    _attr_icon = "mdi:counter"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self):
        since = self.now() - lightning.KEEP

        return sum(
            1 for strike, _ in
            self.coordinator.strikes_for(self.code, self.area)
            if strike["time"] >= since
        )

class DmiLightningTime(DmiLightningEntity, SensorEntity):
    _attr_icon = "mdi:clock-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self):
        latest = self.latest()
        return latest[0]["time"] if latest else None

class DmiLightningDistance(DmiLightningEntity, SensorEntity):
    source = "calculated"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_suggested_display_precision = 1

    @property
    def native_value(self):
        latest = self.latest()
        return round(latest[1], 1) if latest else None

class DmiLightningDegrees(DmiLightningEntity, SensorEntity):
    source = "calculated"
    _attr_icon = "mdi:compass"
    _attr_native_unit_of_measurement = DEGREE

    def degrees(self):
        latest = self.latest()

        if not latest:
            return None

        latitude, longitude = self.coordinator.position(self.code)

        return bearing(
            latitude, longitude,
            latest[0]["latitude"], latest[0]["longitude"]
        )

    @property
    def native_value(self):
        degrees = self.degrees()
        return None if degrees is None else round(degrees) % 360

class DmiLightningDirection(DmiLightningDegrees):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_native_unit_of_measurement = None
    _attr_options = DIRECTIONS

    @property
    def native_value(self):
        degrees = self.degrees()

        if degrees is None:
            return None

        return DIRECTIONS[int((degrees + 22.5) // 45) % 8]

class DmiLightningCurrent(DmiLightningEntity, SensorEntity):
    _attr_icon = "mdi:flash"
    _attr_native_unit_of_measurement = "kA"

    @property
    def native_value(self):
        latest = self.latest()
        return abs(latest[0]["amp"]) if latest else None

    @property
    def extra_state_attributes(self):
        attributes = super().extra_state_attributes

        if latest := self.latest():
            strike = latest[0]
            attributes["polarity"] = (
                "negative" if strike["amp"] < 0 else "positive"
            )
            attributes["type"] = "cloud" if strike["type"] == 2 else "ground"

        return attributes

class DmiLightningNear(DmiLightningEntity, BinarySensorEntity):
    _attr_icon = "mdi:flash-alert"

    @property
    def is_on(self):
        return self.latest(NEAR_KEEP) is not None

SENSORS = (
    (DmiLightningCount, "count_area", "area"),
    (DmiLightningCount, "count_area1", "area1"),
    (DmiLightningCount, "count_area2", "area2"),
    (DmiLightningTime, "time_area", "area"),
    (DmiLightningTime, "time_area1", "area1"),
    (DmiLightningTime, "time_area2", "area2"),
    (DmiLightningDistance, "distance", "area"),
    (DmiLightningDirection, "direction", "area"),
    (DmiLightningDegrees, "degrees", "area"),
    (DmiLightningCurrent, "current", "area"),
)

BINARY_SENSORS = (
    (DmiLightningNear, "near_area1", "area1"),
    (DmiLightningNear, "near_area2", "area2"),
)

def setup_lightning(entry, platform, descriptions, async_add_entities):
    data = entry.runtime_data
    cities = data["cities"]
    coordinator = data["lightning_coordinator"]

    def add(code):
        async_add_entities([
            entity_class(coordinator, cities[code], key, area)
            for entity_class, key, area in descriptions
        ])

    coordinator.register_entity_adder(platform, add)

    for code in cities:
        if coordinator.city_enabled(code):
            add(code)