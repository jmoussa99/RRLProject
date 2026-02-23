"""
Geoapify location services for proximity-aware scheduling.
Provides geocoding, travel distance calculation, and nearby-event scanning.
"""
import json
import logging
import os
from datetime import datetime, timedelta
from math import radians, sin, cos, sqrt, atan2
from typing import Any, Optional

import requests as http_requests   # renamed to avoid clash with scheduler.env.requests

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# API key (loaded from env)
# ---------------------------------------------------------------------------
_GEOAPIFY_KEY: str = ""


def _get_key() -> str:
    global _GEOAPIFY_KEY
    if not _GEOAPIFY_KEY:
        _GEOAPIFY_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()
    return _GEOAPIFY_KEY


# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------

def geocode(place_name: str) -> Optional[dict]:
    """
    Geocode a place name → {name, lat, lon, formatted_address, city, state}.
    Uses Geoapify Geocoding API.  Returns None on failure.
    """
    key = _get_key()
    if not key:
        logger.warning("GEOAPIFY_API_KEY not set – geocoding unavailable")
        return None

    url = "https://api.geoapify.com/v1/geocode/search"
    params = {"text": place_name, "apiKey": key, "limit": 1, "format": "json"}
    try:
        resp = http_requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("results", [])
        if not results:
            return None
        r = results[0]
        return {
            "name": place_name,
            "lat": r.get("lat"),
            "lon": r.get("lon"),
            "formatted_address": r.get("formatted", ""),
            "city": r.get("city", ""),
            "state": r.get("state", ""),
        }
    except Exception as e:
        logger.error("Geocoding failed for %r: %s", place_name, e)
        return None


# ---------------------------------------------------------------------------
# Haversine fallback (no API call needed)
# ---------------------------------------------------------------------------

def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km between two lat/lon points."""
    R = 6371.0
    la1, lo1, la2, lo2 = map(radians, [lat1, lon1, lat2, lon2])
    dlat = la2 - la1
    dlon = lo2 - lo1
    a = sin(dlat / 2) ** 2 + cos(la1) * cos(la2) * sin(dlon / 2) ** 2
    return R * 2 * atan2(sqrt(a), sqrt(1 - a))


# ---------------------------------------------------------------------------
# Travel distance (Route Matrix API, with haversine fallback)
# ---------------------------------------------------------------------------

def travel_distance(
    origin: dict, destination: dict
) -> dict:
    """
    Calculate driving distance & time between two geocoded points.
    Returns {distance_km, travel_time_min, mode}.
    Falls back to haversine estimate if the Route Matrix call fails.
    """
    key = _get_key()
    lat1, lon1 = origin["lat"], origin["lon"]
    lat2, lon2 = destination["lat"], destination["lon"]

    if key:
        url = "https://api.geoapify.com/v1/routematrix"
        params = {"apiKey": key}
        body = {
            "mode": "drive",
            "sources": [{"location": [lon1, lat1]}],
            "targets": [{"location": [lon2, lat2]}],
        }
        try:
            resp = http_requests.post(url, params=params, json=body, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            cell = data["sources_to_targets"][0][0]
            return {
                "distance_km": round(cell["distance"] / 1000.0, 1),
                "travel_time_min": round(cell["time"] / 60.0, 0),
                "mode": "drive",
            }
        except Exception as e:
            logger.warning("Route Matrix API failed, falling back to haversine: %s", e)

    # Haversine fallback (estimate drive time at ~40 km/h city driving)
    dist = _haversine_km(lat1, lon1, lat2, lon2)
    return {
        "distance_km": round(dist, 1),
        "travel_time_min": round(dist / 40.0 * 60, 0),  # ~40 km/h average
        "mode": "haversine_estimate",
    }


# ---------------------------------------------------------------------------
# Nearby-event scanner
# ---------------------------------------------------------------------------

def find_nearby_events(
    calendar: Any,
    target_location: dict,
    days_ahead: int = 7,
    radius_km: float = 10.0,
) -> list[dict]:
    """
    Scan upcoming calendar appointments for any whose location geocodes
    within *radius_km* of *target_location* (already geocoded dict with lat/lon).

    Returns list of dicts:
        [{title, start, end, location, distance_km, travel_time_min}, ...]
    sorted by date.
    """
    from_dt = datetime.now()
    to_dt = from_dt + timedelta(days=days_ahead)
    nearby: list[dict] = []

    for appt in calendar.list_between(from_dt, to_dt):
        loc = getattr(appt, "location", None)
        if not loc:
            continue
        geo = geocode(loc)
        if not geo or geo.get("lat") is None:
            continue
        dist_info = travel_distance(target_location, geo)
        if dist_info["distance_km"] <= radius_km:
            nearby.append({
                "title": appt.title,
                "start": appt.start.isoformat(),
                "end": appt.end.isoformat(),
                "location": loc,
                "distance_km": dist_info["distance_km"],
                "travel_time_min": dist_info["travel_time_min"],
            })

    nearby.sort(key=lambda e: e["start"])
    return nearby
