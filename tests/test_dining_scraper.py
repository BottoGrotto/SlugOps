from __future__ import annotations

from pathlib import Path

import slugops.tools.dining as dining_tool
from slugops.config import Settings
from slugops.db import connect, init_db
from slugops.providers.dining_provider import (
    canonical_hall,
    dining_hall_keys,
    DiningLocation,
    UCSCDiningProvider,
    build_longmenu_url,
    parse_label_page,
    parse_locations,
    parse_menu_page,
)
from slugops.tools.dining import find_food_item, get_dininghall_menu, refresh_dining_menus


MAIN_PAGE_HTML = """
<div id='locationchoices'>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=40&locationName=John+R.+Lewis+%26+College+Nine+Dining+Hall&naFlag=1">John R. Lewis & College Nine Dining Hall</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=05&locationName=Cowell+%26+Stevenson+Dining+Hall&naFlag=1">Cowell & Stevenson Dining Hall</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=20&locationName=Crown+%26+Merrill+Dining+Hall&naFlag=1">Crown & Merrill Dining Hall</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=25&locationName=Porter+%26+Kresge+Dining+Hall&naFlag=1">Porter & Kresge Dining Hall</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=30&locationName=Rachel+Carson+%26+Oakes+Dining+Hall&naFlag=1">Rachel Carson & Oakes Dining Hall</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=21&locationName=Banana+Joe%27s&naFlag=1">Banana Joe's</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=23&locationName=Oakes+Cafe&naFlag=1">Oakes Cafe</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=46&locationName=Global+Village+Cafe&naFlag=1">Global Village Cafe</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=24&locationName=Owl%27s+Nest+Cafe&naFlag=1">Owl's Nest Cafe</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=45&locationName=UCen+Coffee+Bar+%26+Bistro&naFlag=1">UCen Coffee Bar & Bistro</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=26&locationName=Stevenson+Coffee+House&naFlag=1">Stevenson Coffee House</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=22&locationName=Perk+Coffee+Bar&naFlag=1">Perk Coffee Bar</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=50&locationName=Porter+Market&naFlag=1">Porter Market</a>
<a href="shortmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=47&locationName=Merrill+Market&naFlag=1">Merrill Market</a>
</div>
"""


MENU_HTML = """
<html><body>
<div>Menus for Monday, February 2, 2026</div>
<div>Breakfast &nbsp;&nbsp; Nutrition Calculator</div>
<div>-- Entrees --</div>
<div>Cage-Free Scrambled Eggs <img alt="Vegetarian"><img alt="Contains egg"></div>
<div>Chicken Apple Sausage <img alt="Contains pork"></div>
<div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
<div>-- Clean Plate --</div>
<div>Tofu with Kosher Salt <img alt="Vegan"><img alt="Contains soy"></div>
<div>Salad Bar</div>
<div>Dinner &nbsp;&nbsp; Nutrition Calculator</div>
<div>-- Grill and Soups --</div>
<div>Tomato Soup <img alt="Vegetarian"></div>
</body></html>
"""


LONGMENU_HTML = """
<html><body>
<div class="longmenugridheader">Lunch Menu for Saturday, May 16, 2026</div>
<table>
  <tr><td><div class='longmenucolmenucat'>-- Brunch --</div></td></tr>
  <tr>
    <td>
      <div class='longmenucoldispname'>
        <a href='label.aspx?locationNum=05&locationName=Cowell+%26+Stevenson+Dining+Hall&dtdate=05%2f16%2f2026&RecNumAndPort=217011*2'>Banana and Coconut Pancakes</a>
      </div>
    </td>
    <td><img src="LegendImages/veggie.gif" alt=""></td>
    <td><img src="LegendImages/soy.gif" alt=""></td>
  </tr>
</table>
</body></html>
"""


SHORTMENU_WITH_LONG_LINK_HTML = """
<html><body>
<a href="longmenu.aspx?sName=UC+Santa+Cruz+Dining&locationNum=05&locationName=Cowell+%26+Stevenson+Dining+Hall&naFlag=1&WeeksMenus=UCSC+-+This+Week%27s+Menus&dtdate=05%2f16%2f2026&mealName=Lunch">Lunch</a>
</body></html>
"""


