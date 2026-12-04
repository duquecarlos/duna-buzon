"""HTML body -> plain text, stdlib only (`html.parser`): no script or style
text, a word-boundary space forced at every block-level tag (so two table
cells or paragraphs with no literal whitespace between them in the source
never glue into one token -- BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-C;
a bank's own HTML layout, table cells especially, routinely has no
whitespace between `</td><td>` at all, which used to concatenate a label,
an amount and the next field into one unparseable word, e.g.
`Monto$150.000Fecha01/12/2026`), whitespace collapsed, truncated to the
wire's own 20,000-character cap on `cuerpo_texto`.
"""

from __future__ import annotations

from html.parser import HTMLParser

LIMITE_CARACTERES = 20_000

_ETIQUETAS_SIN_TEXTO = frozenset({"script", "style"})

# Every tag that a real bank's own HTML layout uses to separate one field
# (a label, an amount, a date, a merchant name) from the next, whether or
# not the source carries any literal whitespace between them. Deliberately
# NOT inline tags (`b`, `i`, `span`, `a`, `strong`, `em`, `font`, ...): those
# exist to style a run of text, never to separate two distinct values, and
# forcing a space around them would split a currency symbol and its amount
# when a template puts each in its own inline tag right next to the other.
_ETIQUETAS_BLOQUE = frozenset(
    {
        "p",
        "div",
        "tr",
        "td",
        "th",
        "li",
        "br",
        "hr",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "ul",
        "ol",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "section",
        "article",
        "header",
        "footer",
        "blockquote",
        "pre",
    }
)


class _ExtractorDeTexto(HTMLParser):
    def __init__(self, *, separador: str = " ") -> None:
        super().__init__(convert_charrefs=True)
        self._separador = separador
        self._fragmentos: list[str] = []
        self._profundidad_omitida = 0

    def _forzar_separador(self) -> None:
        if self._profundidad_omitida == 0:
            self._fragmentos.append(self._separador)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _ETIQUETAS_SIN_TEXTO:
            self._profundidad_omitida += 1
            return
        if tag in _ETIQUETAS_BLOQUE:
            self._forzar_separador()

    def handle_endtag(self, tag: str) -> None:
        if tag in _ETIQUETAS_SIN_TEXTO:
            if self._profundidad_omitida > 0:
                self._profundidad_omitida -= 1
            return
        if tag in _ETIQUETAS_BLOQUE:
            self._forzar_separador()

    def handle_data(self, data: str) -> None:
        if self._profundidad_omitida == 0:
            self._fragmentos.append(data)

    def texto(self) -> str:
        return "".join(self._fragmentos)


def html_a_texto(html: str) -> str:
    extractor = _ExtractorDeTexto()
    extractor.feed(html)
    extractor.close()
    colapsado = " ".join(extractor.texto().split())
    return colapsado[:LIMITE_CARACTERES]


def html_a_texto_con_saltos(html: str) -> str:
    """BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1 -- like `html_a_texto`,
    but a block-level tag forces a real line break instead of a single
    collapsed space, and only the HORIZONTAL whitespace within one
    resulting line is trimmed -- the shape `reenvio.extraer_origen`'s own
    quoted "From: ... Subject: ..." block regex needs (`^`/`$` anchored
    per line; `html_a_texto`'s own single-line collapse would erase every
    line break the regex depends on). Used ONLY by `sincronizar.
    _candidato_por_remitente_original` to recognise a forwarded message's
    own quoted header block in an ordinary source's body -- never for the
    `cuerpo_texto` actually posted to Finanzas, which stays `html_a_texto`'s
    own form, unchanged by this function's existence."""
    extractor = _ExtractorDeTexto(separador="\n")
    extractor.feed(html)
    extractor.close()
    lineas = (" ".join(linea.split()) for linea in extractor.texto().splitlines())
    return "\n".join(lineas)[:LIMITE_CARACTERES]
