"""Expose the DMI ID for each configured location."""
from dataclasses import dataclass
import math
import logging
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance, history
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
    ATTR_UNIT_OF_MEASUREMENT,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN, NATIONAL_ID
from .cities import label
from .meteoalarm import DmiMeteoAlarmEntity
from .source import VALUES, WeatherSources
from .weather_codes import GROUPS, WEATHER_CODES

@dataclass(frozen=True, kw_only=True)
class DmiCurrentDescription(SensorEntityDescription):
    source: str
    factor: float = 1.0

# key: (own sensor, calculation, minutes)
PAST_HOUR = {
    "temp_max_past1h": ("temperature", "max", 60),
    "temp_mean_past1h": ("temperature", "mean", 60),
    "temp_min_past1h": ("temperature", "min", 60),
    "wind_gust_always_past1h": ("wind_gust", "max", 60),
    "wind_min": ("wind_speed", "min", 10),
    "wind_min_past1h": ("wind_speed", "min", 60),
    "wind_dir_past1h": ("wind_direction", "direction", 60),
    "wind_max_per10min_past1h": ("wind_speed", "max10", 60),    
}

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
        key="pressure_at_sea",
        translation_key="pressure_at_sea",
        source="pressure_at_sea",
        device_class=SensorDeviceClass.ATMOSPHERIC_PRESSURE,
        native_unit_of_measurement=UnitOfPressure.HPA,
        suggested_display_precision=1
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
    DmiCurrentDescription(
        key="cloud_cover",
        translation_key="cloud_cover",
        source="cloudCover",
        icon="mdi:cloud-percent",
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0
    ),
    DmiCurrentDescription(
        key="cloud_height",
        translation_key="cloud_height",
        source="cloudHeight",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.METERS,
        suggested_display_precision=0
    ),
    DmiCurrentDescription(
        key="dew_point",
        translation_key="dew_point",
        source="dewPoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="humidity_1h",
        translation_key="humidity_1h",
        source="humidity1h",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0
    ),
    DmiCurrentDescription(
        key="visibility_mean",
        translation_key="visibility_mean",
        source="visibilityMean",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=1
    ),    
    DmiCurrentDescription(
        key="temp_max_past1h",
        translation_key="temp_max_past1h",
        source="temp_max_past1h",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="temp_mean_past1h",
        translation_key="temp_mean_past1h",
        source="temp_mean_past1h",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="temp_min_past1h",
        translation_key="temp_min_past1h",
        source="temp_min_past1h",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),  
    DmiCurrentDescription(
        key="wind_gust_always_past1h",
        translation_key="wind_gust_always_past1h",
        source="wind_gust_always_past1h",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_min",
        translation_key="wind_min",
        source="wind_min",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_min_past1h",
        translation_key="wind_min_past1h",
        source="wind_min_past1h",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),
    DmiCurrentDescription(
        key="wind_dir_past1h",
        translation_key="wind_dir_past1h",
        source="wind_dir_past1h",
        device_class=SensorDeviceClass.WIND_DIRECTION,
        native_unit_of_measurement="°",
        suggested_display_precision=0
    ),   
    DmiCurrentDescription(
        key="wind_max_per10min_past1h",
        translation_key="wind_max_per10min_past1h",
        source="wind_max_per10min_past1h",
        device_class=SensorDeviceClass.WIND_SPEED,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        suggested_display_precision=1
    ),    
    DmiCurrentDescription(
        key="weather",
        translation_key="weather",
        source="weather_code",
        device_class=SensorDeviceClass.ENUM,
        options=list(GROUPS),
        icon="mdi:weather-partly-cloudy"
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
        DmiSunSensor(coordinator, kind)
        for coordinator in entry.runtime_data["coordinators"].values()
        for kind in ("sunrise", "sunset")
    )

    entities.extend(
        DmiTextSensor(coordinator, kind)
        for kind, coordinator in entry.runtime_data["text_coordinators"].items()
    )

    entities.extend(
        (DmiPastHourSensor if description.key in PAST_HOUR
         else DmiWeatherSensor if description.key == "weather"
         else DmiCurrentSensor)(coordinator, description, entry)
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

class DmiSunSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator, kind):
        super().__init__(coordinator)

        self._kind = kind
        city = coordinator.city
        code = city["id"]

        self._attr_translation_key = kind
        self._attr_unique_id = f"{code}_{kind}"
        self._attr_icon = (
            "mdi:weather-sunset-up" if kind == "sunrise"
            else "mdi:weather-sunset-down"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def native_value(self):
        raw = (self.coordinator.data or {}).get("raw", {})

        try:
            # DMI giver klokkeslættet som fx "837" = 08:37
            text = raw["lastupdate"][:8] + str(raw[self._kind]).zfill(4)
            value = datetime.strptime(text, "%Y%m%d%H%M")
        except (KeyError, TypeError, ValueError):
            return None

        return value.replace(tzinfo=ZoneInfo("Europe/Copenhagen"))
    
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
        value, source = self.reading(self.entity_description.key)
        return source != "forecast" or (value is not None and super().available)

    @property
    def name(self):
        value, source = self.reading(self.entity_description.key)

        if value is None or self.entity_description.key == "precipitation":
            return super().name

        suffix = {"sensor": "sensor", "station": "lokal", "forecast": "prognose"}
        return f"{super().name} ({suffix[source]})"

    @property
    def suggested_object_id(self):
        # Keep the source out of the entity_id
        return super().name

    @property
    def native_value(self):
        return self.reading(self.entity_description.key)[0]

    @property
    def extra_state_attributes(self):
        return {"source": self.reading(self.entity_description.key)[1]}

class DmiPastHourSensor(DmiCurrentSensor):
    """Values calculated over the last minutes of an own sensor."""

    def __init__(self, coordinator, description, entry):
        super().__init__(coordinator, description, entry)
        self._own_key, self._calculation, minutes = PAST_HOUR[description.key]
        self._window = minutes * 60
        self._samples = []

    async def async_added_to_hass(self):
        await super().async_added_to_hass()

        sensor = self._own.get(self._own_key)
        if not sensor:
            return

        self.async_on_remove(async_track_state_change_event(
            self.hass, [sensor], self._sensor_changed
        ))
        self.async_on_remove(async_track_time_interval(
            self.hass, self._source_changed, timedelta(minutes=1)
        ))

        if "recorder" not in self.hass.config.components:
            return

        states = await get_instance(self.hass).async_add_executor_job(partial(
            history.state_changes_during_period,
            self.hass,
            dt_util.utcnow() - timedelta(seconds=self._window),
            entity_id=sensor,
        ))
        old = [self._sample(state) for state in states.get(sensor, [])]
        self._samples = sorted(old + self._samples, key=lambda sample: sample[0])

    def _sample(self, state):
        """Return (time, value in the DMI unit or None)."""
        _, converter, unit, _ = VALUES[self._own_key]
        try:
            value = float(state.state)
            if converter is not None:
                value = converter.convert(
                    value, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT), unit
                )
        except (ValueError, TypeError, KeyError, HomeAssistantError):
            value = None

        if value is not None and not math.isfinite(value):
            value = None

        return (state.last_updated.timestamp(), value)

    @callback
    def _sensor_changed(self, event):
        now = dt_util.utcnow().timestamp()
        state = event.data["new_state"]
        self._samples.append((now, None) if state is None else self._sample(state))

        # Keep one sample from before the period
        while len(self._samples) > 1 and self._samples[1][0] <= now - self._window:
            self._samples.pop(0)

        self.async_write_ha_state()

    def _period(self, start, end):
        """Return the values and their durations between start and end."""
        ends = [sample[0] for sample in self._samples[1:]] + [math.inf]
        values = []
        durations = []

        for (time, value), sample_end in zip(self._samples, ends):
            duration = min(sample_end, end) - max(time, start)

            if value is None or duration < 0:
                continue

            values.append(value)
            durations.append(duration)

        return values, durations

    def _own_value(self, key):
        now = dt_util.utcnow().timestamp()

        # Highest 10 minute mean within the last hour
        if self._calculation == "max10":
            means = []
            for block in range(6):
                end = now - block * 600
                values, durations = self._period(end - 600, end)
                seconds = sum(durations)
                if seconds >= 300:
                    means.append(sum(v * d for v, d in zip(values, durations)) / seconds)

            return max(means) if len(means) >= 3 else None

        values, durations = self._period(now - self._window, now)

        # Data for less than half the period: use the station instead
        seconds = sum(durations)
        if seconds < self._window / 2:
            return None

        if self._calculation == "max":
            return max(values)
        if self._calculation == "min":
            return min(values)
        if self._calculation == "mean":
            return sum(v * d for v, d in zip(values, durations)) / seconds

        # Wind direction must be averaged as angles
        x = sum(math.cos(math.radians(v)) * d for v, d in zip(values, durations))
        y = sum(math.sin(math.radians(v)) * d for v, d in zip(values, durations))
        if math.hypot(x, y) < seconds * 0.001:
            return None

        # DMI uses 360 for north
        return round(math.degrees(math.atan2(y, x))) % 360 or 360  

_LOGGER = logging.getLogger(__name__)
UNKNOWN_CODES = set()


class DmiWeatherSensor(DmiCurrentSensor):
    """Present weather as text."""

    @property
    def native_value(self):
        code = super().native_value
        if code is None:
            return None

        key = WEATHER_CODES.get(int(code))
        if key is None and int(code) not in UNKNOWN_CODES:
            UNKNOWN_CODES.add(int(code))
            _LOGGER.warning("Unknown DMI weather code: %s", int(code))

        return key

    @property
    def extra_state_attributes(self):
        code = super().native_value
        return {
            **super().extra_state_attributes,
            "code": None if code is None else int(code),
        }
        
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