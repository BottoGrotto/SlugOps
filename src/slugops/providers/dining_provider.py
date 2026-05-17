from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from html import unescape
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

from slugops.config import Settings


NUTRITION_BASE_URL = "https://nutrition.sa.ucsc.edu/"
MAX_NUTRITION_LABELS_PER_REFRESH = 1000


DINING_HALL_KEY_GROUPS: tuple[dict[str, Any], ...] = (
    {
        "key": "cowell",
        "canonical_hall": "Cowell & Stevenson Dining Hall",
        "aliases": ("cs", "c/s", "cowell", "stevenson", "cowell/stevenson", "cowell & stevenson"),
    },
    {
        "key": "crown",
        "canonical_hall": "Crown & Merrill Dining Hall",
        "aliases": ("cm", "c/m", "crown", "merrill", "crown/merrill", "crown & merrill"),
    },
    {
        "key": "porter",
        "canonical_hall": "Porter & Kresge Dining Hall",
        "aliases": ("pk", "p/k", "porter", "kresge", "porter/kresge", "porter & kresge"),
    },
    {
        "key": "jrl",
        "canonical_hall": "John R. Lewis & College Nine Dining Hall",
        "aliases": (
            "jrl",
            "jrl9",
            "jrln",
            "jrl/c9",
            "jrl9 dining",
            "jrl dining",
            "c9",
            "college9",
            "college 9",
            "college nine",
            "john lewis",
            "john lewis dining hall",
            "john r lewis",
            "john r lewis dining hall",
            "john r. lewis",
            "john r. lewis dining hall",
            "john r lewis & college nine",
            "john r. lewis & college nine",
        ),
    },
    {
        "key": "rachel-carson",
        "canonical_hall": "Rachel Carson & Oakes Dining Hall",
        "aliases": ("rco", "rc/o", "rachel carson", "oakes", "rachel carson/oakes", "rachel carson & oakes"),
    },
    {
        "key": "banana-joes",
        "canonical_hall": "Banana Joe's",
        "aliases": ("bj", "bjs", "banana joes", "banana joe's"),
    },
    {
        "key": "oakes-cafe",
        "canonical_hall": "Oakes Cafe",
        "aliases": ("oc", "oakes cafe"),
    },
    {
        "key": "global-village",
        "canonical_hall": "Global Village Cafe",
        "aliases": ("gvc", "gv", "global village", "global village cafe"),
    },
    {
        "key": "owls-nest",
        "canonical_hall": "Owl's Nest Cafe",
        "aliases": ("on", "onc", "owl's nest", "owls nest"),
    },
    {
        "key": "ucen",
        "canonical_hall": "UCen Coffee Bar & Bistro",
        "aliases": ("ucen", "ucen coffee"),
    },
    {
        "key": "stevenson-coffee",
        "canonical_hall": "Stevenson Coffee House",
        "aliases": ("sch", "sc", "stevenson coffee"),
    },
    {
        "key": "perk",
        "canonical_hall": "Perk Coffee Bar",
        "aliases": ("perk",),
    },
    {
        "key": "porter-market",
        "canonical_hall": "Porter Market",
        "aliases": ("pm", "porter market"),
    },
    {
        "key": "merrill-market",
        "canonical_hall": "Merrill Market",
        "aliases": ("mm", "merrill market"),
    },
)

CANONICAL_HALLS = {
    alias: group["canonical_hall"]
    for group in DINING_HALL_KEY_GROUPS
    for alias in (group["key"], *group["aliases"])
}


MOCK_MENUS = {
    "Cowell & Stevenson Dining Hall": {
        "breakfast": ["scrambled eggs", "oatmeal", "fruit", "breakfast potatoes"],
        "lunch": ["grilled chicken bowl", "tofu rice bowl", "salad bar", "tomato soup"],
        "dinner": ["pasta marinara", "roasted vegetables", "turkey burger", "black beans"],
    },
    "Crown & Merrill Dining Hall": {
        "breakfast": ["bagels", "yogurt", "eggs", "hash browns"],
        "lunch": ["vegetarian burrito", "chicken tacos", "greens", "rice"],
        "dinner": ["stir fry vegetables", "teriyaki chicken", "rice", "miso soup"],
    },
    "Porter & Kresge Dining Hall": {
        "breakfast": ["waffles", "fruit", "eggs"],
        "lunch": ["veggie sandwich", "lentil soup", "pasta salad"],
        "dinner": ["pizza", "caesar salad", "roasted squash"],
    },
}


