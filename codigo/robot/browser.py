"""Sesión interactiva de Steam y reclamo de un único juego verificado."""

import logging
import re
from contextlib import contextmanager
from enum import StrEnum
from threading import Lock
from urllib.parse import urlparse

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from .catalog import app_id
from .models import normalized, valid_id
from .promotion import ZERO, f2p_evidence, purchase_evidence

logger = logging.getLogger(__name__)
ACCOUNT_URL = "https://store.steampowered.com/account/"
PROFILE_LOCK = Lock()


class ClaimResult(StrEnum):
    BLOCKED = "blocked"
    UNCERTAIN = "uncertain"
    CONFIRMED = "confirmed"
    OWNED = "owned"


@contextmanager
def browser(root, *, visible=True):
    with PROFILE_LOCK, sync_playwright() as playwright:
        ctx = playwright.chromium.launch_persistent_context(
            str(root / "chromium"), headless=not visible
        )
        try:
            yield ctx, ctx.pages[0] if ctx.pages else ctx.new_page()
        finally:
            try:
                ctx.close()
            except (BrowserError, OSError, RuntimeError) as error:
                logger.warning("Error durante el cierre del navegador (%s)", type(error).__name__)


# Valida la dirección de la tienda y, si se indica, el AppID esperado.
def store_page(url, aid=None):
    try:
        parsed_url = urlparse(url)
        return (
            parsed_url.scheme == "https"
            and parsed_url.netloc == "store.steampowered.com"
            and (app_id(url) == aid if aid else parsed_url.path.rstrip("/") == "/account")
        )
    except ValueError:
        return False


# El SteamID64 se trata como texto porque JavaScript pierde precisión con estos números.
IDENTITY_JS = r"""() => {
    if (location.origin !== "https://store.steampowered.com") return [];
    const ids = [];
    const add = value => {
        if (typeof value === "string" && /^\d{17}$/.test(value)) ids.push(value);
    };
    if (location.pathname.replace(/\/$/, "") === "/account") {
        for (const el of document.querySelectorAll(".youraccount_steamid")) {
            if (el.getClientRects().length && getComputedStyle(el).visibility !== "hidden") {
                const match = el.innerText.match(/\b\d{17}\b/g) || [];
                match.forEach(add);
            }
        }
    }
    add(window.g_steamID);
    try {
        const el = document.getElementById("application_config");
        const info = JSON.parse(el?.getAttribute("data-userinfo") || "{}");
        add(info.steamid);
    } catch (_) {}
    return [...new Set(ids)];
}"""


# Recoge los identificadores de cuenta que muestra la página oficial.
def observed_ids(page):
    try:
        parsed_url = urlparse(page.url)
        if parsed_url.scheme != "https" or parsed_url.netloc != "store.steampowered.com":
            return set()
        values = page.evaluate(IDENTITY_JS)
        if not isinstance(values, list):
            return set()
        return {v for v in values if valid_id(v)}
    except (BrowserError, OSError, RuntimeError) as error:
        logger.warning("Error durante la lectura de la cuenta activa (%s)", type(error).__name__)
        return set()


# Exige que la página identifique únicamente a la cuenta configurada.
def identity(page, steamid):
    return valid_id(steamid) and observed_ids(page) == {steamid}


# Describe el resultado de comprobar la cuenta activa para mostrarlo en la interfaz.
def session_result(page, steamid):
    if not store_page(page.url):
        return (
            "Abre Detalles de la cuenta de Steam tras iniciar sesión para confirmar tu identidad."
        )
    ids = observed_ids(page)
    if ids == {steamid}:
        return "Sesión confirmada. El SteamID64 coincide con la cuenta configurada."
    if ids:
        return "El SteamID64 detectado es diferente o hay datos contradictorios. Revisa la cuenta configurada."
    return "No se pudo leer el SteamID64. Abre Detalles de la cuenta y comprueba que Steam muestra tu ID."


def session(root, steamid, prepare=False):
    if not valid_id(steamid):
        raise ValueError("Configura el SteamID64")
    with browser(root, visible=prepare) as (_, page):
        page.goto(ACCOUNT_URL, timeout=25000, wait_until="domcontentloaded")
        predicate = (
            r'() => location.origin === "https://store.steampowered.com" && location.pathname.replace(/\/$/, "") === "/account" && ('
            + IDENTITY_JS
            + (f')().includes("{steamid}")' if prepare else ")().length > 0")
        )
        if prepare or store_page(page.url):
            try:
                page.wait_for_function(predicate, timeout=180000 if prepare else 10000)
            except BrowserError:
                if page.is_closed():
                    return "Ventana cerrada. Vuelve a comprobar la sesión."
        return session_result(page, steamid)


# Busca un aviso de propiedad que mencione expresamente el juego consultado.
def owned_banner(page, title):
    # La ausencia del aviso no demuestra que falte el juego en la biblioteca.
    loc = page.locator(".game_area_already_owned")
    for i in range(loc.count()):
        item = loc.nth(i)
        if item.is_visible():
            text = item.inner_text()
            if normalized(title) in normalized(text) and re.search(
                r"(?:already in your steam library|already in your library|in your steam library|ya (?:está|se encuentra) en tu biblioteca)",
                text,
                re.IGNORECASE,
            ):
                return True
    return False


