"""Fetch and prepare DMI city forecasts."""
import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

import aiohttp
from asyncio import Lock
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .cities import label
from .const import DOMAIN, METEOALARM_UPDATE_MINUTES
from .meteoalarm import async_fetch_warnings
from .stations import (
    async_fetch_stations,
    async_fetch_observations,
    stations_for_city,
)

_LOGGER = logging.getLogger(__name__)
URL = "https://www.dmi.dk/NinJo2DmiDk/ninjo2dmidk"
HOUR = timedelta(hours=1)
DENMARK = ZoneInfo("Europe/Copenhagen")

CONDITIONS = {
    1: "sunny", 2: "partlycloudy", 3: "cloudy",
    38: "windy", 45: "fog",
    60: "rainy", 63: "pouring",
    68: "snowy-rainy", 69: "snowy-rainy",
    70: "snowy", 73: "snowy",
    80: "rainy", 81: "pouring",
    83: "snowy-rainy", 84: "snowy-rainy",
    85: "snowy", 86: "snowy",
    95: "lightning-rainy",
}

def condition(symbol):
    if symbol == 101:
        return "clear-night"
    if isinstance(symbol, int) and symbol >= 100:
        symbol -= 100
    return CONDITIONS.get(symbol)

def timestamp(row):
    dt = datetime.fromisoformat(row["localTimeIso"])
    if dt.tzinfo is None:
        raise ValueError("DMI forecast timestamp has no timezone")
    return dt.astimezone(UTC)

def hourly_values(row):
    fields = {
        "native_temperature": "temp",
        "humidity": "humidity",
        "native_pressure": "pressure",
        "native_wind_speed": "windSpeed",
        "native_wind_gust_speed": "windGust",
        "wind_bearing": "windDegree",
        "native_precipitation": "precip1",
    }

    result = {
        key: row[field]
        for key, field in fields.items()
        if row.get(field) is not None
    }

    if (value := condition(row.get("symbol"))) is not None:
        result["condition"] = value

    return result

def prepare_forecast(data, now=None):
    now = now or datetime.now(UTC)

    points = sorted(
        ((timestamp(row), row) for row in data["timeserie"]),
        key=lambda item: item[0]
    )

    if not points:
        raise ValueError("Empty DMI forecast")

    _, current = min(points, key=lambda item: abs(item[0] - now))

    hourly = []
    first_hour = now.replace(minute=0, second=0, microsecond=0)

    for index, (dt, row) in enumerate(points):
        if index and dt - points[index - 1][0] != HOUR:
            break

        if dt >= first_hour:
            hourly.append({
                "datetime": dt.isoformat(),
                **hourly_values(row)
            })

    symbols = {
        timestamp(row).astimezone(DENMARK).date(): row.get("symbol12")
        for row in data.get("twelveHourSymbols", [])
    }

    daily = []
    today = now.astimezone(DENMARK).date()

    for row in data.get("aggData", []):
        day = datetime.strptime(row["time"], "%Y%m%d").date()

        if day < today:
            continue

        dt = datetime.combine(day, time.min, tzinfo=DENMARK)

        forecast = {
            "datetime": dt.astimezone(UTC).isoformat()
        }

        for key, field in {
            "native_temperature": "maxTemp",
            "native_templow": "minTemp",
            "native_precipitation": "precipSum",
        }.items():
            if row.get(field) is not None:
                forecast[key] = row[field]

        if (value := condition(symbols.get(day))) is not None:
            forecast["condition"] = value

        daily.append(forecast)

    periods = {
        1: [],
        3: [],
        6: []
    }

    for index, (dt, row) in enumerate(points):
        if index:
            hours = (dt - points[index - 1][0]) / HOUR
        else:
            hours = next(
                (h for h in periods if row.get(f"precip{h}") is not None),
                1
            )

        if hours in periods:
            periods[hours].append(row)

    return {
        "current": current,
        "hourly": hourly,
        "daily": daily,
        "periods": periods,
        "raw": data
    }

class DmiCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, city):
        self.city = city
        self.session = async_get_clientsession(hass)

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=label(city),
            update_interval=HOUR
        )

    async def _async_update_data(self):
        try:
            async with self.session.get(
                URL,
                params={"cmd": "llj", "id": self.city["id"]},
                timeout=aiohttp.ClientTimeout(total=30)
            ) as response:
                response.raise_for_status()
                data = await response.json(content_type=None)

            return prepare_forecast(data)

        except (aiohttp.ClientError, TimeoutError, ValueError,
                TypeError, KeyError) as err:
            raise UpdateFailed(f"Cannot fetch DMI forecast: {err}") from err
            
TEXT_URLS = {
    "land": "https://www.dmi.dk/dmidk_byvejrWS/rest/texts/forecast/land/Danmark",
    "land7": "https://www.dmi.dk/dmidk_byvejrWS/rest/json/Danmark/DK/land7",
}

def parse_land_forecast(payload):
    if not isinstance(payload, list) or not payload:
        raise ValueError("Invalid DMI land forecast")

    products = payload[0]["products"]

    if isinstance(products, list):
        product = next(
            (p for p in products if p.get("text_type") == "land"),
            None
        )
    else:
        product = products

    if not isinstance(product, dict):
        raise ValueError("Missing DMI land forecast product")

    root = ET.fromstring(product["text"])

    def read_text(tag):
        node = root.find(f"{tag}/text")
        return "".join(node.itertext()).strip() if node is not None else ""

    forecast = {
        "timestamp": product.get("timestamp"),
        "date": read_text("dato"),
        "valid": read_text("gyldighed"),
        "weatherForecast": read_text("udsigt"),
        "glatfoerevarsel": read_text("glatfoerevarsel"),
    }

    if not forecast["weatherForecast"]:
        raise ValueError("Empty DMI land forecast")

    return forecast

def parse_week_forecast(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid DMI 7-day forecast")

    sections = payload.get("sections")

    if not isinstance(sections, list) or not sections:
        raise ValueError("Missing DMI forecast sections")

    return {
        key: payload[key]
        for key in (
            "date", "valid", "headline", "synopsis",
            "sections", "uncertainty", "weatherForecast"
        )
        if key in payload
    }

class DmiTextCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, kind):
        self.kind = kind
        self.session = async_get_clientsession(hass)

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"DMI Danmark {kind}",
            update_interval=HOUR
        )

    async def _async_update_data(self):
        try:
            async with self.session.get(
                TEXT_URLS[self.kind],
                timeout=aiohttp.ClientTimeout(total=30)
            ) as response:
                response.raise_for_status()
                payload = await response.json(content_type=None)

            if self.kind == "land":
                return parse_land_forecast(payload)

            return parse_week_forecast(payload)

        except (aiohttp.ClientError, TimeoutError, ValueError,
                TypeError, KeyError, ET.ParseError) as err:
            raise UpdateFailed(f"Cannot fetch DMI text forecast: {err}") from err
            
class DmiMeteoAlarmCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, regions):
        self.session = async_get_clientsession(hass)
        self.regions = regions
        self.enabled_cities = set()
        self._settings_lock = Lock()
        self._entity_adders = {}

        self._poll_interval = timedelta(
            minutes=METEOALARM_UPDATE_MINUTES
        )

        self._store = Store(
            hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.meteoalarm",
            atomic_writes=True
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="MeteoAlarm Danmark",
            update_interval=None
        )

    async def async_load_settings(self):
        data = await self._store.async_load() or {}

        self.enabled_cities = (
            set(data.get("enabled_cities", []))
            & set(self.regions)
        )

        self.update_interval = (
            self._poll_interval
            if self.has_enabled_regions else None
        )

        for code in self.regions:
            if not self.city_enabled(code):
                self.async_remove_city_entities(code)

    @callback
    def register_entity_adder(self, platform, adder):
        self._entity_adders[platform] = adder

    def city_enabled(self, code):
        return code in self.enabled_cities

    @property
    def has_enabled_regions(self):
        return any(
            region is not None and self.city_enabled(code)
            for code, region in self.regions.items()
        )

    async def async_set_city_enabled(self, code, enabled):
        async with self._settings_lock:
            if self.city_enabled(code) == enabled:
                return

            cities = self.enabled_cities.copy()

            if enabled:
                cities.add(code)
            else:
                cities.discard(code)

            await self._store.async_save({
                "enabled_cities": sorted(cities)
            })

            self.enabled_cities = cities

            self.update_interval = (
                self._poll_interval
                if self.has_enabled_regions else None
            )

            if enabled:
                for adder in self._entity_adders.values():
                    adder(code)
            else:
                self.async_remove_city_entities(code)

            if not self.has_enabled_regions:
                self.async_set_updated_data([])

            elif enabled and self.regions.get(code) is not None:
                await self.async_refresh()
                self.async_update_listeners()

            else:
                self.async_update_listeners()

    @callback
    def async_remove_city_entities(self, code):
        registry = er.async_get(self.hass)

        unique_ids = {
            f"{code}_meteoalarm",
            f"{code}_meteoalarm_level",
            f"{code}_meteoalarm_count",
            f"{code}_meteoalarm_start",
            f"{code}_meteoalarm_end"
        }

        for entity in er.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            if entity.unique_id in unique_ids:
                registry.async_remove(entity.entity_id)

    async def _async_update_data(self):
        if not self.has_enabled_regions:
            return []

        try:
            warnings = await async_fetch_warnings(self.session)

            _LOGGER.debug(
                "MeteoAlarm: %s warnings received",
                len(warnings)
            )

            return warnings if self.has_enabled_regions else []

        except (aiohttp.ClientError, TimeoutError, ValueError,
                TypeError, KeyError, IndexError) as err:
            raise UpdateFailed(
                f"Cannot fetch MeteoAlarm warnings: {err}"
            ) from err
            
class DmiStationCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, cities):
        self.session = async_get_clientsession(hass)
        self.cities = cities
        self.stations = {}
        self._stations_fetched = None        
        self.enabled_cities = set()
        self.selected_stations = {}
        self.reserve_stations = {}        
        self.sources = {}
        self._settings_lock = Lock()
        self._entity_adders = {}

        self._poll_interval = timedelta(minutes=10)

        self._store = Store(
            hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.stations",
            atomic_writes=True
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="DMI Weather Stations",
            update_interval=None
        )

    async def async_load_settings(self):
        data = await self._store.async_load() or {}

        self.sources = data.get("sources", {})

        self.enabled_cities = (
            set(data.get("enabled_cities", []))
            & set(self.cities)
        )

        self.selected_stations = {
            code: station_id
            for code, station_id in
            data.get("selected_stations", {}).items()
            if code in self.cities
        }        

        self.reserve_stations = {
            code: station_id
            for code, station_id in
            data.get("reserve_stations", {}).items()
            if code in self.cities
        }        

        self.update_interval = (
            self._poll_interval
            if self.enabled_cities else None
        )
        
        for code in self.cities:
            if not self.city_enabled(code):
                self.async_remove_city_entities(code)        

    async def async_save_settings(self):
        await self._store.async_save({
            "enabled_cities": sorted(self.enabled_cities),
            "selected_stations": self.selected_stations,
            "reserve_stations": self.reserve_stations,            
            "sources": self.sources
        })

    @callback
    def register_entity_adder(self, platform, adder):
        self._entity_adders[platform] = adder

    @callback
    def async_remove_city_entities(self, code):
        registry = er.async_get(self.hass)

        unique_ids = {
            f"{code}_station_data",
            f"{code}_station_select",
            f"{code}_reserve_station_select"
        }

        for entity in er.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            if entity.unique_id in unique_ids:
                registry.async_remove(entity.entity_id)

    def city_enabled(self, code):
        return code in self.enabled_cities

    def available_stations(self, code):
        return stations_for_city(
            self.stations,
            self.cities[code]
        )

    def selected_station(self, code):
        station_id = self.selected_stations.get(code)

        if station_id is not None:
            return station_id

        stations = self.available_stations(code)

        return stations[0]["id"] if stations else None

    def reserve_station(self, code):
        station_id = self.reserve_stations.get(code)

        # No reserve if it is the same as the first station
        if station_id == self.selected_station(code):
            return None

        return station_id

    async def async_select_reserve_station(self, code, station_id):
        async with self._settings_lock:
            if station_id is None:
                self.reserve_stations.pop(code, None)
            elif station_id in self.stations:
                self.reserve_stations[code] = station_id
            else:
                raise ValueError("Invalid DMI weather station")

            await self.async_save_settings()

            if self.city_enabled(code):
                await self.async_refresh()

    async def async_set_city_enabled(self, code, enabled):
        async with self._settings_lock:
            if self.city_enabled(code) == enabled:
                return

            if enabled:
                self.enabled_cities.add(code)
            else:
                self.enabled_cities.discard(code)

            await self.async_save_settings()

            self.update_interval = (
                self._poll_interval
                if self.enabled_cities else None
            )

            if enabled:
                for adder in self._entity_adders.values():
                    adder(code)
            else:
                self.async_remove_city_entities(code)

            if not self.enabled_cities:
                self.async_set_updated_data({})

            elif enabled:
                await self.async_refresh()

            else:
                self.async_update_listeners()

    async def async_select_station(self, code, station_id):
        async with self._settings_lock:
            if station_id not in self.stations:
                raise ValueError("Invalid DMI weather station")

            if self.selected_stations.get(code) == station_id:
                return

            self.selected_stations[code] = station_id

            await self.async_save_settings()

            if self.city_enabled(code):
                await self.async_refresh()

    def has_own_sensors(self, code):
        sensors = self.config_entry.options.get("sensors", {})
        return bool(sensors.get(code))

    def data_source(self, code):
        source = self.sources.get(code)

        if source == "forecast":
            return source

        if source != "station" and self.has_own_sensors(code):
            return "sensor"

        return "station" if self.city_enabled(code) else "forecast"

    async def async_set_source(self, code, source):
        async with self._settings_lock:
            self.sources[code] = source
            await self.async_save_settings()
        self.async_update_listeners()

    async def _async_update_data(self):
        if not self.enabled_cities:
            return {}

        now = datetime.now(UTC)

        if (self._stations_fetched is None
                or now - self._stations_fetched >= timedelta(hours=12)):
            try:
                self.stations = await async_fetch_stations(
                    self.session
                )
                self._stations_fetched = now

                _LOGGER.debug(
                    "DMI: %s weather stations received",
                    len(self.stations)
                )

            except (aiohttp.ClientError, TimeoutError,
                    ValueError, TypeError, KeyError) as err:
                # Keep the old list if we have one
                if not self.stations:
                    raise UpdateFailed(
                        f"Cannot fetch DMI weather stations: {err}"
                    ) from err

                _LOGGER.warning(
                    "Cannot update DMI station list: %s", err
                )

        station_ids = {
            self.selected_station(code)
            for code in self.enabled_cities
        }

        station_ids |= {
            self.reserve_station(code)
            for code in self.enabled_cities
        }

        station_ids.discard(None)

        observations = {}

        for station_id in station_ids:
            try:
                observations[station_id] = (
                    await async_fetch_observations(
                        self.session,
                        station_id
                    )
                )

                _LOGGER.debug(
                    "DMI station %s: %s observations received",
                    station_id,
                    len(observations[station_id])
                )

            except (aiohttp.ClientError, TimeoutError,
                    ValueError, TypeError, KeyError) as err:
                _LOGGER.warning(
                    "Cannot fetch DMI station %s: %s",
                    station_id,
                    err
                )

        return observations            