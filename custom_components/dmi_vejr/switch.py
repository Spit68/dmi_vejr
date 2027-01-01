"""MeteoAlarm configuration switches."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .cities import label

async def async_setup_entry(hass, entry, async_add_entities):
    data = entry.runtime_data

    async_add_entities([
        DmiMeteoAlarmSwitch(
            data["meteoalarm_coordinator"],
            city
        )
        for city in data["cities"].values()
    ])
    
    async_add_entities([
        DmiLightningSwitch(
            data["lightning_coordinator"],
            city
        )
        for city in data["cities"].values()
    ])    
    
    async_add_entities([
        DmiStationSwitch(
            data["station_coordinator"],
            city
        )
        for city in data["cities"].values()
    ])    

class DmiMeteoAlarmSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "meteoalarm_enabled"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:weather-lightning"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)

        self.code = city["id"]

        self._attr_unique_id = f"{self.code}_meteoalarm_enabled"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.city_enabled(self.code)

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, False
        )
        self.async_write_ha_state()

class DmiStationSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "station_enabled"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:weather-partly-cloudy"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)

        self.code = city["id"]

        self._attr_unique_id = f"{self.code}_station_enabled"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.city_enabled(self.code)

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, False
        )
        self.async_write_ha_state()
        

class DmiLightningSwitch(CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "lightning_enabled"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)

        self.code = city["id"]

        self._attr_unique_id = f"{self.code}_lightning_enabled"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        return True

    @property
    def is_on(self):
        return self.coordinator.city_enabled(self.code)

    async def async_turn_on(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        await self.coordinator.async_set_city_enabled(
            self.code, False
        )
        self.async_write_ha_state()        