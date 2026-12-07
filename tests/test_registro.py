"""`registro.linea_resumen`'s own formatting -- counts, in a fixed order,
plus the optional fields only a provider that has something to report
ever adds."""

from __future__ import annotations

from duna_buzon.registro import linea_resumen
from duna_buzon.sincronizar import Contadores


def test_ya_enviados_siempre_aparece_nunca_oculto() -> None:
    # BUZON-YA-ENVIADOS-CONTADOR-1 -- unlike every optional counter below,
    # `ya_enviados` is always shown, right beside `reenviados`/`duplicados`,
    # whether it is zero or not -- a reader must never wonder if it was
    # merely omitted.
    assert "ya_enviados=0" in linea_resumen(Contadores())
    assert "ya_enviados=3" in linea_resumen(Contadores(ya_enviados=3))


def test_omitidos_por_error_proveedor_ausente_cuando_es_cero() -> None:
    # Every existing Microsoft/Gmail pass, and every IMAP pass before
    # BUZON-IMAP-MENSAJE-AISLADO-1, never had anything to report here --
    # the line must stay byte-identical to what it always was.
    linea = linea_resumen(Contadores())
    assert "omitidos_por_error_proveedor" not in linea


def test_omitidos_por_error_proveedor_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(), omitidos_por_error_proveedor=2)
    assert "omitidos_por_error_proveedor=2" in linea
    # Sits with the other always-present counts, before the optional
    # reintentos/top/finalizado_en fields.
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_error_proveedor=2"
    )


def test_omitidos_por_error_proveedor_convive_con_reintentos_y_top() -> None:
    linea = linea_resumen(Contadores(), reintentos=3, top=10, omitidos_por_error_proveedor=1)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_error_proveedor=1 "
        "reintentos=3 top=10"
    )


def test_adjuntos_descartados_por_razon_ausentes_cuando_son_cero() -> None:
    # BUZON-ADJUNTO-DESCARTADO-RAZON-1 -- every pass before this slice, and
    # every pass since where nothing was dropped for a given reason, never
    # had anything to report for it -- the line must stay byte-identical
    # to what it always was.
    linea = linea_resumen(Contadores())
    assert "adjuntos_descartados_por_tamano" not in linea
    assert "adjuntos_descartados_por_tipo" not in linea
    assert "adjuntos_descartados_por_cantidad" not in linea
    assert "adjuntos_descartados_por_cuerpo" not in linea


def test_adjuntos_descartados_por_razon_aparecen_cuando_no_son_cero() -> None:
    linea = linea_resumen(
        Contadores(
            adjuntos_descartados=10,
            adjuntos_descartados_por_tamano=3,
            adjuntos_descartados_por_tipo=2,
            adjuntos_descartados_por_cantidad=4,
            adjuntos_descartados_por_cuerpo=1,
        )
    )
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=10 adjuntos_descartados_por_tamano=3 "
        "adjuntos_descartados_por_tipo=2 adjuntos_descartados_por_cantidad=4 "
        "adjuntos_descartados_por_cuerpo=1"
    )


def test_adjuntos_descartados_por_una_sola_razon_no_muestra_las_demas() -> None:
    linea = linea_resumen(Contadores(adjuntos_descartados=1, adjuntos_descartados_por_tipo=1))
    assert "adjuntos_descartados_por_tipo=1" in linea
    assert "adjuntos_descartados_por_tamano" not in linea
    assert "adjuntos_descartados_por_cantidad" not in linea
    assert "adjuntos_descartados_por_cuerpo" not in linea


def test_omitidos_por_reglas_con_adjunto_financiero_ausente_cuando_es_cero() -> None:
    # Every ordinary rule-skip that carried no PDF/XML/ZIP attachment, and
    # every pass before this field existed, never had anything to report
    # here -- the line must stay byte-identical to what it always was.
    linea = linea_resumen(Contadores())
    assert "omitidos_por_reglas_con_adjunto_financiero" not in linea


