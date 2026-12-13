"""Un ciclo de búsqueda con un máximo de un reclamo por ejecución."""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import browser
from .catalog import Catalog, CatalogLimit, library
from .models import Game, Settings
from .promotion import deadline
from .scan import checkpoint
from .sources import Listing, Offer, free_page, giveaways
from .storage import database

BATCH = 3


@dataclass
class Report:
    checked: int = 0
    eligible: int = 0
    action: str = ""
    warnings: list[str] = field(default_factory=list)
    listings: list[Listing] = field(default_factory=list)
    direct: int = 0
    available: list[Game] = field(default_factory=list)
    acquired: Game | None = None


def _gamerpower(report):
    checkpoint("Buscando promociones de juegos en GamerPower…")
    try:
        report.listings = giveaways()
    except RuntimeError as error:
        report.warnings.append(str(error))
        return []
    return [entry.offer for entry in report.listings if entry.offer]


def _promotions(store, catalog, report):
    offers = _gamerpower(report)
    report.direct = len(offers)
    start = store.offset("offers")
    if start >= len(offers):
        start = 0
    batch = offers[start : start + BATCH]
    yield from batch
    store.advance("offers", start, BATCH, len(offers))
    if len(batch) < BATCH:
        checkpoint("Buscando descuentos del 100 % en Steam…")
        yield from _steam_page(store, catalog, report, "specials", BATCH - len(batch))


def _steam_page(store, catalog, report, source, count):
    start = store.offset(source)
    try:
        ids, total = free_page(catalog, start, count, specials=source == "specials")
    except CatalogLimit:
        raise
    except RuntimeError as error:
        report.warnings.append(str(error))
        return
    for identifier in ids:
        yield Offer(identifier, "", "")
    store.advance(source, start, count, total)


def _offers(store, catalog, settings, report):
    yield from _promotions(store, catalog, report)
    if settings.watch:
        yield Offer(settings.watch, "", "")
    if settings.f2p:
        waiting = store.waiting_f2p()
        if waiting:
            yield Offer(waiting["appid"], "", "")
        # Reserva una petición para la lista y dos por cada ficha de Steam.
        count = min(6, (catalog.max_calls - catalog.calls - 1) // 2)
        if count > 0:
            checkpoint("Buscando juegos Free to Play en Steam…")
            yield from _steam_page(store, catalog, report, "f2p", count)


def _candidates(store, catalog, settings, owned, report):
    ready = report.available
    seen = set()
    for offer in _offers(store, catalog, settings, report):
        checkpoint(f"Verificando en Steam · {offer.title or offer.appid}")
        try:
            identifier = offer.appid or catalog.search(offer.title)
            if not identifier:
                report.warnings.append(f"Sin coincidencia única en Steam · {offer.title}")
                continue
            if identifier in seen:
                continue
            game = catalog.inspect(identifier, offer.title, offer.expires)
        except CatalogLimit:
            raise
        except (ValueError, RuntimeError) as error:
            report.warnings.append(f"{offer.title or offer.appid} · {error}")
            continue
        seen.add(identifier)
        report.checked += 1
        if owned is not None and identifier in owned:
            store.observe(game, "owned", "Ya está en la biblioteca")
        elif reason := game.exclusion(settings):
            store.observe(game, "excluded", reason)
        elif store.observe(game, "ready", "Cumple los filtros") == "ready":
            ready.append(game)
            report.eligible += 1
    return ready


def _priority(game: Game):
    return game.kind == "f2p", deadline(game.expires) or datetime.max.replace(tzinfo=UTC)


def _claim(root, store, settings, game):
    checkpoint(f"Verificando la cuenta y el precio en Chromium · {game.title}")

    def reserve():
        # Último punto de cancelación antes de la acción. Después se guarda el resultado.
        checkpoint()
        return store.reserve(game)

    result, reason = browser.claim(root, game, settings.steamid, reserve)
    store.finish(game, result, reason, settings.interval)
    return result, reason


def run(root, settings: Settings, key="", *, automatic=False):
    """La autorización es explícita en cada ejecución y nunca se lee de SQLite."""
    if automatic and not (key.strip() and settings.steamid):
        raise ValueError("El reclamo automático requiere SteamID64 y clave de API.")
    report = Report()
    owned = None
    with database(root, settings.steamid) as store:
        if settings.steamid and key.strip():
            checkpoint("Comprobando la biblioteca de Steam…")
            try:
                owned = library(key.strip(), settings.steamid)
                store.reconcile(owned)
            except RuntimeError as error:
                report.warnings.append(str(error))
        if automatic and owned is None:
            report.warnings.append("Reclamo suspendido por falta de acceso a la biblioteca.")
        try:
            ready = _candidates(store, Catalog(), settings, owned, report)
        except CatalogLimit as error:
            report.warnings.append(f"{error}. Se pospone el reclamo.")
            return report
        checkpoint()
        if automatic and owned is not None and ready:
            game = min(ready, key=_priority)
            result, reason = _claim(root, store, settings, game)
            report.action = f"{game.title} · {reason}"
            # La ficha seleccionada ya tiene un resultado, incluso si cambió el precio.
            ready.remove(game)
            if result == browser.ClaimResult.CONFIRMED:
                report.acquired = game
    return report
