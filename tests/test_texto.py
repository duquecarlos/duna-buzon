from __future__ import annotations

from duna_buzon.texto import LIMITE_CARACTERES, html_a_texto


def test_etiquetas_simples_se_convierten_a_texto() -> None:
    assert html_a_texto("<p>Hola <b>mundo</b></p>") == "Hola mundo"


def test_texto_de_script_y_style_se_descarta() -> None:
    html = "<p>visible</p><script>var x = 'oculto';</script><style>.a{color:red}</style>"
    resultado = html_a_texto(html)
    assert "oculto" not in resultado
    assert "color" not in resultado
    assert resultado == "visible"


def test_espacios_en_blanco_se_colapsan() -> None:
    html = "<p>line one</p>\n\n   <p>line   two</p>"
    assert html_a_texto(html) == "line one line two"


def test_texto_se_trunca_a_20000_caracteres() -> None:
    html = "<p>" + ("a" * 30_000) + "</p>"
    resultado = html_a_texto(html)
    assert len(resultado) == LIMITE_CARACTERES
    assert resultado == "a" * LIMITE_CARACTERES


def test_html_vacio_da_texto_vacio() -> None:
    assert html_a_texto("") == ""


def test_celdas_de_tabla_sin_espacio_en_la_fuente_quedan_separadas() -> None:
    # No literal whitespace at all between `</td>` and the next `<td>` --
    # a real bank's own HTML layout, not a contrived case.
    html = (
        "<table><tr><td>Monto</td><td>$150.000</td></tr>"
        "<tr><td>Fecha</td><td>01/12/2026</td></tr></table>"
    )
    assert html_a_texto(html) == "Monto $150.000 Fecha 01/12/2026"


def test_divs_consecutivos_sin_espacio_quedan_separados() -> None:
    html = "<div>Pago en</div><div>ALMACEN EXITO</div><div>por</div><div>$45.000</div>"
    assert html_a_texto(html) == "Pago en ALMACEN EXITO por $45.000"


def test_etiquetas_en_linea_adyacentes_no_ganan_un_espacio() -> None:
    # `span`/`b` are never a field boundary -- a currency symbol and its
    # amount split across two inline tags must stay glued, exactly as a
    # browser would render them.
    assert html_a_texto("<span>$</span><span>150.000</span>") == "$150.000"


def test_br_separa_lineas_sin_espacio_en_la_fuente() -> None:
    assert html_a_texto("linea uno<br>linea dos") == "linea uno linea dos"