LABEL_HTML = """
<html><body class="labelbody">
<div class="labelrecipe">Banana and Coconut Pancakes</div>
<table>
<tr><td><font>Serving Size&nbsp;</font><font>2 ea</font><br>
<font><b>Calories&nbsp;258</b></font></td></tr>
<tr><td><b>Total Fat&nbsp;</b>5.5g</td><td><b>Tot. Carb.&nbsp;</b>48.8g</td></tr>
<tr><td>Dietary Fiber&nbsp;2g</td><td>Sugars&nbsp;15.2g</td></tr>
<tr><td><b>Protein&nbsp;</b>4.4g</td><td><b>Sodium&nbsp;</b>502.3mg</td></tr>
</table>
<div class="labelingredientsvalue">Flour, banana, coconut.</div>
<div class="labelallergensvalue">Contains wheat, soy</div>
</body></html>
"""


class FakeDiningProvider:
    def __init__(self, menus, locations=None, error: Exception | None = None, last_errors=None):
        self.menus = menus
        self.locations = locations or [
            DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://nutrition.sa.ucsc.edu/cowell")
        ]
        self.error = error
        self.last_errors = last_errors or []
        self.fetch_calls = 0

    def discover_locations(self):
        return self.locations

    def fetch_menus(self, day: str, hall=None, meal=None, include_nutrition=True):
        self.fetch_calls += 1
        if self.error:
            raise self.error
        return [
            {
                **menu,
                "date": day,
            }
            for menu in self.menus
        ]


class FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        return None


class FakeSession:
    def __init__(self) -> None:
        self.headers = {}
        self.urls: list[str] = []

    def get(self, url: str, timeout: int):
        self.urls.append(url)
        if url == "https://nutrition.sa.ucsc.edu/":
            return FakeResponse(MAIN_PAGE_HTML)
        if "longmenu.aspx" in url:
            return FakeResponse(LONGMENU_HTML)
        if "label.aspx" in url:
            return FakeResponse(LABEL_HTML)
        if "shortmenu.aspx" in url:
            return FakeResponse(SHORTMENU_WITH_LONG_LINK_HTML)
        return FakeResponse(MENU_HTML)


def cfg(tmp_path: Path) -> Settings:
    settings = Settings(db_path=tmp_path / "slugops.db", dining_provider="ucsc")
    init_db(settings.db_path)
    return settings


def test_parse_locations_discovers_all_ucsc_links() -> None:
    locations = parse_locations(MAIN_PAGE_HTML)

    assert len(locations) == 14
    assert locations[0].name == "John R. Lewis & College Nine Dining Hall"
    assert locations[0].location_num == "40"
    assert locations[-1].name == "Merrill Market"


def test_john_r_lewis_aliases_match_foodpro_hall() -> None:
    assert canonical_hall("John R Lewis dining hall") == "John R. Lewis & College Nine Dining Hall"
    assert canonical_hall("John R. Lewis Dining Hall") == "John R. Lewis & College Nine Dining Hall"
    assert canonical_hall("John Lewis") == "John R. Lewis & College Nine Dining Hall"
    assert canonical_hall("JRL") == "John R. Lewis & College Nine Dining Hall"
    assert canonical_hall("c9") == "John R. Lewis & College Nine Dining Hall"


def test_dining_hall_keys_include_common_shorthands() -> None:
    keys = {hall["key"]: hall for hall in dining_hall_keys()}

    assert keys["cowell"]["canonical_hall"] == "Cowell & Stevenson Dining Hall"
    assert "cs" in keys["cowell"]["accepted_values"]
    assert "cm" in keys["crown"]["accepted_values"]
    assert "pk" in keys["porter"]["accepted_values"]
    assert "jrl" in keys["jrl"]["accepted_values"]
    assert "rco" in keys["rachel-carson"]["accepted_values"]


def test_parse_locations_ignores_off_origin_shortmenu_links() -> None:
    html = """
    <div id='locationchoices'>
      <a href="https://evil.example/shortmenu.aspx?locationNum=05">Bad Link</a>
      <a href="shortmenu.aspx?locationNum=05">Good Link</a>
    </div>
    """

    locations = parse_locations(html)

    assert [location.name for location in locations] == ["Good Link"]


def test_parse_menu_page_extracts_meals_stations_items_and_tags() -> None:
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(MENU_HTML, location, "2026-02-02")

    assert [menu["meal"] for menu in menus] == ["breakfast", "lunch", "dinner"]
    assert menus[0]["items"][0]["name"] == "Cage-Free Scrambled Eggs"
    assert menus[0]["items"][0]["station"] == "Entrees"
    assert menus[0]["items"][0]["dietary_tags"] == ["contains egg", "vegetarian"]
    assert menus[1]["items"][0]["dietary_tags"] == ["contains soy", "vegan"]


