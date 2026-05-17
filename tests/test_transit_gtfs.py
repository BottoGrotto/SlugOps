from __future__ import annotations

import zipfile
from pathlib import Path

from slugops.config import Settings
from slugops.db import init_db
from slugops.providers.transit_provider import GTFSTransitProvider, RealtimeStopUpdate, _GTFSRealtimeOverlay
from slugops.tools.transit import get_next_buses, plan_bus_trip, refresh_transit_data


def write_gtfs(path: Path) -> None:
    files = {
        "stops.txt": (
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "cowell,Cowell College Stop,36.997,-122.054\n"
            "e2,Engineering 2 Stop,37.000,-122.063\n"
            "mchenry,McHenry Library Stop,36.995,-122.059\n"
            "metro,Downtown Metro Center,36.974,-122.026\n"
        ),
        "routes.txt": "route_id,route_short_name,route_long_name\n18,18,UCSC via Main Gate\n20,20,UCSC via Empire Grade\n",
        "trips.txt": (
            "route_id,service_id,trip_id,trip_headsign,direction_id\n"
            "18,weekday,t1,Downtown,0\n"
            "18,weekday,t2,Downtown,0\n"
            "20,weekday,t3,Campus,0\n"
        ),
        "stop_times.txt": (
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "t1,13:05:00,13:05:00,cowell,1\n"
            "t1,13:14:00,13:14:00,e2,2\n"
            "t1,13:35:00,13:35:00,metro,3\n"
            "t2,14:05:00,14:05:00,cowell,1\n"
            "t2,14:14:00,14:14:00,e2,2\n"
            "t2,14:35:00,14:35:00,metro,3\n"
            "t3,25:10:00,25:10:00,metro,1\n"
            "t3,25:35:00,25:35:00,cowell,2\n"
        ),
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\nweekday,1,1,1,1,1,0,0,20260501,20260630\n",
        "calendar_dates.txt": "service_id,date,exception_type\nweekday,20260525,2\nweekday,20260516,1\n",
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def write_calendar_dates_only_gtfs(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "stops.txt",
            "stop_id,stop_name,stop_lat,stop_lon\ncowell,Cowell College Stop,36.997,-122.054\ne2,Engineering 2 Stop,37.000,-122.063\n",
        )
        archive.writestr("routes.txt", "route_id,route_short_name,route_long_name\n18,18,UCSC via Main Gate\n")
        archive.writestr("trips.txt", "route_id,service_id,trip_id,trip_headsign,direction_id\n18,special,t1,Downtown,0\n")
        archive.writestr(
            "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "t1,13:05:00,13:05:00,cowell,1\n"
            "t1,13:14:00,13:14:00,e2,2\n",
        )
        archive.writestr("calendar_dates.txt", "service_id,date,exception_type\nspecial,20260516,1\n")


def write_nearby_downtown_gtfs(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "stops.txt",
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "1118,Heller Dr & McLaughlin Dr (UCSC - Kresge College),36.999287,-122.064552\n"
            "1615,Pacific & Center,36.965668,-122.025360\n"
            "front,Front & Laurel,36.969833,-122.023819\n",
        )
        archive.writestr("routes.txt", "route_id,route_short_name,route_long_name\n18,18,UCSC via Main Gate - Mission\n")
        archive.writestr("trips.txt", "route_id,service_id,trip_id,trip_headsign,direction_id\n18,weekday,t1,Downtown,0\n")
        archive.writestr(
            "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "t1,11:44:00,11:44:00,1118,1\n"
            "t1,12:07:00,12:07:00,front,2\n",
        )
        archive.writestr("calendar_dates.txt", "service_id,date,exception_type\nweekday,20260516,1\n")


def settings(tmp_path: Path) -> Settings:
    gtfs_path = tmp_path / "gtfs.zip"
    write_gtfs(gtfs_path)
    cfg = Settings(db_path=tmp_path / "slugops.db", transit_provider="gtfs", gtfs_zip_path=gtfs_path)
    init_db(cfg.db_path)
    return cfg


def test_gtfs_transit_trip_returns_route_candidates_for_location_names(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=settings(tmp_path),
    )

    assert result["source"] == "gtfs-static"
    assert result["search_mode"] == "depart_at"
    assert result["resolved_origin"]["stop_id"] == "cowell"
    assert result["resolved_destination"]["stop_id"] == "e2"
    assert result["options"][0] == {
        "route": "18",
        "route_id": "18",
        "route_name": "UCSC via Main Gate",
        "trip_id": "t1",
        "headsign": "Downtown",
        "boarding_stop": {"stop_id": "cowell", "name": "Cowell College Stop"},
        "alighting_stop": {"stop_id": "e2", "name": "Engineering 2 Stop"},
        "departure": "2026-05-16T13:05:00",
        "arrival": "2026-05-16T13:14:00",
        "ride_minutes": 9,
        "walking_buffer_minutes": 8,
        "confidence": "scheduled",
    }
    assert len(result["options"]) == 2
    assert "model should choose" in result["recommendation"]
    assert result["answer_constraints"]["realtime_available"] is False
    assert "Only state transit facts" in result["answer_constraints"]["grounding_rule"]


def test_gtfs_transit_trip_arrive_by_searches_backward(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Cowell",
        "Downtown",
        arrive_by="2026-05-16T14:00:00",
        settings=settings(tmp_path),
    )

    assert result["search_mode"] == "arrive_by"
    assert [option["trip_id"] for option in result["options"]] == ["t1"]
    assert result["options"][0]["arrival"] == "2026-05-16T13:35:00"


def test_gtfs_transit_trip_rejects_conflicting_time_modes(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Cowell",
        "Downtown",
        arrive_by="2026-05-16T14:00:00",
        depart_at="2026-05-16T13:00:00",
        settings=settings(tmp_path),
    )

    assert result["options"] == []
    assert result["error"] == "Use either arrive_by or depart_at, not both."
    assert result["recommendation"].startswith("Transit trip search was not run")


def test_gtfs_transit_trip_converts_aware_datetime_to_local_time(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-16T20:00:00Z",
        settings=settings(tmp_path),
    )

    assert result["search_time"] == "2026-05-16T13:00:00"
    assert result["options"][0]["trip_id"] == "t1"


def test_gtfs_transit_trip_handles_after_midnight_gtfs_service(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Downtown",
        "Cowell College",
        depart_at="2026-05-17T00:30:00",
        settings=settings(tmp_path),
    )

    assert result["service_dates"] == ["2026-05-16", "2026-05-17"]
    assert result["options"][0]["trip_id"] == "t3"
    assert result["options"][0]["departure"] == "2026-05-17T01:10:00"


def test_gtfs_next_buses_filters_stop_and_route(tmp_path: Path) -> None:
    provider = GTFSTransitProvider(settings(tmp_path))

    result = provider.get_next_buses("Cowell College", route="18", now="2026-05-16T13:00:00")

    assert result["source"] == "gtfs-static"
    assert result["resolved_stop"]["stop_id"] == "cowell"
    assert [bus["departure"] for bus in result["next_buses"]][:2] == [
        "2026-05-16T13:05:00",
        "2026-05-16T14:05:00",
    ]
    assert all(bus["route"] == "18" for bus in result["next_buses"])


def test_transit_tool_results_include_hard_answer_constraints(tmp_path: Path) -> None:
    next_buses = get_next_buses("Cowell College", route="18", settings=settings(tmp_path))
    trip = plan_bus_trip(
        "Mystery Dorm",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=settings(tmp_path),
    )

    assert next_buses["answer_constraints"]["time_claim_rule"] == "Use scheduled times only. Realtime is not available from this result."
    assert any("Do not infer service frequency" in rule for rule in next_buses["answer_constraints"]["do_not_claim"])
    assert any("Do not name or recommend any transit app" in rule for rule in next_buses["answer_constraints"]["do_not_claim"])
    assert "No scheduled route option was returned" in trip["answer_constraints"]["allowed_summary"]


def test_gtfs_realtime_adjusts_trip_options(tmp_path: Path, monkeypatch) -> None:
    def fake_fetch(self):
        return {
            ("t1", "cowell"): RealtimeStopUpdate(departure_delay_seconds=180),
            ("t1", "e2"): RealtimeStopUpdate(arrival_delay_seconds=300),
        }

    monkeypatch.setattr(_GTFSRealtimeOverlay, "_fetch_trip_updates", fake_fetch)
    cfg = settings(tmp_path)
    cfg = Settings(
        db_path=cfg.db_path,
        transit_provider="gtfs",
        gtfs_zip_path=cfg.gtfs_zip_path,
        gtfs_realtime_enabled=True,
    )

    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=cfg,
    )

    option = result["options"][0]
    assert result["realtime"]["status"] == "ok"
    assert result["answer_constraints"]["realtime_available"] is True
    assert result["answer_constraints"]["schedule_label"] == "realtime-adjusted only where confidence says realtime-adjusted"
    assert option["scheduled_departure"] == "2026-05-16T13:05:00"
    assert option["departure"] == "2026-05-16T13:08:00"
    assert option["arrival"] == "2026-05-16T13:19:00"
    assert option["confidence"] == "realtime-adjusted"


