"""Consultas de metadatos y promociones a la tienda pública de Steam."""

import re
import time
from dataclasses import replace
from urllib.parse import urlparse

import requests

from .models import BASE, Game, normalized, valid_id
from .promotion import f2p_evidence, purchase_evidence
from .scan import checkpoint

LIBRARY_URL = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"


# Consulta los juegos de la biblioteca y devuelve sus AppID.
def library(key, steamid):
    if not valid_id(steamid) or not key:
        raise ValueError("Configura SteamID64 y Steam Web API Key")
    try:
        response = requests.get(
            LIBRARY_URL,
            params={
                "key": key,
                "steamid": steamid,
                "include_played_free_games": 1,
            },
            timeout=15,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError(f"La biblioteca devolvió HTTP {response.status_code}")
        data = response.json().get("response", {})
        if not isinstance(data, dict) or type(data.get("game_count")) is not int:
            raise RuntimeError(
                "No se pudo acceder a la biblioteca. Revisa la privacidad y los permisos de la API."
            )
        count = data["game_count"]
        games = data.get("games", [])
        if count < 0 or not isinstance(games, list) or len(games) != count:
            raise RuntimeError("La lista de juegos está incompleta")
        result = set()
        for item in games:
            if not isinstance(item, dict) or not (identifier := app_id(item.get("appid", ""))):
                raise RuntimeError("Hay un AppID no reconocido en la biblioteca")
            result.add(identifier)
        if len(result) != count:
            raise RuntimeError("La biblioteca contiene entradas duplicadas")
        return result
    except (requests.RequestException, ValueError, AttributeError):
        raise RuntimeError("No se pudo consultar la biblioteca de Steam") from None


# Extrae un AppID válido de un número o de una URL de la tienda oficial.
def app_id(value):
    value = str(value).strip()
    if re.fullmatch(r"[1-9]\d{0,9}", value):
        return value
    try:
        parsed_url = urlparse(value)
        if parsed_url.scheme != "https" or parsed_url.netloc.lower() != "store.steampowered.com":
            return None
        match = re.match(r"^/app/([1-9]\d{0,9})(?:/|$)", parsed_url.path)
        return match.group(1) if match else None
    except ValueError:
        return None


# Retira los sufijos promocionales para buscar el título en Steam.
def promotion_title(title):
    return re.sub(
        r"\s*(?:\(Steam\)\s*(?:Giveaway|Free Game)?|Steam Giveaway|Giveaway)\s*$",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()


# Acepta el AppID de los enlaces de la oferta solo si todos apuntan al mismo juego.
def direct_app_id(offer):
    candidates = set()
    for key in ("open_giveaway_url", "gamerpower_url", "description", "instructions"):
        raw = offer.get(key)
        if not isinstance(raw, str):
            continue
        for url in re.findall(r'https://[^\s<>"\']+', raw):
            found = app_id(url.rstrip(".,);]"))
            if found:
                candidates.add(found)
    if len(candidates) > 1:
        raise ValueError("Enlaces a varios juegos distintos")
    return next(iter(candidates), None)


# Identifica los géneros Free to Play y acceso anticipado por código o nombre.
def _genre_flags(details):
    genres = (
        [x for x in details.get("genres", []) if isinstance(x, dict)]
        if isinstance(details.get("genres"), list)
        else []
    )
    genre_ids = {str(x.get("id", "")) for x in genres}
    genre_names = {
        normalized(x["description"]) for x in genres if isinstance(x.get("description"), str)
    }
    free_genre = "37" in genre_ids or "free to play" in genre_names
    early_access = "70" in genre_ids or "early access" in genre_names

    return free_genre, early_access


class InvalidResponse(RuntimeError):
    """Formato de respuesta del proveedor no reconocido."""


class CatalogLimit(RuntimeError):
    """Indica que el resto de las consultas debe esperar a otro ciclo."""


class Catalog:
    # Prepara las cachés y los límites de consultas del catálogo.
    def __init__(self, min_interval=1.0, max_calls=20):
        self.min_interval = min_interval
        self.max_calls = max_calls
        self.calls = 0
        self.last = None
        self.blocked = False
        self.cache = {}

    # Respeta la pausa entre solicitudes y detecta los límites de acceso de Steam.
    def response(self, route, params):
        if self.blocked or self.calls >= self.max_calls:
            raise CatalogLimit("Límite de consultas de Steam alcanzado")
        if self.last is not None:
            time.sleep(max(0, self.min_interval - (time.monotonic() - self.last)))
        checkpoint()
        self.last = time.monotonic()
        self.calls += 1
        try:
            response = requests.get(BASE + route, params=params, timeout=10, allow_redirects=False)
            if response.status_code in (403, 429):
                self.blocked = True
                raise CatalogLimit(f"Steam devolvió HTTP {response.status_code}")
            if response.status_code != 200:
                raise RuntimeError(f"Steam devolvió HTTP {response.status_code}")
            return response
        except (requests.RequestException, ValueError):
            raise RuntimeError("No se pudo consultar la ficha pública de Steam") from None

    # Lee una respuesta JSON del catálogo y comprueba su estructura.
    def get(self, route, params):
        try:
            data = self.response(route, params).json()
        except ValueError:
            raise RuntimeError("Respuesta JSON de Steam no reconocida") from None
        if not isinstance(data, dict):
            raise InvalidResponse("Respuesta de Steam no reconocida")
        return data

    # Busca el título exacto y exige una única coincidencia de AppID.
    def search(self, name):
        if not name:
            return None
        data = self.get("/api/storesearch/", {"term": name, "cc": "ES", "l": "english"})
        items = data.get("items", [])
        if not isinstance(items, list):
            raise InvalidResponse("Resultados de búsqueda de Steam no reconocidos")
        ids = {
            app_id(x.get("id", ""))
            for x in items
            if isinstance(x, dict)
            and isinstance(x.get("name"), str)
            and normalized(x["name"]) == normalized(name)
        } - {None}
        return next(iter(ids)) if len(ids) == 1 else None

    def inspect(self, identifier, expected="", expires=""):
        """Vincula el AppID y el nombre a la misma ficha antes de clasificarla."""
        if not identifier or app_id(identifier) != identifier:
            raise ValueError("AppID no válido")
        if identifier not in self.cache:
            self.cache[identifier] = self._inspect(identifier)
        game = self.cache[identifier]
        if expected and normalized(expected) != normalized(game.title):
            raise ValueError("El título de la oferta no coincide con la ficha")
        return replace(game, expires=expires)

    def _inspect(self, identifier):
        params = {"cc": "ES", "l": "english"}
        payload = self.get("/api/appdetails", {"appids": identifier, **params})
        item = payload.get(identifier)
        if not isinstance(item, dict) or item.get("success") is not True:
            raise RuntimeError("Steam no devolvió una ficha válida")
        details = item.get("data")
        if not isinstance(details, dict) or str(details.get("steam_appid")) != identifier:
            raise RuntimeError("La ficha no coincide con el AppID solicitado")
        title = details.get("name")
        if not isinstance(title, str) or not title.strip():
            raise RuntimeError("Ficha sin título")
        if details.get("type") != "game":
            return Game(identifier, title, "excluded", reason="No es un juego base")

        metacritic = details.get("metacritic")
        score = metacritic.get("score") if isinstance(metacritic, dict) else None
        if type(score) is not int or not 0 <= score <= 100:
            score = None
        price = details.get("price_overview")
        if price is not None and (
            not isinstance(price, dict)
            or type(price.get("final")) is not int
            or price["final"] != 0
        ):
            return Game(identifier, title, "excluded", score, reason="Precio positivo o ambiguo")

        html = self.response(f"/app/{identifier}/", params).text
        image = details.get("header_image")
        original = (price or {}).get("initial_formatted")
        game = Game(
            identifier, title, "permanent", score,
            image=image if isinstance(image, str) else "",
            original_price=original if isinstance(original, str) else "",
        )
        kind, _ = purchase_evidence(html, title)
        if kind == "permanent":
            return game
        if kind == "temporary":
            return Game(identifier, title, kind, score, reason="Solo acceso temporal")
        free_genre, early = _genre_flags(details)
        if (
            details.get("is_free") is True
            and free_genre
            and not early
            and f2p_evidence(html, title, require_button=False)
        ):
            return replace(game, kind="f2p")
        return Game(identifier, title, "excluded", score, reason="Licencia gratuita sin verificar")
