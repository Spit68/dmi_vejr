"""Expose the DMI ID for each configured location."""
import math
import logging
import re
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    EntityCategory,
    MATCH_ALL,
    PERCENTAGE,
    UnitOfLength,
    UnitOfIrradiance,
    UnitOfPrecipitationDepth,
    UnitOfTime,
    UnitOfTemperature,    
    ATTR_UNIT_OF_MEASUREMENT,
    LIGHT_LUX,
    UV_INDEX,  
    UnitOfVolumetricFlux,    
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.util import dt as dt_util

from .const import DOMAIN, NATIONAL_ID, source_name
from .lightning_entities import SENSORS as LIGHTNING_SENSORS, setup_lightning
from .cities import label
from .meteoalarm import DmiMeteoAlarmEntity
from .parameters import STATION_SENSORS
from .source import VALUES, WeatherSources
from .weather_codes import GROUPS, WEATHER_CODES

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
    "precip_past10min": ("rain_total", "rain", 10),
    "precip_past1h": ("rain_total", "rain", 60), 
    "precip_past1min": ("rain_total", "rain", 1),
    "humidity_1h": ("humidity", "mean", 60),
    "wind_speed_past1h": ("wind_speed", "mean", 60),
    "radia_glob_past1h": ("radia_glob", "mean", 60),
    "wind_gust_past10min": ("wind_gust", "max", 10),
    "wind_gust_last1h": ("wind_gust", "max", 60),
    "wind_gust_last3h": ("wind_gust", "max", 180),
    "wind_gust_last6h": ("wind_gust", "max", 360),
    "temp_grass_max_past1h": ("temp_grass", "max", 60),
    "temp_grass_mean_past1h": ("temp_grass", "mean", 60),
    "temp_grass_min_past1h": ("temp_grass", "min", 60),
    "temp_soil_max_past1h": ("temp_soil", "max", 60),
    "temp_soil_mean_past1h": ("temp_soil", "mean", 60),
    "temp_soil_min_past1h": ("temp_soil", "min", 60),    
}

# Number of decimals where it is not 1
PRECISION = {
    PERCENTAGE: 0,
    DEGREE: 0,
    UnitOfLength.METERS: 0,
    UnitOfTime.MINUTES: 0,
    UnitOfIrradiance.WATTS_PER_SQUARE_METER: 0,
}

ICONS = {
    "cloud_cover": "mdi:cloud-percent",
    "weather": "mdi:weather-partly-cloudy",
}

def station_description(key, enabled, unit, device_class):
    return SensorEntityDescription(
        key=key,
        translation_key=key,
        device_class=device_class,
        native_unit_of_measurement=unit,
        suggested_unit_of_measurement=(
            unit if device_class == SensorDeviceClass.WIND_SPEED else None
        ),
        entity_registry_enabled_default=enabled,
        suggested_display_precision=(
            None if key == "weather" else PRECISION.get(unit, 1)
        ),
        options=list(GROUPS) if key == "weather" else None,
        icon=ICONS.get(key),
    )

CURRENT_SENSORS = (
    # The only value that comes from the forecast alone
    SensorEntityDescription(
        key="precipitation",
        translation_key="precipitation",
        device_class=SensorDeviceClass.PRECIPITATION,
        native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
        suggested_display_precision=2
    ),
    # Own sensor, otherwise calculated
    SensorEntityDescription(
        key="apparent_temperature",
        translation_key="apparent_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        suggested_display_precision=1
    ),    
    # Values that only an own sensor can supply
    SensorEntityDescription(
        key="illuminance",
        translation_key="illuminance",
        device_class=SensorDeviceClass.ILLUMINANCE,
        native_unit_of_measurement=LIGHT_LUX,
        suggested_display_precision=0
    ),
    SensorEntityDescription(
        key="uv_index",
        translation_key="uv_index",
        native_unit_of_measurement=UV_INDEX,
        suggested_display_precision=1,
        icon="mdi:sun-wireless"
    ),
    SensorEntityDescription(
        key="rain_rate",
        translation_key="rain_rate",
        device_class=SensorDeviceClass.PRECIPITATION_INTENSITY,
        native_unit_of_measurement=UnitOfVolumetricFlux.MILLIMETERS_PER_HOUR,
        suggested_display_precision=1
    ),    
    *(
        SensorEntityDescription(
            key=key,
            translation_key=key,
            device_class=SensorDeviceClass.PRECIPITATION,
            native_unit_of_measurement=UnitOfPrecipitationDepth.MILLIMETERS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_display_precision=1
        )
        for key in ("rain_today", "rain_week", "rain_month", "rain_year")
    ),    
    *(
        station_description(key, enabled, unit, device_class)
        for _, key, enabled, unit, device_class in STATION_SENSORS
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

def manage_current_sensors(hass, entry, coordinator, async_add_entities):
    """Create the sensors that have a value and remove the others."""
    registry = er.async_get(hass)
    station_coordinator = entry.runtime_data["station_coordinator"]
    code = coordinator.city["id"]
    added = set()

    @callback
    def update(*args):
        new = []

        for description in CURRENT_SENSORS:
            key = description.key
            sensor_class = (
                DmiPastHourSensor if key in PAST_HOUR
                else DmiWeatherSensor if key == "weather"
                else DmiCurrentSensor
            )
            sensor = sensor_class(coordinator, description, entry)
            sensor.hass = hass

            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, sensor.unique_id
            )

            # Keep existing sensors when a fetch has failed
            if sensor.has_value() or (entity_id and sensor.data_missing()):
                if key not in added:
                    added.add(key)
                    new.append(sensor)
            else:
                added.discard(key)
                if entity_id:
                    registry.async_remove(entity_id)

        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(update))
    entry.async_on_unload(station_coordinator.async_add_listener(update))

    own = entry.options.get("sensors", {}).get(code, {})
    if own:
        entry.async_on_unload(
            async_track_state_change_event(hass, list(own.values()), update)
        )

    update()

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
    

    for city_coordinator in entry.runtime_data["coordinators"].values():
        manage_current_sensors(
            hass, entry, city_coordinator, async_add_entities
        )    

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

    setup_lightning(entry, "sensor", LIGHTNING_SENSORS, async_add_entities)        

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
    _attr_device_class = SensorDeviceClass.TIMESTAMP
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
    def native_value(self):
        raw = (self.coordinator.data or {}).get("raw", {})

        try:
            value = datetime.strptime(raw["lastupdate"], "%Y%m%d%H%M%S")
        except (KeyError, TypeError, ValueError):
            return None

        return value.replace(tzinfo=ZoneInfo("Europe/Copenhagen"))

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

