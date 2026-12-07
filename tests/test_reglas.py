from __future__ import annotations

from pathlib import Path

import pytest

from duna_buzon.reglas import (
    MensajeCandidato,
    Reglas,
    ReglasInvalidasError,
    cargar_reglas,
    coincide,
    nombre_parece_adjunto_financiero,
    parece_financiero_sin_coincidir,
    parsear_reglas,
    reglas_aceptar_todo,
)

import datetime


def _reglas() -> Reglas:
    return Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=("notificaciones@banco-ejemplo.com", "ejemplo-empleador.com"),
        palabras=("factura", "comprobante", "nomina"),
    )


def test_regla_a_direccion_exacta_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="notificaciones@banco-ejemplo.com", asunto="hola", nombres_adjuntos=[]
    )
    assert coincide(candidato, _reglas())


def test_regla_a_dominio_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="nomina@ejemplo-empleador.com", asunto="nada relevante", nombres_adjuntos=[]
    )
    assert coincide(candidato, _reglas())


def test_regla_a_no_coincide_con_otro_remitente() -> None:
    candidato = MensajeCandidato(remitente="alguien@otro-dominio.com", asunto=None, nombres_adjuntos=[])
    assert not coincide(candidato, _reglas())


def test_regla_a_subdominio_de_un_nivel_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="facturas@mail.ejemplo-empleador.com", asunto=None, nombres_adjuntos=[]
    )
    assert coincide(candidato, _reglas())


def test_regla_a_subdominio_de_dos_niveles_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="alertas@billing.notificaciones.ejemplo-empleador.com",
        asunto=None,
        nombres_adjuntos=[],
    )
    assert coincide(candidato, _reglas())


def test_regla_a_no_coincide_con_dominio_parecido_sin_punto() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@notejemplo-empleador.com", asunto=None, nombres_adjuntos=[]
    )
    assert not coincide(candidato, _reglas())


def test_regla_a_no_coincide_con_dominio_como_sufijo_de_otro() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@ejemplo-empleador.com.evil.io", asunto=None, nombres_adjuntos=[]
    )
    assert not coincide(candidato, _reglas())


def test_regla_a_direccion_completa_sigue_siendo_exacta() -> None:
    candidato = MensajeCandidato(
        remitente="otra-cuenta@banco-ejemplo.com", asunto=None, nombres_adjuntos=[]
    )
    assert not coincide(candidato, _reglas())


def test_regla_a_arroba_inicial_en_la_entrada_sigue_aceptandose() -> None:
    reglas = Reglas(
        desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        remitentes=("@ejemplo-empleador.com",),
        palabras=(),
    )
    candidato = MensajeCandidato(
        remitente="nomina@mail.ejemplo-empleador.com", asunto=None, nombres_adjuntos=[]
    )
    assert coincide(candidato, reglas)


def test_regla_a_dominio_es_insensible_a_mayusculas() -> None:
    candidato = MensajeCandidato(
        remitente="Nomina@MAIL.Ejemplo-Empleador.COM", asunto=None, nombres_adjuntos=[]
    )
    assert coincide(candidato, _reglas())


def test_regla_b_adjunto_pdf_mas_palabra_en_asunto_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="Tu factura de este mes",
        nombres_adjuntos=["detalle.pdf"],
    )
    assert coincide(candidato, _reglas())


def test_regla_b_es_insensible_a_mayusculas_y_acentos() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="Tu NÓMINA de este mes",
        nombres_adjuntos=["detalle.PDF"],
    )
    assert coincide(candidato, _reglas())


def test_regla_b_adjunto_sin_palabra_no_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="Foto de las vacaciones",
        nombres_adjuntos=["detalle.pdf"],
    )
    assert not coincide(candidato, _reglas())


def test_regla_b_palabra_sin_adjunto_reconocido_no_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="Tu factura de este mes",
        nombres_adjuntos=["foto.jpg"],
    )
    assert not coincide(candidato, _reglas())


def test_regla_b_palabra_en_remitente_tambien_coincide() -> None:
    candidato = MensajeCandidato(
        remitente="facturas@otro-dominio.com",
        asunto="sin relacion",
        nombres_adjuntos=["adjunto.xml"],
    )
    assert coincide(candidato, _reglas())


def test_regla_c_adjunto_zip_coincide_sin_nada_mas() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com", asunto="asunto cualquiera", nombres_adjuntos=["bundle.zip"]
    )
    assert coincide(candidato, _reglas())


def test_regla_c_adjunto_xml_coincide_sin_nada_mas() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com", asunto="asunto cualquiera", nombres_adjuntos=["factura.xml"]
    )
    assert coincide(candidato, _reglas())


def test_sin_coincidencia_cuando_nada_aplica() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="asunto cualquiera",
        nombres_adjuntos=["foto.jpg"],
    )
    assert not coincide(candidato, _reglas())


def test_adjunto_jpg_no_dispara_regla_b_ni_c() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com",
        asunto="factura adjunta",
        nombres_adjuntos=["foto.jpg"],
    )
    assert not coincide(candidato, _reglas())


def test_cargar_reglas_desde_archivo(tmp_path: Path) -> None:
    ruta = tmp_path / "reglas.json"
    ruta.write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": ["factura"]}',
        encoding="utf-8",
    )
    reglas = cargar_reglas(ruta)
    assert reglas.remitentes == ("a@b.com",)
    assert reglas.palabras == ("factura",)


