"""Expose the DMI ID for each configured location."""
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import (
    EntityCategory,
    MATCH_ALL,
    PERCENTAGE,
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN, NATIONAL_ID
from .cities import label
from .meteoalarm import DmiMeteoAlarmEntity
from .source import WeatherSources

@dataclass(frozen=True, kw_only=True)
class DmiCurrentDescription(SensorEntityDescription):
    source: str
    factor: float = 1.0

CURRENT_SENSORS = (
    DmiCurrentDescription(
        key="temperature",
        translation_key="temperature",
        source="temp",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="humidity",
        translation_key="humidity",
        source="humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0
    ),
    DmiCurrentDescription(
        key="pressure",
        translation_key="pressure",
        source="pressure",
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=UnitOfPressure.HPA,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_speed",
        translation_key="wind_speed",
        source="windSpeed",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_gust",
        translation_key="wind_gust",
        source="windGust",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_direction",
        translation_key="wind_direction",
        source="windDegree",
        device_class=SensorDeviceClass.WIND_DIRECTION,
        native_unit_of_measurement="°",
        suggested_display_precision=0
    ),
    DmiCurrentDescription(
        key="precipitation",
        translation_key="precipitation",
        source="precip1",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        suggested_display_precision=2
    ),
    DmiCurrentDescription(
        key="visibility",
        translation_key="visibility",
        source="visibility",
        factor=0.001,
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=1
    ),
)

METEOALARM_SENSORS = (
    SensorEntityDescription(
        key="meteoalarm_level",
        translation_key="meteoalarm_level",
        icon="mdi:alert"
    ),
    SensorEntityDescription(
        key="meteoalarm_count",
        translation_key="meteoalarm_count",
        icon="mdi:counter"
    ),
    SensorEntityDescription(
        key="meteoalarm_start",
        translation_key="meteoalarm_start",
        device_class=SensorDeviceClass.TIMESTAMP
    ),
    SensorEntityDescription(
        key="meteoalarm_end",
        translation_key="meteoalarm_end",
        device_class=SensorDeviceClass.TIMESTAMP
    ),
)

async def async_setup_entry(hass, entry, async_add_entities):
    entities = [
        CityId(city)
        for city in entry.runtime_data["cities"].values()
    ]

    entities.extend(
        DmiForecast(coordinator, hours)
        for coordinator in entry.runtime_data["coordinators"].values()
        for hours in (1, 3, 6)
    )

    entities.extend(
        DmiTextSensor(coordinator, kind)
        for kind, coordinator in entry.runtime_data["text_coordinators"].items()
    )

    entities.extend(
        DmiCurrentSensor(coordinator, description, entry)
        for coordinator in entry.runtime_data["coordinators"].values()
        for description in CURRENT_SENSORS
    )

    coordinator = entry.runtime_data["meteoalarm_coordinator"]
    cities = entry.runtime_data["cities"]
    regions = entry.runtime_data["meteoalarm_regions"]

    def add_meteoalarm_sensors(code):
        async_add_entities([
            DmiMeteoAlarmSensor(
                coordinator,
                cities[code],
                regions.get(code),
                description
            )
            for description in METEOALARM_SENSORS
        ])

    coordinator.register_entity_adder(
        "sensor", add_meteoalarm_sensors
    )

    async_add_entities(entities)

    for code in cities:
        if coordinator.city_enabled(code):
            add_meteoalarm_sensors(code)
            
    station_coordinator = entry.runtime_data["station_coordinator"]

    def add_station_sensor(code):
        async_add_entities([
            DmiStationSensor(
                station_coordinator,
                cities[code]
            )
        ])

    station_coordinator.register_entity_adder(
        "sensor", add_station_sensor
    )

    for code in cities:
        if station_coordinator.city_enabled(code):
            add_station_sensor(code)            

class CityId(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "DMI-ID"
    _attr_icon = "mdi:map-marker"
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, city):
        code = city["id"]
        self._attr_unique_id = f"{code}_dmi_id"
        self._attr_native_value = code
        self._attr_extra_state_attributes = dict(city)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)}, name=label(city), manufacturer="DMI",
            model="Byvejr",
        )