def test_omitidos_por_reglas_con_adjunto_financiero_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(omitidos_por_reglas=3, omitidos_por_reglas_con_adjunto_financiero=2))
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=3 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_reglas_con_adjunto_financiero=2"
    )


def test_omitidos_por_fecha_proveedor_ausente_cuando_es_cero() -> None:
    linea = linea_resumen(Contadores())
    assert "omitidos_por_fecha_proveedor" not in linea


def test_omitidos_por_fecha_proveedor_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(), omitidos_por_fecha_proveedor=2)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_fecha_proveedor=2"
    )


def test_omitidos_por_fecha_y_por_error_proveedor_conviven_en_ese_orden() -> None:
    linea = linea_resumen(Contadores(), omitidos_por_error_proveedor=1, omitidos_por_fecha_proveedor=2)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_error_proveedor=1 "
        "omitidos_por_fecha_proveedor=2"
    )


def test_omitidos_por_confirmar_ausente_cuando_es_cero() -> None:
    # Every non-`reenvio` source, and every `reenvio` pass with nothing
    # held, never had anything to report here.
    linea = linea_resumen(Contadores())
    assert "omitidos_por_confirmar" not in linea


def test_omitidos_por_confirmar_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(omitidos_por_confirmar=2))
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_confirmar=2"
    )


def test_coincididos_por_remitente_original_ausente_cuando_es_cero() -> None:
    # Every pass before BUZON-REMITENTE-ORIGINAL-FUENTES-ORDINARIAS-1, and
    # every pass since where nothing matched through a forwarded message's
    # original sender, never had anything to report here.
    linea = linea_resumen(Contadores())
    assert "coincididos_por_remitente_original" not in linea


def test_coincididos_por_remitente_original_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(reenviados=3, coincididos_por_remitente_original=1))
    assert linea == (
        "vistos=0 reenviados=3 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 coincididos_por_remitente_original=1"
    )


def test_adjuntos_en_linea_incluidos_ausente_cuando_es_cero() -> None:
    # Every pass where every inline part was a decorative image, and every
    # pass before BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G, never had
    # anything to report here.
    linea = linea_resumen(Contadores())
    assert "adjuntos_en_linea_incluidos" not in linea


def test_adjuntos_en_linea_incluidos_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(reenviados=1, adjuntos_en_linea_incluidos=1))
    assert linea == (
        "vistos=0 reenviados=1 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 adjuntos_en_linea_incluidos=1"
    )


def test_adjuntos_omitidos_por_finanzas_ausente_cuando_es_cero() -> None:
    # Every pass where Finanzas' own response never reported dropping
    # anything, and every pass before BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-
    # 04-N, never had anything to report here.
    linea = linea_resumen(Contadores())
    assert "adjuntos_omitidos_por_finanzas" not in linea


def test_adjuntos_omitidos_por_finanzas_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(reenviados=1, adjuntos_omitidos_por_finanzas=1))
    assert linea == (
        "vistos=0 reenviados=1 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 adjuntos_omitidos_por_finanzas=1"
    )


def test_cuerpos_truncados_por_tamano_ausente_cuando_es_cero() -> None:
    # Every pass where no matched message's own HTML body was over
    # `texto.LIMITE_CARACTERES_ENTRADA`, and every pass before
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AI, never had anything to
    # report here.
    linea = linea_resumen(Contadores())
    assert "cuerpos_truncados_por_tamano" not in linea


def test_cuerpos_truncados_por_tamano_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(reenviados=1, cuerpos_truncados_por_tamano=1))
    assert linea == (
        "vistos=0 reenviados=1 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 cuerpos_truncados_por_tamano=1"
    )


