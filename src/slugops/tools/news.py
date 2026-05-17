from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any

from slugops.config import Settings, get_settings
from slugops.db import log_tool
from slugops.tools.grounding import normalize_tool_status, utc_timestamp, with_grounding


GOOGLE_NEWS_RSS_URL = "https://news.google.com/rss/search"
DEFAULT_NEWS_LIMIT = 5
MAX_NEWS_LIMIT = 10


def search_news(
    query: str,
    settings: Settings | None = None,
    limit: int = DEFAULT_NEWS_LIMIT,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    clean_query = " ".join(query.strip().split())
    if not clean_query:
        raise ValueError("search_news requires a non-empty query.")
    capped_limit = max(1, min(limit, MAX_NEWS_LIMIT))
    try:
        if cfg.news_provider == "mock":
            result = _mock_news(clean_query, capped_limit)
        elif cfg.news_provider == "google-news-rss":
            result = _google_news_rss(clean_query, capped_limit)
        else:
            raise ValueError(f"Unsupported news provider: {cfg.news_provider}")
        with_grounding(result)
        log_tool(
            "news.search_news",
            {"query": clean_query, "limit": capped_limit},
            f"Returned {len(result.get('articles', []))} news articles",
            bool(result.get("articles")),
            db_path=cfg.db_path,
        )
        return result
    except Exception as exc:
        result = {
            "query": clean_query,
            "articles": [],
            "source": "unavailable",
            "error": str(exc),
            "fetched_at": utc_timestamp(),
            "summary": "News search is unavailable.",
        }
        with_grounding(result)
        log_tool("news.search_news", {"query": clean_query, "limit": capped_limit}, "news search failed", False, str(exc), cfg.db_path)
        return result


def get_news_for_topics(
    topics: list[str],
    settings: Settings | None = None,
    limit_per_topic: int = 3,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    clean_topics = [_clean_topic(topic) for topic in topics]
    clean_topics = [topic for topic in dict.fromkeys(clean_topics) if topic]
    if not clean_topics:
        result = {
            "enabled": True,
            "topics": [],
            "articles": [],
            "summary": "No preferred news topics are saved.",
            "source": "preferences",
            "fetched_at": utc_timestamp(),
        }
        return with_grounding(result)
    sections = [search_news(topic, settings=cfg, limit=limit_per_topic) for topic in clean_topics[:5]]
    articles = []
    for section in sections:
        topic = section.get("query")
        for article in section.get("articles", []):
            articles.append({"topic": topic, **article})
    sources = sorted({str(section.get("source")) for section in sections if section.get("source")})
    result = {
        "enabled": True,
        "topics": clean_topics[:5],
        "articles": articles,
        "sections": sections,
        "summary": _topics_summary(clean_topics, articles, sections),
        "source": ",".join(sources) if sources else "unavailable",
        "fetched_at": utc_timestamp(),
        "answer_constraints": [
            "Use only returned article titles, snippets, sources, publish times, and links for news claims.",
            "Do not claim an article was read in full; summaries are based on RSS title/snippet metadata.",
            "Include links when mentioning articles.",
        ],
    }
    result["grounding"] = normalize_tool_status(sections, source=result["source"], fetched_at=result["fetched_at"])
    result["ok"] = result["grounding"]["ok"]
    result["unavailable"] = result["grounding"]["unavailable"]
    return result


def _google_news_rss(query: str, limit: int) -> dict[str, Any]:
    params = {
        "q": query,
        "hl": "en-US",
        "gl": "US",
        "ceid": "US:en",
    }
    url = f"{GOOGLE_NEWS_RSS_URL}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "SlugOps/0.1"})
    with urllib.request.urlopen(request, timeout=10) as response:
        payload = response.read()
    root = ET.fromstring(payload)
    articles = []
    for item in root.findall("./channel/item")[:limit]:
        article = _article_from_item(item)
        if article:
            articles.append(article)
    return {
        "query": query,
        "articles": articles,
        "source": "google-news-rss",
        "fetched_at": utc_timestamp(),
        "summary": f"Found {len(articles)} article(s) for {query}.",
    }


def _article_from_item(item: ET.Element) -> dict[str, Any] | None:
    title = _text(item, "title")
    link = _text(item, "link")
    if not title or not link:
        return None
    source_element = item.find("source")
    published = _published_iso(_text(item, "pubDate"))
    snippet = _clean_snippet(_text(item, "description"))
    return {
        "title": title,
        "link": link,
        "source_name": source_element.text.strip() if source_element is not None and source_element.text else None,
        "published_at": published,
        "snippet": snippet,
    }


def _mock_news(query: str, limit: int) -> dict[str, Any]:
    articles = [
        {
            "title": f"Mock news update for {query}",
            "link": "https://example.com/mock-news",
            "source_name": "Mock News",
            "published_at": utc_timestamp(),
            "snippet": "Mock news provider result for offline tests.",
        }
    ][:limit]
    return {
        "query": query,
        "articles": articles,
        "source": "mock",
        "fetched_at": utc_timestamp(),
        "summary": f"Found {len(articles)} mock article(s) for {query}.",
    }


def _topics_summary(topics: list[str], articles: list[dict[str, Any]], sections: list[dict[str, Any]]) -> str:
    if articles:
        return f"Found {len(articles)} article(s) across {len(topics[:5])} preferred news topic(s)."
    unavailable = [section for section in sections if section.get("unavailable")]
    if unavailable:
        return "News search was unavailable for the preferred topics."
    return "No articles were returned for the preferred topics."


def _clean_topic(topic: Any) -> str:
    if not isinstance(topic, str):
        return ""
    return " ".join(topic.strip().split())[:120]


def _text(item: ET.Element, tag: str) -> str:
    child = item.find(tag)
    return child.text.strip() if child is not None and child.text else ""


def _published_iso(value: str) -> str | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError):
        return value


def _clean_snippet(value: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", value or ""))
    text = " ".join(text.split())
    return text[:500]
