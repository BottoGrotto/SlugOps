from __future__ import annotations

import csv
import io
import re
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from slugops.config import Settings

LOCAL_TIMEZONE_NAME = "America/Los_Angeles"
LOCAL_TIMEZONE = ZoneInfo(LOCAL_TIMEZONE_NAME)
MAX_OPTIONS = 3
SEARCH_WINDOW = timedelta(hours=8)

CAMPUS_LOCATION_ALIASES = {
    "cowell": "1361",
    "cowell college": "1361",
    "stevenson": "1361",
    "stevenson college": "1361",
    "john r. lewis college": "1169",
    "john r lewis college": "1169",
    "college 9": "1169",
    "kresge": "1118",
    "kresge college": "1118",
    "porter": "1501",
    "porter college": "1501",
    "engineering 2": "1168",
    "engineering two": "1168",
    "eng 2": "1168",
    "science hill": "1168",
    "mchenry": "1168",
    "mchenry library": "1168",
    "downtown": "1615",
    "downtown santa cruz": "1615",
    "metro center": "1615",
}


@dataclass(frozen=True)
class Stop:
    stop_id: str
    name: str
    lat: float | None = None
    lon: float | None = None


@dataclass(frozen=True)
class StopTime:
    trip_id: str
    stop_id: str
    arrival_seconds: int
    departure_seconds: int
    stop_sequence: int


@dataclass(frozen=True)
class RealtimeStopUpdate:
    arrival_time: datetime | None = None
    departure_time: datetime | None = None
    arrival_delay_seconds: int | None = None
    departure_delay_seconds: int | None = None


class TransitProvider:
    def plan_bus_trip(self, origin: str, destination: str, arrive_by: str | None, depart_at: str | None) -> dict[str, Any]:
        raise NotImplementedError

    def get_next_buses(self, stop: str, route: str | None = None) -> dict[str, Any]:
        raise NotImplementedError

    def estimate_travel_time(self, origin: str, destination: str) -> dict[str, Any]:
        raise NotImplementedError


class MockTransitProvider(TransitProvider):
    def plan_bus_trip(self, origin: str, destination: str, arrive_by: str | None, depart_at: str | None) -> dict[str, Any]:
        option = {
            "route": "Campus connector / Santa Cruz Metro",
            "route_id": None,
            "route_name": "Mock transit route",
            "trip_id": "mock-trip",
            "headsign": destination,
            "boarding_stop": {"stop_id": "mock-origin", "name": origin},
            "alighting_stop": {"stop_id": "mock-destination", "name": destination},
            "departure": "1:15 PM" if arrive_by else "in 15 minutes",
            "arrival": arrive_by or "about 25 minutes after departure",
            "ride_minutes": 18,
            "walking_buffer_minutes": 8,
            "confidence": "mock",
        }
        return {
            "origin": origin,
            "destination": destination,
            "arrive_by": arrive_by,
            "depart_at": depart_at,
            "search_mode": "arrive_by" if arrive_by else "depart_at",
            "options": [option],
            "route": "Campus connector / Santa Cruz Metro",
            "leave_time": "1:15 PM" if arrive_by else "in 15 minutes",
            "arrival_time": arrive_by or "about 25 minutes after departure",
            "walking_buffer_minutes": 8,
            "bus_buffer_minutes": 12,
            "realtime": {"status": "mock"},
            "recommendation": "Use the bus if rain probability is meaningful or if carrying a bag across campus.",
            "source": "mock",
        }

    def get_next_buses(self, stop: str, route: str | None = None) -> dict[str, Any]:
        buses = [
            {"route": route, "route_id": route, "departure": "in 12 minutes", "confidence": "mock"},
            {"route": route, "route_id": route, "departure": "in 28 minutes", "confidence": "mock"},
            {"route": route, "route_id": route, "departure": "in 43 minutes", "confidence": "mock"},
        ]
        return {
            "stop": stop,
            "route": route,
            "next_buses": buses,
            "realtime": {"status": "mock"},
            "recommendation": "Returned mock upcoming buses.",
            "source": "mock",
        }

    def estimate_travel_time(self, origin: str, destination: str) -> dict[str, Any]:
        return {
            "origin": origin,
            "destination": destination,
            "walking_minutes": 22,
            "bus_minutes": 18,
            "recommended_buffer_minutes": 15,
            "source": "mock",
        }


