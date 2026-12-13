"""Reproduce la tabla de la memoria con «python -m ensayos.seleccion».

Se usan datos ficticios, una base temporal vacía para cada fila y un
observador que registra el título elegido sin abrir ningún navegador.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import urlparse

from robot import cycle
from robot.catalog import Catalog, LIBRARY_URL
from robot.models import BASE, Settings

# Título, nota y días restantes. Los dos últimos son casos de control.
JUEGOS = {
    "71001": ("Atlas de sal", 81, 5),
    "71002": ("Puerto lunar", 78, 2),
    "71003": ("Marea norte", 92, None),  # Fin de semana gratuito
    "71004": ("Órbita cero", 95, None),  # Free to Play
}


def respuesta(url, params, **kwargs):
    """Entrega localmente los datos que normalmente leería el catálogo."""
    res = Mock(status_code=200)
    hoy = datetime.now(UTC).date()
    if url == LIBRARY_URL:
        res.json.return_value = {"response": {"game_count": 0}}
    elif url == "https://www.gamerpower.com/api/giveaways":
        res.json.return_value = [
            {
                "type": "Game",
                "title": nombre,
                "description": f"{BASE}/app/{aid}/",
                "end_date": str(hoy + timedelta(days=dias)) if dias else "",
            }
            for aid, (nombre, _, dias) in JUEGOS.items()
            if aid != "71004"
        ]
    elif url == BASE + "/search/results/":
        enlace = (
            f'<a class="search_result_row" href="{BASE}/app/71004/" '
            'data-ds-appid="71004">Órbita cero</a>'
        )
        res.json.return_value = {"total_count": 1, "results_html": enlace}
    elif url == BASE + "/api/appdetails":
        aid = params["appids"]
        nombre, nota, _ = JUEGOS[aid]
        datos = {
            "type": "game",
            "steam_appid": int(aid),
            "name": nombre,
            "metacritic": {"score": nota},
        }
        if aid == "71004":
            datos.update(is_free=True, genres=[{"id": "37"}])
        else:
            datos["price_overview"] = {"initial": 599, "final": 0, "discount_percent": 100}
        res.json.return_value = {aid: {"success": True, "data": datos}}
    elif url.startswith(BASE + "/app/"):
        aid = urlparse(url).path.split("/")[2]
        nombre, _, dias = JUEGOS[aid]
        if aid == "71004":
            oferta = '<span class="game_purchase_price">Free To Play</span>'
        else:
            texto = "Free weekend"
            if dias:
                texto = f"Free to keep when you get it before {hoy + timedelta(days=dias)}"
            oferta = f'{texto} -100% <span class="discount_final_price">0,00 €</span>'
        res.text = f'<div class="game_area_purchase_game"><h1>{nombre}</h1>{oferta}</div>'
    else:
        raise AssertionError(f"Consulta imprevista en el ensayo: {url}")
    return res


@contextmanager
def simulacion():
    with (
        patch("requests.get", side_effect=respuesta),
        patch("robot.cycle.Catalog", side_effect=lambda: Catalog(min_interval=0)),
        patch("robot.cycle._claim", return_value=("blocked", "Ensayo sin clic")) as observador,
    ):
        yield observador


def main():
    casos = [
        (78, 85, 3, "Puerto lunar"),
        (79, 85, 2, "Atlas de sal"),
        (82, 85, 1, "Órbita cero"),
        (82, 96, 0, "Ninguno"),
    ]
    print("Promoción | Free to Play | Aptos | Selección")
    for minimo, minimo_f2p, aptos, esperado in casos:
        config = Settings(
            steamid="10000000000000001", f2p=True, minimum=minimo, minimum_f2p=minimo_f2p
        )
        with TemporaryDirectory() as carpeta, simulacion() as observador:
            informe = cycle.run(Path(carpeta), config, "simulada", automatic=True)
            elegido = observador.call_args.args[3].title if observador.called else "Ninguno"
            assert not informe.warnings, informe.warnings
            assert observador.call_count == int(aptos > 0)
            assert (informe.checked, informe.eligible, elegido) == (4, aptos, esperado)
            print(f"{minimo:^9} | {minimo_f2p:^12} | {aptos:^5} | {elegido}")


if __name__ == "__main__":
    main()
