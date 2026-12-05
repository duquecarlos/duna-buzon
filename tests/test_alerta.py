from __future__ import annotations

import datetime
from pathlib import Path

from duna_buzon import alerta


def test_cargar_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_auth_fallando_desde(str(tmp_path)) is None


def test_marcar_escribe_el_momento(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_auth_fallando(str(tmp_path), momento)
    assert alerta.cargar_auth_fallando_desde(str(tmp_path)) == momento


def test_marcar_dos_veces_conserva_el_primer_momento(tmp_path: Path) -> None:
    primero = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 11, 20, 20, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_auth_fallando(str(tmp_path), primero)
    alerta.marcar_auth_fallando(str(tmp_path), segundo)
    assert alerta.cargar_auth_fallando_desde(str(tmp_path)) == primero


def test_limpiar_borra_el_marcador(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_auth_fallando(str(tmp_path), momento)
    alerta.limpiar_auth_fallando(str(tmp_path))
    assert alerta.cargar_auth_fallando_desde(str(tmp_path)) is None


def test_limpiar_sin_marcador_no_falla(tmp_path: Path) -> None:
    alerta.limpiar_auth_fallando(str(tmp_path))
    assert alerta.cargar_auth_fallando_desde(str(tmp_path)) is None


# ---------------------------------------------------------------------------
# BUZON-ALERTA-SILENCIO-1 -- `ultimo_visto_en`, a separate marker from the
# auth one above: no "clear" step, since every pass that sees mail simply
# moves it forward to that pass's own moment.
# ---------------------------------------------------------------------------


def test_cargar_ultimo_visto_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_ultimo_visto_en(str(tmp_path)) is None


def test_marcar_ultimo_visto_escribe_el_momento(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_ultimo_visto(str(tmp_path), momento)
    assert alerta.cargar_ultimo_visto_en(str(tmp_path)) == momento


def test_marcar_ultimo_visto_dos_veces_conserva_el_segundo_momento(tmp_path: Path) -> None:
    # Unlike `marcar_auth_fallando`'s own set-once marker, this one tracks
    # the LATEST sighting -- every call moves it forward.
    primero = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 11, 20, 20, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_ultimo_visto(str(tmp_path), primero)
    alerta.marcar_ultimo_visto(str(tmp_path), segundo)
    assert alerta.cargar_ultimo_visto_en(str(tmp_path)) == segundo


# ---------------------------------------------------------------------------
# BUZON-CARPETAS-CONTEO-1 -- `primera_pasada_en`: set once, on the FIRST
# pass this connector ever attempted for a source, the silence alert's own
# fallback for a source that has NEVER once seen mail.
# ---------------------------------------------------------------------------


def test_cargar_primera_pasada_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_primera_pasada_en(str(tmp_path)) is None


def test_marcar_primera_pasada_escribe_el_momento(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_primera_pasada(str(tmp_path), momento)
    assert alerta.cargar_primera_pasada_en(str(tmp_path)) == momento


def test_marcar_primera_pasada_dos_veces_conserva_el_primer_momento(tmp_path: Path) -> None:
    # Set once -- unlike `marcar_ultimo_visto`'s own latest-sighting
    # marker, every later pass is a no-op so this always names when this
    # connector FIRST started watching the source.
    primero = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 11, 20, 20, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_primera_pasada(str(tmp_path), primero)
    alerta.marcar_primera_pasada(str(tmp_path), segundo)
    assert alerta.cargar_primera_pasada_en(str(tmp_path)) == primero


# ---------------------------------------------------------------------------
# BUZON-SILENCIO-SIN-CORREO-NUEVO-1 -- `carpetas_actual`/`carpetas_base`:
# each a `{carpeta: uidnext}` map, `actual` always overwritten,
# `base` overwritten only when the caller (`cli.py`) decides the window
# has restarted.
# ---------------------------------------------------------------------------


def test_cargar_carpetas_actual_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_carpetas_actual(str(tmp_path)) is None


def test_marcar_carpetas_actual_escribe_el_mapa(tmp_path: Path) -> None:
    alerta.marcar_carpetas_actual(str(tmp_path), {"INBOX": 36, "Newsletter": 2})
    assert alerta.cargar_carpetas_actual(str(tmp_path)) == {"INBOX": 36, "Newsletter": 2}


def test_marcar_carpetas_actual_dos_veces_conserva_el_segundo_mapa(tmp_path: Path) -> None:
    alerta.marcar_carpetas_actual(str(tmp_path), {"INBOX": 36})
    alerta.marcar_carpetas_actual(str(tmp_path), {"INBOX": 40})
    assert alerta.cargar_carpetas_actual(str(tmp_path)) == {"INBOX": 40}


def test_borrar_carpetas_actual_sin_marcador_no_falla(tmp_path: Path) -> None:
    alerta.borrar_carpetas_actual(str(tmp_path))
    assert alerta.cargar_carpetas_actual(str(tmp_path)) is None


def test_borrar_carpetas_actual_quita_el_marcador_existente(tmp_path: Path) -> None:
    alerta.marcar_carpetas_actual(str(tmp_path), {"INBOX": 36})
    alerta.borrar_carpetas_actual(str(tmp_path))
    assert alerta.cargar_carpetas_actual(str(tmp_path)) is None


def test_cargar_carpetas_base_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_carpetas_base(str(tmp_path)) is None


def test_marcar_carpetas_base_escribe_el_mapa(tmp_path: Path) -> None:
    alerta.marcar_carpetas_base(str(tmp_path), {"INBOX": 36, "Newsletter": 2})
    assert alerta.cargar_carpetas_base(str(tmp_path)) == {"INBOX": 36, "Newsletter": 2}


def test_marcar_carpetas_base_dos_veces_conserva_el_segundo_mapa(tmp_path: Path) -> None:
    # Unlike `marcar_primera_pasada`'s own set-once marker, this function
    # always overwrites -- it is the CALLER's job to decide when that
    # should happen, never this one's.
    alerta.marcar_carpetas_base(str(tmp_path), {"INBOX": 36})
    alerta.marcar_carpetas_base(str(tmp_path), {"INBOX": 40})
    assert alerta.cargar_carpetas_base(str(tmp_path)) == {"INBOX": 40}


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AG -- `aislados_consecutivos`: the
# number of consecutive passes, ending with the most recent one, where this
# source's provider isolated at least one message. `0` and "never written"
# read identically (absent).
# ---------------------------------------------------------------------------


def test_cargar_aislados_consecutivos_sin_marcador_es_cero(tmp_path: Path) -> None:
    assert alerta.cargar_aislados_consecutivos(str(tmp_path)) == 0


def test_marcar_aislados_consecutivos_escribe_el_numero(tmp_path: Path) -> None:
    alerta.marcar_aislados_consecutivos(str(tmp_path), 2)
    assert alerta.cargar_aislados_consecutivos(str(tmp_path)) == 2


def test_marcar_aislados_consecutivos_dos_veces_conserva_el_segundo_numero(tmp_path: Path) -> None:
    alerta.marcar_aislados_consecutivos(str(tmp_path), 1)
    alerta.marcar_aislados_consecutivos(str(tmp_path), 2)
    assert alerta.cargar_aislados_consecutivos(str(tmp_path)) == 2


def test_marcar_aislados_consecutivos_con_cero_borra_el_marcador(tmp_path: Path) -> None:
    alerta.marcar_aislados_consecutivos(str(tmp_path), 3)
    alerta.marcar_aislados_consecutivos(str(tmp_path), 0)
    assert alerta.cargar_aislados_consecutivos(str(tmp_path)) == 0
    assert not (tmp_path / "aislados.json").is_file()


def test_marcar_aislados_consecutivos_cero_sin_marcador_no_falla(tmp_path: Path) -> None:
    alerta.marcar_aislados_consecutivos(str(tmp_path), 0)
    assert alerta.cargar_aislados_consecutivos(str(tmp_path)) == 0


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AO -- `mensajes_aislados`: the
# streak per message IDENTITY, fixing `aislados_consecutivos` above's own
# conflation of "any message isolated this pass" with "the SAME one, every
# pass".
# ---------------------------------------------------------------------------


def test_cargar_mensajes_aislados_sin_marcador_es_vacio(tmp_path: Path) -> None:
    assert alerta.cargar_mensajes_aislados(str(tmp_path)) == {}


def test_marcar_mensajes_aislados_la_misma_id_cada_pasada_acumula_la_racha(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    rachas = alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    assert rachas == {"msg-1": 3}
    assert alerta.cargar_mensajes_aislados(str(tmp_path)) == {"msg-1": 3}


def test_marcar_mensajes_aislados_una_id_distinta_cada_pasada_nunca_acumula(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-2"])
    rachas = alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-3"])
    # Each one is its own id -- a recovered id drops straight back to 0
    # rather than ever accumulating with a DIFFERENT one (it is still kept
    # around, at 0, until `LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO` passes
    # unseen -- see the bounding tests below).
    assert rachas["msg-3"] == 1
    assert max(rachas.values()) == 1


def test_marcar_mensajes_aislados_recuperada_vuelve_a_cero_de_inmediato(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    rachas = alerta.marcar_mensajes_aislados(str(tmp_path), [])
    assert rachas == {"msg-1": 0}
    assert alerta.cargar_mensajes_aislados(str(tmp_path)) == {"msg-1": 0}


def test_marcar_mensajes_aislados_dos_ids_a_la_vez_cada_una_su_propia_racha(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1", "msg-2"])
    rachas = alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    assert rachas == {"msg-1": 2, "msg-2": 0}


def test_marcar_mensajes_aislados_sin_nada_nunca_escribe_marcador(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), [])
    assert alerta.cargar_mensajes_aislados(str(tmp_path)) == {}
    assert not (tmp_path / "mensajes_aislados.json").is_file()


def test_marcar_mensajes_aislados_acotado_descarta_tras_el_limite(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    rachas: dict[str, int] = {}
    for _ in range(alerta.LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO):
        rachas = alerta.marcar_mensajes_aislados(str(tmp_path), [])
    assert "msg-1" not in rachas
    assert alerta.cargar_mensajes_aislados(str(tmp_path)) == {}


def test_marcar_mensajes_aislados_sigue_acotado_justo_antes_del_limite(tmp_path: Path) -> None:
    alerta.marcar_mensajes_aislados(str(tmp_path), ["msg-1"])
    rachas: dict[str, int] = {}
    for _ in range(alerta.LIMITE_PASADAS_SIN_VER_MENSAJE_AISLADO - 1):
        rachas = alerta.marcar_mensajes_aislados(str(tmp_path), [])
    assert rachas == {"msg-1": 0}


# ---------------------------------------------------------------------------
# BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AH -- `finanzas_transitorio_
# consecutivas`: the number of consecutive passes, ending with the most
# recent one, where this source's own pass stopped specifically on the SAME
# Finanzas transient condition. `0` and "never written" read identically
# (absent).
# ---------------------------------------------------------------------------


def test_cargar_finanzas_transitorio_consecutivas_sin_marcador_es_cero(tmp_path: Path) -> None:
    assert alerta.cargar_finanzas_transitorio_consecutivas(str(tmp_path)) == 0


def test_marcar_finanzas_transitorio_consecutivas_escribe_el_numero(tmp_path: Path) -> None:
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 2)
    assert alerta.cargar_finanzas_transitorio_consecutivas(str(tmp_path)) == 2


def test_marcar_finanzas_transitorio_consecutivas_dos_veces_conserva_el_segundo_numero(
    tmp_path: Path,
) -> None:
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 1)
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 2)
    assert alerta.cargar_finanzas_transitorio_consecutivas(str(tmp_path)) == 2


def test_marcar_finanzas_transitorio_consecutivas_con_cero_borra_el_marcador(tmp_path: Path) -> None:
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 3)
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 0)
    assert alerta.cargar_finanzas_transitorio_consecutivas(str(tmp_path)) == 0
    assert not (tmp_path / "finanzas_transitorio.json").is_file()


def test_marcar_finanzas_transitorio_consecutivas_cero_sin_marcador_no_falla(tmp_path: Path) -> None:
    alerta.marcar_finanzas_transitorio_consecutivas(str(tmp_path), 0)


# ---------------------------------------------------------------------------
# BUZON-REENVIO-TOKEN-REVOCADO-LIMPIEZA-1 -- `revocada_desde`, set-once like
# `auth_fallando_desde` above.
# ---------------------------------------------------------------------------


def test_cargar_revocada_sin_marcador_es_none(tmp_path: Path) -> None:
    assert alerta.cargar_revocada_desde(str(tmp_path)) is None


def test_marcar_revocada_escribe_el_momento(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_revocada(str(tmp_path), momento)
    assert alerta.cargar_revocada_desde(str(tmp_path)) == momento


def test_marcar_revocada_dos_veces_conserva_el_primer_momento(tmp_path: Path) -> None:
    primero = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    segundo = datetime.datetime(2026, 11, 20, 20, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_revocada(str(tmp_path), primero)
    alerta.marcar_revocada(str(tmp_path), segundo)
    assert alerta.cargar_revocada_desde(str(tmp_path)) == primero


def test_limpiar_revocada_borra_el_marcador(tmp_path: Path) -> None:
    momento = datetime.datetime(2026, 11, 20, 8, 0, 0, tzinfo=datetime.UTC)
    alerta.marcar_revocada(str(tmp_path), momento)
    alerta.limpiar_revocada(str(tmp_path))
    assert alerta.cargar_revocada_desde(str(tmp_path)) is None


def test_limpiar_revocada_sin_marcador_no_falla(tmp_path: Path) -> None:
    alerta.limpiar_revocada(str(tmp_path))
    assert alerta.cargar_revocada_desde(str(tmp_path)) is None
    assert alerta.cargar_finanzas_transitorio_consecutivas(str(tmp_path)) == 0