class GTFSTransitProvider(MockTransitProvider):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.feed = _GTFSFeed(settings.gtfs_zip_path)
        self.realtime = _GTFSRealtimeOverlay(settings)

    def plan_bus_trip(self, origin: str, destination: str, arrive_by: str | None, depart_at: str | None) -> dict[str, Any]:
        if arrive_by and depart_at:
            return _invalid_trip_result(origin, destination, "Use either arrive_by or depart_at, not both.")
        if not self.feed.available:
            return _unavailable_result(origin, destination, self.settings.gtfs_zip_path)
        origin_stop = self.feed.resolve_stop(origin)
        destination_stop = self.feed.resolve_stop(destination)
        unresolved: dict[str, Any] = {}
        if origin_stop is None:
            unresolved["origin"] = origin
            unresolved["origin_suggestions"] = self.feed.suggest_stops(origin)
        if destination_stop is None:
            unresolved["destination"] = destination
            unresolved["destination_suggestions"] = self.feed.suggest_stops(destination)
        if unresolved:
            return {
                "origin": origin,
                "destination": destination,
                "options": [],
                "unresolved": unresolved,
                "source": "gtfs-static",
                "realtime": self.realtime.status(),
                "recommendation": "Transit location could not be resolved; choose one of the suggested stops or provide a closer landmark.",
            }

        target = _resolve_search_datetime(arrive_by or depart_at)
        search_mode = "arrive_by" if arrive_by else "depart_at"
        options = self.feed.trip_options(origin_stop.stop_id, destination_stop.stop_id, target, search_mode)
        alternate_destination: dict[str, Any] | None = None
        if not options:
            options = self.feed.trip_options_to_nearby_stops(origin_stop.stop_id, destination_stop, target, search_mode)
            if options:
                alternate_destination = {
                    "requested_stop": _stop_payload(destination_stop),
                    "used_stop": options[0].get("alighting_stop"),
                    "reason": "No one-seat trip reached the exact destination stop, so a nearby stop was used.",
                }
        self.realtime.apply_to_trip_options(options, origin_stop.stop_id, destination_stop.stop_id)
        options.sort(key=lambda option: option["arrival"] if search_mode == "arrive_by" else option["departure"])
        if search_mode == "arrive_by":
            options.reverse()
        result = {
            "origin": origin,
            "destination": destination,
            "resolved_origin": _stop_payload(origin_stop),
            "resolved_destination": _stop_payload(destination_stop),
            "date": target.date().isoformat(),
            "search_time": target.isoformat(),
            "search_mode": search_mode,
            "service_dates": _candidate_service_dates(target),
            "options": options,
            "source": "gtfs-static",
            "realtime": self.realtime.status(),
            "recommendation": (
                f"Returned {len(options)} scheduled options; model should choose based on user context."
                if options
                else "No scheduled one-seat GTFS trips found for those stops and time."
            ),
        }
        if alternate_destination:
            result["alternate_destination"] = alternate_destination
            result["recommendation"] = (
                f"Returned {len(options)} scheduled options to a nearby stop because no one-seat trip reached the exact destination stop."
            )
        return result

    def get_next_buses(self, stop: str, route: str | None = None, now: str | None = None) -> dict[str, Any]:
        if not self.feed.available:
            return _unavailable_next_buses(stop, route, self.settings.gtfs_zip_path)
        resolved = self.feed.resolve_stop(stop)
        if resolved is None:
            return {
                "stop": stop,
                "route": route,
                "next_buses": [],
                "unresolved": {"stop": stop, "stop_suggestions": self.feed.suggest_stops(stop)},
                "source": "gtfs-static",
                "realtime": self.realtime.status(),
                "recommendation": "Transit stop could not be resolved; choose one of the suggested stops.",
            }
        target = _resolve_search_datetime(now)
        buses = self.feed.next_buses(resolved.stop_id, route, target)
        buses = self.realtime.apply_to_next_buses(buses, resolved.stop_id, target)
        return {
            "stop": stop,
            "route": route,
            "resolved_stop": _stop_payload(resolved),
            "search_time": target.isoformat(),
            "service_dates": _candidate_service_dates(target),
            "next_buses": buses,
            "source": "gtfs-static",
            "realtime": self.realtime.status(),
            "recommendation": f"Returned {len(buses)} scheduled upcoming buses; model should choose based on user context.",
        }

    def estimate_travel_time(self, origin: str, destination: str) -> dict[str, Any]:
        trip = self.plan_bus_trip(origin, destination, arrive_by=None, depart_at=None)
        first = trip.get("options", [{}])[0] if trip.get("options") else {}
        return {
            "origin": origin,
            "destination": destination,
            "walking_minutes": 22,
            "bus_minutes": first.get("ride_minutes"),
            "recommended_buffer_minutes": 15,
            "source": trip.get("source", "gtfs-static"),
            "resolved_origin": trip.get("resolved_origin"),
            "resolved_destination": trip.get("resolved_destination"),
            "recommendation": trip.get("recommendation"),
        }


