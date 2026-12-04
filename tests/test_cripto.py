from __future__ import annotations

import os
from pathlib import Path

import pytest

from duna_buzon import cripto

_CLAVE_A = b"\x01" * 32
_CLAVE_B = b"\x02" * 32


def test_cifrar_descifrar_ida_y_vuelta() -> None:
    datos = b"contenido secreto de prueba"
    cifrado = cripto.cifrar(datos, _CLAVE_A)
    assert cripto.descifrar(cifrado, _CLAVE_A) == datos


def test_cada_escritura_usa_un_nonce_distinto() -> None:
    datos = b"los mismos datos claros"
    primero = cripto.cifrar(datos, _CLAVE_A)
    segundo = cripto.cifrar(datos, _CLAVE_A)
    assert primero != segundo
    assert primero[:12] != segundo[:12]


def test_clave_equivocada_es_rechazada() -> None:
    cifrado = cripto.cifrar(b"datos", _CLAVE_A)
    with pytest.raises(cripto.ClaveInvalidaError):
        cripto.descifrar(cifrado, _CLAVE_B)


def test_directorio_de_datos_es_modo_0700(tmp_path: Path, no_es_windows: None) -> None:
    directorio = tmp_path / "datos"
    cripto.asegurar_directorio_datos(directorio)
    assert cripto.modo_octal(directorio) == 0o700


def test_archivo_sensible_es_modo_0600(tmp_path: Path, no_es_windows: None) -> None:
    ruta = tmp_path / "datos" / "secreto.bin"
    cripto.escribir_archivo_sensible(ruta, b"contenido")
    assert cripto.modo_octal(ruta) == 0o600
    assert ruta.read_bytes() == b"contenido"


def test_archivo_sensible_nunca_tiene_una_ventana_con_modo_amplio(
    tmp_path: Path, no_es_windows: None
) -> None:
    # The file is created O_CREAT with the final mode already, never
    # chmod'd open-then-narrow.
    ruta = tmp_path / "datos" / "secreto.bin"
    descriptor_original = os.open

    modos_vistos: list[int] = []

    def open_instrumentado(ruta_arg, flags, mode=0o777):  # type: ignore[no-untyped-def]
        resultado = descriptor_original(ruta_arg, flags, mode)
        modos_vistos.append(mode)
        return resultado

    os.open = open_instrumentado  # type: ignore[assignment]
    try:
        cripto.escribir_archivo_sensible(ruta, b"x")
    finally:
        os.open = descriptor_original  # type: ignore[assignment]

    assert modos_vistos == [0o600]


def test_archivo_sensible_no_deja_archivo_tmp(tmp_path: Path) -> None:
    ruta = tmp_path / "datos" / "secreto.bin"
    cripto.escribir_archivo_sensible(ruta, b"contenido")
    nombres = [p.name for p in ruta.parent.iterdir()]
    assert ruta.name in nombres
    assert not any(n.endswith(".tmp") for n in nombres)


def test_archivo_sensible_sobrescribe_sin_dejar_tmp(tmp_path: Path) -> None:
    ruta = tmp_path / "datos" / "secreto.bin"
    cripto.escribir_archivo_sensible(ruta, b"primero")
    cripto.escribir_archivo_sensible(ruta, b"segundo")
    assert ruta.read_bytes() == b"segundo"
    nombres = [p.name for p in ruta.parent.iterdir()]
    assert not any(n.endswith(".tmp") for n in nombres)


