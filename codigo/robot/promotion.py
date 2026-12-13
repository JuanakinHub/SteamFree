"""Interpretación del texto visible y los precios de los bloques de compra de Steam."""

import re
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser


class PurchaseParser(HTMLParser):
    VOID = frozenset(
        {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
    )

    # Prepara la pila de etiquetas y los bloques de compra encontrados.
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.blocks = []

    # Registra el bloque actual y si su contenido es visible, un título o un precio final.
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        parent = self.stack[-1][1] if self.stack else None
        block = parent
        if tag == "div" and "game_area_purchase_game" in classes and parent is None:
            block = {"text": [], "headings": [], "final_prices": []}
            self.blocks.append(block)
        hidden = (
            (self.stack[-1][2] if self.stack else False)
            or tag in ("script", "style", "template", "noscript")
            or "hidden" in a
            or bool(re.search(r"display\s*:\s*none", a.get("style") or "", re.IGNORECASE))
        )
        heading = (self.stack[-1][3] if self.stack else False) or tag == "h1" or tag == "h2"
        final_price = (
            self.stack[-1][4] if self.stack else False
        ) or "discount_final_price" in classes
        if tag not in self.VOID:
            self.stack.append((tag, block, hidden, heading, final_price))

    # Procesa una etiqueta autocerrada sin dejarla abierta en la pila.
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    # Cierra la etiqueta indicada y retira sus elementos anidados.
    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    # Recoge el texto visible y separa los encabezados de los precios finales.
    def handle_data(self, data):
        if self.stack:
            _, block, hidden, heading, final_price = self.stack[-1]
            if block is not None and not hidden and data.strip():
                block["text"].append(data.strip())
                if heading:
                    block["headings"].append(data.strip())
                if final_price:
                    block["final_prices"].append(data.strip())


# Unifica espacios y saltos de línea para comparar textos de la tienda.
def clean(s):
    return " ".join(s.split())


# Steam muestra distintos formatos para el precio cero, como 0,--€ y 0,00 €.
MONEY = re.compile(
    r"(?<![\d.,])(?:\d+(?:[.,]\d{3})*(?:[.,](?:\d{2}|[-–—]{1,2}))?\s*(?:€|EUR|\$|£)|(?:€|EUR|\$|£)\s*\d+(?:[.,]\d{3})*(?:[.,](?:\d{2}|[-–—]{1,2}))?)(?![\d.,])",
    re.IGNORECASE,
)
ZERO = re.compile(
    r"(?:0(?:[.,](?:00|[-–—]{1,2}))?\s*(?:€|EUR|\$|£)|(?:€|EUR|\$|£)\s*0(?:[.,](?:00|[-–—]{1,2}))?)",
    re.IGNORECASE,
)


# Quita los verbos de compra y las comillas del encabezado de una oferta.
def heading_title(value):
    value = clean(value).casefold()
    value = re.sub(r"^(?:get|buy|play|consigue|comprar|jugar a)\s+", "", value)
    return value.strip(' «»“”"')


# Selecciona los bloques de compra cuyo encabezado coincide con el juego.
def _matching_blocks(html, title):
    parser = PurchaseParser()
    parser.feed(html)
    expected = clean(title).casefold()
    for block in parser.blocks:
        heading = clean(" ".join(block["headings"])).casefold()
        if heading == expected or heading_title(heading) == expected:
            yield block, clean(" ".join(block["text"]))


# Distingue una licencia permanente de una prueba temporal usando el texto y el precio.
def purchase_evidence(html, title):
    matches = []
    for block, text in _matching_blocks(html, title):
        permanent = re.search(
            r"(?:\bfree to keep when you get it before\s+|\bquédatelo gratis si lo añades a tu cuenta antes del\s+)([^.?]{1,100})",
            text,
            re.IGNORECASE,
        )
        temporary = re.search(
            r"\b(?:free weekend|play for free until|free to play until|free to play for a limited time|fin de semana gratuito|juega gratis hasta)\b",
            text,
            re.IGNORECASE,
        )
        # Si falta el precio final, toma el último importe para evitar el precio tachado.
        final_text = clean(" ".join(block["final_prices"]))
        amounts = MONEY.findall(final_text or text)
        zero = bool(amounts and ZERO.fullmatch(amounts[-1].strip()))
        if permanent and not temporary and zero and re.search(r"[-−]\s*100\s*%", text):
            matches.append(("permanent", permanent.group(1).strip()))
        elif temporary and not permanent:
            matches.append(("temporary", ""))
    unique = set(matches)
    return unique.pop() if len(unique) == 1 else ("unknown", "")


# Respeta la zona indicada, asume UTC si falta y admite fechas sin hora hasta terminar el día.
def deadline(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        end = datetime.fromisoformat(value)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            end += timedelta(days=1)
    except (ValueError, OverflowError):
        return None
    return end if end.tzinfo else end.replace(tzinfo=UTC)


# Comprueba el vencimiento incluso en ofertas antiguas del historial sin zona horaria.
def expired(value, now=None):
    end = deadline(value)
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return end is not None and end <= current


# La tienda pública puede ofrecer solo «Jugar». El clic exige «Añadir» en la sesión.
def f2p_evidence(html, title, *, require_button=True):
    matches = 0
    for block, text in _matching_blocks(html, title):
        if re.search(
            r"free to keep|free weekend|free to play until|play for free until|limited time|early access|fin de semana gratuito|juega gratis hasta|[-−]\s*100\s*%",
            text,
            re.IGNORECASE,
        ):
            continue
        if any(not ZERO.fullmatch(amount.strip()) for amount in MONEY.findall(text)):
            continue
        if not any(
            re.fullmatch(r"Free(?: to Play)?|Gratis|Juega gratis", clean(v), re.IGNORECASE)
            or ZERO.fullmatch(clean(v))
            for v in block["text"]
        ):
            continue
        if require_button and not any(
            re.fullmatch(
                r"Add to (?:Account|Library)|Añadir a (?:la cuenta|la biblioteca)",
                clean(v),
                re.IGNORECASE,
            )
            for v in block["text"]
        ):
            continue
        matches += 1
    return matches == 1
