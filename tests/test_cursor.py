from __future__ import annotations

import datetime
from pathlib import Path

from duna_buzon import cursor


def test_sin_archivo_usa_el_valor_inicial(tmp_path: Path) -> None:
    inicial = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    assert cursor.cargar_cursor(str(tmp_path), valor_inicial=inicial) == inicial


def test_guardar_y_cargar_ida_y_vuelta(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, 10, 30, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), momento)
    cargado = cursor.cargar_cursor(str(tmp_path), valor_inicial=datetime.datetime(2000, 1, 1))
    assert cargado == momento


def test_archivo_de_cursor_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    momento = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), momento)
    ruta = tmp_path / cursor.NOMBRE_ARCHIVO
    assert cripto.modo_octal(ruta) == 0o600


def test_el_solape_es_de_diez_minutos() -> None:
    assert cursor.SOLAPE == datetime.timedelta(minutes=10)


def test_guardar_cursor_no_deja_archivo_tmp(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), momento)
    nombres = [p.name for p in tmp_path.iterdir()]
    assert cursor.NOMBRE_ARCHIVO in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_guardar_cursor_sobreescribe_sin_dejar_tmp(tmp_path: Path) -> None:
    primero = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), primero)
    cursor.guardar_cursor(str(tmp_path), segundo)
    cargado = cursor.cargar_cursor(str(tmp_path), valor_inicial=datetime.datetime(2000, 1, 1))
    assert cargado == segundo
    nombres = [p.name for p in tmp_path.iterdir()]
    assert not any(n.endswith(".tmp") for n in nombres)


def test_guardar_cursor_proveedor_no_deja_archivo_tmp(tmp_path: Path) -> None:
    cursor.guardar_cursor_proveedor(str(tmp_path), "123:456")
    nombres = [p.name for p in tmp_path.iterdir()]
    assert cursor.NOMBRE_ARCHIVO_PROVEEDOR in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_guardar_cursor_proveedor_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    cursor.guardar_cursor_proveedor(str(tmp_path), "123:456")
    ruta = tmp_path / cursor.NOMBRE_ARCHIVO_PROVEEDOR
    assert cripto.modo_octal(ruta) == 0o600


def test_guardar_cursor_atomico_ida_y_vuelta(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, 10, 30, tzinfo=datetime.UTC)
    cursor.guardar_cursor_atomico(str(tmp_path), momento)
    cargado = cursor.cargar_cursor(str(tmp_path), valor_inicial=datetime.datetime(2000, 1, 1))
    assert cargado == momento


def test_guardar_cursor_atomico_no_deja_archivo_tmp(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor_atomico(str(tmp_path), momento)
    nombres = [p.name for p in tmp_path.iterdir()]
    assert cursor.NOMBRE_ARCHIVO in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_guardar_cursor_atomico_sobreescribe_un_cursor_existente(tmp_path: Path) -> None:
    primero = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), primero)
    cursor.guardar_cursor_atomico(str(tmp_path), segundo)
    cargado = cursor.cargar_cursor(str(tmp_path), valor_inicial=datetime.datetime(2000, 1, 1))
    assert cargado == segundo


def test_guardar_cursor_atomico_archivo_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    momento = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor_atomico(str(tmp_path), momento)
    ruta = tmp_path / cursor.NOMBRE_ARCHIVO
    assert cripto.modo_octal(ruta) == 0o600


def test_guardar_cursor_una_escritura_interrumpida_deja_el_cursor_anterior_intacto(
    tmp_path: Path, monkeypatch
) -> None:
    primero = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), primero)

    def _reemplazo_que_falla(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full, simulated")

    monkeypatch.setattr(cursor.os, "replace", _reemplazo_que_falla)
    segundo = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)
    try:
        cursor.guardar_cursor(str(tmp_path), segundo)
    except OSError:
        pass

    # The old cursor is exactly as it was -- never truncated, never
    # half-written -- and no leftover temp file survives the failure.
    cargado = cursor.cargar_cursor(str(tmp_path), valor_inicial=datetime.datetime(2000, 1, 1))
    assert cargado == primero
    nombres = [p.name for p in tmp_path.iterdir()]
    assert not any(n.endswith(".tmp") for n in nombres)


def test_borrar_cursor_proveedor_sin_archivo_no_falla(tmp_path: Path) -> None:
    cursor.borrar_cursor_proveedor(str(tmp_path))  # no-op, never raises
    assert cursor.cargar_cursor_proveedor(str(tmp_path)) is None


def test_borrar_cursor_proveedor_quita_el_archivo_existente(tmp_path: Path) -> None:
    cursor.guardar_cursor_proveedor(str(tmp_path), "123:456")
    assert cursor.cargar_cursor_proveedor(str(tmp_path)) == "123:456"
    cursor.borrar_cursor_proveedor(str(tmp_path))
    assert cursor.cargar_cursor_proveedor(str(tmp_path)) is None
    assert not (tmp_path / cursor.NOMBRE_ARCHIVO_PROVEEDOR).exists()


