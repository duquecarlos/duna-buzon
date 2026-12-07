from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from duna_buzon import cripto
from duna_buzon.fuentes import (
    FuenteConfig,
    FuenteError,
    FuenteInvalidaError,
    cargar_fuente,
    cuenta_sub_efectiva,
    directorio_fuente,
    fuentes_activas,
    guardar_fuente,
    id_fuente_conectada_efectiva,
    id_fuente_cuenta,
    listar_fuentes,
    listar_fuentes_con_errores,
    migrar_fuente_unica_si_necesario,
)

_CLAVE = base64.b64decode(base64.b64encode(b"\x02" * 32))


def _fuente(**over) -> FuenteConfig:
    base = dict(
        id="hotmail-carlos",
        proveedor="microsoft",
        direccion="carlos@hotmail.com",
        etiqueta="Hotmail",
        token_finanzas_ref="carlos",
        activa=True,
    )
    base.update(over)
    return FuenteConfig(**base)


def test_etiqueta_registro_combina_proveedor_e_id() -> None:
    assert _fuente().etiqueta_registro == "microsoft:hotmail-carlos"


def test_guardar_y_cargar_ida_y_vuelta(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente())
    cargada = cargar_fuente(str(tmp_path), "hotmail-carlos")
    assert cargada == _fuente()


def test_origen_por_defecto_es_local() -> None:
    assert _fuente().origen == "local"


def test_fuente_json_sin_campo_origen_se_lee_como_local(tmp_path: Path) -> None:
    # A `fuente.json` written before BUZON-FUENTES-PULL-1 never had an
    # `origen` key at all -- it must keep meaning exactly what it always
    # meant.
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "microsoft",
                "direccion": "carlos@hotmail.com",
                "etiqueta": "Hotmail",
                "token_finanzas_ref": "carlos",
                "activa": True,
            }
        ),
        encoding="utf-8",
    )
    assert cargar_fuente(str(tmp_path), "hotmail-carlos").origen == "local"


def test_guardar_y_cargar_una_fuente_de_cuenta_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_cuenta = _fuente(
        id="cuenta-abc123", proveedor="google", direccion="carlos@gmail.com", origen="cuenta"
    )
    guardar_fuente(str(tmp_path), fuente_cuenta)
    assert cargar_fuente(str(tmp_path), "cuenta-abc123") == fuente_cuenta


def test_id_fuente_cuenta_antepone_el_prefijo() -> None:
    assert id_fuente_cuenta("abc123") == "cuenta-abc123"


# ---------------------------------------------------------------------------
# `id_fuente_conectada` / `id_fuente_conectada_efectiva` (CUENTA-BUZON-
# FUENTE-ID-ECO-2)
# ---------------------------------------------------------------------------


def test_id_fuente_conectada_por_defecto_es_nulo() -> None:
    assert _fuente().id_fuente_conectada is None


def test_guardar_y_cargar_una_fuente_de_cuenta_con_id_conectada_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_cuenta = _fuente(
        id="cuenta-abc123",
        proveedor="google",
        direccion="carlos@gmail.com",
        origen="cuenta",
        id_fuente_conectada="abc123",
    )
    guardar_fuente(str(tmp_path), fuente_cuenta)
    assert cargar_fuente(str(tmp_path), "cuenta-abc123") == fuente_cuenta


def test_id_fuente_conectada_efectiva_usa_el_campo_cuando_esta_presente() -> None:
    fuente = _fuente(
        id="cuenta-abc123", proveedor="google", origen="cuenta", id_fuente_conectada="abc123"
    )
    assert id_fuente_conectada_efectiva(fuente) == "abc123"


def test_id_fuente_conectada_efectiva_la_recupera_del_prefijo_en_un_fuente_json_legado() -> None:
    # A `fuente.json` written before this slice has no `id_fuente_conectada`
    # key at all -- it must still echo the right id.
    fuente = _fuente(id="cuenta-abc123", proveedor="google", origen="cuenta")
    assert fuente.id_fuente_conectada is None
    assert id_fuente_conectada_efectiva(fuente) == "abc123"


def test_id_fuente_conectada_efectiva_es_nula_para_una_fuente_local() -> None:
    assert id_fuente_conectada_efectiva(_fuente()) is None


# ---------------------------------------------------------------------------
# `servidor_cuentas`/`dominio_api` and the "zoho" provider (BUZON-ZOHO-REST-1)
# ---------------------------------------------------------------------------


