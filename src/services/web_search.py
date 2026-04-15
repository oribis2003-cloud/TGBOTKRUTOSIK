import html
import re
from urllib.parse import quote_plus, urlparse

import aiohttp


RESULT_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
SNIPPET_RE = re.compile(
    r'<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(?P<snippet_div>.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r"<[^>]+>")


async def search_public_web(query: str, limit: int = 5) -> list[dict]:
    query = query.strip()
    if not query:
        return []

    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    headers = {"User-Agent": "Mozilla/5.0 (Chronos Bot Read-Only Web Search)"}

    async with aiohttp.ClientSession(headers=headers) as session:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=25)) as resp:
            if resp.status == 200:
                body = await resp.text()
            else:
                return await _fallback_instant_answer(session, query, limit)

    title_matches = list(RESULT_RE.finditer(body))
    snippet_matches = list(SNIPPET_RE.finditer(body))
    results = []

    for index, match in enumerate(title_matches[:limit]):
        raw_title = TAG_RE.sub("", match.group("title"))
        raw_url = html.unescape(match.group("url"))
        snippet_match = snippet_matches[index] if index < len(snippet_matches) else None
        raw_snippet = ""
        if snippet_match:
            raw_snippet = snippet_match.group("snippet") or snippet_match.group("snippet_div") or ""
            raw_snippet = TAG_RE.sub("", raw_snippet)

        host = ""
        try:
            host = urlparse(raw_url).netloc
        except Exception:
            host = ""

        results.append({
            "title": html.unescape(raw_title).strip(),
            "url": raw_url.strip(),
            "host": host,
            "snippet": html.unescape(raw_snippet).strip(),
        })

    return results


async def _fallback_instant_answer(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    url = f"https://api.duckduckgo.com/?q={quote_plus(query)}&format=json&no_redirect=1&no_html=1&skip_disambig=1"
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            return await _fallback_wikipedia(session, query, limit)
        data = await resp.json()

    results = []
    abstract = (data.get("AbstractText") or "").strip()
    abstract_url = (data.get("AbstractURL") or "").strip()
    heading = (data.get("Heading") or query).strip()
    if abstract:
        results.append({
            "title": heading,
            "url": abstract_url,
            "host": urlparse(abstract_url).netloc if abstract_url else "",
            "snippet": abstract,
        })

    related = data.get("RelatedTopics") or []
    for item in related:
        if len(results) >= limit:
            break
        if isinstance(item, dict) and item.get("Text") and item.get("FirstURL"):
            first_url = item["FirstURL"]
            results.append({
                "title": item["Text"][:120],
                "url": first_url,
                "host": urlparse(first_url).netloc if first_url else "",
                "snippet": item["Text"],
            })

    if results:
        return results[:limit]
    return await _fallback_wikipedia(session, query, limit)


async def _fallback_wikipedia(session: aiohttp.ClientSession, query: str, limit: int) -> list[dict]:
    search_url = (
        "https://ru.wikipedia.org/w/api.php"
        f"?action=query&list=search&srsearch={quote_plus(query)}&utf8=1&format=json&srlimit={limit}"
    )
    async with session.get(search_url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
        if resp.status != 200:
            raise Exception(f"Web search error {resp.status}")
        data = await resp.json()

    items = data.get("query", {}).get("search", [])
    results = []
    for item in items[:limit]:
        title = item.get("title", "").strip()
        snippet = TAG_RE.sub("", item.get("snippet", "")).strip()
        url = f"https://ru.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
        results.append({
            "title": title,
            "url": url,
            "host": "ru.wikipedia.org",
            "snippet": html.unescape(snippet),
        })
    return results


def format_search_context(query: str, results: list[dict]) -> str:
    if not results:
        return f"По запросу '{query}' ничего не найдено."

    lines = [f"Результаты веб-поиска по запросу: {query}"]
    for idx, item in enumerate(results, start=1):
        lines.append(f"{idx}. {item['title']}")
        if item["host"]:
            lines.append(f"   Источник: {item['host']}")
        if item["snippet"]:
            lines.append(f"   Фрагмент: {item['snippet']}")
        lines.append(f"   URL: {item['url']}")
    return "\n".join(lines)