# Comprueba la propiedad del juego en una pestaña independiente.
def read_app_ownership(ctx, game, steamid):
    identifier = app_id(game.url)
    if not identifier or not game.title.strip():
        return False
    page = None
    try:
        page = ctx.new_page()
        page.goto(
            f"https://store.steampowered.com/app/{identifier}/?l=english",
            timeout=20000,
            wait_until="domcontentloaded",
        )
        if not store_page(page.url, identifier) or not identity(page, steamid):
            return False
        try:
            page.locator(".game_area_already_owned:visible").first.wait_for(
                state="visible", timeout=6000
            )
        except (BrowserError, OSError, RuntimeError) as error:
            logger.warning(
                "Error durante la espera de confirmación de propiedad (%s)", type(error).__name__
            )
        return (
            store_page(page.url, identifier)
            and identity(page, steamid)
            and owned_banner(page, game.title)
        )
    except (BrowserError, OSError, RuntimeError) as error:
        logger.warning("Error durante la lectura de propiedad (%s)", type(error).__name__)
        return False
    finally:
        if page is not None:
            try:
                page.close()
            except (BrowserError, OSError, RuntimeError) as error:
                logger.warning("Error durante el cierre de la ficha (%s)", type(error).__name__)


# Verifica el precio visible y las condiciones del bloque de compra del juego.
def _valid_block(block, game, free_play):
    html = block.evaluate("(el) => el.outerHTML")
    if free_play:
        price = block.locator(".game_purchase_price:visible, .discount_final_price:visible")
        if price.count() != 1:
            return False
        text = price.inner_text().strip()
        return bool(
            (
                re.fullmatch(r"Free(?: to Play)?|Gratis|Juega gratis", text, re.IGNORECASE)
                or ZERO.fullmatch(text)
            )
            and f2p_evidence(html, game.title)
        )
    price = block.locator(".discount_final_price:visible")
    return (
        purchase_evidence(html, game.title)[0] == "permanent"
        and price.count() == 1
        and ZERO.fullmatch(price.inner_text().strip())
    )


# Reúne los botones visibles que cumplen las condiciones de la promoción.
def _purchase_buttons(page, game, free_play):
    action = (
        r"^(?:Add to Account|Add to Library|Añadir a la cuenta|Añadir a la biblioteca)$"
        if free_play
        else r"^(?:Add to Account|Añadir a la cuenta)$"
    )
    blocks = page.locator(".game_area_purchase_game")
    candidates = []
    for i in range(blocks.count()):
        block = blocks.nth(i)
        if not block.is_visible():
            continue
        if not _valid_block(block, game, free_play):
            continue
        target = block.get_by_text(re.compile(action, re.IGNORECASE), exact=True)
        # La etiqueta por sí sola no acredita que el elemento sea interactivo.
        if (
            target.count() == 1
            and target.is_visible()
            and target.is_enabled()
            and target.evaluate('(el) => !!el.closest("a,button,[role=button]")')
        ):
            candidates.append((target, block))
    return candidates


# Comprueba el resultado en la ficha original o en otra pestaña sin repetir el clic.
def _confirm_action(ctx, page, target, game, steamid, identifier):
    try:
        target.click(timeout=5000)
        # Solo se comprueba el resultado del primer clic en el mismo juego.
        page.locator(".game_area_already_owned:visible").first.wait_for(
            state="visible", timeout=3000
        )
        if (
            store_page(page.url, identifier)
            and identity(page, steamid)
            and owned_banner(page, game.title)
        ):
            return (
                ClaimResult.CONFIRMED,
                "Steam confirma que el juego está en la biblioteca tras la acción",
            )
    except (BrowserError, OSError, RuntimeError) as error:
        logger.warning("Error durante la confirmación de la adquisición (%s)", type(error).__name__)
    # La página inicial puede mostrar un aviso de instalación o cambiar de dirección.
    # Una pestaña independiente permite comprobar la propiedad sin repetir la acción.
    if read_app_ownership(ctx, game, steamid):
        return (
            ClaimResult.CONFIRMED,
            "Steam confirma propiedad en una nueva consulta de la ficha tras la acción",
        )
    return (
        ClaimResult.UNCERTAIN,
        "Steam aún no confirma el resultado. Revisa tus licencias. El bot evitará repetir el clic.",
    )


# Realiza la acción gratuita autorizada una sola vez y contrasta el resultado.
def claim(root, game, steamid, reserve):
    identifier = app_id(game.url)
    free_play = game.kind == "f2p"
    if identifier != game.appid or not identifier or not game.claimable or not valid_id(steamid):
        return ClaimResult.BLOCKED, "Licencia gratuita no verificada"
    try:
        with browser(root) as (ctx, page):
            page.goto(f"https://store.steampowered.com/app/{identifier}/?l=english", timeout=25000)
            if not store_page(page.url, identifier) or not identity(page, steamid):
                return ClaimResult.BLOCKED, "Sesión caducada o identidad no confirmada"
            if owned_banner(page, game.title):
                return ClaimResult.OWNED, "Steam indica que ya está en la biblioteca"

            candidates = _purchase_buttons(page, game, free_play)
            if len(candidates) != 1:
                return (
                    ClaimResult.BLOCKED,
                    "Revisa la oferta. Hace falta un único botón gratuito para añadir el juego.",
                )
            if not identity(page, steamid) or not store_page(page.url, identifier):
                return ClaimResult.BLOCKED, "Cuenta o página modificada"
            target, block = candidates[0]
            if (
                not _valid_block(block, game, free_play)
                or target.count() != 1
                or not target.is_visible()
                or not target.is_enabled()
            ):
                return ClaimResult.BLOCKED, "El precio o la oferta han cambiado. Revisa la ficha."
            if not reserve():
                return ClaimResult.BLOCKED, "Oferta caducada o intento ya registrado"
            return _confirm_action(ctx, page, target, game, steamid, identifier)
    except (BrowserError, OSError, RuntimeError) as error:
        logger.warning(
            "Error durante el procesamiento de la oferta en el navegador (%s)", type(error).__name__
        )
        return (
            ClaimResult.BLOCKED,
            "No se pudo completar la operación. Comprueba la sesión y la instalación de Chromium.",
        )