def test_servidor_cuentas_y_dominio_api_por_defecto_son_nulos() -> None:
    assert _fuente().servidor_cuentas is None
    assert _fuente().dominio_api is None


def test_guardar_y_cargar_una_fuente_zoho_con_servidor_cuentas_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_zoho = _fuente(
        id="cuenta-zoho1",
        proveedor="zoho",
        direccion="persona@zoho.eu",
        origen="cuenta",
        servidor_cuentas="https://accounts.zoho.eu",
        dominio_api="https://www.zohoapis.eu",
    )
    guardar_fuente(str(tmp_path), fuente_zoho)
    assert cargar_fuente(str(tmp_path), "cuenta-zoho1") == fuente_zoho


def test_fuente_json_sin_servidor_cuentas_se_lee_como_nulo(tmp_path: Path) -> None:
    # Every `fuente.json` written before this slice never had these keys at
    # all -- and every Google/Microsoft/IMAP source never gets them either.
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "microsoft",
                "direccion": "carlos@hotmail.com",
                "etiqueta": "Hotmail",
                "token_finanzas_ref": "carlos",
                "activa": True,
            }
        ),
        encoding="utf-8",
    )
    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    assert fuente.servidor_cuentas is None
    assert fuente.dominio_api is None


def test_cargar_fuente_zoho_con_servidor_cuentas_invalido_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "cuenta-zoho1"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "zoho",
                "direccion": "persona@zoho.eu",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "cuenta",
                "servidor_cuentas": 12345,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "cuenta-zoho1")


def test_guardar_y_cargar_una_fuente_reenvio_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_reenvio = _fuente(
        id="cuenta-reenvio1",
        proveedor="reenvio",
        direccion="abc123@entrada.duna.solutions",
        origen="cuenta",
    )
    guardar_fuente(str(tmp_path), fuente_reenvio)
    assert cargar_fuente(str(tmp_path), "cuenta-reenvio1") == fuente_reenvio


def test_cargar_fuente_reenvio_con_origen_local_se_rechaza(tmp_path: Path) -> None:
    # BUZON-REENVIO-RECEPTOR-1 -- this connector never mints or signs in to
    # a `reenvio` address itself, only Cuenta Duna does.
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "reenvio",
                "direccion": "abc123@entrada.duna.solutions",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "local",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_cargar_fuente_zoho_con_origen_local_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "zoho",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "local",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_cargar_fuente_origen_desconocido_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "microsoft",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "remoto",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_cargar_fuente_google_sin_origen_cuenta_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "google",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "local",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_cargar_fuente_imap_con_origen_cuenta_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "imap",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "origen": "cuenta",
                "host": "imap.zoho.com",
                "port": 993,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_carpetas_por_defecto_es_none() -> None:
    assert _fuente(proveedor="imap", host="imap.zoho.com", port=993).carpetas is None


def test_guardar_y_cargar_fuente_con_carpetas_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_imap = _fuente(
        id="legal-duna",
        proveedor="imap",
        direccion="carlos@duna.solutions",
        host="imap.zoho.com",
        port=993,
        carpetas=("Legal", "Compartidos/Facturas"),
    )
    guardar_fuente(str(tmp_path), fuente_imap)
    assert cargar_fuente(str(tmp_path), "legal-duna") == fuente_imap


def test_fuente_json_sin_campo_carpetas_se_lee_como_none(tmp_path: Path) -> None:
    # Every `fuente.json` written before this slice never had a `carpetas`
    # key at all -- absent must keep meaning exactly what it always meant:
    # every selectable folder.
    ruta = tmp_path / "fuentes" / "legal-duna"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "imap",
                "direccion": "carlos@duna.solutions",
                "etiqueta": "Legal",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "host": "imap.zoho.com",
                "port": 993,
            }
        ),
        encoding="utf-8",
    )
    assert cargar_fuente(str(tmp_path), "legal-duna").carpetas is None


def test_cargar_fuente_carpetas_no_es_lista_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "legal-duna"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "imap",
                "direccion": "carlos@duna.solutions",
                "etiqueta": "Legal",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "host": "imap.zoho.com",
                "port": 993,
                "carpetas": "Legal",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "legal-duna")


# ---------------------------------------------------------------------------
# BUZON-GRAPH-502-1 -- `carpetas` extended to `proveedor == "microsoft"`.
# ---------------------------------------------------------------------------


def test_carpetas_en_microsoft_por_defecto_es_none() -> None:
    assert _fuente().carpetas is None


