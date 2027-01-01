"""Lightning settings per city."""
import logging
from asyncio import Lock
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DOMAIN
from .lightning_data import async_fetch_strikes
from .stations import distance_km

_LOGGER = logging.getLogger(__name__)

# Default radius in km, largest first
RADII = {"area": 30, "area1": 10, "area2": 5}
DENMARK = ZoneInfo("Europe/Copenhagen")
POLL = timedelta(minutes=1)
KEEP = timedelta(hours=24)
# Fetched again every time, to catch late data
OVERLAP = timedelta(minutes=30)
# TEMPORARY: set to a date such as "2026-07-15" to test
TEST_DAY = None

class DmiLightningCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, cities):
        self.cities = cities
        self.enabled_cities = set()
        self.centres = {}
        self.radii = {}    
        self.types = {}
        self.strikes = {}
        self._last_fetch = None
        self._nearby = {}        
        self.session = async_get_clientsession(hass)        
        self._settings_lock = Lock()
        self._entity_adders = {}

        self._store = Store(
            hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.lightning",
            atomic_writes=True
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="DMI Lightning",
            update_interval=None
        )

    async def async_load_settings(self):
        data = await self._store.async_load() or {}

        self.enabled_cities = (
            set(data.get("enabled_cities", []))
            & set(self.cities)
        )

        self.centres = {
            code: zone
            for code, zone in data.get("centres", {}).items()
            if code in self.cities
        }

        self.radii = {
            code: values
            for code, values in data.get("radii", {}).items()
            if code in self.cities
        }

        self.types = {
            code: value
            for code, value in data.get("types", {}).items()
            if code in self.cities
        }

        self.update_interval = POLL if self.enabled_cities else None

        for code in self.cities:
            if not self.city_enabled(code):
                self.async_remove_city_entities(code)

    async def async_save_settings(self):
        await self._store.async_save({
            "enabled_cities": sorted(self.enabled_cities),
            "centres": self.centres,
            "radii": self.radii,
            "types": self.types
        })

    @callback
    def register_entity_adder(self, platform, adder):
        self._entity_adders[platform] = adder

    @callback
    def async_remove_city_entities(self, code):
        registry = er.async_get(self.hass)

        prefix = f"{code}_lightning_"

        for entity in er.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            # Everything except the on/off switch itself
            if (entity.unique_id.startswith(prefix)
                    and entity.unique_id != f"{prefix}enabled"):
                registry.async_remove(entity.entity_id)

    def city_enabled(self, code):
        return code in self.enabled_cities

    async def async_set_city_enabled(self, code, enabled):
        async with self._settings_lock:
            if self.city_enabled(code) == enabled:
                return

            if enabled:
                self.enabled_cities.add(code)
            else:
                self.enabled_cities.discard(code)

            await self.async_save_settings()
            
            self.update_interval = POLL if self.enabled_cities else None

            if enabled:
                for adder in self._entity_adders.values():
                    adder(code)
            else:
                self.async_remove_city_entities(code)

            if not self.enabled_cities:
                self.strikes = {}
                self._last_fetch = None
                self._nearby = {}                
                self.async_set_updated_data({})

            elif enabled:
                await self.async_refresh()

            self.async_update_listeners()

    def centre(self, code):
        """Return the chosen zone, or None for the city centre."""
        zone = self.centres.get(code)

        # A deleted zone falls back to the city centre
        if zone and self.hass.states.get(zone):
            return zone

        return None

    def position(self, code):
        """Return (latitude, longitude) to measure from."""
        zone = self.centre(code)
        place = (
            self.hass.states.get(zone).attributes
            if zone else self.cities[code]
        )

        return place["latitude"], place["longitude"]

    async def async_set_centre(self, code, zone):
        async with self._settings_lock:
            if zone is None:
                self.centres.pop(code, None)
            else:
                self.centres[code] = zone

            await self.async_save_settings()

        self.async_update_listeners()

    def radius(self, code, key):
        return self.radii.get(code, {}).get(key, RADII[key])

    async def async_set_radius(self, code, key, value):
        async with self._settings_lock:
            radii = {k: self.radius(code, k) for k in RADII}
            radii[key] = value

            if not radii["area"] > radii["area1"] > radii["area2"]:
                raise HomeAssistantError(
                    "Radius: område > område 1 > område 2"
                )

            self.radii[code] = radii
            await self.async_save_settings()

        self.async_update_listeners()

    def lightning_type(self, code):
        return self.types.get(code, "all")

    async def async_set_type(self, code, value):
        async with self._settings_lock:
            self.types[code] = value
            await self.async_save_settings()

        self.async_update_listeners()

    def strikes_for(self, code, key="area"):
        """Return [(strike, km)] inside the radius, oldest first."""
        latitude, longitude = self.position(code)
        ground_only = self.lightning_type(code) == "ground"
        place = (latitude, longitude, ground_only)

        # Distances are only calculated once per fetch and place
        if place not in self._nearby:
            nearby = []

            for strike in self.strikes.values():
                # Type 2 is cloud to cloud
                if ground_only and strike["type"] == 2:
                    continue

                km = distance_km(
                    latitude, longitude,
                    strike["latitude"], strike["longitude"]
                )

                # 100 km is the largest radius
                if km <= 100:
                    nearby.append((strike, km))

            self._nearby[place] = sorted(
                nearby, key=lambda item: item[0]["time"]
            )

        radius = self.radius(code, key)

        return [item for item in self._nearby[place] if item[1] <= radius]

    async def _async_update_data(self):
        if not self.enabled_cities:
            return {}

        now = datetime.now(UTC)
        keep_from = now - KEEP
        start = keep_from
        end = None

        if self._last_fetch:
            start = max(keep_from, self._last_fetch - OVERLAP)

        if TEST_DAY:
            start = keep_from = datetime.fromisoformat(TEST_DAY).replace(
                tzinfo=DENMARK
            )
            end = start + timedelta(days=1)

        try:
            fetched = await async_fetch_strikes(self.session, start, end)
        except (aiohttp.ClientError, TimeoutError, ValueError,
                TypeError, KeyError) as err:
            raise UpdateFailed(f"Cannot fetch DMI lightning: {err}") from err

        self.strikes = {
            key: strike
            for key, strike in {**self.strikes, **fetched}.items()
            if strike["time"] >= keep_from
        }
        self._last_fetch = now
        self._nearby = {}

        if TEST_DAY:
            self._log_test()

        return self.strikes

    def _log_test(self):
        # TEMPORARY: remove together with TEST_DAY
        _LOGGER.warning("LYN TEST %s: %s i alt", TEST_DAY, len(self.strikes))

        for code in self.enabled_cities:
            _LOGGER.warning(
                "LYN TEST %s (%s, %s): %s",
                self.cities[code]["name"],
                self.centre(code) or "byens centrum",
                self.lightning_type(code),
                {key: len(self.strikes_for(code, key)) for key in RADII}
            )