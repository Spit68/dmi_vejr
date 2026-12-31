"""Fetch DMI weather stations and observations."""
import math
from datetime import UTC, datetime, timedelta
from urllib.parse import urljoin

import aiohttp
from .parameters import STATION_SENSORS

BASE_URL = "https://opendataapi.dmi.dk/v2/metObs/collections"

# Field names used by the forecast and own sensors, where they differ from the key
FIELDS = {
    "temperature": "temp",
    "dew_point": "dewPoint",
    "humidity_1h": "humidity1h",
    "wind_speed": "windSpeed",
    "wind_gust": "windGust",
    "wind_direction": "windDegree",
    "visibility_mean": "visibilityMean",
    "cloud_cover": "cloudCover",
    "cloud_height": "cloudHeight",
    "weather": "weather_code",
}

STATION_PARAMETERS = {
    FIELDS.get(key, key): dmi_name
    for dmi_name, key, *_ in STATION_SENSORS
}

def distance_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(
        math.radians, (lat1, lon1, lat2, lon2)
    )

    a = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1)
        * math.cos(lat2)
        * math.sin((lon2 - lon1) / 2) ** 2
    )

    return 6371 * 2 * math.asin(math.sqrt(min(1, a)))

async def async_fetch_features(session, collection, params):
    url = f"{BASE_URL}/{collection}/items"
    features = []

    while url:
        async with session.get(
            url,
            params=params,
            timeout=aiohttp.ClientTimeout(total=30)
        ) as response:
            response.raise_for_status()
            data = await response.json(content_type=None)

        features.extend(data["features"])

        next_url = next(
            (
                link["href"]
                for link in data.get("links", [])
                if link.get("rel") == "next"
            ),
            None
        )

        url = urljoin(url, next_url) if next_url else None
        params = None

    return features

async def async_fetch_stations(session):
    now = datetime.now(UTC).isoformat()

    features = await async_fetch_features(
        session,
        "station",
        {
            "status": "Active",
            "type": "Synop",
            "bbox": "7,54,16,58",
            "datetime": f"{now}/..",
            "limit": 1000
        }
    )

    stations = {}

    for feature in features:
        props = feature["properties"]

        if props.get("country") != "DNK":
            continue

        lon, lat = feature["geometry"]["coordinates"][:2]
        station_id = props["stationId"]

        stations[station_id] = {
            "id": station_id,
            "name": props["name"],
            "latitude": lat,
            "longitude": lon,
            "parameters": props.get("parameterId", [])
        }

    if not stations:
        raise ValueError("No active DMI weather stations")

    return stations

def stations_for_city(stations, city):
    result = []

    for station in stations.values():
        distance = distance_km(
            city["latitude"],
            city["longitude"],
            station["latitude"],
            station["longitude"]
        )

        result.append({
            **station,
            "distance": distance
        })

    return sorted(
        result,
        key=lambda station: station["distance"]
    )

async def async_fetch_observations(session, station_id):
    features = await async_fetch_features(
        session,
        "observation",
        {
            "stationId": station_id,
            # 90 minutes, so hourly values don't drop out before the next one
            "datetime": f"{(datetime.now(UTC) - timedelta(minutes=90)).isoformat()}/..",
            "limit": 1000
        }
    )

    observations = {}

    for feature in features:
        props = feature["properties"]
        parameter = props["parameterId"]
        value = props.get("value")

        if value is None:
            continue
            
        # -0.1 means a trace of precipitation
        if parameter.startswith("precip_past") and value < 0:
            value = 0

        # 112 means the sky cannot be seen
        if parameter == "cloud_cover" and value > 100:
            continue            

        previous = observations.get(parameter)

        if previous is None or (
            datetime.fromisoformat(props["observed"])
            > datetime.fromisoformat(previous["observed"])
        ):
            observations[parameter] = {
                "value": value,
                "observed": props["observed"]
            }

    return observations