def test_guardar_y_cargar_fuente_microsoft_con_carpetas_ida_y_vuelta(tmp_path: Path) -> None:
    fuente_microsoft = _fuente(carpetas=("inbox",))
    guardar_fuente(str(tmp_path), fuente_microsoft)
    assert cargar_fuente(str(tmp_path), "hotmail-carlos") == fuente_microsoft


def test_fuente_json_microsoft_sin_campo_carpetas_se_lee_como_none(tmp_path: Path) -> None:
    # Every `fuente.json` for a Microsoft source written before this slice
    # never had a `carpetas` key at all -- absent must keep meaning exactly
    # what it always meant: `/me/messages`, every folder in one call.
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "microsoft",
                "direccion": "carlos@hotmail.com",
                "etiqueta": "Hotmail",
                "token_finanzas_ref": "carlos",
                "activa": True,
            }
        ),
        encoding="utf-8",
    )
    assert cargar_fuente(str(tmp_path), "hotmail-carlos").carpetas is None


def test_cargar_fuente_microsoft_carpetas_vacia_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "microsoft",
                "direccion": "carlos@hotmail.com",
                "etiqueta": "Hotmail",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "carpetas": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "hotmail-carlos")


def test_cargar_fuente_carpetas_vacia_se_rechaza(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "legal-duna"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "imap",
                "direccion": "carlos@duna.solutions",
                "etiqueta": "Legal",
                "token_finanzas_ref": "carlos",
                "activa": True,
                "host": "imap.zoho.com",
                "port": 993,
                "carpetas": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "legal-duna")


def test_archivo_de_fuente_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    guardar_fuente(str(tmp_path), _fuente())
    ruta = tmp_path / "fuentes" / "hotmail-carlos" / "fuente.json"
    assert cripto.modo_octal(ruta) == 0o600


def test_guardar_fuente_asegura_el_directorio_de_la_fuente_en_0700(
    tmp_path: Path, no_es_windows: None
) -> None:
    """A source written only through `guardar_fuente` -- every
    `origen="cuenta"` source, which never calls `entrar` and so never gets
    a `credencial.bin` write to fix the directory after the fact -- must
    not be left at the OS default mode for as long as it exists
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-D)."""
    guardar_fuente(str(tmp_path), _fuente(id="cuenta-abc123", origen="cuenta"))
    directorio = tmp_path / "fuentes" / "cuenta-abc123"
    assert cripto.modo_octal(directorio) == 0o700


def test_cargar_fuente_inexistente(tmp_path: Path) -> None:
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "no-existe")


