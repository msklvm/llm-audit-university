"""Ограниченный обход официального сайта и извлечение HTML/PDF-текста."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader


SECTION_TERMS = (
    "сведения об образовательной организации",
    "сведения об оо",
    "об организации",
    "основные сведения",
    "сведения об учреждении",
)
USER_AGENT = "OrgResearchAgent/0.1 (+official-site research crawler)"


@dataclass
class CollectedMaterial:
    url: str
    title: str | None
    material_type: str
    text: str
    published_at: str | None
    collected_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "success"
    error: str | None = None
    dimensions: list[str] = field(default_factory=list)


@dataclass
class CollectionResult:
    start_url: str | None
    materials: list[CollectedMaterial]
    discovery_error: str | None = None


def _host_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def _normalize_url(url: str) -> str:
    url, _fragment = urldefrag(url)
    parsed = urlparse(url)
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", parsed.query, ""))


def _extract_text(response: httpx.Response, url: str) -> CollectedMaterial:
    content_type = response.headers.get("content-type", "").lower()
    is_pdf = "application/pdf" in content_type or urlparse(url).path.lower().endswith(".pdf")
    if is_pdf:
        try:
            reader = PdfReader(io.BytesIO(response.content))
            text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
            metadata = reader.metadata
            title = str(metadata.title).strip() if metadata and metadata.title else None
            published = str(metadata.creation_date) if metadata and metadata.creation_date else None
            return CollectedMaterial(
                url=url, title=title, material_type="PDF", text=text,
                published_at=published, status="success" if text else "empty",
                error=None if text else "PDF не содержит извлекаемого текста",
            )
        except Exception as exc:  # malformed or encrypted documents are retained as errors
            return CollectedMaterial(url, None, "PDF", "", None, status="error", error=str(exc))

    try:
        decoded = response.text
        soup = BeautifulSoup(decoded, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else None
        published = None
        for attr, key in (("property", "article:modified_time"), ("name", "dateModified"), ("name", "date")):
            meta = soup.find("meta", attrs={attr: key})
            if meta and meta.get("content"):
                published = meta["content"].strip()
                break
        for node in soup(["script", "style", "noscript", "svg"]):
            node.decompose()
        text = soup.get_text(" ", strip=True)
        return CollectedMaterial(
            url=url, title=title, material_type="HTML", text=text, published_at=published,
            status="success" if text else "empty",
            error=None if text else "На странице не найден текст",
        )
    except Exception as exc:
        return CollectedMaterial(url, None, "HTML", "", None, status="error", error=str(exc))


def _same_domain(url: str, official_site: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(_host_key(url)) and _host_key(url) == _host_key(official_site)


class OfficialSiteCollector:
    """Fetch only the configured official host, to a maximum link depth of two."""

    def __init__(self, client: httpx.Client | None = None, timeout: float = 20.0):
        self.client = client or httpx.Client(
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
            max_redirects=5,
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def _get(self, url: str, official_site: str) -> tuple[httpx.Response | None, str | None]:
        if not _same_domain(url, official_site):
            return None, "URL находится вне официального домена"
        try:
            response = self.client.get(url)
            if not _same_domain(str(response.url), official_site):
                return None, f"Перенаправление за пределы официального домена: {response.url}"
            return response, None
        except httpx.HTTPError as exc:
            return None, str(exc)

    def _find_start(self, official_site: str, configured_start: str) -> tuple[str | None, str | None]:
        base = official_site.rstrip("/")
        guesses = list(dict.fromkeys((configured_start.rstrip("/"), configured_start.rstrip("/") + "/")))
        for candidate in guesses:
            response, error = self._get(candidate, official_site)
            if response is not None and response.is_success:
                return str(response.url), None
        home, error = self._get(official_site, official_site)
        if home is None or not home.is_success:
            return None, f"Не удалось открыть /sveden и главную страницу: {error or (home.status_code if home else 'ошибка')}"

        soup = BeautifulSoup(home.text, "html.parser")
        candidates: list[tuple[int, str]] = []
        for anchor in soup.find_all("a", href=True):
            label = " ".join(anchor.get_text(" ", strip=True).lower().split())
            href = urljoin(str(home.url), anchor["href"])
            if not _same_domain(href, official_site):
                continue
            lowered_url = href.lower()
            score = 0
            if any(term in label for term in SECTION_TERMS):
                score += 10
            if "sveden" in lowered_url:
                score += 8
            if "об образовательной организации" in label:
                score += 3
            if score:
                candidates.append((score, _normalize_url(href)))
        for _score, candidate in sorted(set(candidates), reverse=True):
            response, _candidate_error = self._get(candidate, official_site)
            if response is not None and response.is_success:
                return str(response.url), None
        return None, "Раздел /sveden и аналогичный раздел в навигации главной страницы не обнаружен"

    def collect(
        self,
        official_site: str,
        configured_start: str,
        *,
        max_depth: int = 2,
        max_pages: int = 100,
    ) -> CollectionResult:
        if max_depth < 0 or max_depth > 2:
            raise ValueError("Глубина обхода должна находиться в диапазоне от 0 до 2")
        start, discovery_error = self._find_start(official_site, configured_start)
        if start is None:
            return CollectionResult(None, [], discovery_error)

        queue: list[tuple[str, int]] = [(start, 0)]
        seen: set[str] = set()
        materials: list[CollectedMaterial] = []
        while queue and len(seen) < max_pages:
            url, depth = queue.pop(0)
            normalized = _normalize_url(url)
            if normalized in seen or not _same_domain(normalized, official_site):
                continue
            seen.add(normalized)
            response, error = self._get(normalized, official_site)
            if response is None:
                materials.append(CollectedMaterial(
                    normalized, None, "PDF" if normalized.lower().endswith(".pdf") else "HTML",
                    "", None, status="error", error=error,
                ))
                continue
            if not response.is_success:
                materials.append(CollectedMaterial(
                    normalized, None, "PDF" if "pdf" in response.headers.get("content-type", "").lower() else "HTML",
                    "", None, status="error", error=f"HTTP {response.status_code}",
                ))
                continue
            final_url = _normalize_url(str(response.url))
            if final_url in seen and final_url != normalized:
                continue
            seen.add(final_url)
            material = _extract_text(response, final_url)
            materials.append(material)
            if depth >= max_depth or material.material_type != "HTML":
                continue
            soup = BeautifulSoup(response.text, "html.parser")
            for anchor in soup.find_all("a", href=True):
                target = _normalize_url(urljoin(final_url, anchor["href"]))
                if _same_domain(target, official_site) and target not in seen:
                    queue.append((target, depth + 1))
        return CollectionResult(start, materials)