# ---------------------------------------------------------------------------
# BUZON-ZOHO-IDENTIDAD-DE-CONTENIDO-1 -- the fixed, one-time migration
# boundary for a Zoho source switching its `id_externo` onto the content
# hash.
# ---------------------------------------------------------------------------


def test_corte_identidad_zoho_sin_archivo_es_none(tmp_path: Path) -> None:
    assert cursor.cargar_corte_identidad_zoho(str(tmp_path)) is None


def test_corte_identidad_zoho_guardar_y_cargar_ida_y_vuelta(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.UTC)
    cursor.guardar_corte_identidad_zoho(str(tmp_path), momento)
    assert cursor.cargar_corte_identidad_zoho(str(tmp_path)) == momento


def test_corte_identidad_zoho_una_segunda_escritura_sobreescribe(tmp_path: Path) -> None:
    """Round-trip only -- the ONE-TIME rule (`cli.py` never calling this a
    second time for the same source) is this module's caller's own
    contract, not something `guardar_corte_identidad_zoho` enforces
    itself, exactly like `guardar_cursor`."""
    primero = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 12, 5, 9, 0, tzinfo=datetime.UTC)
    cursor.guardar_corte_identidad_zoho(str(tmp_path), primero)
    cursor.guardar_corte_identidad_zoho(str(tmp_path), segundo)
    assert cursor.cargar_corte_identidad_zoho(str(tmp_path)) == segundo


def test_corte_identidad_zoho_archivo_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    from duna_buzon import cripto

    momento = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.UTC)
    cursor.guardar_corte_identidad_zoho(str(tmp_path), momento)
    ruta = tmp_path / cursor.NOMBRE_ARCHIVO_CORTE_IDENTIDAD_ZOHO
    assert cripto.modo_octal(ruta) == 0o600


def test_corte_identidad_zoho_no_deja_archivo_tmp(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 12, 4, 9, 0, tzinfo=datetime.UTC)
    cursor.guardar_corte_identidad_zoho(str(tmp_path), momento)
    nombres = [p.name for p in tmp_path.iterdir()]
    assert cursor.NOMBRE_ARCHIVO_CORTE_IDENTIDAD_ZOHO in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


# ---------------------------------------------------------------------------
# BUZON-RELEE-ULTIMO-1 -- `ids_ventana`, an additive field alongside
# `cursor` in the SAME `cursor.json`: the raw provider ids a pass already
# finished, kept only as long as their own `recibido_en` is still within
# reach of a future overlap query (`cursor - SOLAPE`) -- anything older is
# pruned on write, since no future pass's own `$filter` can ever re-list it
# again.
# ---------------------------------------------------------------------------


def test_sin_ids_ventana_cargar_ids_ventana_es_vacio(tmp_path: Path) -> None:
    assert cursor.cargar_ids_ventana(str(tmp_path)) == {}


def test_guardar_cursor_sin_ids_ventana_no_escribe_ninguno(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), momento)
    assert cursor.cargar_ids_ventana(str(tmp_path)) == {}


def test_guardar_cursor_con_ids_ventana_ida_y_vuelta(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    ids = {
        "m1": momento,
        "m2": momento - datetime.timedelta(minutes=5),
    }
    cursor.guardar_cursor(str(tmp_path), momento, ids)
    assert cursor.cargar_ids_ventana(str(tmp_path)) == ids


def test_guardar_cursor_poda_los_ids_fuera_de_la_ventana_de_solape(tmp_path: Path) -> None:
    """An id whose own `recibido_en` is already older than `momento - SOLAPE`
    can never be re-listed by a future pass's own overlap query, so it is
    dropped on write rather than kept forever."""
    momento = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    ids = {
        "dentro": momento - datetime.timedelta(minutes=9),
        "en_el_borde": momento - cursor.SOLAPE,
        "fuera": momento - datetime.timedelta(minutes=11),
    }
    cursor.guardar_cursor(str(tmp_path), momento, ids)
    recargados = cursor.cargar_ids_ventana(str(tmp_path))
    assert recargados == {
        "dentro": momento - datetime.timedelta(minutes=9),
        "en_el_borde": momento - cursor.SOLAPE,
    }


def test_guardar_cursor_atomico_con_ids_ventana_ida_y_vuelta(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    ids = {"m1": momento}
    cursor.guardar_cursor_atomico(str(tmp_path), momento, ids)
    assert cursor.cargar_ids_ventana(str(tmp_path)) == ids


def test_guardar_cursor_sin_ids_ventana_despues_de_uno_con_ids_los_limpia(tmp_path: Path) -> None:
    """`rebobinar-cursor --aplicar` calls `guardar_cursor_atomico` with no
    `ids_ventana` at all -- a rewind must forget this memory, not carry it
    forward onto a cursor it no longer matches."""
    primero = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    cursor.guardar_cursor(str(tmp_path), primero, {"m1": primero})
    assert cursor.cargar_ids_ventana(str(tmp_path)) != {}

    segundo = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
    cursor.guardar_cursor_atomico(str(tmp_path), segundo)
    assert cursor.cargar_ids_ventana(str(tmp_path)) == {}
