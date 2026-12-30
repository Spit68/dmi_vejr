"""Fetch DMI weather stations and observations."""
import math
from datetime import UTC, datetime
from urllib.parse import urljoin

import aiohttp

BASE_URL = "https://opendataapi.dmi.dk/v2/metObs/collections"

STATION_PARAMETERS = {
    "temp": "temp_dry",
    "humidity": "humidity",
    "pressure": "pressure",    
    "pressure_at_sea": "pressure_at_sea",
    "windSpeed": "wind_speed",
    "windGust": "wind_max",
    "windDegree": "wind_dir",
    "visibility": "visibility",
    "cloudCover": "cloud_cover",
    "cloudHeight": "cloud_height",
    "dewPoint": "temp_dew",
    "humidity1h": "humidity_past1h",
    "visibilityMean": "visib_mean_last10min", 
    "temp_max_past1h": "temp_max_past1h",
    "temp_mean_past1h": "temp_mean_past1h",
    "temp_min_past1h": "temp_min_past1h",   
    "wind_gust_always_past1h": "wind_gust_always_past1h",
    "wind_min": "wind_min",
    "wind_min_past1h": "wind_min_past1h",
    "wind_dir_past1h": "wind_dir_past1h",    
    "wind_max_per10min_past1h": "wind_max_per10min_past1h",    
    "weather_code": "weather",    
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
            "period": "latest-hour",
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
