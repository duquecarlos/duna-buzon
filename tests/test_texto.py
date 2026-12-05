from __future__ import annotations

from duna_buzon.texto import (
    LIMITE_CARACTERES,
    LIMITE_CARACTERES_ENTRADA,
    entrada_excede_limite,
    html_a_texto,
    html_a_texto_con_saltos,
)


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


def test_entrada_excede_limite_distingue_normal_de_sobredimensionado() -> None:
    assert entrada_excede_limite("<p>Hola</p>") is False
    assert entrada_excede_limite("a" * LIMITE_CARACTERES_ENTRADA) is False
    assert entrada_excede_limite("a" * (LIMITE_CARACTERES_ENTRADA + 1)) is True


def test_cuerpo_sobredimensionado_se_trunca_antes_de_parsear_y_termina_rapido() -> None:
    # Tens of MB in characters, named by `BUZON-SIGUIENTE-SEGUIMIENTO-
    # 2026-12-04-T`'s own census as the shape never measured end to end.
    # One single, un-nested tag around it keeps the parse trivial other
    # than the sheer size of the input -- the input-size cap is what this
    # test actually proves, never the parser's own complexity.
    html = "<p>" + ("a" * 20_000_000) + "</p>"
    assert entrada_excede_limite(html) is True

    import time

    inicio = time.monotonic()
    resultado = html_a_texto(html)
    duracion = time.monotonic() - inicio

    # Bounded by `LIMITE_CARACTERES_ENTRADA` having been applied to the
    # INPUT before `HTMLParser.feed` -- without that cap this would have
    # been the full 20,000,000 characters passed to the parser instead.
    assert resultado == "a" * LIMITE_CARACTERES
    assert duracion < 5.0


def test_cuerpo_normal_no_se_ve_afectado_por_el_limite_de_entrada() -> None:
    # Well under `LIMITE_CARACTERES_ENTRADA`, and over `LIMITE_CARACTERES`
    # -- proves the input cap never changes a message that was already
    # being truncated at the OUTPUT stage only, same as before this cap
    # existed.
    html = "<p>" + ("b" * 25_000) + "</p>"
    assert entrada_excede_limite(html) is False
    assert html_a_texto(html) == "b" * LIMITE_CARACTERES


def test_html_a_texto_con_saltos_tambien_aplica_el_limite_de_entrada() -> None:
    html = "<p>" + ("a" * (LIMITE_CARACTERES_ENTRADA + 1_000)) + "</p>"
    resultado = html_a_texto_con_saltos(html)
    assert len(resultado) <= LIMITE_CARACTERES
    assert set(resultado) <= {"a", "\n"}
