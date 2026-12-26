import json
import logging

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .cities import DATA, label
from datetime import datetime, timezone
from homeassistant.const import MATCH_ALL
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-denmark"

_LOGGER = logging.getLogger(__name__)

REGION_URL = (
    "https://gitlab.com/meteoalarm-pm-group/documents/-/raw/master/"
    "MeteoAlarm_Geocodes_2026_11_13.json?inline=false"
)

REGION_FILE = DATA / "meteoalarm_regions.json"
REGION_CODES = {f"DK{i:03}" for i in range(1, 9)}

def parse_warnings(payload, now=None):
    now = now or datetime.now(timezone.utc)

    messages = [
        row["alert"]
        for row in payload["warnings"]
        if row["alert"].get("status") == "Actual"
        and row["alert"].get("scope") == "Public"
    ]

    replaced = set()

    for alert in messages:
        if alert.get("msgType") in ("Update", "Cancel"):
            for reference in (alert.get("references") or "").split():
                parts = reference.split(",")

                if len(parts) == 3:
                    replaced.add((parts[0], parts[1]))

    result = {}

    for alert in messages:
        key = (alert["sender"], alert["identifier"])

        if key in replaced:
            continue

        if alert.get("msgType") not in ("Alert", "Update"):
            continue

        infos = alert["info"]

        info = next(
            (
                i for i in infos
                if i.get("language", "").lower() == "da-dk"
            ),
            infos[0]
        )

        params = {
            p["valueName"]: p["value"]
            for p in info.get("parameter", [])
        }

        level = int(params["awareness_level"].split(";")[0])

        if level == 1:
            continue

        if level not in (2, 3, 4):
            raise ValueError(f"Unexpected MeteoAlarm level: {level}")

        start = datetime.fromisoformat(
            info.get("onset")
            or info.get("effective")
            or alert["sent"]
        )

        end = datetime.fromisoformat(info["expires"])

        if end <= now:
            continue

        areas = info.get("area", [])

        codes = sorted({
            g["value"]
            for area in areas
            for g in area.get("geocode", [])
            if g.get("valueName") == "EMMA_ID"
        })

        result[key] = {
            "id": alert["identifier"],
            "level": level,
            "color": {
                2: "yellow",
                3: "orange",
                4: "red"
            }[level],
            "type": info.get("event"),
            "awareness_type": params.get("awareness_type"),
            "severity": info.get("severity"),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "headline": info.get("headline"),
            "text": info.get("description"),
            "instruction": info.get("instruction"),
            "impacts": params.get("impacts"),
            "areas": [
                area.get("areaDesc")
                for area in areas
            ],
            "emma_ids": codes,
        }

    return sorted(
        result.values(),
        key=lambda a: (
            -a["level"],
            datetime.fromisoformat(a["start"]),
            a["id"]
        )
    )

async def async_fetch_warnings(session):
    async with session.get(URL, timeout=30) as response:
        response.raise_for_status()
        payload = await response.json(content_type=None)

    return parse_warnings(payload)

def warnings_for_region(warnings, emma_id):
    return [
        warning
        for warning in warnings
        if emma_id in warning["emma_ids"]
    ]

def read_regions():
    try:
        regions = json.loads(
            REGION_FILE.read_text(encoding="utf-8")
        )

        if isinstance(regions, dict) and set(regions) == REGION_CODES:
            return regions

    except (OSError, ValueError, TypeError):
        pass

    return {}

def save_regions(raw):
    payload = json.loads(raw)

    regions = {
        feature["properties"]["code"]: {
            "name": feature["properties"]["name"],
            "geometry": feature["geometry"]
        }
        for feature in payload["features"]
        if feature["properties"]["country"] == "DK"
        and feature["properties"]["code"] in REGION_CODES
    }

    if set(regions) != REGION_CODES:
        raise ValueError("Incomplete Danish MeteoAlarm regions")

    DATA.mkdir(parents=True, exist_ok=True)

    temporary = REGION_FILE.with_suffix(".tmp")

    try:
        temporary.write_text(
            json.dumps(regions, ensure_ascii=False),
            encoding="utf-8"
        )
        temporary.replace(REGION_FILE)
    finally:
        temporary.unlink(missing_ok=True)

    return regions

async def async_load_regions(hass):
    regions = await hass.async_add_executor_job(read_regions)

    if regions:
        return regions

    try:
        session = async_get_clientsession(hass)

        async with session.get(
            REGION_URL,
            timeout=aiohttp.ClientTimeout(total=90)
        ) as response:
            response.raise_for_status()
            raw = await response.read()

        return await hass.async_add_executor_job(save_regions, raw)

    except (aiohttp.ClientError, TimeoutError, OSError,
            ValueError, TypeError, KeyError) as err:
        _LOGGER.warning("Cannot load MeteoAlarm regions: %s", err)
        return {}

def inside_ring(lon, lat, ring):
    inside = False

    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > lat) != (y2 > lat):
            if lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                inside = not inside

    return inside

def region_for_city(city, regions):
    lon = city["longitude"]
    lat = city["latitude"]

    for code, region in regions.items():
        geometry = region["geometry"]

        polygons = (
            [geometry["coordinates"]]
            if geometry["type"] == "Polygon"
            else geometry["coordinates"]
        )

        for polygon in polygons:
            if inside_ring(lon, lat, polygon[0]) and not any(
                inside_ring(lon, lat, ring)
                for ring in polygon[1:]
            ):
                _LOGGER.warning(
                    "MeteoAlarm: %s -> %s (%s)",
                    city["name"], code, region["name"]
                )

                return {
                    "emma_id": code,
                    "name": region["name"]
                }

    _LOGGER.warning(
        "No MeteoAlarm region found for %s", city["name"]
    )

    return None
    
class DmiMeteoAlarmEntity(CoordinatorEntity):
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({MATCH_ALL})

    def __init__(self, coordinator, city, region, key):
        super().__init__(coordinator)

        self.city = city
        self.region = region

        code = city["id"]

        self._attr_unique_id = f"{code}_{key}"

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, code)},
            name=label(city),
            manufacturer="DMI",
            model="Byvejr"
        )

    @property
    def available(self):
        return (
            super().available
            and self.coordinator.city_enabled(self.city["id"])
            and self.region is not None
            and self.coordinator.data is not None
        )

    @property
    def active_warnings(self):
        if not self.available:
            return []

        return warnings_for_region(
            self.coordinator.data,
            self.region["emma_id"]
        )    
               