def test_parse_menu_page_extracts_tags_from_icon_metadata() -> None:
    html = """
    <html><body>
    <div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
    <div>-- Clean Plate --</div>
    <div>Vegan Chili
      <img src="/images/vegan.png">
      <img src="/images/gluten-friendly.png">
      <span class="allergen-soy icon"></span>
      <img aria-label="Halal icon">
    </div>
    </body></html>
    """
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(html, location, "2026-02-02")

    assert menus[0]["items"][0]["dietary_tags"] == ["contains soy", "gluten friendly", "halal", "vegan"]


def test_parse_menu_page_does_not_treat_nutrition_metadata_as_peanut() -> None:
    html = """
    <html><body>
    <div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
    <div>-- Entrees --</div>
    <div>Rice Bowl <span class="nutrition-calculator"></span></div>
    </body></html>
    """
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(html, location, "2026-02-02")

    assert menus[0]["items"][0]["dietary_tags"] == []


def test_parse_longmenu_item_extracts_label_metadata() -> None:
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(LONGMENU_HTML, location, "2026-05-16")

    item = menus[0]["items"][0]
    assert menus[0]["meal"] == "lunch"
    assert item["name"] == "Banana and Coconut Pancakes"
    assert item["station"] == "Brunch"
    assert item["dietary_tags"] == ["contains soy", "vegetarian"]
    assert item["nutrition_url"].startswith("https://nutrition.sa.ucsc.edu/label.aspx?")
    assert item["nutrition_ref"]["rec_num_and_port"] == "217011*2"


def test_parse_menu_page_skips_foodpro_headers_portions_and_navigation_rows() -> None:
    html = """
    <html><body>
    <div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
    <div>-- Entrees --</div>
    <div>Recipe Description</div>
    <div>Qty</div>
    <div>Portion</div>
    <div>2 ea</div>
    <div>4 oz</div>
    <div>Tofu Bowl</div>
    <div>Top of Page</div>
    </body></html>
    """
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(html, location, "2026-02-02")

    assert [item["name"] for item in menus[0]["items"]] == ["Tofu Bowl"]


def test_parse_menu_page_skips_portion_only_numeric_artifacts() -> None:
    html = """
    <html><body>
    <div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
    <div>-- Desserts --</div>
    <div>1/12 pie</div>
    <div>1 1</div>
    <div>Apple Pie</div>
    </body></html>
    """
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(html, location, "2026-02-02")

    assert [item["name"] for item in menus[0]["items"]] == ["Apple Pie"]


def test_parse_menu_page_keeps_legitimate_names_with_numbers() -> None:
    html = """
    <html><body>
    <div>Lunch &nbsp;&nbsp; Nutrition Calculator</div>
    <div>-- Drinks --</div>
    <div>100% Juice</div>
    </body></html>
    """
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    menus = parse_menu_page(html, location, "2026-02-02")

    assert [item["name"] for item in menus[0]["items"]] == ["100% Juice"]


def test_parse_label_page_extracts_core_nutrition() -> None:
    nutrition = parse_label_page(LABEL_HTML, "https://nutrition.sa.ucsc.edu/label.aspx?RecNumAndPort=217011*2")

    assert nutrition["serving_size"] == "2 ea"
    assert nutrition["calories"] == 258
    assert nutrition["fat_g"] == 5.5
    assert nutrition["carbs_g"] == 48.8
    assert nutrition["fiber_g"] == 2.0
    assert nutrition["sugars_g"] == 15.2
    assert nutrition["protein_g"] == 4.4
    assert nutrition["sodium_mg"] == 502.3
    assert nutrition["ingredients"] == "Flour, banana, coconut."
    assert nutrition["allergens"] == ["Contains wheat", "soy"]


def test_build_longmenu_url_uses_foodpro_date_and_meal() -> None:
    location = DiningLocation("Cowell & Stevenson Dining Hall", "05", "https://example.test/cowell")

    url = build_longmenu_url(location, "2026-05-16", "lunch")

    assert url.startswith("https://nutrition.sa.ucsc.edu/longmenu.aspx?")
    assert "locationNum=05" in url
    assert "dtdate=05%2F16%2F2026" in url
    assert "mealName=Lunch" in url


def test_ucsc_provider_fetches_nutrition_for_selected_menu(tmp_path: Path) -> None:
    session = FakeSession()
    provider = UCSCDiningProvider(cfg(tmp_path), session=session)

    menus = provider.fetch_menus("2026-05-16", hall="cowell", meal="lunch")

    item = menus[0]["items"][0]
    assert any("longmenu.aspx" in url for url in session.urls)
    assert any("label.aspx" in url for url in session.urls)
    assert item["nutrition"]["calories"] == 258


