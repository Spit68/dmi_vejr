"""DMI weather station selection."""
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .cities import label

async def async_setup_entry(hass, entry, async_add_entities):
    data = entry.runtime_data
    cities = data["cities"]
    coordinator = data["station_coordinator"]

    def add_station_select(code):
        async_add_entities([
            DmiStationSelect(coordinator, cities[code]),
            DmiReserveStationSelect(coordinator, cities[code])
        ])

    coordinator.register_entity_adder(
        "select", add_station_select
    )

    for code in cities:
        if coordinator.city_enabled(code):
            add_station_select(code)
            
    async_add_entities(
        DmiSourceSelect(coordinator, city) for city in cities.values()
    )            

class DmiStationSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "station_select"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:map-marker"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)

        self.code = city["id"]

        self._attr_unique_id = f"{self.code}_station_select"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    def station_options(self):
        options = {}

        for station in self.coordinator.available_stations(
            self.code
        ):
            option = (
                f"{station['name']} "
                f"({station['distance']:.1f} km)"
            )

            if option in options:
                option += f" [{station['id']}]"

            options[option] = station["id"]

        return options

    @property
    def available(self):
        return (
            self.coordinator.city_enabled(self.code)
            and bool(self.coordinator.stations)
        )

    @property
    def options(self):
        return list(self.station_options())

    @property
    def current_option(self):
        station_id = self.coordinator.selected_station(self.code)

        return next(
            (
                option
                for option, code in self.station_options().items()
                if code == station_id
            ),
            None
        )

    async def async_select_option(self, option):
        station_id = self.station_options().get(option)

        if station_id is None:
            raise HomeAssistantError("Invalid DMI weather station")

        await self.coordinator.async_select_station(
            self.code, station_id
        )

        self.async_write_ha_state()

class DmiReserveStationSelect(DmiStationSelect):
    _attr_translation_key = "reserve_station_select"
    _attr_icon = "mdi:map-marker-plus"

    def __init__(self, coordinator, city):
        super().__init__(coordinator, city)
        self._attr_unique_id = f"{self.code}_reserve_station_select"

    def station_options(self):
        first = self.coordinator.selected_station(self.code)

        return {
            option: station_id
            for option, station_id in super().station_options().items()
            if station_id != first
        }

    @property
    def options(self):
        return ["none", *self.station_options()]

    @property
    def current_option(self):
        station_id = self.coordinator.reserve_station(self.code)

        return next(
            (
                option
                for option, code in self.station_options().items()
                if code == station_id
            ),
            "none"
        )

    async def async_select_option(self, option):
        station_id = self.station_options().get(option)

        if station_id is None and option != "none":
            raise HomeAssistantError("Invalid DMI weather station")

        await self.coordinator.async_select_reserve_station(
            self.code, station_id
        )

        self.async_write_ha_state()

class DmiSourceSelect(CoordinatorEntity, SelectEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "data_source"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:database-arrow-right"

    def __init__(self, coordinator, city):
        super().__init__(coordinator)
        self.code = city["id"]
        self._attr_unique_id = f"{self.code}_data_source"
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
    def options(self):
        options = ["station", "forecast"]
        if self.coordinator.has_own_sensors(self.code):
            options.insert(0, "sensor")
        return options

    @property
    def current_option(self):
        return self.coordinator.data_source(self.code)

    async def async_select_option(self, option):
        if option == "station":
            await self.coordinator.async_set_city_enabled(self.code, True)
        await self.coordinator.async_set_source(self.code, option)