"""Web access for the Researcher: search, news, Wikipedia and safe page reading.

Everything here is READ-ONLY and treats the web as untrusted:
- only http(s) URLs to public internet addresses are fetched (no localhost,
  no private network: a page can never make Vision call Ollama or the dashboard),
- redirects are followed manually so every hop is checked,
- downloads are capped in size and time.

Network calls are blocking; callers run them with asyncio.to_thread.
"""

from __future__ import annotations

import io
import ipaddress
import socket
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import httpx

from .config import load_config
from .logger import log_event

MAX_REDIRECTS = 5
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class BlockedURL(Exception):
    pass


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str = ""
    source: str = "web"  # web | news | wikipedia
    date: str = ""


@dataclass
class Page:
    url: str
    title: str
    text: str
    meta: dict = field(default_factory=dict)


# ---------- safety ----------


def check_url(url: str) -> None:
    """Raise BlockedURL unless the URL is http(s) to a public internet address."""
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BlockedURL(f"only http(s) URLs are allowed: {url}")
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise BlockedURL(f"cannot resolve {parts.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise BlockedURL(f"{parts.hostname} points to a non-public address ({ip})")


# ---------- client ----------


class WebClient:
    def __init__(self):
        cfg = load_config()["research"]
        self.timeout = cfg["fetch_timeout_seconds"]
        self.max_bytes = cfg["max_page_bytes"]
        self.headers = {"User-Agent": cfg["user_agent"], "Accept-Language": "en,fr;q=0.8"}
        self.backends = cfg.get("search_backends") or ["auto"]

    # --- search ---
    def search(self, query: str, n: int = 5) -> list[SearchHit]:
        """Web search, trying each configured backend until one returns results."""
        from ddgs import DDGS

        rows = []
        for backend in self.backends:
            try:
                rows = DDGS().text(query, max_results=n, backend=backend) or []
            except Exception as e:  # "no results" and rate limits are exceptions in ddgs
                log_event("search_backend_miss", backend=backend, query=query, error=str(e)[:120])
            if rows:
                break
        return [SearchHit(r.get("title", ""), r["href"], r.get("body", ""), "web") for r in rows]

    def news(self, query: str, n: int = 8, timelimit: str = "w") -> list[SearchHit]:
        """timelimit: d (day), w (week), m (month)."""
        from ddgs import DDGS

        rows = DDGS().news(query, max_results=n, timelimit=timelimit) or []
        return [
            SearchHit(
                r.get("title", ""),
                r["url"],
                r.get("body", ""),
                f"news · {r.get('source', '')}".strip(" ·"),
                (r.get("date") or "")[:10],
            )
            for r in rows
        ]

    def wikipedia(self, query: str, lang: str = "en", n: int = 2) -> list[Page]:
        """Search Wikipedia and return the plain-text articles directly (no HTML parsing)."""
        api = f"https://{lang}.wikipedia.org/w/api.php"
        with httpx.Client(headers=self.headers, timeout=self.timeout) as c:
            found = c.get(
                api,
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": n,
                    "format": "json",
                },
            ).json()
            titles = [r["title"] for r in found.get("query", {}).get("search", [])]
            if not titles:
                return []
            data = c.get(
                api,
                params={
                    "action": "query",
                    "prop": "extracts",
                    "explaintext": 1,
                    "titles": "|".join(titles),
                    "format": "json",
                    "redirects": 1,
                },
            ).json()
        pages = []
        for p in data.get("query", {}).get("pages", {}).values():
            text = (p.get("extract") or "").strip()
            if text:
                title = p["title"]
                url = f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}"
                pages.append(Page(url, f"{title} — Wikipedia", text, {"source": "wikipedia"}))
        return pages

    # --- reading ---
    def fetch(self, url: str) -> Page:
        """Download a page safely and return its main text."""
        with httpx.Client(headers=self.headers, timeout=self.timeout) as c:
            for _ in range(MAX_REDIRECTS + 1):
                check_url(url)
                with c.stream("GET", url, follow_redirects=False) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers.get("location", ""))
                        continue
                    r.raise_for_status()
                    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                    body = self._read_capped(r)
                    break
            else:
                raise BlockedURL("too many redirects")
        if ctype == "application/pdf" or url.lower().endswith(".pdf"):
            return self._pdf(url, body)
        if ctype and not ctype.startswith(TEXT_TYPES):
            raise ValueError(f"unsupported content type {ctype}")
        return self._html(url, body.decode(r.encoding or "utf-8", errors="replace"))

    def _read_capped(self, response: httpx.Response) -> bytes:
        buf = bytearray()
        for chunk in response.iter_bytes():
            buf.extend(chunk)
            if len(buf) >= self.max_bytes:
                log_event("fetch_truncated", url=str(response.url))
                break
        return bytes(buf)

    @staticmethod
    def _html(url: str, html: str) -> Page:
        import trafilatura

        text = trafilatura.extract(html, url=url, include_comments=False, include_tables=True)
        meta = trafilatura.extract_metadata(html, default_url=url)
        title = (meta.title if meta and meta.title else "") or urlparse(url).hostname or url
        info = {"date": meta.date if meta and meta.date else "", "source": "web"}
        return Page(url, title, (text or "").strip(), info)

    @staticmethod
    def _pdf(url: str, data: bytes) -> Page:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:40])
        title = (reader.metadata.title if reader.metadata else None) or url.rsplit("/", 1)[-1]
        return Page(url, title, text.strip(), {"source": "pdf"})