class _GTFSRealtimeOverlay:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.enabled = settings.gtfs_realtime_enabled
        self._loaded = False
        self._status: dict[str, Any] = {"status": "not-configured"}
        self._updates: dict[tuple[str, str], RealtimeStopUpdate] = {}

    def status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"status": "not-configured"}
        self._ensure_loaded()
        return dict(self._status)

    def apply_to_trip_options(self, options: list[dict[str, Any]], origin_stop_id: str, destination_stop_id: str) -> None:
        if not self.enabled:
            return
        self._ensure_loaded()
        if not self._updates:
            return
        for option in options:
            trip_id = option.get("trip_id")
            if not trip_id:
                continue
            scheduled_departure = _parse_iso_datetime(option["departure"])
            scheduled_arrival = _parse_iso_datetime(option["arrival"])
            departure = self._adjusted_departure(trip_id, origin_stop_id, scheduled_departure)
            arrival = self._adjusted_arrival(trip_id, destination_stop_id, scheduled_arrival)
            if departure == scheduled_departure and arrival == scheduled_arrival:
                option.setdefault("realtime", {"status": "scheduled-only"})
                continue
            option["scheduled_departure"] = option["departure"]
            option["scheduled_arrival"] = option["arrival"]
            option["departure"] = departure.isoformat()
            option["arrival"] = arrival.isoformat()
            option["ride_minutes"] = int((arrival - departure).total_seconds() // 60)
            option["confidence"] = "realtime-adjusted"
            option["realtime"] = {"status": "updated", "source": "gtfs-realtime"}

    def apply_to_next_buses(self, buses: list[dict[str, Any]], stop_id: str, target: datetime) -> list[dict[str, Any]]:
        if not self.enabled:
            return buses
        self._ensure_loaded()
        if not self._updates:
            return buses
        adjusted_buses = []
        for bus in buses:
            trip_id = bus.get("trip_id")
            if not trip_id:
                adjusted_buses.append(bus)
                continue
            scheduled_departure = _parse_iso_datetime(bus["departure"])
            departure = self._adjusted_departure(trip_id, stop_id, scheduled_departure)
            if departure != scheduled_departure:
                bus = dict(bus)
                bus["scheduled_departure"] = bus["departure"]
                bus["departure"] = departure.isoformat()
                bus["confidence"] = "realtime-adjusted"
                bus["realtime"] = {"status": "updated", "source": "gtfs-realtime"}
            else:
                bus.setdefault("realtime", {"status": "scheduled-only"})
            if departure >= target:
                adjusted_buses.append(bus)
        adjusted_buses.sort(key=lambda item: item["departure"])
        return adjusted_buses[:MAX_OPTIONS]

    def _adjusted_departure(self, trip_id: str, stop_id: str, scheduled: datetime) -> datetime:
        update = self._updates.get((trip_id, stop_id))
        if update is None:
            return scheduled
        if update.departure_time is not None:
            return update.departure_time
        if update.departure_delay_seconds is not None:
            return scheduled + timedelta(seconds=update.departure_delay_seconds)
        if update.arrival_time is not None:
            return update.arrival_time
        if update.arrival_delay_seconds is not None:
            return scheduled + timedelta(seconds=update.arrival_delay_seconds)
        return scheduled

    def _adjusted_arrival(self, trip_id: str, stop_id: str, scheduled: datetime) -> datetime:
        update = self._updates.get((trip_id, stop_id))
        if update is None:
            return scheduled
        if update.arrival_time is not None:
            return update.arrival_time
        if update.arrival_delay_seconds is not None:
            return scheduled + timedelta(seconds=update.arrival_delay_seconds)
        if update.departure_time is not None:
            return update.departure_time
        if update.departure_delay_seconds is not None:
            return scheduled + timedelta(seconds=update.departure_delay_seconds)
        return scheduled

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            self._updates = self._fetch_trip_updates()
        except Exception as exc:
            self._updates = {}
            self._status = {
                "status": "unavailable",
                "source": "gtfs-realtime",
                "url": self.settings.gtfs_rt_trip_updates_url,
                "error": _safe_realtime_error(exc),
            }
            return
        self._status = {
            "status": "ok",
            "source": "gtfs-realtime",
            "url": self.settings.gtfs_rt_trip_updates_url,
            "trip_updates": len({trip_id for trip_id, _ in self._updates}),
            "stop_updates": len(self._updates),
            "fetched_at": datetime.now(LOCAL_TIMEZONE).isoformat(timespec="seconds"),
        }

    def _fetch_trip_updates(self) -> dict[tuple[str, str], RealtimeStopUpdate]:
        try:
            from google.transit import gtfs_realtime_pb2
        except ImportError as exc:
            raise RuntimeError("GTFS-Realtime parser missing. Install with: pip install -e '.[realtime]'") from exc

        request = urllib.request.Request(
            self.settings.gtfs_rt_trip_updates_url,
            headers={"User-Agent": "SlugOps/0.1 local campus assistant"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            payload = response.read()
        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(payload)
        updates: dict[tuple[str, str], RealtimeStopUpdate] = {}
        for entity in feed.entity:
            if not entity.HasField("trip_update"):
                continue
            trip_update = entity.trip_update
            trip_id = trip_update.trip.trip_id
            if not trip_id:
                continue
            for stop_update in trip_update.stop_time_update:
                stop_id = stop_update.stop_id
                if not stop_id:
                    continue
                updates[(trip_id, stop_id)] = RealtimeStopUpdate(
                    arrival_time=_realtime_epoch_to_local(stop_update.arrival.time if stop_update.HasField("arrival") else None),
                    departure_time=_realtime_epoch_to_local(stop_update.departure.time if stop_update.HasField("departure") else None),
                    arrival_delay_seconds=stop_update.arrival.delay if stop_update.HasField("arrival") and stop_update.arrival.HasField("delay") else None,
                    departure_delay_seconds=stop_update.departure.delay if stop_update.HasField("departure") and stop_update.departure.HasField("delay") else None,
                )
        return updates


class _GTFSFeed:
    def __init__(self, zip_path: Path) -> None:
        self.zip_path = Path(zip_path)
        self.available = self.zip_path.exists()
        self.stops: dict[str, Stop] = {}
        self.routes: dict[str, dict[str, str]] = {}
        self.trips: dict[str, dict[str, str]] = {}
        self.stop_times_by_trip: dict[str, list[StopTime]] = {}
        self.service_days: dict[str, dict[str, Any]] = {}
        self.service_exceptions: dict[str, dict[str, int]] = {}
        if self.available:
            self._load()

    def _load(self) -> None:
        with zipfile.ZipFile(self.zip_path) as archive:
            self.stops = {
                row["stop_id"]: Stop(
                    stop_id=row["stop_id"],
                    name=row.get("stop_name", row["stop_id"]),
                    lat=_float_or_none(row.get("stop_lat")),
                    lon=_float_or_none(row.get("stop_lon")),
                )
                for row in _read_csv(archive, "stops.txt")
            }
            self.routes = {row["route_id"]: row for row in _read_csv(archive, "routes.txt")}
            self.trips = {row["trip_id"]: row for row in _read_csv(archive, "trips.txt")}
            for row in _read_csv(archive, "stop_times.txt"):
                stop_time = StopTime(
                    trip_id=row["trip_id"],
                    stop_id=row["stop_id"],
                    arrival_seconds=_parse_gtfs_seconds(row["arrival_time"]),
                    departure_seconds=_parse_gtfs_seconds(row["departure_time"]),
                    stop_sequence=int(row["stop_sequence"]),
                )
                self.stop_times_by_trip.setdefault(stop_time.trip_id, []).append(stop_time)
            for trip_id in self.stop_times_by_trip:
                self.stop_times_by_trip[trip_id].sort(key=lambda item: item.stop_sequence)
            if "calendar.txt" in archive.namelist():
                self.service_days = {
                    row["service_id"]: {
                        "days": {day: row.get(day, "0") == "1" for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")},
                        "start_date": _parse_gtfs_date(row["start_date"]),
                        "end_date": _parse_gtfs_date(row["end_date"]),
                    }
                    for row in _read_csv(archive, "calendar.txt")
                }
            if "calendar_dates.txt" in archive.namelist():
                for row in _read_csv(archive, "calendar_dates.txt"):
                    self.service_exceptions.setdefault(row["service_id"], {})[row["date"]] = int(row["exception_type"])

    def resolve_stop(self, text: str) -> Stop | None:
        normalized = _normalize(text)
        alias_stop_id = CAMPUS_LOCATION_ALIASES.get(normalized)
        if alias_stop_id in self.stops:
            return self.stops[alias_stop_id]
        suggestions = self.suggest_stops(text, limit=1)
        if suggestions and suggestions[0]["score"] >= 0.55:
            return self.stops[suggestions[0]["stop_id"]]
        return None

    def suggest_stops(self, text: str, limit: int = 3) -> list[dict[str, Any]]:
        normalized = _normalize(text)
        scored = []
        for stop in self.stops.values():
            stop_norm = _normalize(stop.name)
            score = SequenceMatcher(None, normalized, stop_norm).ratio()
            if normalized and (normalized in stop_norm or stop_norm in normalized):
                score = max(score, 0.85)
            scored.append((score, stop))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [{**_stop_payload(stop), "score": round(score, 3)} for score, stop in scored[:limit]]

    def trip_options(self, origin_stop_id: str, destination_stop_id: str, target: datetime, search_mode: str) -> list[dict[str, Any]]:
        options = []
        for trip_id, stop_times in self.stop_times_by_trip.items():
            trip = self.trips.get(trip_id)
            if not trip:
                continue
            for service_date in (target.date() - timedelta(days=1), target.date()):
                if not self._service_active(trip.get("service_id", ""), service_date):
                    continue
                origin_time, destination_time = _find_leg(stop_times, origin_stop_id, destination_stop_id)
                if origin_time is None or destination_time is None:
                    continue
                departure = _datetime_for_gtfs_seconds(service_date, origin_time.departure_seconds)
                arrival = _datetime_for_gtfs_seconds(service_date, destination_time.arrival_seconds)
                if search_mode == "depart_at" and departure < target:
                    continue
                if search_mode == "depart_at" and departure > target + SEARCH_WINDOW:
                    continue
                if search_mode == "arrive_by" and arrival > target:
                    continue
                if search_mode == "arrive_by" and arrival < target - SEARCH_WINDOW:
                    continue
                route = self.routes.get(trip.get("route_id", ""), {})
                option = _option_payload(trip, route, self.stops[origin_stop_id], self.stops[destination_stop_id], departure, arrival)
                options.append(option)
        options.sort(key=lambda option: option["arrival"] if search_mode == "arrive_by" else option["departure"])
        if search_mode == "arrive_by":
            options.reverse()
        return options[:MAX_OPTIONS]

    def trip_options_to_nearby_stops(self, origin_stop_id: str, destination_stop: Stop, target: datetime, search_mode: str) -> list[dict[str, Any]]:
        if destination_stop.lat is None or destination_stop.lon is None:
            return []
        options = []
        for nearby_stop in self.nearby_stops(destination_stop, radius_miles=0.5, limit=12):
            if nearby_stop.stop_id == destination_stop.stop_id:
                continue
            for option in self.trip_options(origin_stop_id, nearby_stop.stop_id, target, search_mode):
                option["alternate_destination"] = {
                    "requested_stop": _stop_payload(destination_stop),
                    "used_stop": _stop_payload(nearby_stop),
                    "distance_miles": round(_distance_miles(destination_stop, nearby_stop), 2),
                }
                options.append(option)
        options.sort(key=lambda option: option["arrival"] if search_mode == "arrive_by" else option["departure"])
        if search_mode == "arrive_by":
            options.reverse()
        return options[:MAX_OPTIONS]

    def nearby_stops(self, stop: Stop, radius_miles: float, limit: int) -> list[Stop]:
        if stop.lat is None or stop.lon is None:
            return []
        candidates = [
            (_distance_miles(stop, candidate), candidate)
            for candidate in self.stops.values()
            if candidate.lat is not None and candidate.lon is not None
        ]
        candidates = [(distance, candidate) for distance, candidate in candidates if distance <= radius_miles]
        candidates.sort(key=lambda item: item[0])
        return [candidate for _, candidate in candidates[:limit]]

    def next_buses(self, stop_id: str, route_filter: str | None, target: datetime) -> list[dict[str, Any]]:
        buses = []
        for trip_id, stop_times in self.stop_times_by_trip.items():
            trip = self.trips.get(trip_id)
            if not trip:
                continue
            route = self.routes.get(trip.get("route_id", ""), {})
            route_short_name = route.get("route_short_name") or trip.get("route_id")
            if route_filter and route_filter not in {trip.get("route_id"), route_short_name}:
                continue
            for service_date in (target.date() - timedelta(days=1), target.date()):
                if not self._service_active(trip.get("service_id", ""), service_date):
                    continue
                for stop_time in stop_times:
                    if stop_time.stop_id != stop_id:
                        continue
                    departure = _datetime_for_gtfs_seconds(service_date, stop_time.departure_seconds)
                    if departure >= target:
                        buses.append(
                            {
                                "route": route_short_name,
                                "route_id": trip.get("route_id"),
                                "route_name": route.get("route_long_name"),
                                "trip_id": trip_id,
                                "headsign": trip.get("trip_headsign"),
                                "departure": departure.isoformat(),
                                "confidence": "scheduled",
                            }
                        )
        buses.sort(key=lambda item: item["departure"])
        return buses[:MAX_OPTIONS]

    def _service_active(self, service_id: str, service_date: date) -> bool:
        exception = self.service_exceptions.get(service_id, {}).get(service_date.strftime("%Y%m%d"))
        if exception == 1:
            return True
        if exception == 2:
            return False
        service = self.service_days.get(service_id)
        if not service:
            return False
        if service_date < service["start_date"] or service_date > service["end_date"]:
            return False
        return bool(service["days"][service_date.strftime("%A").lower()])


def refresh_gtfs(settings: Settings) -> dict[str, Any]:
    target = Path(settings.gtfs_zip_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if "developer.scmetro.org" in settings.gtfs_url:
        request = urllib.request.Request(
            settings.gtfs_url,
            headers={"User-Agent": "SlugOps/0.1 local campus assistant"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            target.write_bytes(response.read())
    else:
        urllib.request.urlretrieve(settings.gtfs_url, target)
    feed = _GTFSFeed(target)
    return {
        "refreshed": True,
        "source": "gtfs-static",
        "url": settings.gtfs_url,
        "path": str(target),
        "stops": len(feed.stops),
        "routes": len(feed.routes),
        "trips": len(feed.trips),
    }


def get_transit_provider(settings: Settings) -> TransitProvider:
    if settings.transit_provider == "gtfs":
        return GTFSTransitProvider(settings)
    return MockTransitProvider()


def _read_csv(archive: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    with archive.open(name) as file:
        text = io.TextIOWrapper(file, encoding="utf-8-sig")
        return list(csv.DictReader(text))


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _float_or_none(value: str | None) -> float | None:
    try:
        return float(value) if value not in {None, ""} else None
    except ValueError:
        return None


def _distance_miles(first: Stop, second: Stop) -> float:
    if first.lat is None or first.lon is None or second.lat is None or second.lon is None:
        return float("inf")
    lat_miles = (first.lat - second.lat) * 69.0
    lon_miles = (first.lon - second.lon) * 69.0
    return (lat_miles * lat_miles + lon_miles * lon_miles) ** 0.5


def _parse_gtfs_date(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def _parse_gtfs_seconds(value: str) -> int:
    hours, minutes, seconds = (int(part) for part in value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


def _datetime_for_gtfs_seconds(service_date: date, seconds: int) -> datetime:
    return datetime.combine(service_date, time.min) + timedelta(seconds=seconds)


def _resolve_search_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now().replace(microsecond=0)
    if "T" in value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(LOCAL_TIMEZONE).replace(tzinfo=None)
        return parsed.replace(microsecond=0)
    return datetime.combine(date.today(), time.fromisoformat(value)).replace(microsecond=0)


def _parse_iso_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _realtime_epoch_to_local(value: int | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromtimestamp(value, LOCAL_TIMEZONE).replace(tzinfo=None, microsecond=0)


def _candidate_service_dates(target: datetime) -> list[str]:
    return [(target.date() - timedelta(days=1)).isoformat(), target.date().isoformat()]


def _find_leg(stop_times: list[StopTime], origin_stop_id: str, destination_stop_id: str) -> tuple[StopTime | None, StopTime | None]:
    origin = None
    for stop_time in stop_times:
        if origin is None and stop_time.stop_id == origin_stop_id:
            origin = stop_time
        elif origin is not None and stop_time.stop_id == destination_stop_id:
            return origin, stop_time
    return None, None


def _option_payload(trip: dict[str, str], route: dict[str, str], origin: Stop, destination: Stop, departure: datetime, arrival: datetime) -> dict[str, Any]:
    return {
        "route": route.get("route_short_name") or trip.get("route_id"),
        "route_id": trip.get("route_id"),
        "route_name": route.get("route_long_name"),
        "trip_id": trip.get("trip_id"),
        "headsign": trip.get("trip_headsign"),
        "boarding_stop": {"stop_id": origin.stop_id, "name": origin.name},
        "alighting_stop": {"stop_id": destination.stop_id, "name": destination.name},
        "departure": departure.isoformat(),
        "arrival": arrival.isoformat(),
        "ride_minutes": int((arrival - departure).total_seconds() // 60),
        "walking_buffer_minutes": 8,
        "confidence": "scheduled",
    }


def _stop_payload(stop: Stop) -> dict[str, Any]:
    return {"stop_id": stop.stop_id, "name": stop.name, "lat": stop.lat, "lon": stop.lon}


def _unavailable_result(origin: str, destination: str, gtfs_zip_path: Path) -> dict[str, Any]:
    return {
        "origin": origin,
        "destination": destination,
        "options": [],
        "source": "gtfs-unavailable",
        "realtime": {"status": "unavailable"},
        "recommendation": f"GTFS cache is missing at {gtfs_zip_path}. Run transit-refresh on the Spark host before using transit tools.",
    }


def _invalid_trip_result(origin: str, destination: str, error: str) -> dict[str, Any]:
    return {
        "origin": origin,
        "destination": destination,
        "options": [],
        "source": "gtfs-static",
        "realtime": {"status": "not-configured"},
        "error": error,
        "recommendation": f"Transit trip search was not run: {error}",
    }


def _unavailable_next_buses(stop: str, route: str | None, gtfs_zip_path: Path) -> dict[str, Any]:
    return {
        "stop": stop,
        "route": route,
        "next_buses": [],
        "source": "gtfs-unavailable",
        "realtime": {"status": "unavailable"},
        "recommendation": f"GTFS cache is missing at {gtfs_zip_path}. Run transit-refresh on the Spark host before using transit tools.",
    }


def _safe_realtime_error(exc: Exception) -> str:
    text = str(exc)
    if "GTFS-Realtime parser missing" in text:
        return "GTFS-Realtime parser missing. Install with: pip install -e '.[realtime]'"
    if "urlopen" in text or "timed out" in text:
        return "GTFS-Realtime feed fetch failed."
    return text[:200] or exc.__class__.__name__
