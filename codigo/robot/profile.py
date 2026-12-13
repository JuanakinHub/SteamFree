"""Nombre y avatar públicos del SteamID64 configurado."""

from urllib.parse import urlparse

import requests

from .models import valid_id

MAX_IMAGE = 512 * 1024


def _avatar(url):
    if not isinstance(url, str):
        return b""
    try:
        parts = urlparse(url)
        if parts.scheme != "https" or not parts.netloc.endswith(".steamstatic.com"):
            return b""
        with requests.get(url, timeout=6, allow_redirects=False, stream=True) as response:
            if response.status_code != 200:
                return b""
            image = bytearray()
            for chunk in response.iter_content(16384):
                if len(image) + len(chunk) > MAX_IMAGE:
                    return b""
                image.extend(chunk)
            return bytes(image)
    except (requests.RequestException, ValueError):
        return b""


def fetch_profile(steamid, key):
    if not valid_id(steamid) or not key:
        raise ValueError("Configura el SteamID64 y la clave de API para cargar el perfil.")
    try:
        response = requests.get(
            "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
            params={"key": key, "steamids": steamid},
            timeout=8,
            allow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError("Steam no devolvió el perfil.")
        player = response.json()["response"]["players"][0]
        name = player["personaname"]
        if player["steamid"] != steamid or not isinstance(name, str) or not name.strip():
            raise ValueError("Perfil incorrecto")
        return name.strip(), _avatar(player.get("avatarfull"))
    except (requests.RequestException, ValueError, KeyError, TypeError, IndexError):
        raise RuntimeError("No se pudo verificar el perfil en Steam.") from None
