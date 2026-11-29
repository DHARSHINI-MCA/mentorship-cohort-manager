"""Canonical location and timezone mappings matching frontend/src/data/cities.js."""
from typing import Dict, List, Optional, TypedDict


class CityLocation(TypedDict):
    city: str
    country: str
    timezone: str


# Order matches frontend/src/data/cities.js (India first, then USA).
CITIES: List[CityLocation] = [
    {"city": "Ahmedabad", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Bengaluru", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Chennai", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Delhi", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Hyderabad", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Jaipur", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Kochi", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Kolkata", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Mumbai", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Pune", "country": "India", "timezone": "Asia/Kolkata"},
    {"city": "Austin", "country": "USA", "timezone": "America/Chicago"},
    {"city": "Boston", "country": "USA", "timezone": "America/New_York"},
    {"city": "Chicago", "country": "USA", "timezone": "America/Chicago"},
    {"city": "Dallas", "country": "USA", "timezone": "America/Chicago"},
    {"city": "Denver", "country": "USA", "timezone": "America/Denver"},
    {"city": "Honolulu", "country": "USA", "timezone": "Pacific/Honolulu"},
    {"city": "Los Angeles", "country": "USA", "timezone": "America/Los_Angeles"},
    {"city": "New York", "country": "USA", "timezone": "America/New_York"},
    {"city": "San Francisco", "country": "USA", "timezone": "America/Los_Angeles"},
    {"city": "Seattle", "country": "USA", "timezone": "America/Los_Angeles"},
]


def location_label(city: str, country: str) -> str:
    return f"{city}, {country}"


_LOCATION_TIMEZONES: Dict[str, str] = {
    location_label(item["city"], item["country"]): item["timezone"]
    for item in CITIES
}


def get_timezone(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    return _LOCATION_TIMEZONES.get(label.strip())


def all_location_labels() -> List[str]:
    return [location_label(item["city"], item["country"]) for item in CITIES]