def test_gtfs_realtime_adjusts_next_buses(tmp_path: Path, monkeypatch) -> None:
    def fake_fetch(self):
        return {("t1", "cowell"): RealtimeStopUpdate(departure_delay_seconds=420)}

    monkeypatch.setattr(_GTFSRealtimeOverlay, "_fetch_trip_updates", fake_fetch)
    cfg = settings(tmp_path)
    cfg = Settings(
        db_path=cfg.db_path,
        transit_provider="gtfs",
        gtfs_zip_path=cfg.gtfs_zip_path,
        gtfs_realtime_enabled=True,
    )
    provider = GTFSTransitProvider(cfg)

    result = provider.get_next_buses("Cowell College", route="18", now="2026-05-16T13:00:00")

    bus = result["next_buses"][0]
    assert result["realtime"]["status"] == "ok"
    assert bus["scheduled_departure"] == "2026-05-16T13:05:00"
    assert bus["departure"] == "2026-05-16T13:12:00"
    assert bus["confidence"] == "realtime-adjusted"


def test_gtfs_realtime_failure_keeps_scheduled_times(tmp_path: Path, monkeypatch) -> None:
    def fake_fetch(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(_GTFSRealtimeOverlay, "_fetch_trip_updates", fake_fetch)
    cfg = settings(tmp_path)
    cfg = Settings(
        db_path=cfg.db_path,
        transit_provider="gtfs",
        gtfs_zip_path=cfg.gtfs_zip_path,
        gtfs_realtime_enabled=True,
    )

    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=cfg,
    )

    assert result["realtime"]["status"] == "unavailable"
    assert result["options"][0]["departure"] == "2026-05-16T13:05:00"
    assert result["options"][0]["confidence"] == "scheduled"


