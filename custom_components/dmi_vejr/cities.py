"""Shared DMI catalogue and local selections. File operations run in the executor."""
import asyncio
import json
import logging
import os
from pathlib import Path
import tempfile
import time

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
DATA = Path(__file__).parent / "data"
CATALOG = DATA / "byliste.json"
SELECTED = DATA / "byer.json"
URL = "https://www.dmi.dk/solr/city_core/select"
PARAMS = {"q": "realm:1 AND feature:PPL*", "rows": "20000",
          "fl": "id,name,municipality,latitude,longitude,country", "wt": "json"}
_LOGGER = logging.getLogger(__name__)

def label(city):
    return f"{city['name']} ({city['municipality'] or city['id']})"

def first(value):
    return value[0] if isinstance(value, list) and value else value

def validate(rows):
    if not isinstance(rows, list):
        raise ValueError("Invalid city list")
    result = {}
    for city in rows:
        code = city["id"]
        if (not isinstance(code, str) or not code.isdigit() or code in result
                or not isinstance(city["name"], str) or not city["name"].strip()
                or not isinstance(city["municipality"], str)
                or not -90 <= city["latitude"] <= 90
                or not -180 <= city["longitude"] <= 180):
            raise ValueError("Invalid or duplicate city")
        result[code] = city
    return result

def parse(payload):
    response = payload["response"]
    docs = response["docs"]
    if len(docs) != response["numFound"] or response.get("numFoundExact") is False:
        raise ValueError("Incomplete DMI response")
    rows = [{"id": str(d["id"]), "name": first(d["name"]),
             "municipality": first(d.get("municipality")) or "",
             "latitude": float(first(d["latitude"])), "longitude": float(first(d["longitude"]))}
            for d in docs if first(d["country"]) == "DK"]
    if not rows:
        raise ValueError("No Danish cities")
    return validate(rows)

def read(path):
    try:
        return validate(json.loads(path.read_text(encoding="utf-8"))["cities"])
    except FileNotFoundError:
        return {}

def write(path, cities):
    rows = list(cities.values())
    validate(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                       suffix=".tmp", delete=False)
    try:
        with file:
            json.dump({"cities": rows}, file, ensure_ascii=False,
                      indent=4 if path == SELECTED else None, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(file.name, path)
    finally:
        Path(file.name).unlink(missing_ok=True)

def cached():
    try:
        return read(CATALOG), time.time() - CATALOG.stat().st_mtime < 30 * 86400
    except (OSError, ValueError, KeyError, TypeError):
        return {}, False

async def catalogue(hass):
    old, fresh = await hass.async_add_executor_job(cached)
    if old and fresh:
        return old
    try:
        session = async_get_clientsession(hass)
        async with session.get(URL, params=PARAMS, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            resp.raise_for_status()
            payload = await resp.json(content_type=None)
        cities = await hass.async_add_executor_job(parse, payload)
        await hass.async_add_executor_job(write, CATALOG, cities)
        return cities
    except (aiohttp.ClientError, OSError, ValueError, KeyError, TypeError):
        if not old:
            raise
        _LOGGER.warning("DMI catalogue refresh failed, using local copy", exc_info=True)
        return old

async def change(hass, *, additions=None, remove=None):
    async with hass.data.setdefault(DOMAIN + "_lock", asyncio.Lock()):
        current = await hass.async_add_executor_job(read, SELECTED)
        if remove is not None:
            current.pop(remove, None)
        elif not additions or current.keys() & additions.keys():
            return False
        else:
            current.update(additions)
        await hass.async_add_executor_job(write, SELECTED, current)
        return True
