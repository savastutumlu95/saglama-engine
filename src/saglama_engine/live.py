"""Read what saglama.com prints for a company, and check a company's own document by its hash.

Only ``saglama-engine check --live`` and ``--documents`` use the network. Nothing is stored.
"""

from __future__ import annotations

import hashlib
import html
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from decimal import Decimal

PAGE = "https://www.saglama.com/hisse/{ticker}"
AGENT = "saglama-engine (+https://github.com/savastutumlu95/saglama-engine)"
_SCREENS = ("debt", "assets", "income")          # the order of the three sheets on the page
_FIGURE = r"(\d+(?:\.\d{3})*,\d{2})"
_RANGE = re.compile(
    rf"(?:Oran aralığı|Okunan kalemlerle ölçülen aralık) yüzde {_FIGURE} ile {_FIGURE} arasında"
    rf"|(?:Alt ve üst sınır aynıdır|Okunan kalemlerle ölçülen oran):? yüzde {_FIGURE}")
_SOURCE_LINE = re.compile(r"Kaynak: şirket finansal raporu[^·]{0,80}· (\d{2})\.(\d{2})\.(\d{4})")


# some companies serve their PDF inside a serialized Java byte array: this header, four bytes of length, the file
_JAVA_BYTES = bytes.fromhex("aced0005757200025b42acf317f8060854e0020000" "7870")


class PageError(RuntimeError):
    """The page did not answer, or does not look the way this program expects."""


class Gone(PageError):
    """The server answered that there is nothing at this address (404 or 410)."""


@dataclass(frozen=True)
class Page:
    url: str
    period_end: str
    links: frozenset[str]                          # every address the page links to
    ratios: dict[str, tuple[Decimal, Decimal]]     # name -> (lower, upper), as printed


def _get(url: str, limit: int = 80_000_000) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            body: bytes = answer.read(limit)
            return body
    except urllib.error.HTTPError as problem:
        raise (Gone if problem.code in (404, 410) else PageError)(f"{url}: {problem}") from problem
    except (urllib.error.URLError, TimeoutError) as problem:
        raise PageError(f"{url}: {problem}") from problem


def _figure(text: str) -> Decimal:
    return Decimal(text.replace(".", "").replace(",", "."))


def parse_page(url: str, source: str) -> Page:
    links = frozenset(html.unescape(x) for x in re.findall(r'href="(https?://[^"]+)"', source))
    text = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", source, flags=re.S)))
    text = re.sub(r"\s+", " ", text)
    period = _SOURCE_LINE.search(text)
    ranges = []
    for low, high, single in _RANGE.findall(text):
        ranges.append((_figure(single), _figure(single)) if single else (_figure(low), _figure(high)))
    # the purification note below the sheets may repeat the income range
    if period is None or len(ranges) < 3 or any(extra != ranges[2] for extra in ranges[3:]):
        raise PageError(f"{url}: the page has no three printed ranges (found {len(ranges)})")
    return Page(url=url, period_end=f"{period[3]}-{period[2]}-{period[1]}", links=links,
                ratios=dict(zip(_SCREENS, ranges[:3], strict=True)))


def read_page(ticker: str) -> Page:
    url = PAGE.format(ticker=ticker)
    return parse_page(url, _get(url).decode("utf-8", "replace"))


def unwrap(body: bytes) -> bytes:
    start = len(_JAVA_BYTES) + 4
    if body.startswith(_JAVA_BYTES) and int.from_bytes(body[start - 4:start], "big") == len(body) - start:
        return body[start:]
    return body


def document_hash(url: str) -> str:
    """The SHA-256 of the document the company serves at ``url`` today."""
    return hashlib.sha256(unwrap(_get(url))).hexdigest()
