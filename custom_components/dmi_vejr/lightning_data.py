"""Fetch lightning observations from DMI."""
from datetime import UTC, datetime

import aiohttp

URL = ("https://opendataapi.dmi.dk/v2/lightningdata/"
       "collections/observation/items")
# Denmark plus about 100 km (west,south,east,north)
BBOX = "6.0,53.5,17.5,59.0"
PAGE = 10000

def iso(moment):
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

async def async_fetch_strikes(session, start, end=None):
    """Return {id: strike} observed from start to end (None = now)."""
    params = {
        "bbox": BBOX,
        "datetime": f"{iso(start)}/{iso(end) if end else '..'}",
        "limit": PAGE,
        "offset": 0,
    }
    strikes = {}

    while True:
        async with session.get(
            URL, params=params,
            timeout=aiohttp.ClientTimeout(total=30)
        ) as response:
            response.raise_for_status()
            payload = await response.json(content_type=None)

        features = payload["features"]

        for feature in features:
            longitude, latitude = feature["geometry"]["coordinates"]
            properties = feature["properties"]

            strikes[feature["id"]] = {
                "time": datetime.fromisoformat(properties["observed"]),
                "latitude": latitude,
                "longitude": longitude,
                "type": int(properties["type"]),
                "amp": properties["amp"],
            }

        if not features or not any(
            link.get("rel") == "next" for link in payload.get("links", [])
        ):
            return strikes

        params["offset"] += len(features)