MONTHS = (
    "januar", "februar", "marts", "april", "maj", "juni",
    "juli", "august", "september", "oktober", "november", "december"
)

def text_time(data):
    """Return when DMI issued a text forecast."""
    try:
        # Landudsigt: "2026-12-30T07:26:17.054Z[UTC]"
        if stamp := data.get("timestamp"):
            return datetime.fromisoformat(stamp.split("[")[0])

        # 7 døgn: "Onsdag den 30. december 2026" og "Udsendt kl. 11.45"
        day, month, year = re.search(
            r"(\d+)\.\s*(\w+)\s+(\d{4})", data["date"]
        ).groups()
        hour, minute = re.search(
            r"kl\.\s*(\d{1,2})[.:](\d{2})", data["valid"]
        ).groups()

        return datetime(
            int(year), MONTHS.index(month.lower()) + 1, int(day),
            int(hour), int(minute), tzinfo=ZoneInfo("Europe/Copenhagen")
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    
class DmiTextSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:text-box-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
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
    def native_value(self):
        return text_time(self.coordinator.data or {})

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
        
        # A sensor the user has chosen is enabled from the start
        if description.key in self._own:
            self._attr_entity_registry_enabled_default = True        

        if description.device_class == SensorDeviceClass.WIND_DIRECTION:
            self._attr_state_class = SensorStateClass.MEASUREMENT_ANGLE
        elif (description.state_class is None
                and description.key not in ("precipitation", "weather")):
            self._attr_state_class = SensorStateClass.MEASUREMENT        

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    async def async_added_to_hass(self):
        await super().async_added_to_hass()

        # Unhide sensors that were hidden by an earlier version
        entry = self.registry_entry
        if entry and entry.hidden_by == er.RegistryEntryHider.INTEGRATION:
            er.async_get(self.hass).async_update_entity(
                self.entity_id, hidden_by=None
            )

    def has_value(self):
        return self.reading(self.entity_description.key)[0] is not None

    def data_missing(self):
        """True if a fetch failed, so we can't tell if the value exists."""
        if not self.coordinator.last_update_success:
            return True

        station = self._station

        if (station.data_source(self._code) == "forecast"
                or not station.city_enabled(self._code)):
            return False

        if not station.last_update_success:
            return True

        return any(
            station_id is not None and station_id not in (station.data or {})
            for station_id in (
                station.selected_station(self._code),
                station.reserve_station(self._code),
            )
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

        text = source_name(self.hass, source)
        if source == "station" and (station := self.station_name(self.entity_description.key)):
            text = f"{text} {station}"

        return f"{super().name} ({text})"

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

    def has_value(self):
        if super().has_value():
            return True

        # The period may still be collecting data from the own sensor
        return (
            self._station.data_source(self._code) == "sensor"
            and WeatherSources._own_value(self, self._own_key) is not None
        )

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

    def _rain(self, start):
        """Return how much the rain counter has risen since start."""
        # The counter value from before the period is needed
        if not any(time <= start and value is not None
                   for time, value in self._samples):
            return None

        previous = None
        rain = 0

        for time, value in self._samples:
            if value is None:
                continue
            if previous is not None and time > start:
                # A lower value means the counter was reset
                rain += value - previous if value >= previous else value
            previous = value

        return round(rain, 2)

    def _own_value(self, key):
        now = dt_util.utcnow().timestamp()

        if self._calculation == "rain":
            # The gauge's own value for the last hour comes first
            if self._window == 3600:
                value = WeatherSources._own_value(self, "rain_hour")
                if value is not None:
                    return value

            return self._rain(now - self._window)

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
    _unrecorded_attributes = frozenset({MATCH_ALL})    
    _attr_icon = "mdi:weather-partly-cloudy"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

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
    def native_value(self):
        station_id = self.coordinator.selected_station(self.code)
        observations = (self.coordinator.data or {}).get(station_id, {})

        return max(
            (
                datetime.fromisoformat(item["observed"])
                for item in observations.values()
            ),
            default=None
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

        attributes = {
            "station_id": station_id,
            "station_name": station["name"],
            "distance_km": round(station["distance"], 1),
            "latitude": station["latitude"],
            "longitude": station["longitude"],
            "supported_parameters": station["parameters"],
            "observations": observations
        }

        reserve_id = self.coordinator.reserve_station(self.code)
        reserve = next(
            (
                item
                for item in self.coordinator.available_stations(self.code)
                if item["id"] == reserve_id
            ),
            None
        )

        if reserve is not None:
            attributes["reserve_station_id"] = reserve_id            
            attributes["reserve_station_name"] = reserve["name"]
            attributes["reserve_distance_km"] = round(reserve["distance"], 1)
            attributes["reserve_observations"] = (
                (self.coordinator.data or {}).get(reserve_id, {})
            )

        return attributes      