def test_marca_buzon_fallo_ausente_cuando_es_cero() -> None:
    # Every pass that measured its marker fine, and every pass before
    # BUZON-SILENCIO-INFO-GMAIL-GRAPH-1, never had anything to report here.
    linea = linea_resumen(Contadores())
    assert "marca_buzon_fallo" not in linea


def test_marca_buzon_fallo_aparece_cuando_es_1() -> None:
    linea = linea_resumen(Contadores(), marca_buzon_fallo=1)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 marca_buzon_fallo=1"
    )


def test_marca_buzon_fallo_convive_con_los_demas_opcionales_en_ese_orden() -> None:
    linea = linea_resumen(
        Contadores(),
        reintentos=3,
        top=10,
        omitidos_por_error_proveedor=1,
        omitidos_por_fecha_proveedor=2,
        marca_buzon_fallo=1,
    )
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 omitidos_por_error_proveedor=1 "
        "omitidos_por_fecha_proveedor=2 marca_buzon_fallo=1 reintentos=3 top=10"
    )


def test_reintentos_finanzas_ausente_cuando_es_cero() -> None:
    # Every pass before BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AJ, and every
    # pass since where `FinanzasClient` never retried a POST for this
    # source, never had anything to report here -- the line must stay
    # byte-identical to what it always was.
    linea = linea_resumen(Contadores())
    assert "reintentos_finanzas" not in linea


def test_reintentos_finanzas_aparece_cuando_no_es_cero() -> None:
    linea = linea_resumen(Contadores(reenviados=1), reintentos_finanzas=2)
    assert linea == (
        "vistos=0 reenviados=1 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 reintentos_finanzas=2"
    )


def test_reintentos_finanzas_convive_con_reintentos_y_top_en_ese_orden() -> None:
    linea = linea_resumen(Contadores(), reintentos=3, top=10, reintentos_finanzas=2)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 reintentos_finanzas=2 "
        "reintentos=3 top=10"
    )


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AS -- Zoho's own distinct-folders-
# seen and accounts-returned counts, shown ONLY when either is more than 1:
# seeing exactly one of either is the ordinary, boring case for every other
# provider (which never reports these at all, `zoho_carpetas_vistas=0` /
# `zoho_cuentas_totales=0` by default) and for most real Zoho mailboxes too.
# ---------------------------------------------------------------------------


def test_zoho_carpetas_vistas_ausente_cuando_es_cero_o_uno() -> None:
    assert "zoho_carpetas_vistas" not in linea_resumen(Contadores())
    assert "zoho_carpetas_vistas" not in linea_resumen(Contadores(), zoho_carpetas_vistas=1)


def test_zoho_carpetas_vistas_aparece_cuando_es_mas_de_uno() -> None:
    linea = linea_resumen(Contadores(reenviados=2), zoho_carpetas_vistas=2)
    assert linea == (
        "vistos=0 reenviados=2 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 zoho_carpetas_vistas=2"
    )


def test_zoho_cuentas_totales_ausente_cuando_es_cero_o_uno() -> None:
    assert "zoho_cuentas_totales" not in linea_resumen(Contadores())
    assert "zoho_cuentas_totales" not in linea_resumen(Contadores(), zoho_cuentas_totales=1)


def test_zoho_cuentas_totales_aparece_cuando_es_mas_de_uno() -> None:
    linea = linea_resumen(Contadores(), zoho_cuentas_totales=2)
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 zoho_cuentas_totales=2"
    )


def test_zoho_carpetas_vistas_y_cuentas_totales_conviven_con_reintentos() -> None:
    linea = linea_resumen(
        Contadores(), reintentos=3, zoho_carpetas_vistas=2, zoho_cuentas_totales=2
    )
    assert linea == (
        "vistos=0 reenviados=0 duplicados=0 ya_enviados=0 omitidos_por_reglas=0 "
        "omitidos_por_413_422=0 adjuntos_descartados=0 zoho_carpetas_vistas=2 "
        "zoho_cuentas_totales=2 reintentos=3"
    )