def test_cargar_fuente_json_invalido(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rota"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text("esto no es json", encoding="utf-8")
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rota")


def test_cargar_fuente_campo_faltante(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "incompleta"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps({"proveedor": "microsoft", "direccion": "a@b.com"}), encoding="utf-8"
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "incompleta")


def test_cargar_fuente_proveedor_desconocido(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "rara"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "proveedor": "pop3",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "rara")


def test_cargar_fuente_id_interno_distinto_del_directorio(tmp_path: Path) -> None:
    ruta = tmp_path / "fuentes" / "hotmail-carlos"
    ruta.mkdir(parents=True)
    (ruta / "fuente.json").write_text(
        json.dumps(
            {
                "id": "otro-id",
                "proveedor": "microsoft",
                "direccion": "a@b.com",
                "etiqueta": "x",
                "token_finanzas_ref": "carlos",
                "activa": True,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "hotmail-carlos")


def test_listar_fuentes_vacio_sin_directorio(tmp_path: Path) -> None:
    assert listar_fuentes(str(tmp_path)) == []


def test_listar_fuentes_ordenadas_por_id(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente(id="z-fuente"))
    guardar_fuente(str(tmp_path), _fuente(id="a-fuente"))
    (tmp_path / "fuentes" / "sin-json").mkdir(parents=True)

    fuentes = listar_fuentes(str(tmp_path))
    assert [f.id for f in fuentes] == ["a-fuente", "z-fuente"]


def test_listar_fuentes_una_fuente_rota_no_aborta_el_resto(tmp_path: Path) -> None:
    # BUZON-FUENTES-LISTAR-RESILIENTE-1 -- one bad `fuente.json` used to
    # make `listar_fuentes` raise and abort the whole listing.
    guardar_fuente(str(tmp_path), _fuente(id="a-sana"))
    guardar_fuente(str(tmp_path), _fuente(id="z-sana"))
    ruta_rota = tmp_path / "fuentes" / "b-rota"
    ruta_rota.mkdir(parents=True)
    (ruta_rota / "fuente.json").write_text(
        json.dumps({"proveedor": "microsoft", "direccion": "a@b.com"}), encoding="utf-8"
    )

    fuentes = listar_fuentes(str(tmp_path))
    assert [f.id for f in fuentes] == ["a-sana", "z-sana"]


def test_listar_fuentes_con_errores_reporta_id_y_motivo_sin_contenido(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente(id="a-sana"))
    ruta_rota = tmp_path / "fuentes" / "b-rota"
    ruta_rota.mkdir(parents=True)
    (ruta_rota / "fuente.json").write_text(
        json.dumps({"proveedor": "microsoft", "direccion": "a@b.com"}), encoding="utf-8"
    )

    fuentes, errores = listar_fuentes_con_errores(str(tmp_path))
    assert [f.id for f in fuentes] == ["a-sana"]
    assert errores == [
        FuenteError(id="b-rota", motivo="fuente.json for 'b-rota' is missing required field: etiqueta")
    ]


def test_listar_fuentes_con_errores_sin_nada_roto(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente(id="a-sana"))
    fuentes, errores = listar_fuentes_con_errores(str(tmp_path))
    assert [f.id for f in fuentes] == ["a-sana"]
    assert errores == []


def test_fuentes_activas_filtra_las_inactivas(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente(id="activa", activa=True))
    guardar_fuente(str(tmp_path), _fuente(id="inactiva", activa=False))

    activas = fuentes_activas(str(tmp_path))
    assert [f.id for f in activas] == ["activa"]


# ---------------------------------------------------------------------------
# Migration from the single-mailbox layout
# ---------------------------------------------------------------------------


def test_migracion_no_hace_nada_sin_nada_legado(tmp_path: Path) -> None:
    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is False
    assert listar_fuentes(str(tmp_path)) == []


def test_migracion_no_hace_nada_si_fuentes_ya_existe(tmp_path: Path) -> None:
    guardar_fuente(str(tmp_path), _fuente(id="ya-migrada"))
    (tmp_path / "cursor.json").write_text('{"cursor": "2026-01-01T00:00:00+00:00"}', encoding="utf-8")

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is False
    # The legacy file is left untouched -- migration never runs once
    # `fuentes/` exists, so it never even looks at it.
    assert (tmp_path / "cursor.json").is_file()
    assert [f.id for f in listar_fuentes(str(tmp_path))] == ["ya-migrada"]


def test_migracion_preserva_el_cursor_exacto(tmp_path: Path) -> None:
    (tmp_path / "cursor.json").write_text('{"cursor": "2026-03-01T10:30:00+00:00"}', encoding="utf-8")
    (tmp_path / "reglas.json").write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": []}',
        encoding="utf-8",
    )
    (tmp_path / "estado.json").write_bytes(b"vistos=3 reenviados=2")

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is True

    destino = directorio_fuente(str(tmp_path), "hotmail-carlos")
    assert json.loads((destino / "cursor.json").read_text())["cursor"] == "2026-03-01T10:30:00+00:00"
    assert json.loads((destino / "reglas.json").read_text())["remitentes"] == ["a@b.com"]
    assert (destino / "estado.json").read_bytes() == b"vistos=3 reenviados=2"

    # Nothing legacy is left behind at the root.
    assert not (tmp_path / "cursor.json").exists()
    assert not (tmp_path / "reglas.json").exists()
    assert not (tmp_path / "estado.json").exists()

    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    assert fuente.proveedor == "microsoft"
    assert fuente.activa is True


def test_migracion_es_idempotente(tmp_path: Path) -> None:
    (tmp_path / "cursor.json").write_text('{"cursor": "2026-03-01T10:30:00+00:00"}', encoding="utf-8")

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is True
    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is False

    destino = directorio_fuente(str(tmp_path), "hotmail-carlos")
    assert json.loads((destino / "cursor.json").read_text())["cursor"] == "2026-03-01T10:30:00+00:00"


def test_migracion_recupera_la_direccion_de_la_cache_msal(tmp_path: Path) -> None:
    contenido_cache = json.dumps(
        {"Account": {"clave-1": {"username": "carlos@hotmail.com", "home_account_id": "x"}}}
    ).encode("utf-8")
    (tmp_path / "cache.bin").write_bytes(cripto.cifrar(contenido_cache, _CLAVE))

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is True

    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    assert fuente.direccion == "carlos@hotmail.com"

    destino = directorio_fuente(str(tmp_path), "hotmail-carlos")
    descifrado = cripto.descifrar((destino / "credencial.bin").read_bytes(), _CLAVE)
    assert descifrado == contenido_cache
    assert not (tmp_path / "cache.bin").exists()


def test_migracion_con_clave_equivocada_no_falla_direccion_vacia(tmp_path: Path) -> None:
    otra_clave = bytes((b + 1) % 256 for b in _CLAVE)
    (tmp_path / "cache.bin").write_bytes(cripto.cifrar(b"{}", otra_clave))

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is True

    fuente = cargar_fuente(str(tmp_path), "hotmail-carlos")
    assert fuente.direccion == ""
    # The ciphertext still moved -- migration never loses the credential,
    # even when it cannot read an address out of it under this key.
    destino = directorio_fuente(str(tmp_path), "hotmail-carlos")
    assert (destino / "credencial.bin").is_file()
    assert not (tmp_path / "cache.bin").exists()


def test_migracion_solo_con_reglas_json(tmp_path: Path) -> None:
    # A fresh install where the operator wrote reglas.json by hand but
    # nobody has run `entrar` yet -- still migrates, with no credential to
    # carry.
    (tmp_path / "reglas.json").write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": [], "palabras": []}',
        encoding="utf-8",
    )

    assert migrar_fuente_unica_si_necesario(str(tmp_path), _CLAVE) is True
    destino = directorio_fuente(str(tmp_path), "hotmail-carlos")
    assert (destino / "reglas.json").is_file()
    assert not (destino / "credencial.bin").exists()


# ---------------------------------------------------------------------------
# `cuenta_sub` / `cuenta_sub_efectiva` (BUZON-VARIAS-PERSONAS-1) -- whose
# person a Cuenta-origin source belongs to.
# ---------------------------------------------------------------------------


def test_cuenta_sub_ausente_para_una_fuente_local() -> None:
    assert cuenta_sub_efectiva(_fuente(origen="local")) is None


def test_cuenta_sub_se_guarda_y_se_carga(tmp_path: Path) -> None:
    guardar_fuente(
        str(tmp_path),
        _fuente(
            id="cuenta-abc",
            proveedor="google",
            direccion="x@gmail.com",
            origen="cuenta",
            token_finanzas_ref="sub-persona-b",
            cuenta_sub="sub-persona-b",
        ),
    )
    fuente = cargar_fuente(str(tmp_path), "cuenta-abc")
    assert fuente.cuenta_sub == "sub-persona-b"
    assert cuenta_sub_efectiva(fuente) == "sub-persona-b"


def test_cuenta_sub_ausente_cae_al_token_finanzas_ref(tmp_path: Path) -> None:
    """A `fuente.json` written before this slice has no `cuenta_sub` key at
    all -- `cuenta_sub_efectiva` recovers the same value from
    `token_finanzas_ref`, which `cli._pull_fuentes_cuenta` has always set
    to the owning person's own sub for an `origen == "cuenta"` source."""
    ruta_fuentes = tmp_path / "fuentes" / "cuenta-xyz"
    ruta_fuentes.mkdir(parents=True)
    (ruta_fuentes / "fuente.json").write_text(
        json.dumps(
            {
                "id": "cuenta-xyz",
                "proveedor": "google",
                "direccion": "x@gmail.com",
                "etiqueta": "x@gmail.com",
                "token_finanzas_ref": "sub-carlos",
                "activa": True,
                "origen": "cuenta",
            }
        ),
        encoding="utf-8",
    )
    fuente = cargar_fuente(str(tmp_path), "cuenta-xyz")
    assert fuente.cuenta_sub is None
    assert cuenta_sub_efectiva(fuente) == "sub-carlos"


def test_cuenta_sub_invalido_se_rechaza(tmp_path: Path) -> None:
    ruta_fuentes = tmp_path / "fuentes" / "cuenta-xyz"
    ruta_fuentes.mkdir(parents=True)
    (ruta_fuentes / "fuente.json").write_text(
        json.dumps(
            {
                "id": "cuenta-xyz",
                "proveedor": "google",
                "direccion": "x@gmail.com",
                "etiqueta": "x@gmail.com",
                "token_finanzas_ref": "sub-carlos",
                "activa": True,
                "origen": "cuenta",
                "cuenta_sub": 123,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FuenteInvalidaError):
        cargar_fuente(str(tmp_path), "cuenta-xyz")