@dataclass(frozen=True)
class DiningLocation:
    name: str
    location_num: str | None
    source_url: str
    enabled: bool = True


class DiningScrapeError(RuntimeError):
    pass


def canonical_hall(hall: str | None) -> str | None:
    if hall is None:
        return None
    normalized = re.sub(r"\s+", " ", hall.strip().lower().replace("-", " "))
    normalized = normalized.replace(" and ", " & ")
    return CANONICAL_HALLS.get(normalized, hall)


def dining_hall_keys() -> list[dict[str, Any]]:
    return [
        {
            "key": group["key"],
            "canonical_hall": group["canonical_hall"],
            "accepted_values": sorted(set((group["key"], *group["aliases"]))),
        }
        for group in DINING_HALL_KEY_GROUPS
    ]


def parse_locations(html: str, base_url: str = NUTRITION_BASE_URL) -> list[DiningLocation]:
    soup = BeautifulSoup(html, "html.parser")
    locations: list[DiningLocation] = []
    for link in soup.select("#locationchoices a[href], a[href*='shortmenu.aspx']"):
        name = " ".join(link.get_text(" ", strip=True).split())
        href = link.get("href", "")
        if not name or "shortmenu.aspx" not in href:
            continue
        source_url = urljoin(base_url, href)
        if not _is_valid_foodpro_url(source_url, "shortmenu.aspx"):
            continue
        query = parse_qs(urlparse(source_url).query)
        locations.append(
            DiningLocation(
                name=unescape(name),
                location_num=(query.get("locationNum") or [None])[0],
                source_url=source_url,
            )
        )
    deduped: dict[str, DiningLocation] = {}
    for location in locations:
        deduped[location.name] = location
    return list(deduped.values())


def build_longmenu_url(location: DiningLocation, requested_date: str, meal_name: str | None = None) -> str:
    parsed_date = datetime.strptime(requested_date, "%Y-%m-%d")
    params = {
        "sName": "UC Santa Cruz Dining",
        "locationNum": location.location_num or "",
        "locationName": location.name,
        "naFlag": "1",
        "WeeksMenus": "UCSC - This Week's Menus",
        "dtdate": parsed_date.strftime("%m/%d/%Y"),
    }
    if meal_name:
        params["mealName"] = meal_name.title()
    query = "&".join(f"{key}={quote_plus(value)}" for key, value in params.items())
    return urljoin(NUTRITION_BASE_URL, f"longmenu.aspx?{query}")


