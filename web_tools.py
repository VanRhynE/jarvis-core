import requests

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 10


def find_place(text: str):
    """Look up a town. Accepts 'Parys' or 'Parys, South Africa'."""
    name, _, country = text.partition(",")
    name = name.strip()
    country = country.strip().lower()

    response = requests.get(
        GEOCODE_URL,
        params={"name": name, "count": 10, "language": "en", "format": "json"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    results = response.json().get("results") or []

    if country:
        results = [
            r
            for r in results
            if country in f"{r.get('country', '')} {r.get('admin1', '')}".lower()
        ]
    if not results:
        return None

    top = results[0]
    return {
        "name": top["name"],
        "region": top.get("admin1", ""),
        "country": top.get("country", ""),
        "lat": top["latitude"],
        "lon": top["longitude"],
    }


def describe_place(place: dict) -> str:
    return ", ".join(part for part in (place["name"], place["region"], place["country"]) if part)


def weather_text(code: int) -> str:
    if code == 0:
        return "clear sky"
    if code in (1, 2):
        return "mostly clear with some cloud"
    if code == 3:
        return "overcast"
    if code in (45, 48):
        return "fog"
    if 51 <= code <= 57:
        return "drizzle"
    if 61 <= code <= 67:
        return "rain"
    if 71 <= code <= 77:
        return "snow"
    if 80 <= code <= 82:
        return "rain showers"
    if code in (85, 86):
        return "snow showers"
    if 95 <= code <= 99:
        return "thunderstorms"
    return "unsettled weather"


def get_weather_report(place: dict) -> str:
    response = requests.get(
        FORECAST_URL,
        params={
            "latitude": place["lat"],
            "longitude": place["lon"],
            "current": "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "timezone": "auto",
            "forecast_days": 3,
        },
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    current = data["current"]
    daily = data["daily"]

    lines = [
        f"Place: {describe_place(place)}",
        (
            f"Now: {weather_text(current['weather_code'])}, "
            f"{current['temperature_2m']} C (feels like {current['apparent_temperature']} C), "
            f"wind {current['wind_speed_10m']} km/h, "
            f"rain right now {current['precipitation']} mm"
        ),
    ]
    labels = ["Today", "Tomorrow", "The day after tomorrow"]
    for i, day in enumerate(daily["time"]):
        lines.append(
            f"{labels[i]} ({day}): {weather_text(daily['weather_code'][i])}, "
            f"high {daily['temperature_2m_max'][i]} C, "
            f"low {daily['temperature_2m_min'][i]} C, "
            f"chance of rain {daily['precipitation_probability_max'][i]}%"
        )
    return "\n".join(lines)