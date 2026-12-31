"""Choose where current weather values come from."""
import math

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfVolumetricFlux,    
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

from .parameters import STATION_SENSORS
from .stations import STATION_PARAMETERS

# key: (DMI field, converter, unit, device classes for own sensor)
VALUES = {
    "temperature": ("temp", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),
    "humidity": ("humidity", None, None, ["humidity"]),
    "pressure": ("pressure", PressureConverter, UnitOfPressure.HPA, ["atmospheric_pressure", "pressure"]),
    "pressure_at_sea": ("pressure_at_sea", PressureConverter, UnitOfPressure.HPA, ["atmospheric_pressure", "pressure"]),
    "temp_grass": ("temp_grass", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),
    "temp_soil": ("temp_soil", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),
    "dew_point": ("dewPoint", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),    
    "apparent_temperature": ("apparent_temperature", TemperatureConverter, UnitOfTemperature.CELSIUS, ["temperature"]),    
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
    "radia_glob": ("radia_glob", None, None, ["irradiance"]),
    "illuminance": ("illuminance", None, None, ["illuminance"]),
    # None: HA has no device class for UV, so any sensor can be chosen
    "uv_index": ("uv_index", None, None, None),    
    # Own rain gauge. rain_total only feeds the last 10 minutes and hour
    "rain_rate": ("rain_rate", SpeedConverter, UnitOfVolumetricFlux.MILLIMETERS_PER_HOUR, ["precipitation_intensity"]),
    "rain_hour": ("rain_hour", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),    
    "rain_total": ("rain_total", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),
    "rain_today": ("rain_today", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),
    "rain_week": ("rain_week", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),
    "rain_month": ("rain_month", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),
    "rain_year": ("rain_year", DistanceConverter, UnitOfLength.MILLIMETERS, ["precipitation"]),    
}

# New station values have no forecast field and no own sensor yet
for _, key, *_ in STATION_SENSORS:
    VALUES.setdefault(key, (key, None, None, []))

def feels_like(temperature, wind_speed, humidity):
    """Wind chill when cold, heat index when hot, else the air temperature.

    Temperature in °C, wind speed in m/s and humidity in percent.
    """
    if temperature is None:
        return None

    # Wind chill (JAG/TI), wind speed in km/h
    if temperature <= 10:
        if wind_speed is None:
            return None
        if wind_speed <= 1.34:
            return temperature
        v = (wind_speed * 3.6) ** 0.16
        return 13.12 + 0.6215 * temperature - 11.37 * v + 0.3965 * temperature * v

    # Heat index (NOAA), calculated in Fahrenheit
    if temperature >= (80 - 32) / 1.8:
        if humidity is None:
            return None
        if humidity >= 40:
            t = temperature * 1.8 + 32
            r = humidity
            index = (
                -42.379 + 2.04901523 * t + 10.14333127 * r
                - 0.22475541 * t * r - 6.83783e-3 * t * t
                - 5.481717e-2 * r * r + 1.22874e-3 * t * t * r
                + 8.5282e-4 * t * r * r - 1.99e-6 * t * t * r * r
            )
            return (index - 32) / 1.8

    return temperature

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

    def _station_reading(self, field):
        """Return (value, station_id) from the first station that has it."""
        station = self._station
        if not station.city_enabled(self._code) or not station.last_update_success:
            return None, None

        parameter = STATION_PARAMETERS.get(field)

        for station_id in (
            station.selected_station(self._code),
            station.reserve_station(self._code),
        ):
            observations = (station.data or {}).get(station_id, {})
            value = observations.get(parameter, {}).get("value")
            if value is not None:
                return value, station_id

        return None, None

    def station_name(self, key):
        """Name of the station that supplies this value."""
        station_id = self._station_reading(VALUES[key][0])[1]

        return next(
            (
                station["name"]
                for station in self._station.available_stations(self._code)
                if station["id"] == station_id
            ),
            None
        )

    def reading(self, key):
        """Return (value, source)."""
        field = VALUES[key][0]
        # DMI visibility is in metres
        factor = 0.001 if key in ("visibility", "visibility_mean") else 1

        mode = self._station.data_source(self._code)

        if mode == "sensor" and (value := self._own_value(key)) is not None:
            return value, "sensor"

        if key == "apparent_temperature":
            value = feels_like(*(
                self.reading(name)[0]
                for name in ("temperature", "wind_speed", "humidity")
            ))
            return value, "calculated"            

        if mode != "forecast":
            value = self._station_reading(field)[0]
            if value is not None:
                return value * factor, "station"

        value = (self.coordinator.data or {}).get("current", {}).get(field)
        return (None if value is None else value * factor), "forecast"
