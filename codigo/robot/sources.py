"""Dos fuentes de descubrimiento. La tienda de Steam tiene la última palabra."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser

import requests

from .catalog import InvalidResponse, app_id, direct_app_id, promotion_title
from .promotion import deadline, expired

# Reconoce menciones de claves en las descripciones de los proveedores.
KEY_MENTION = re.compile(
    r"\b(?:steam\s+(?:(?:game|dlc|activation|product)\s+)?keys?"
    r"|keys?\s+giveaways?|giveaways?\s+(?:of\s+)?(?:steam\s+)?keys?"
    r"|product\s+keys?|activation\s+codes?"
    r"|(?:claves?|c[oó]digos?)\s+(?:de|para)\s+steam)\b",
    re.IGNORECASE,
)
DRAW = re.compile(
    r"\b(?:chance\s+to\s+win|enter\s+(?:the\s+)?(?:draw|raffle|contest)"
    r"|random(?:ly)?\s+(?:selected|chosen|winners?)|raffle|lottery|sweepstakes"
    r"|win\s+a\s+key|sorteos?|ganadores?\s+al\s+azar|participa\s+para\s+ganar)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Offer:
    appid: str | None
    title: str
    expires: str


@dataclass(frozen=True)
class Listing:
    title: str
    category: str
    access: str
    expires: str
    url: str
    offer: Offer | None = None


def _listing(row):
    if not isinstance(row, dict):
        return None
    title = row.get("title")
    end = str(row.get("end_date") or "")
    if not isinstance(title, str) or not title.strip() or expired(end):
        return None
    category = {"game": "Juego", "dlc": "DLC", "early access": "Acceso anticipado"}.get(
        str(row.get("type")).lower(), "Otros"
    )
    text = " ".join(str(row.get(k, "")) for k in ("title", "description", "instructions"))
    offer = None
    access = "Manual"
    if DRAW.search(text):
        access = "Sorteo"
    elif KEY_MENTION.search(text):
        access = "Clave"
    elif category == "Juego" and promotion_title(title):
        try:
            offer = Offer(direct_app_id(row), promotion_title(title), end)
            access = "Comprobar en Steam"
        except ValueError:
            access = "Varios juegos"
    url = str(row.get("gamerpower_url") or "")
    if not re.fullmatch(r"https://(?:www[.])?gamerpower[.]com/[a-zA-Z0-9_-]+/?", url):
        url = ""
    return Listing(title.strip(), category, access, end, url, offer)


def giveaways():
    try:
        response = requests.get(
            "https://www.gamerpower.com/api/giveaways",
            params={"platform": "steam"},
            timeout=15,
            allow_redirects=False,
        )
        if response.status_code == 201:
            return []
        if response.status_code != 200:
            raise RuntimeError(f"GamerPower devolvió HTTP {response.status_code}")
        data = response.json()
    except (requests.RequestException, ValueError):
        raise RuntimeError("No se pudo consultar GamerPower") from None
    if not isinstance(data, list):
        raise InvalidResponse("Formato de GamerPower no reconocido")
    listings = [item for row in data if (item := _listing(row))]
    latest = datetime.max.replace(tzinfo=UTC)
    return sorted(listings, key=lambda listing: deadline(listing.expires) or latest)


class SearchRows(HTMLParser):
    # Prepara el recuento de filas y la lista de identificadores detectados.
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids = []
        self.rows = 0

    # Acepta una fila solo cuando el enlace y su atributo de AppID coinciden.
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag != "a" or "search_result_row" not in (a.get("class") or "").split():
            return
        self.rows += 1
        app_id_value = app_id(a.get("href") or "")
        if app_id_value and a.get("data-ds-appid") == app_id_value and app_id_value not in self.ids:
            self.ids.append(app_id_value)


# Lee una página de resultados y devuelve los AppID junto al total del catálogo.
def free_page(catalog, start, count, *, specials=False):
    params = {
        "start": start,
        "count": count,
        "infinite": 1,
        "category1": 998,
        "maxprice": "free",
        "cc": "ES",
        "l": "english",
    }
    if specials:
        params["specials"] = 1
    data = catalog.get("/search/results/", params)
    total, html = data.get("total_count"), data.get("results_html")
    if (
        data.get("success") in (False, 0)
        or type(total) is not int
        or total < 0
        or not isinstance(html, str)
    ):
        raise RuntimeError("Formato de búsqueda de Steam no reconocido")
    parser = SearchRows()
    parser.feed(html)
    if start < total and not parser.rows:
        raise RuntimeError("Steam no devolvió filas reconocibles")
    return parser.ids[:count], total