def parse_menu_page(html: str, location: DiningLocation, requested_date: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(string=re.compile("Runtime Error", re.I)):
        raise DiningScrapeError(f"FoodPro returned a runtime error for {location.name}.")

    body = soup.body or soup
    menus_by_meal: dict[str, dict[str, Any]] = {}
    current_meal: str | None = None
    current_station: str | None = None

    for element in body.descendants:
        if not isinstance(element, Tag):
            continue
        text = _clean_text(element.get_text(" ", strip=True))
        if not text:
            continue
        meal = _meal_from_text(text)
        if meal:
            current_meal = meal
            current_station = None
            menus_by_meal.setdefault(
                current_meal,
                {
                    "hall": location.name,
                    "meal": current_meal,
                    "date": requested_date,
                    "source": "ucsc",
                    "source_url": location.source_url,
                    "summary": f"{location.name} {current_meal} menu from UCSC FoodPro.",
                    "items": [],
                },
            )
            continue
        station = _station_from_text(text) or _station_from_element(element)
        if station and current_meal:
            current_station = station
            continue
        if current_meal and _looks_like_item(element, text):
            item = _parse_item(element, text, current_station)
            if item and not _item_exists(menus_by_meal[current_meal]["items"], item["name"], item["station"]):
                menus_by_meal[current_meal]["items"].append(item)

    return [menu for menu in menus_by_meal.values() if menu["items"]]


def parse_label_page(html: str, source_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    if soup.find(string=re.compile("Runtime Error", re.I)):
        raise DiningScrapeError(f"FoodPro returned a runtime error for label {source_url}.")

    text = _clean_text(soup.get_text(" ", strip=True))
    return {
        "serving_size": _extract_serving_size(text),
        "calories": _extract_number(text, r"\bCalories\s+({number})\b", int),
        "protein_g": _extract_number(text, r"\bProtein\s+({number})\s*g\b", float),
        "carbs_g": _extract_number(text, r"\b(?:Tot\.\s*Carb\.|Total\s+Carbohydrate|Carbohydrate)\s+({number})\s*g\b", float),
        "fat_g": _extract_number(text, r"\bTotal\s+Fat\s+({number})\s*g\b", float),
        "fiber_g": _extract_number(text, r"\bDietary\s+Fiber\s+({number})\s*g\b", float),
        "sugars_g": _extract_number(text, r"\b(?:Total\s+Sugars|Sugars)\s+({number})\s*g\b", float),
        "sodium_mg": _extract_number(text, r"\bSodium\s+({number})\s*mg\b", float),
        "ingredients": _extract_label_value(soup, "labelingredientsvalue"),
        "allergens": _extract_allergens(soup),
        "source_url": source_url,
        "source": "ucsc_foodpro_label",
    }


def _clean_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", unescape(text.replace("\xa0", " "))).strip()
    cleaned = re.sub(r"\s+Image(?:\s+Image)*$", "", cleaned).strip()
    return cleaned


def _extract_serving_size(text: str) -> str | None:
    match = re.search(r"\bServing\s+Size\s+(.+?)(?=\s+Calories\b|\s+Amount/Serving\b|$)", text, re.I)
    return match.group(1).strip() if match else None


def _extract_number(text: str, pattern: str, caster):
    match = re.search(pattern.format(number=r"[0-9]+(?:\.[0-9]+)?"), text, re.I)
    if not match:
        return None
    value = float(match.group(1))
    return caster(value)


def _extract_label_value(soup: BeautifulSoup, class_name: str) -> str | None:
    value = soup.find(class_=class_name)
    if not value:
        return None
    text = _clean_text(value.get_text(" ", strip=True))
    return text or None


def _extract_allergens(soup: BeautifulSoup) -> list[str]:
    text = _extract_label_value(soup, "labelallergensvalue")
    if not text:
        return []
    return [item.strip() for item in re.split(r",|;", text) if item.strip()]


def _meal_from_text(text: str) -> str | None:
    match = re.match(r"^(Breakfast|Brunch|Lunch|Dinner|Late Night)\b", text, re.I)
    return match.group(1).lower() if match else None


def _station_from_text(text: str) -> str | None:
    match = re.match(r"^--\s*(.*?)\s*--$", text)
    return match.group(1).strip() if match else None


def _station_from_element(element: Tag) -> str | None:
    classes = element.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    if any("longmenucolmenucat" in class_name.lower() for class_name in classes):
        text = _clean_text(element.get_text(" ", strip=True)).strip(" -")
        return text or None
    return None


def _looks_like_item(element: Tag, text: str) -> bool:
    if len(text) < 2 or len(text) > 140:
        return False
    lowered = text.lower()
    blocked = (
        "nutrition calculator",
        "set filters",
        "choose another location",
        "find your favorites",
        "menus for ",
        "powered by",
        "nutrient composition",
        "copyright",
        "recipe description",
        "qty",
        "portion",
        "top of page",
    )
    if any(term in lowered for term in blocked):
        return False
    if _looks_like_portion_or_numeric_artifact(lowered):
        return False
    if _station_from_text(text) or _meal_from_text(text):
        return False
    item_elements = {"a", "td", "div", "span", "li", "tr"}
    if element.name in item_elements and (element.find(["a", "img"]) or element.name in {"td", "div", "span", "li"}):
        return True
    return False


def _looks_like_portion_or_numeric_artifact(text: str) -> bool:
    if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:ea|oz|ozl|slc|cup|tbsp|tsp|fl oz|g|ml|ptn|each)\b", text):
        return True
    if re.fullmatch(r"\d+\s+\d+/\d+\s*(?:oz|ea)\b", text):
        return True
    if re.fullmatch(r"(?:\d+(?:\.\d+)?|\d+/\d+)(?:\s+(?:\d+(?:\.\d+)?|\d+/\d+))*", text):
        return True
    if re.fullmatch(r"\d+/\d+\s+(?:pie|cake|pan|tray|loaf|slice|slc|each|ea|ptn|portion)\b", text):
        return True
    return False


def _parse_item(element: Tag, text: str, station: str | None) -> dict[str, Any] | None:
    nutrition_url = _extract_nutrition_url(element)
    name = _item_name(element, text)
    if not name:
        return None
    return {
        "name": name,
        "station": station,
        "dietary_tags": _dietary_tags(element),
        "nutrition_url": nutrition_url,
        "nutrition_ref": _nutrition_ref(nutrition_url) if nutrition_url else {},
        "nutrition": None,
    }


def _item_name(element: Tag, text: str) -> str:
    label_link = _nutrition_link(element)
    if label_link:
        link_text = _clean_text(label_link.get_text(" ", strip=True))
        if link_text:
            return re.sub(r"\s+Image(?:\s+Image)*", "", link_text).strip(" -")
    return re.sub(r"\s+Image(?:\s+Image)*", "", text).strip(" -")


def _extract_nutrition_url(element: Tag) -> str | None:
    link = _nutrition_link(element)
    if not link:
        return None
    return _nutrition_url_from_tag(link)


def _nutrition_link(element: Tag) -> Tag | None:
    if element.name == "a" and _nutrition_url_from_tag(element):
        return element
    for link in element.find_all("a"):
        if _nutrition_url_from_tag(link):
            return link
    return None


def _nutrition_url_from_tag(tag: Tag) -> str | None:
    for attr in ("href", "onclick", "data-href"):
        value = tag.get(attr)
        if value:
            nutrition_url = _nutrition_url_from_value(str(value))
            if nutrition_url:
                return nutrition_url
    return None


def _nutrition_url_from_value(value: str) -> str | None:
    cleaned = unescape(value).strip()
    candidates = [cleaned]
    candidates.extend(re.findall(r"(?:https?://nutrition\.sa\.ucsc\.edu/)?label\.aspx\?[^'\"\s)>]+", cleaned, re.I))
    for candidate in candidates:
        absolute_url = urljoin(NUTRITION_BASE_URL, candidate)
        if _is_valid_label_url(absolute_url):
            return absolute_url
    return None


def _is_valid_label_url(url: str) -> bool:
    return _is_valid_foodpro_url(url, "label.aspx")


def _is_valid_foodpro_url(url: str, path_suffix: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc.lower() == "nutrition.sa.ucsc.edu"
        and parsed.path.lower().endswith(f"/{path_suffix}")
    )


def _longmenu_urls(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    urls: list[str] = []
    for link in soup.find_all("a", href=True):
        absolute_url = urljoin(NUTRITION_BASE_URL, str(link.get("href")))
        if _is_valid_foodpro_url(absolute_url, "longmenu.aspx"):
            urls.append(absolute_url)
    return list(dict.fromkeys(urls))


def _nutrition_ref(url: str) -> dict[str, str]:
    query = parse_qs(urlparse(url).query)
    return {
        "rec_num_and_port": (query.get("RecNumAndPort") or query.get("recnumandport") or [None])[0],
        "dtdate": (query.get("dtdate") or [None])[0],
        "location_num": (query.get("locationNum") or query.get("locationnum") or [None])[0],
        "location_name": (query.get("locationName") or query.get("locationname") or [None])[0],
    }


def _dietary_tags(element: Tag) -> list[str]:
    tags: list[str] = []
    for tag in element.find_all(True):
        for value in _tag_metadata_values(tag):
            dietary_tag = _normalize_dietary_tag(value)
            if dietary_tag:
                tags.append(dietary_tag)
    return sorted(set(tags))


def _tag_metadata_values(tag: Tag) -> list[str]:
    values: list[str] = []
    for attr in ("alt", "title", "aria-label", "src", "class"):
        value = tag.get(attr)
        if not value:
            continue
        if isinstance(value, list):
            values.extend(str(item) for item in value)
        else:
            values.append(str(value))
    return values


def _normalize_dietary_tag(value: str) -> str | None:
    normalized = unquote(value).lower()
    normalized = re.sub(r"\.[a-z0-9]+(?:\?.*)?$", " ", normalized)
    normalized = re.sub(r"[/_:-]+", " ", normalized)
    normalized = re.sub(r"\b(?:image|icon|icons|images|legend|allergen|contains)\b", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return None

    tag_patterns = (
        ("gluten friendly", ("gluten friendly", "gluten free", "gluten")),
        ("contains tree nut", ("tree nut", "treenut")),
        ("contains peanut", ("peanut", "nut")),
        ("contains shellfish", ("shellfish",)),
        ("contains sesame", ("sesame",)),
        ("contains pork", ("pork",)),
        ("contains milk", ("milk", "dairy")),
        ("contains soy", ("soy",)),
        ("contains fish", ("fish",)),
        ("contains alcohol", ("alcohol",)),
        ("contains beef", ("beef",)),
        ("contains wheat", ("wheat",)),
        ("contains egg", ("egg",)),
        ("vegetarian", ("vegetarian", "veggie")),
        ("vegan", ("vegan",)),
        ("halal", ("halal",)),
    )
    for label, patterns in tag_patterns:
        if any(_has_tag_pattern(normalized, pattern) for pattern in patterns):
            return label
    return None


def _has_tag_pattern(value: str, pattern: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(pattern)}(?![a-z0-9])", value))


def _item_exists(items: list[dict[str, Any]], name: str, station: str | None) -> bool:
    return any(item["name"] == name and item.get("station") == station for item in items)


class DiningProvider:
    last_errors: list[str] = []

    def discover_locations(self) -> list[DiningLocation]:
        return []

    def fetch_menus(
        self,
        day: str,
        hall: str | None = None,
        meal: str | None = None,
        include_nutrition: bool = True,
    ) -> list[dict[str, Any]]:
        raise NotImplementedError


class MockDiningProvider(DiningProvider):
    def discover_locations(self) -> list[DiningLocation]:
        return [
            DiningLocation(name=hall, location_num=None, source_url=f"mock://{hall}")
            for hall in MOCK_MENUS
        ]

    def fetch_menus(
        self,
        day: str,
        hall: str | None = None,
        meal: str | None = None,
        include_nutrition: bool = True,
    ) -> list[dict[str, Any]]:
        menus: list[dict[str, Any]] = []
        selected_hall = canonical_hall(hall)
        selected_meal = meal.lower() if meal else None
        for hall_name, meals in MOCK_MENUS.items():
            if selected_hall and hall_name != selected_hall:
                continue
            for meal_name, items in meals.items():
                if selected_meal and meal_name != selected_meal:
                    continue
                menus.append(
                    {
                        "hall": hall_name,
                        "meal": meal_name,
                        "date": day,
                        "source": "mock",
                        "source_url": f"mock://{hall_name}",
                        "summary": f"{hall_name} {meal_name} has practical student-friendly options.",
                        "items": [
                            {
                                "name": item,
                                "station": "main",
                                "dietary_tags": ["vegetarian"] if "tofu" in item or "veggie" in item else [],
                                "nutrition_url": None,
                                "nutrition_ref": {},
                                "nutrition": {},
                            }
                            for item in items
                        ],
                    }
                )
        return menus


class UCSCDiningProvider(DiningProvider):
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or requests.Session()
        self.last_errors: list[str] = []
        self._locations: list[DiningLocation] | None = None
        self.session.headers.update(
            {
                "User-Agent": "SlugOps/0.1 (+local UCSC student dining cache)",
                "Accept": "text/html,application/xhtml+xml",
            }
        )

    def discover_locations(self) -> list[DiningLocation]:
        if self._locations is not None:
            return self._locations
        response = self.session.get(NUTRITION_BASE_URL, timeout=15)
        response.raise_for_status()
        locations = parse_locations(response.text, NUTRITION_BASE_URL)
        if not locations:
            raise DiningScrapeError("No UCSC dining locations found on nutrition page.")
        self._locations = locations
        return locations

    def fetch_menus(
        self,
        day: str,
        hall: str | None = None,
        meal: str | None = None,
        include_nutrition: bool = True,
    ) -> list[dict[str, Any]]:
        menus: list[dict[str, Any]] = []
        self.last_errors = []
        label_cache: dict[str, dict[str, Any]] = {}
        labels_remaining = MAX_NUTRITION_LABELS_PER_REFRESH
        selected_meal = meal.lower() if meal else None
        for location in self._selected_locations(hall):
            try:
                location_menus = self._fetch_location_menus(location, day, meal)
                if selected_meal:
                    location_menus = [menu for menu in location_menus if menu["meal"] == selected_meal]
                if include_nutrition:
                    labels_remaining = self._enrich_menus_with_labels(location_menus, label_cache, labels_remaining)
                menus.extend(location_menus)
            except Exception as exc:
                self.last_errors.append(f"{location.name}: {exc}")
        if not menus and self.last_errors:
            raise DiningScrapeError("; ".join(self.last_errors))
        return menus

    def _fetch_location_menus(self, location: DiningLocation, day: str, meal: str | None) -> list[dict[str, Any]]:
        if meal:
            response = self.session.get(build_longmenu_url(location, day, meal), timeout=15)
            response.raise_for_status()
            return parse_menu_page(response.text, location, day)

        short_response = self.session.get(location.source_url, timeout=15)
        short_response.raise_for_status()
        longmenu_urls = _longmenu_urls(short_response.text)
        if not longmenu_urls:
            return parse_menu_page(short_response.text, location, day)

        menus: list[dict[str, Any]] = []
        for longmenu_url in longmenu_urls:
            try:
                response = self.session.get(longmenu_url, timeout=15)
                response.raise_for_status()
                menus.extend(parse_menu_page(response.text, location, day))
            except Exception as exc:
                self.last_errors.append(f"{location.name} long menu: {exc}")
        return menus

    def _selected_locations(self, hall: str | None) -> list[DiningLocation]:
        locations = self.discover_locations()
        selected_hall = canonical_hall(hall)
        if selected_hall is None:
            return locations
        return [location for location in locations if location.name == selected_hall]

    def _enrich_menus_with_labels(
        self,
        menus: list[dict[str, Any]],
        label_cache: dict[str, dict[str, Any]],
        labels_remaining: int,
    ) -> int:
        for menu in menus:
            for item in menu.get("items", []):
                nutrition_url = item.get("nutrition_url")
                if not nutrition_url:
                    continue
                if not _is_valid_label_url(nutrition_url):
                    item["nutrition_url"] = None
                    item["nutrition_ref"] = {}
                    self.last_errors.append(f"{item.get('name', 'Unknown item')}: invalid FoodPro label URL skipped")
                    continue
                if nutrition_url in label_cache:
                    item["nutrition"] = label_cache[nutrition_url]
                    continue
                if labels_remaining <= 0:
                    continue
                labels_remaining -= 1
                try:
                    response = self.session.get(nutrition_url, timeout=15)
                    response.raise_for_status()
                    nutrition = parse_label_page(response.text, nutrition_url)
                    label_cache[nutrition_url] = nutrition
                    item["nutrition"] = nutrition
                except Exception as exc:
                    self.last_errors.append(f"{item.get('name', 'Unknown item')} label: {exc}")
        return labels_remaining


def get_dining_provider(settings: Settings) -> DiningProvider:
    if settings.dining_provider == "ucsc":
        return UCSCDiningProvider(settings)
    return MockDiningProvider()