def test_archivo_sensible_una_escritura_interrumpida_deja_el_archivo_anterior_intacto(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-K -- the one property this
    # slice exists to prove: a process killed mid-write (systemd's own
    # `TimeoutStartSec`, the OOM killer, a crash) must never leave a
    # token/credential/alert marker file truncated or half-written.
    ruta = tmp_path / "datos" / "secreto.bin"
    cripto.escribir_archivo_sensible(ruta, b"primero")

    def _reemplazo_que_falla(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk full, simulated")

    monkeypatch.setattr(cripto.os, "replace", _reemplazo_que_falla)
    try:
        cripto.escribir_archivo_sensible(ruta, b"segundo")
    except OSError:
        pass

    assert ruta.read_bytes() == b"primero"
    nombres = [p.name for p in ruta.parent.iterdir()]
    assert not any(n.endswith(".tmp") for n in nombres)


def _preparar_arbol_suelto(directorio_datos: Path) -> tuple[Path, Path, Path, Path]:
    """A data directory, its `fuentes/` subdirectory, one source directory
    under it, and one file inside -- all left at loose OS-default-ish
    modes, the shape `reparar_permisos_datos` is meant to repair."""
    directorio_datos.mkdir()
    os.chmod(directorio_datos, 0o755)
    directorio_fuentes = directorio_datos / "fuentes"
    directorio_fuentes.mkdir()
    os.chmod(directorio_fuentes, 0o755)
    directorio_fuente = directorio_fuentes / "abc"
    directorio_fuente.mkdir()
    os.chmod(directorio_fuente, 0o755)
    archivo = directorio_fuente / "credencial.bin"
    archivo.write_bytes(b"contenido")
    os.chmod(archivo, 0o644)
    return directorio_datos, directorio_fuentes, directorio_fuente, archivo


def test_reparar_permisos_datos_endurece_un_arbol_suelto(tmp_path: Path, no_es_windows: None) -> None:
    directorio_datos, directorio_fuentes, directorio_fuente, archivo = _preparar_arbol_suelto(
        tmp_path / "datos"
    )

    resultado = cripto.reparar_permisos_datos(directorio_datos)

    assert resultado.directorios == 3
    assert resultado.archivos == 1
    assert resultado.fallos == 0
    assert cripto.modo_octal(directorio_datos) == 0o700
    assert cripto.modo_octal(directorio_fuentes) == 0o700
    assert cripto.modo_octal(directorio_fuente) == 0o700
    assert cripto.modo_octal(archivo) == 0o600


def test_reparar_permisos_datos_segunda_pasada_no_cambia_nada(
    tmp_path: Path, no_es_windows: None
) -> None:
    directorio_datos, _, _, _ = _preparar_arbol_suelto(tmp_path / "datos")

    primera = cripto.reparar_permisos_datos(directorio_datos)
    segunda = cripto.reparar_permisos_datos(directorio_datos)

    assert primera.directorios == 3
    assert primera.archivos == 1
    assert segunda == cripto.ResultadoReparacionPermisos(directorios=0, archivos=0, fallos=0)


def test_reparar_permisos_datos_no_sigue_un_enlace_simbolico_hacia_afuera(
    tmp_path: Path, no_es_windows: None
) -> None:
    externo = tmp_path / "externo"
    externo.mkdir()
    os.chmod(externo, 0o777)

    directorio_datos = tmp_path / "datos"
    directorio_datos.mkdir()
    os.chmod(directorio_datos, 0o700)
    enlace = directorio_datos / "enlace"
    os.symlink(externo, enlace, target_is_directory=True)

    resultado = cripto.reparar_permisos_datos(directorio_datos)

    assert cripto.modo_octal(externo) == 0o777
    assert resultado.fallos == 0


def test_reparar_permisos_datos_una_falla_de_chmod_no_detiene_la_pasada(
    tmp_path: Path, no_es_windows: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    directorio_datos = tmp_path / "datos"
    directorio_datos.mkdir()
    os.chmod(directorio_datos, 0o700)
    archivo_que_falla = directorio_datos / "a.bin"
    archivo_que_falla.write_bytes(b"1")
    os.chmod(archivo_que_falla, 0o644)
    archivo_ok = directorio_datos / "b.bin"
    archivo_ok.write_bytes(b"2")
    os.chmod(archivo_ok, 0o644)

    chmod_original = os.chmod

    def chmod_que_falla(ruta, modo, *args, **kwargs):  # type: ignore[no-untyped-def]
        if Path(ruta) == archivo_que_falla:
            raise OSError("permiso denegado simulado")
        return chmod_original(ruta, modo, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", chmod_que_falla)

    resultado = cripto.reparar_permisos_datos(directorio_datos)

    assert resultado.fallos == 1
    assert cripto.modo_octal(archivo_ok) == 0o600


# ---------------------------------------------------------------------------
# BUZON-ESTADO-UNIDAD-HONESTA-1 -- `info_permisos_fuente`, the read-only
# sweep `estado` prints per source.
# ---------------------------------------------------------------------------


def test_info_permisos_fuente_arbol_correcto_no_tiene_archivos_fuera_de_modo(
    tmp_path: Path, no_es_windows: None
) -> None:
    directorio = tmp_path / "fuentes" / "abc"
    cripto.asegurar_directorio_datos(directorio)
    cripto.escribir_archivo_sensible(directorio / "credencial.bin", b"contenido")
    cripto.escribir_archivo_sensible(directorio / "cursor.json", b"{}")

    info = cripto.info_permisos_fuente(directorio)

    assert info.modo == 0o700
    assert info.propietario is not None
    assert info.archivos_no_0600 == 0


def test_info_permisos_fuente_cuenta_archivos_fuera_de_0600(
    tmp_path: Path, no_es_windows: None
) -> None:
    directorio = tmp_path / "fuentes" / "abc"
    directorio.mkdir(parents=True)
    os.chmod(directorio, 0o700)
    suelto = directorio / "credencial.bin"
    suelto.write_bytes(b"contenido")
    os.chmod(suelto, 0o644)
    bien = directorio / "cursor.json"
    bien.write_bytes(b"{}")
    os.chmod(bien, 0o600)

    info = cripto.info_permisos_fuente(directorio)

    assert info.archivos_no_0600 == 1


def test_info_permisos_fuente_nunca_sigue_un_enlace_simbolico_hacia_afuera(
    tmp_path: Path, no_es_windows: None
) -> None:
    externo = tmp_path / "externo"
    externo.mkdir()
    os.chmod(externo, 0o777)
    archivo_externo = externo / "no-deberia-contarse.bin"
    archivo_externo.write_bytes(b"x")
    os.chmod(archivo_externo, 0o644)

    directorio = tmp_path / "fuentes" / "abc"
    directorio.mkdir(parents=True)
    os.chmod(directorio, 0o700)
    os.symlink(externo, directorio / "enlace", target_is_directory=True)

    info = cripto.info_permisos_fuente(directorio)

    assert info.archivos_no_0600 == 0


def test_info_permisos_fuente_directorio_inexistente_es_none_sin_archivos(tmp_path: Path) -> None:
    info = cripto.info_permisos_fuente(tmp_path / "no-existe")

    assert info == cripto.InfoPermisosFuente(modo=None, propietario=None, archivos_no_0600=0)


def test_info_permisos_fuente_en_windows_no_revienta(tmp_path: Path) -> None:
    # No OS-specific assertion here -- this just proves the call never
    # raises, on any platform, even with a real (empty) directory.
    directorio = tmp_path / "fuentes" / "abc"
    directorio.mkdir(parents=True)
    info = cripto.info_permisos_fuente(directorio)
    assert info.archivos_no_0600 == 0
    if os.name != "posix":
        assert info.modo is None
        assert info.propietario is None