class DmiForecast(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:weather-partly-cloudy"
    _attr_native_value = "OK"
    _unrecorded_attributes = frozenset({MATCH_ALL})


    def __init__(self, coordinator, hours):
        super().__init__(coordinator)

        self._hours = hours
        city = coordinator.city
        code = city["id"]

        self._attr_translation_key = f"forecast_{hours}h"
        self._attr_unique_id = f"{code}_forecast_{hours}h"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def extra_state_attributes(self):
        periods = (self.coordinator.data or {}).get("periods", {})

        return {
            "timeserie": periods.get(self._hours, [])
        }
    
class DmiTextSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:text-box-outline"
    _attr_native_value = "OK"
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator, kind):
        super().__init__(coordinator)

        self._attr_name = (
            "Landudsigt" if kind == "land" else "7 døgn udsigt"
        )

        self._attr_unique_id = f"{NATIONAL_ID}_{kind}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, NATIONAL_ID)},
            name="DMI Danmark",
            manufacturer="DMI",
            model="Vejrudsigter"
        )

    @property
    def extra_state_attributes(self):
        return self.coordinator.data or {}    

class DmiCurrentSensor(WeatherSources, CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, description, entry):
        super().__init__(coordinator)

        self.entity_description = description
        city = coordinator.city
        code = city["id"]
        self.setup_sources(entry, code)

        self._attr_unique_id = f"{code}_{description.key}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        source = self.reading(self.entity_description.key)[1]
        return source != "forecast" or super().available

    @property
    def native_value(self):
        return self.reading(self.entity_description.key)[0]

    @property
    def extra_state_attributes(self):
        return {"source": self.reading(self.entity_description.key)[1]}
        
class DmiMeteoAlarmSensor(DmiMeteoAlarmEntity, SensorEntity):
    def __init__(self, coordinator, city, region, description):
        super().__init__(
            coordinator, city, region, description.key
        )

        self.entity_description = description

    @property
    def native_value(self):
        if not self.available:
            return None

        warnings = self.active_warnings
        key = self.entity_description.key

        if key == "meteoalarm_count":
            return len(warnings)

        if key == "meteoalarm_level":
            return warnings[0]["level"] if warnings else 1

        if not warnings:
            return None

        warning = warnings[0]

        if key == "meteoalarm_start":
            return datetime.fromisoformat(warning["start"])

        if key == "meteoalarm_end":
            return datetime.fromisoformat(warning["end"])

        return None

    @property
    def extra_state_attributes(self):
        if self.entity_description.key != "meteoalarm_level":
            return None

        if not self.available:
            return None

        warnings = self.active_warnings

        if not warnings:
            return {"color": "green"}

        warning = warnings[0]

        return {
            "color": warning["color"],
            "severity": warning["severity"],
            "type": warning["type"],
            "headline": warning["headline"],
            "text": warning["text"],
            "instruction": warning["instruction"]
        }        
        
class DmiStationSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "station_data"
    _attr_icon = "mdi:weather-partly-cloudy"
    _attr_native_value = "OK"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)

        self.code = city["id"]

        self._attr_unique_id = f"{self.code}_station_data"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        station_id = self.coordinator.selected_station(self.code)
        observations = (self.coordinator.data or {}).get(
            station_id, {}
        )

        return (
            super().available
            and self.coordinator.city_enabled(self.code)
            and bool(observations)
        )

    @property
    def extra_state_attributes(self):
        station_id = self.coordinator.selected_station(self.code)

        station = next(
            (
                station
                for station in self.coordinator.available_stations(
                    self.code
                )
                if station["id"] == station_id
            ),
            None
        )

        if station is None:
            return {}

        observations = (self.coordinator.data or {}).get(
            station_id, {}
        )

        return {
            "station_id": station_id,
            "station_name": station["name"],
            "distance_km": round(station["distance"], 1),
            "latitude": station["latitude"],
            "longitude": station["longitude"],
            "supported_parameters": station["parameters"],
            "observations": observations
        }        