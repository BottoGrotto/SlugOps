from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SurfSpot:
    name: str
    aliases: tuple[str, ...]
    latitude: float
    longitude: float


SURF_SPOTS: tuple[SurfSpot, ...] = (
    SurfSpot(
        name="Cowells / Main Beach",
        aliases=("cowells", "cowell", "main beach", "santa cruz main beach"),
        latitude=36.9607,
        longitude=-122.0250,
    ),
    SurfSpot(
        name="Steamer Lane",
        aliases=("steamer lane", "steamers", "the lane"),
        latitude=36.9517,
        longitude=-122.0263,
    ),
    SurfSpot(
        name="Pleasure Point",
        aliases=("pleasure point", "pleasure"),
        latitude=36.9560,
        longitude=-121.9708,
    ),
    SurfSpot(
        name="Natural Bridges",
        aliases=("natural bridges", "bridges"),
        latitude=36.9506,
        longitude=-122.0575,
    ),
)


def resolve_surf_spot(text: str | None) -> SurfSpot | None:
    if not text:
        return None
    lowered = text.lower()
    for spot in SURF_SPOTS:
        if spot.name.lower() in lowered or any(alias in lowered for alias in spot.aliases):
            return spot
    return None


def default_surf_spot() -> SurfSpot:
    return SURF_SPOTS[0]
