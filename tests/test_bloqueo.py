from __future__ import annotations

import os
from pathlib import Path

import pytest

from duna_buzon import bloqueo


def test_adquirir_crea_el_archivo_con_el_propio_pid(tmp_path: Path) -> None:
    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    assert ruta.is_file()
    assert int(ruta.read_text(encoding="ascii")) == os.getpid()


def test_adquirir_dos_veces_desde_el_mismo_proceso_falla(tmp_path: Path) -> None:
    # The holder is THIS process, very much alive -- a second acquire for
    # the same data directory must never silently succeed.
    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    with pytest.raises(bloqueo.BloqueoActivoError) as excinfo:
        bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    assert excinfo.value.pid == os.getpid()
    assert str(os.getpid()) in str(excinfo.value)


def test_liberar_permite_adquirir_de_nuevo(tmp_path: Path) -> None:
    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    bloqueo.liberar_bloqueo_pasada(str(tmp_path))
    assert not (tmp_path / bloqueo.NOMBRE_ARCHIVO).is_file()
    # No BloqueoActivoError this time -- the lock is genuinely free again.
    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))


def test_liberar_sin_adquirir_nunca_falla(tmp_path: Path) -> None:
    bloqueo.liberar_bloqueo_pasada(str(tmp_path))


def test_liberar_no_toca_un_bloqueo_que_ya_es_de_otro_pid(tmp_path: Path) -> None:
    """The reclaim race this module's own docstring names: a lock reclaimed
    out from under a holder this process (wrongly) believed was dead must
    never be released by that former holder's own, now-meaningless, call."""
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    ruta.write_text(str(os.getpid() + 1), encoding="ascii")

    bloqueo.liberar_bloqueo_pasada(str(tmp_path))

    assert ruta.is_file()
    assert ruta.read_text(encoding="ascii") == str(os.getpid() + 1)


def test_un_bloqueo_con_pid_vivo_bloquea_un_segundo_adquirir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    ruta.write_text("4242", encoding="ascii")
    monkeypatch.setattr(bloqueo, "_proceso_vivo", lambda pid: pid == 4242)

    with pytest.raises(bloqueo.BloqueoActivoError) as excinfo:
        bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    assert excinfo.value.pid == 4242
    # Never clobbered -- a live holder's own lock file is left exactly as
    # it was.
    assert ruta.read_text(encoding="ascii") == "4242"


def test_un_bloqueo_con_pid_muerto_se_reclama(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The spec's own 'stale lock blocks every future pass' risk: a holder
    that crashed or was killed without releasing must never wedge every
    later pass forever."""
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    ruta.write_text("4242", encoding="ascii")
    monkeypatch.setattr(bloqueo, "_proceso_vivo", lambda pid: False)

    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))

    assert int(ruta.read_text(encoding="ascii")) == os.getpid()


def test_un_bloqueo_con_contenido_no_numerico_se_reclama(tmp_path: Path) -> None:
    """Corruption (a partial write from a killed process, never a real
    pid) must fail the SAME way as a dead pid -- reclaimed, never a
    permanent block."""
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    ruta.write_text("no-es-un-pid", encoding="ascii")

    bloqueo.adquirir_bloqueo_pasada(str(tmp_path))

    assert int(ruta.read_text(encoding="ascii")) == os.getpid()


def test_un_tercero_gana_la_reclamacion_sigue_siendo_un_error_claro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one genuinely rare race this module names in its own docstring:
    between this call's own stale check and its own re-create, a THIRD
    process wins the file first. This must still raise, never silently
    treat the third process's own lock as this call's own success."""
    ruta = tmp_path / bloqueo.NOMBRE_ARCHIVO
    ruta.write_text("4242", encoding="ascii")
    monkeypatch.setattr(bloqueo, "_proceso_vivo", lambda pid: False)

    original_crear = bloqueo._crear_archivo_bloqueo
    llamadas = {"n": 0}

    def _crear_que_pierde_la_segunda_vez(ruta_bloqueo: Path) -> None:
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise FileExistsError()
        # Simulates a third process having already recreated the file
        # with its own pid, right before this call's own recreate.
        ruta_bloqueo.write_text("9999", encoding="ascii")
        raise FileExistsError()

    monkeypatch.setattr(bloqueo, "_crear_archivo_bloqueo", _crear_que_pierde_la_segunda_vez)

    with pytest.raises(bloqueo.BloqueoActivoError) as excinfo:
        bloqueo.adquirir_bloqueo_pasada(str(tmp_path))
    assert excinfo.value.pid == 9999
    monkeypatch.setattr(bloqueo, "_crear_archivo_bloqueo", original_crear)


def test_proceso_vivo_falso_para_un_pid_que_casi_con_certeza_no_existe() -> None:
    # A pid this large is never a real process on any platform this runs
    # on -- a real, platform-specific check, not a monkeypatched seam.
    assert bloqueo._proceso_vivo(2**30) is False


def test_proceso_vivo_verdadero_para_el_propio_proceso() -> None:
    assert bloqueo._proceso_vivo(os.getpid()) is True


def test_proceso_vivo_rechaza_pid_no_positivo() -> None:
    assert bloqueo._proceso_vivo(0) is False
    assert bloqueo._proceso_vivo(-1) is False


@pytest.mark.skipif(os.name != "posix", reason="os.kill semantics are POSIX-only")
def test_proceso_vivo_posix_trata_permission_error_como_vivo(monkeypatch: pytest.MonkeyPatch) -> None:
    def _kill_que_rechaza(pid: int, senal: int) -> None:
        raise PermissionError()

    monkeypatch.setattr(os, "kill", _kill_que_rechaza)
    assert bloqueo._proceso_vivo_posix(4242) is True


@pytest.mark.skipif(os.name != "posix", reason="os.kill semantics are POSIX-only")
def test_proceso_vivo_posix_trata_oserror_generico_como_muerto(monkeypatch: pytest.MonkeyPatch) -> None:
    def _kill_que_falla(pid: int, senal: int) -> None:
        raise OSError("algo mas")

    monkeypatch.setattr(os, "kill", _kill_que_falla)
    assert bloqueo._proceso_vivo_posix(4242) is False
