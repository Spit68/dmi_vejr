"""Choose where current weather values come from."""
import math

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util.unit_conversion import (
    DistanceConverter,
    PressureConverter,
    SpeedConverter,
    TemperatureConverter,
)

from .stations import STATION_PARAMETERS

# key: (DMI field, converter, unit, device classes for own sensor)
VALUES = {
    "temperature": ("temp", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),
    "humidity": ("humidity", None, None, ["humidity"]),
    "pressure": ("pressure", PressureConverter, UnitOfPressure.HPA, ["atmospheric_pressure", "pressure"]),
    "pressure_at_sea": ("pressure_at_sea", None, None, []),
    "dew_point": ("dewPoint", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),    
    "wind_speed": ("windSpeed", SpeedConverter, UnitOfSpeed.METERS_PER_SECOND, ["wind_speed"]),
    "wind_gust": ("windGust", SpeedConverter, UnitOfSpeed.METERS_PER_SECOND, ["wind_speed"]),
    "wind_direction": ("windDegree", None, None, ["wind_direction"]),
    "visibility": ("visibility", DistanceConverter, UnitOfLength.KILOMETERS, []),
    "precipitation": ("precip1", None, None, []),
    "cloud_cover": ("cloudCover", None, None, []),
    "cloud_height": ("cloudHeight", None, None, []),
    "humidity_1h": ("humidity1h", None, None, []),
    "visibility_mean": ("visibilityMean", None, None, []),
    "temp_max_past1h": ("temp_max_past1h", None, None, []),
    "temp_mean_past1h": ("temp_mean_past1h", None, None, []),
    "temp_min_past1h": ("temp_min_past1h", None, None, []),  
    "wind_gust_always_past1h": ("wind_gust_always_past1h", None, None, []),
    "wind_min": ("wind_min", None, None, []),
    "wind_min_past1h": ("wind_min_past1h", None, None, []),
    "wind_dir_past1h": ("wind_dir_past1h", None, None, []), 
    "wind_max_per10min_past1h": ("wind_max_per10min_past1h", None, None, []),    
    "weather": ("weather_code", None, None, []),    
}

class WeatherSources:
    def setup_sources(self, entry, code):
        self._code = code
        self._station = entry.runtime_data["station_coordinator"]
        self._own = entry.options.get("sensors", {}).get(code, {})

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            self._station.async_add_listener(self._source_changed)
        )
        if self._own:
            self.async_on_remove(async_track_state_change_event(
                self.hass, list(self._own.values()), self._source_changed
            ))

    @callback
    def _source_changed(self, *args):
        self.async_write_ha_state()

    def _own_value(self, key):
        state = self.hass.states.get(self._own.get(key, ""))
        if state is None:
            return None

        _, converter, unit, _ = VALUES[key]
        try:
            value = float(state.state)
            if converter is not None:
                value = converter.convert(
                    value, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT), unit
                )
        except (ValueError, TypeError, KeyError, HomeAssistantError):
            return None

        return value if math.isfinite(value) else None

    def _station_value(self, field):
        station = self._station
        if not station.city_enabled(self._code) or not station.last_update_success:
            return None

        station_id = station.selected_station(self._code)
        observations = (station.data or {}).get(station_id, {})
        return observations.get(STATION_PARAMETERS.get(field), {}).get("value")

    def reading(self, key):
        """Return (value, source)."""
        field = VALUES[key][0]
        # DMI visibility is in metres
        factor = 0.001 if key in ("visibility", "visibility_mean") else 1

        mode = self._station.data_source(self._code)

        if mode == "sensor" and (value := self._own_value(key)) is not None:
            return value, "sensor"

        if mode != "forecast" and (value := self._station_value(field)) is not None:
            return value * factor, "station"

        value = (self.coordinator.data or {}).get("current", {}).get(field)
        return (None if value is None else value * factor), "forecast"
