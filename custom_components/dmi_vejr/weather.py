"""DMI weather entities."""
from homeassistant.components.weather import WeatherEntity, WeatherEntityFeature
from homeassistant.const import (
    UnitOfLength,
    UnitOfPrecipitationDepth,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .cities import label
from .const import DOMAIN
from .coordinator import condition
from .source import WeatherSources

async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        DmiWeather(coordinator, entry)
        for coordinator in entry.runtime_data["coordinators"].values()
    )

class DmiWeather(WeatherSources, CoordinatorEntity, WeatherEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_native_pressure_unit = UnitOfPressure.HPA
    _attr_native_wind_speed_unit = UnitOfSpeed.METERS_PER_SECOND
    _attr_native_visibility_unit = UnitOfLength.KILOMETERS
    _attr_native_precipitation_unit = UnitOfPrecipitationDepth.MILLIMETERS

    _attr_supported_features = (
        WeatherEntityFeature.FORECAST_DAILY
        | WeatherEntityFeature.FORECAST_HOURLY
    )

    def __init__(self, coordinator, entry):
        super().__init__(coordinator)

        city = coordinator.city
        code = city["id"]
        self.setup_sources(entry, code)

        self._attr_unique_id = f"{code}_weather"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def _current(self):
        return (self.coordinator.data or {}).get("current", {})

    @property
    def condition(self):
        return condition(self._current.get("symbol"))

    @property
    def native_temperature(self):
        return self.reading("temperature")[0]

    @property
    def humidity(self):
        return self.reading("humidity")[0]

    @property
    def native_pressure(self):
        # The weather card shows the pressure at sea level
        sea, sea_source = self.reading("pressure_at_sea")
        value, source = self.reading("pressure")

        # An own sensor still comes first
        if source == "sensor" and sea_source != "sensor":
            return value

        return value if sea is None else sea

    @property
    def native_wind_speed(self):
        return self.reading("wind_speed")[0]

    @property
    def native_wind_gust_speed(self):
        return self.reading("wind_gust")[0]

    @property
    def wind_bearing(self):
        return self.reading("wind_direction")[0]

    @property
    def native_visibility(self):
        return self.reading("visibility")[0]
        
    @property
    def cloud_coverage(self):
        return self.reading("cloud_cover")[0]

    @property
    def native_dew_point(self):
        return self.reading("dew_point")[0]      

    @property
    def native_apparent_temperature(self):
        return self.reading("apparent_temperature")[0]        

    @property
    def uv_index(self):
        return self.reading("uv_index")[0]

    @property
    def extra_state_attributes(self):
        return {
            "forecast_time": self._current.get("localTimeIso")
        }

    async def async_forecast_hourly(self):
        return (self.coordinator.data or {}).get("hourly")

    async def async_forecast_daily(self):
        return (self.coordinator.data or {}).get("daily")

    @callback
    def _handle_coordinator_update(self):
        self.async_write_ha_state()
        self.hass.async_create_task(self.async_update_listeners(None))