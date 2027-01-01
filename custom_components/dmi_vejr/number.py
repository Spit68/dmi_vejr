"""Lightning radius settings."""
from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.const import EntityCategory, UnitOfLength
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .cities import label
from .lightning import RADII

async def async_setup_entry(hass, entry, async_add_entities):
    data = entry.runtime_data
    cities = data["cities"]
    coordinator = data["lightning_coordinator"]

    def add_radius_numbers(code):
        async_add_entities([
            DmiLightningRadius(coordinator, cities[code], key)
            for key in RADII
        ])

    coordinator.register_entity_adder(
        "number", add_radius_numbers
    )

    for code in cities:
        if coordinator.city_enabled(code):
            add_radius_numbers(code)

class DmiLightningRadius(CoordinatorEntity, NumberEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:radius-outline"
    _attr_device_class = NumberDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator, city, key):
        super().__init__(coordinator)

        self.code = city["id"]
        self.key = key

        self._attr_translation_key = f"lightning_radius_{key}"
        self._attr_unique_id = f"{self.code}_lightning_radius_{key}"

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
    def native_value(self):
        return self.coordinator.radius(self.code, self.key)

    async def async_set_native_value(self, value):
        await self.coordinator.async_set_radius(
            self.code, self.key, int(value)
        )