def test_ucsc_provider_can_skip_nutrition_labels_for_fast_menu_fetch(tmp_path: Path) -> None:
    session = FakeSession()
    provider = UCSCDiningProvider(cfg(tmp_path), session=session)

    menus = provider.fetch_menus("2026-05-16", hall="cowell", meal="lunch", include_nutrition=False)

    item = menus[0]["items"][0]
    assert any("longmenu.aspx" in url for url in session.urls)
    assert not any("label.aspx" in url for url in session.urls)
    assert item["nutrition"] is None


def test_ucsc_provider_full_refresh_follows_longmenu_links_for_nutrition(tmp_path: Path) -> None:
    session = FakeSession()
    provider = UCSCDiningProvider(cfg(tmp_path), session=session)

    menus = provider.fetch_menus("2026-05-16")

    assert any("shortmenu.aspx" in url for url in session.urls)
    assert any("longmenu.aspx" in url for url in session.urls)
    assert any("label.aspx" in url for url in session.urls)
    assert menus[0]["items"][0]["nutrition"]["calories"] == 258


def test_dining_lookup_reads_cache_without_refresh(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Tofu Bowl", "station": "Entrees", "dietary_tags": ["vegan"]}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)

    first = get_dininghall_menu(hall="cowell", meal="lunch", date_text="2026-02-02", settings=settings)
    second = get_dininghall_menu(hall="cowell", meal="lunch", date_text="2026-02-02", settings=settings)

    assert first["items"][0]["name"] == "Tofu Bowl"
    assert second["items"][0]["name"] == "Tofu Bowl"
    assert provider.fetch_calls == 1


def test_dining_lookup_returns_persisted_nutrition(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [
                    {
                        "name": "Tofu Bowl",
                        "station": "Entrees",
                        "dietary_tags": ["vegan"],
                        "nutrition_url": "https://nutrition.sa.ucsc.edu/label.aspx?RecNumAndPort=123*1",
                        "nutrition_ref": {"rec_num_and_port": "123*1"},
                        "nutrition": {
                            "serving_size": "1 bowl",
                            "calories": 420,
                            "protein_g": 24.5,
                            "carbs_g": 52.0,
                            "fat_g": 12.0,
                            "fiber_g": 8.0,
                            "sugars_g": 6.0,
                            "sodium_mg": 640.0,
                            "source": "ucsc_foodpro_label",
                        },
                    }
                ],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)

    menu = get_dininghall_menu(hall="cowell", meal="lunch", date_text="2026-02-02", settings=settings)

    item = menu["items"][0]
    assert item["nutrition_url"].endswith("RecNumAndPort=123*1")
    assert item["nutrition_ref"] == {"rec_num_and_port": "123*1"}
    assert item["nutrition"]["calories"] == 420
    assert item["nutrition"]["protein_g"] == 24.5


def test_find_food_item_returns_persisted_nutrition(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [
                    {
                        "name": "Protein Bowl",
                        "station": "Entrees",
                        "dietary_tags": [],
                        "nutrition": {"calories": 510, "protein_g": 35.0},
                    }
                ],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)
    refresh_dining_menus("2026-02-02", settings)

    matches = find_food_item("protein", date_text="2026-02-02", settings=settings)

    assert matches[0]["nutrition"] == {"calories": 510, "protein_g": 35.0}


def test_dining_item_nutrition_columns_are_added_to_existing_db(tmp_path: Path) -> None:
    db_path = tmp_path / "slugops.db"
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE dining_items (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              menu_id INTEGER NOT NULL,
              name TEXT NOT NULL,
              station TEXT,
              dietary_tags_json TEXT NOT NULL DEFAULT '[]'
            );
            """
        )

    init_db(db_path)

    with connect(db_path) as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(dining_items)").fetchall()}
    assert {"nutrition_url", "nutrition_ref_json", "nutrition_json"}.issubset(columns)


def test_failed_scrape_returns_latest_cached_menu_as_stale(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    good_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: good_provider)
    refresh_dining_menus("2026-02-02", settings)

    failing_provider = FakeDiningProvider([], error=RuntimeError("FoodPro 500"))
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: failing_provider)

    menu = get_dininghall_menu(hall="cowell", meal="lunch", date_text="2026-02-03", settings=settings)

    assert menu["items"][0]["name"] == "Rice Bowl"
    assert menu["is_stale"] is True
    assert menu["requested_date"] == "2026-02-03"


def test_partial_refresh_marks_omitted_current_rows_stale(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    full_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            },
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "dinner",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Dinner",
                "items": [{"name": "Pasta", "station": "Entrees", "dietary_tags": []}],
            },
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: full_provider)
    refresh_dining_menus("2026-02-02", settings)

    partial_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "New Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ],
        last_errors=["Cowell dinner failed"],
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: partial_provider)
    refresh_dining_menus("2026-02-02", settings)

    with connect(settings.db_path) as conn:
        dinner = conn.execute(
            "SELECT is_stale, unavailable_reason FROM dining_menus WHERE meal = 'dinner'"
        ).fetchone()

    assert dinner["is_stale"] == 1
    assert "Cowell dinner failed" in dinner["unavailable_reason"]


def test_scoped_refresh_does_not_mark_other_halls_stale(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    initial_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            },
            {
                "hall": "Crown & Merrill Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/crown",
                "summary": "Lunch",
                "items": [{"name": "Tacos", "station": "Entrees", "dietary_tags": []}],
            },
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: initial_provider)
    refresh_dining_menus("2026-02-02", settings)

    scoped_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "New Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: scoped_provider)
    refresh_dining_menus("2026-02-02", settings, hall="cowell", meal="lunch")

    with connect(settings.db_path) as conn:
        crown = conn.execute(
            "SELECT is_stale FROM dining_menus WHERE hall = ? AND meal = ?",
            ("Crown & Merrill Dining Hall", "lunch"),
        ).fetchone()
    assert crown["is_stale"] == 0


def test_latest_cached_fallback_is_scoped_to_requested_hall(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    cowell_provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: cowell_provider)
    refresh_dining_menus("2026-02-02", settings)

    crown_provider = FakeDiningProvider(
        [
            {
                "hall": "Crown & Merrill Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/crown",
                "summary": "Lunch",
                "items": [{"name": "Tacos", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: crown_provider)
    refresh_dining_menus("2026-02-03", settings)

    failing_provider = FakeDiningProvider([], error=RuntimeError("FoodPro 500"))
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: failing_provider)

    menu = get_dininghall_menu(hall="cowell", meal="lunch", date_text="2026-02-04", settings=settings)

    assert menu["items"][0]["name"] == "Rice Bowl"
    assert menu["is_stale"] is True
    assert menu["date"] == "2026-02-02"


def test_find_food_item_escapes_like_wildcards(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [
                    {"name": "100% Juice", "station": "Drinks", "dietary_tags": []},
                    {"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []},
                ],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)
    refresh_dining_menus("2026-02-02", settings)

    matches = find_food_item("100%", date_text="2026-02-02", settings=settings)

    assert [match["name"] for match in matches] == ["100% Juice"]


def test_find_food_item_warm_cache_miss_does_not_refresh(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Rice Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)
    refresh_dining_menus("2026-02-02", settings)

    matches = find_food_item("does not exist", date_text="2026-02-02", settings=settings)

    assert matches == []
    assert provider.fetch_calls == 1


def test_find_food_item_cold_cache_does_not_full_refresh_without_scope(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Protein Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)

    matches = find_food_item("protein", date_text="2026-02-02", settings=settings)

    assert matches == []
    assert provider.fetch_calls == 0


def test_find_food_item_cold_cache_refreshes_only_requested_scope(monkeypatch, tmp_path: Path) -> None:
    settings = cfg(tmp_path)
    calls = {}
    provider = FakeDiningProvider(
        [
            {
                "hall": "Cowell & Stevenson Dining Hall",
                "meal": "lunch",
                "source": "ucsc",
                "source_url": "https://nutrition.sa.ucsc.edu/cowell",
                "summary": "Lunch",
                "items": [{"name": "Protein Bowl", "station": "Entrees", "dietary_tags": []}],
            }
        ]
    )
    original_fetch = provider.fetch_menus

    def fake_fetch(day, hall=None, meal=None, include_nutrition=True):
        calls["hall"] = hall
        calls["meal"] = meal
        calls["include_nutrition"] = include_nutrition
        return original_fetch(day, hall=hall, meal=meal, include_nutrition=include_nutrition)

    provider.fetch_menus = fake_fetch
    monkeypatch.setattr(dining_tool, "get_dining_provider", lambda _settings: provider)

    matches = find_food_item("protein", date_text="2026-02-02", hall="cowell", meal="lunch", settings=settings)

    assert matches[0]["name"] == "Protein Bowl"
    assert calls == {
        "hall": "Cowell & Stevenson Dining Hall",
        "meal": "lunch",
        "include_nutrition": False,
    }