def test_gtfs_calendar_dates_only_feed_is_supported(tmp_path: Path) -> None:
    gtfs_path = tmp_path / "calendar-dates-only.zip"
    write_calendar_dates_only_gtfs(gtfs_path)
    cfg = Settings(db_path=tmp_path / "slugops.db", transit_provider="gtfs", gtfs_zip_path=gtfs_path)
    init_db(cfg.db_path)

    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=cfg,
    )

    assert result["options"][0]["trip_id"] == "t1"


def test_gtfs_trip_uses_nearby_destination_when_exact_stop_has_no_one_seat_trip(tmp_path: Path) -> None:
    gtfs_path = tmp_path / "nearby-downtown.zip"
    write_nearby_downtown_gtfs(gtfs_path)
    cfg = Settings(db_path=tmp_path / "slugops.db", transit_provider="gtfs", gtfs_zip_path=gtfs_path)
    init_db(cfg.db_path)

    result = plan_bus_trip(
        "Kresge",
        "Downtown Santa Cruz",
        depart_at="2026-05-16T11:30:00",
        settings=cfg,
    )

    assert result["resolved_origin"]["stop_id"] == "1118"
    assert result["resolved_destination"]["stop_id"] == "1615"
    assert result["alternate_destination"]["used_stop"]["stop_id"] == "front"
    assert result["options"][0]["alighting_stop"]["stop_id"] == "front"
    assert result["options"][0]["alternate_destination"]["distance_miles"] < 0.5


def test_gtfs_unresolved_location_returns_suggestions(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Mystery Dorm",
        "Engineering 2",
        depart_at="2026-05-16T13:00:00",
        settings=settings(tmp_path),
    )

    assert result["options"] == []
    assert result["unresolved"]["origin"] == "Mystery Dorm"
    assert result["unresolved"]["origin_suggestions"]
    assert result["recommendation"].startswith("Transit location could not be resolved")


def test_gtfs_calendar_exception_removes_service(tmp_path: Path) -> None:
    result = plan_bus_trip(
        "Cowell College",
        "Engineering 2",
        depart_at="2026-05-25T13:00:00",
        settings=settings(tmp_path),
    )

    assert result["options"] == []
    assert "No scheduled one-seat GTFS trips" in result["recommendation"]


def test_gtfs_refresh_downloads_feed_to_cache(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.zip"
    target = tmp_path / "cache" / "gtfs.zip"
    write_gtfs(source)
    cfg = Settings(db_path=tmp_path / "slugops.db", gtfs_url="https://example.test/gtfs.zip", gtfs_zip_path=target)
    init_db(cfg.db_path)
    calls = {}

    def fake_urlretrieve(url, filename):
        calls["url"] = url
        Path(filename).write_bytes(source.read_bytes())
        return filename, None

    monkeypatch.setattr("urllib.request.urlretrieve", fake_urlretrieve)

    result = refresh_transit_data(settings=cfg)

    assert calls["url"] == "https://example.test/gtfs.zip"
    assert target.exists()
    assert result["refreshed"] is True
    assert result["stops"] == 4


def test_gtfs_provider_reports_missing_cache(tmp_path: Path) -> None:
    cfg = Settings(db_path=tmp_path / "slugops.db", transit_provider="gtfs", gtfs_zip_path=tmp_path / "missing.zip")

    result = GTFSTransitProvider(cfg).get_next_buses("Cowell")

    assert result["source"] == "gtfs-unavailable"
    assert "Run transit-refresh" in result["recommendation"]