def test_cargar_reglas_archivo_inexistente(tmp_path: Path) -> None:
    with pytest.raises(ReglasInvalidasError):
        cargar_reglas(tmp_path / "no-existe.json")


def test_cargar_reglas_json_invalido(tmp_path: Path) -> None:
    ruta = tmp_path / "reglas.json"
    ruta.write_text("esto no es json", encoding="utf-8")
    with pytest.raises(ReglasInvalidasError):
        cargar_reglas(ruta)


def test_cargar_reglas_campo_faltante(tmp_path: Path) -> None:
    ruta = tmp_path / "reglas.json"
    ruta.write_text('{"desde": "2026-01-01T00:00:00+00:00", "remitentes": []}', encoding="utf-8")
    with pytest.raises(ReglasInvalidasError):
        cargar_reglas(ruta)


def test_parsear_reglas_desde_texto() -> None:
    reglas = parsear_reglas(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": ["factura"]}'
    )
    assert reglas.remitentes == ("a@b.com",)
    assert reglas.palabras == ("factura",)


def test_parsear_reglas_json_invalido() -> None:
    with pytest.raises(ReglasInvalidasError):
        parsear_reglas("esto no es json")


def test_parsear_reglas_campo_faltante() -> None:
    with pytest.raises(ReglasInvalidasError):
        parsear_reglas('{"desde": "2026-01-01T00:00:00+00:00", "remitentes": []}')


def test_parsear_reglas_fecha_invalida() -> None:
    with pytest.raises(ReglasInvalidasError):
        parsear_reglas('{"desde": "no-es-fecha", "remitentes": [], "palabras": []}')


def test_cargar_reglas_usa_parsear_reglas(tmp_path: Path) -> None:
    ruta = tmp_path / "reglas.json"
    ruta.write_text(
        '{"desde": "2026-01-01T00:00:00+00:00", "remitentes": ["a@b.com"], "palabras": ["factura"]}',
        encoding="utf-8",
    )
    assert cargar_reglas(ruta) == parsear_reglas(ruta.read_text(encoding="utf-8"))


def test_parece_financiero_sin_coincidir_marca_pdf_de_remitente_desconocido() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@banco-nuevo-sin-configurar.com",
        asunto="tu resumen del mes",
        nombres_adjuntos=["resumen.pdf"],
    )
    assert not coincide(candidato, _reglas())
    assert parece_financiero_sin_coincidir(candidato)


def test_parece_financiero_sin_coincidir_falso_sin_adjunto_reconocido() -> None:
    candidato = MensajeCandidato(
        remitente="alguien@otro-dominio.com", asunto="asunto cualquiera", nombres_adjuntos=["foto.jpg"]
    )
    assert not coincide(candidato, _reglas())
    assert not parece_financiero_sin_coincidir(candidato)


def test_parece_financiero_sin_coincidir_falso_sin_ningun_adjunto() -> None:
    candidato = MensajeCandidato(remitente="alguien@otro-dominio.com", asunto="hola", nombres_adjuntos=[])
    assert not coincide(candidato, _reglas())
    assert not parece_financiero_sin_coincidir(candidato)


@pytest.mark.parametrize("nombre", ["extracto.pdf", "EXTRACTO.PDF", "datos.xml", "soporte.zip"])
def test_nombre_parece_adjunto_financiero_reconoce_pdf_xml_zip(nombre: str) -> None:
    assert nombre_parece_adjunto_financiero(nombre)


@pytest.mark.parametrize("nombre", ["logo.png", "firma.jpg", ""])
def test_nombre_parece_adjunto_financiero_falso_para_imagen_o_vacio(nombre: str) -> None:
    assert not nombre_parece_adjunto_financiero(nombre)


def test_ejemplo_enviado_no_contiene_remitentes_reales() -> None:
    ruta = Path(__file__).resolve().parents[1] / "deploy" / "reglas.example.json"
    reglas = cargar_reglas(ruta)
    # Only generic placeholders -- never a real bank or employer domain.
    assert all("ejemplo" in remitente for remitente in reglas.remitentes)


# ---------------------------------------------------------------------------
# `aceptar_todo` (BUZON-VARIAS-PERSONAS-1) -- an EXPLICIT "match
# everything", never an empty `remitentes`/`palabras` (which already means
# "only a ZIP or XML attachment", a real, narrower rule -- see rule (c)).
# ---------------------------------------------------------------------------


def test_aceptar_todo_coincide_con_cualquier_mensaje_sin_adjuntos_ni_reglas() -> None:
    mensaje = MensajeCandidato(remitente="quien-sea@dominio-cualquiera.com", asunto=None, nombres_adjuntos=[])
    assert coincide(mensaje, reglas_aceptar_todo())


def test_aceptar_todo_distinto_de_remitentes_y_palabras_vacios() -> None:
    """The EXISTING empty-everything `Reglas` (today's `_reglas_vacias`
    convention across the test suite) still means "only a ZIP or XML
    attachment" -- `aceptar_todo=False` by default, so this never silently
    becomes "accept everything" just because nobody configured a sender."""
    vacias = Reglas(desde=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC), remitentes=(), palabras=())
    mensaje = MensajeCandidato(remitente="quien-sea@dominio-cualquiera.com", asunto=None, nombres_adjuntos=[])
    assert vacias.aceptar_todo is False
    assert not coincide(mensaje, vacias)


def test_aceptar_todo_normal_no_lo_activa_por_accidente() -> None:
    assert _reglas().aceptar_todo is False
