"""Vejrudsigten."""
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
import shutil

from .const import DOMAIN, NATIONAL_ID
from .cities import DATA, SELECTED, read
from .lightning import DmiLightningCoordinator
from .meteoalarm import async_load_regions, region_for_city
from .coordinator import (
    DmiCoordinator,
    DmiTextCoordinator,
    DmiMeteoAlarmCoordinator,
    DmiStationCoordinator,
)

async def async_setup_entry(hass, entry):
    try:
        cities = await hass.async_add_executor_job(read, SELECTED)
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise ConfigEntryNotReady(f"Cannot read byer.json: {err}") from err
    coordinators = {}

    for code, city in cities.items():
        coordinator = DmiCoordinator(hass, entry, city)
        await coordinator.async_refresh()
        coordinators[code] = coordinator

    text_coordinators = {}

    for kind in ("land", "land7"):
        coordinator = DmiTextCoordinator(hass, entry, kind)
        await coordinator.async_refresh()
        text_coordinators[kind] = coordinator

    regions = await async_load_regions(hass)

    meteoalarm_regions = {
        code: region_for_city(city, regions)
        for code, city in cities.items()
    }

    meteoalarm_coordinator = DmiMeteoAlarmCoordinator(
        hass, entry, meteoalarm_regions
    )

    await meteoalarm_coordinator.async_load_settings()

    if meteoalarm_coordinator.has_enabled_regions:
        await meteoalarm_coordinator.async_refresh()   

    station_coordinator = DmiStationCoordinator(
        hass, entry, cities
    )

    await station_coordinator.async_load_settings()

    if station_coordinator.enabled_cities:
        await station_coordinator.async_refresh()
        
    lightning_coordinator = DmiLightningCoordinator(
        hass, entry, cities
    )

    await lightning_coordinator.async_load_settings()    

    if lightning_coordinator.enabled_cities:
        await lightning_coordinator.async_refresh()    

    entry.runtime_data = {
        "meteoalarm_regions": meteoalarm_regions,    
        "cities": cities,
        "coordinators": coordinators,
        "text_coordinators": text_coordinators,
        "meteoalarm_coordinator": meteoalarm_coordinator,
        "station_coordinator": station_coordinator,
        "lightning_coordinator": lightning_coordinator
    }
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if any(
            domain == DOMAIN and code != NATIONAL_ID and code not in cities
            for domain, code in device.identifiers
        ):
            registry.async_remove_device(device.id)
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor", "weather", "binary_sensor", "switch", "select", "number"])
    return True

async def async_unload_entry(hass, entry):
    return await hass.config_entries.async_unload_platforms(entry, ["sensor", "weather", "binary_sensor", "switch", "select", "number"])

async def async_remove_entry(hass, entry):
    """Clean up when the integration is deleted."""
    # True = ignore errors, e.g. if the folder does not exist
    await hass.async_add_executor_job(shutil.rmtree, DATA, True)

    for name in ("meteoalarm", "stations", "lightning"):
        store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.{name}")
        await store.async_remove()