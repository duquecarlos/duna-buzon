"""BUZON-VARIAS-PERSONAS-1 -- a pass serves every person Cuenta Duna lists,
behind `BUZON_VARIAS_PERSONAS`, off by default. Each test here proves ONE
decision from the slice's own build instructions; together they prove a
whole pass where person A and person B each get their own emails posted
under their own Finanzas assertion, and never under anyone else's.
"""

from __future__ import annotations

import datetime
from email.message import EmailMessage
from pathlib import Path

import httpx
import pytest

from duna_buzon import alerta as modulo_alerta
from duna_buzon import cli
from duna_buzon.config import Config
from duna_buzon.cuenta import CuentaPullError, FuenteCuenta, PaginaPersonas
from duna_buzon.finanzas import FinanzasClient
from duna_buzon.fuentes import FuenteConfig, cargar_fuente, guardar_fuente
from duna_buzon.r2 import ObjetoR2

from .conftest import CLAVE_VALIDA_BASE64

SUB_PROPIETARIO = "sub-carlos"
SUB_A = "sub-persona-a"
SUB_B = "sub-persona-b"


def _config(tmp_path: Path, *, varias_personas: bool = True, con_r2: bool = True) -> Config:
    entorno = {
        "BUZON_GRAPH_CLIENT_ID": "cliente",
        "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
        "FINANZAS_BUZON_TOKEN": "token-propietario",
        "BUZON_DATOS": str(tmp_path),
        "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
        "BUZON_CUENTA_CLIENT_ID": "buzon",
        "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
        "BUZON_CUENTA_SUB": SUB_PROPIETARIO,
    }
    if varias_personas:
        entorno["BUZON_VARIAS_PERSONAS"] = "1"
    if con_r2:
        entorno.update(
            {
                "BUZON_REENVIO_R2_ENDPOINT": "https://r2.example.com",
                "BUZON_REENVIO_R2_BUCKET": "duna-entrada",
                "BUZON_REENVIO_R2_ACCESS_KEY_ID": "clave-acceso",
                "BUZON_REENVIO_R2_SECRET_ACCESS_KEY": "clave-secreta",
            }
        )
    return Config.desde_entorno(entorno)


class FakeR2:
    """Same minimal in-memory stand-in `test_reenvio.py` already uses."""

    def __init__(self, objetos: dict[str, bytes]) -> None:
        self.objetos = dict(objetos)
        self.movimientos: list[tuple[str, str]] = []

    def listar_objetos(self, prefijo: str) -> list[ObjetoR2]:
        return [
            ObjetoR2(clave=clave, tamano=len(contenido))
            for clave, contenido in sorted(self.objetos.items())
            if clave.startswith(prefijo)
        ]

    def leer_objeto(self, clave: str) -> bytes:
        return self.objetos[clave]

    def mover_objeto(self, origen: str, destino: str, **_kwargs: object) -> None:
        self.movimientos.append((origen, destino))
        self.objetos[destino] = self.objetos.pop(origen)

    def eliminar_objeto(self, clave: str) -> None:
        del self.objetos[clave]

    def cerrar(self) -> None:
        pass


def _correo_reenvio(remitente_banco: str = "alertas@banco-ejemplo.com") -> bytes:
    """A minimal auto-forwarded message: a real forwarding-mailbox header
    (so `extraer_remitente_reenvio` finds one) and a bank sender -- never
    needed to actually MATCH a rule in these tests (every multi-person
    source here has no `reglas.json`, so `reglas_aceptar_todo` already
    accepts it regardless of sender)."""
    mensaje = EmailMessage()
    mensaje["From"] = remitente_banco
    mensaje["Subject"] = "Aviso"
    mensaje["Date"] = "Tue, 01 Dec 2026 10:00:00 +0000"
    mensaje["X-Forwarded-For"] = "quien-reenvia@gmail.com"
    mensaje.set_content("cuerpo")
    return mensaje.as_bytes()


class FakeCuentaVariasPersonas:
    """Replaces `cli.CuentaClient` for every construction site in one
    pass -- `cli.py` builds a FRESH `CuentaClient` each time it needs one
    (the owner-bound client, the shared multi-person client, each exactly
    when about to use it), so one shared, stateful fake instance -- used
    as `cli.CuentaClient` itself, called like a constructor -- serves
    every one of them correctly as long as each call immediately uses
    what it needs (true throughout `cli.py`, by construction)."""

    def __init__(
        self,
        *,
        personas: list[str],
        fuentes_por_sub: dict[str, list[FuenteCuenta] | CuentaPullError],
        fallos_asercion: dict[str, CuentaPullError] | None = None,
        estados_remitente: dict[str | None, str] | None = None,
    ) -> None:
        self._personas = personas
        self._fuentes_por_sub = fuentes_por_sub
        self._fallos_asercion = fallos_asercion or {}
        self._estados_remitente = estados_remitente
        self._sub_actual: str | None = None
        self.asersiones_pedidas: list[str] = []
        self.estados_enviados: list[tuple[str | None, int]] = []
        self.llamadas_remitente: list[tuple[str | None, str]] = []
        self.cerrado_veces = 0

    def __call__(self, **kwargs: object) -> "FakeCuentaVariasPersonas":
        self._sub_actual = kwargs.get("sub")  # type: ignore[assignment]
        return self

    def listar_personas(self, *, desde: str | None = None) -> PaginaPersonas:
        return PaginaPersonas(personas=tuple(self._personas), siguiente=None)

    def crear_asercion(self, *, sub: str) -> str:
        self.asersiones_pedidas.append(sub)
        if sub in self._fallos_asercion:
            raise self._fallos_asercion[sub]
        return f"jwt-{sub}"

    def listar_fuentes(self, *, sub: str | None = None) -> list[FuenteCuenta]:
        sub_efectivo = sub if sub is not None else self._sub_actual
        resultado = self._fuentes_por_sub.get(sub_efectivo, [])
        if isinstance(resultado, CuentaPullError):
            raise resultado
        return resultado

    def enviar_estado(self, fuentes: list, *, enviado_en, sub: str | None = None) -> None:
        sub_efectivo = sub if sub is not None else self._sub_actual
        self.estados_enviados.append((sub_efectivo, len(fuentes)))

    def enviar_confirmacion_reenvio(self, *, codigo: str, desde: str, sub: str | None = None) -> None:
        raise AssertionError("no Gmail confirmation message in these tests")

    def consultar_remitente_reenvio(self, *, remitente: str, sub: str | None = None) -> str:
        from duna_buzon.cuenta import ESTADO_REMITENTE_CONFIRMADO

        self.llamadas_remitente.append((sub, remitente))
        if self._estados_remitente is not None:
            return self._estados_remitente.get(sub, ESTADO_REMITENTE_CONFIRMADO)
        return ESTADO_REMITENTE_CONFIRMADO

    def cerrar(self) -> None:
        self.cerrado_veces += 1


def _fuente_reenvio_cuenta(id_cuenta: str, token: str) -> FuenteCuenta:
    return FuenteCuenta(id=id_cuenta, proveedor="reenvio", direccion=f"{token}@entrada.duna.solutions")


def _finanzas_factory(handler):
    def _construir(config: Config, **kwargs: object) -> FinanzasClient:
        return FinanzasClient(config, transport=httpx.MockTransport(handler))

    return _construir


# ---------------------------------------------------------------------------
# The switch off -- never touches any of this machinery, byte for byte.
# ---------------------------------------------------------------------------


def test_switch_off_nunca_llama_a_listar_personas_ni_crear_asercion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, varias_personas=False)

    class _NuncaLlamar:
        def __call__(self, **kw):
            return self

        def listar_personas(self, *, desde=None):
            raise AssertionError("listar_personas must never be called with the switch off")

        def crear_asercion(self, *, sub):
            raise AssertionError("crear_asercion must never be called with the switch off")

        def listar_fuentes(self, *, sub=None):
            return []

        def enviar_estado(self, fuentes, *, enviado_en, sub=None):
            pass

        def cerrar(self):
            pass

    monkeypatch.setattr(cli, "CuentaClient", _NuncaLlamar())

    assert config.varias_personas is False
    resultado = cli.comando_sincronizar(config)
    # No active source anywhere (no local, no owner-cuenta, switch off) --
    # today's exact behaviour: exit 1, "no active sources configured".
    assert resultado == 1


# ---------------------------------------------------------------------------
# Decision 5/6 -- a whole pass where person A and person B's own emails
# each post under THEIR OWN assertion, never under anyone else's, and a
# `reenvio` source with no `reglas.json` accepts what it was forwarded.
# ---------------------------------------------------------------------------


def test_dos_personas_cada_email_bajo_su_propia_asercion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)

    r2 = FakeR2(
        {
            "pendientes/token-a/1.eml": _correo_reenvio(),
            "pendientes/token-b/1.eml": _correo_reenvio(),
        }
    )
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)

    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")],
            SUB_B: [_fuente_reenvio_cuenta("fuente-b", "token-b")],
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(201, json={"id": f"e{len(capturadas)}", "duplicada": False, "adjuntos_omitidos": 0})

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(handler))

    assert cli.comando_sincronizar(config) == 0

    assert len(capturadas) == 2
    asersiones_vistas = [req.headers.get("x-duna-asercion") for req in capturadas]
    assert asersiones_vistas == [f"jwt-{SUB_A}", f"jwt-{SUB_B}"]
    # Never the bearer path alongside it.
    assert all(req.headers.get("authorization") is None for req in capturadas)
    assert cuenta_fake.asersiones_pedidas == [SUB_A, SUB_B]

    # Both sources are now on disk, each carrying its OWN person.
    assert cargar_fuente(str(tmp_path), "cuenta-fuente-a").cuenta_sub == SUB_A
    assert cargar_fuente(str(tmp_path), "cuenta-fuente-b").cuenta_sub == SUB_B

    salida = capsys.readouterr()
    assert "personas: listados=2 fallo_pull=0 fuentes_corridas=2 sin_reglas=0" in salida.out


# ---------------------------------------------------------------------------
# The "who may post" gate (BUZON-REENVIO-REMITENTE-1), proven end to end
# across TWO people, not just threaded through in isolation
# (`test_reenvio.py::test_sub_cuenta_se_pasa_a_la_confirmacion_de_gmail_y_al_
# gate_de_remitente` already proves the `sub` argument is passed; this is
# the named open follow-up that argument actually MATTERS -- BUZON-VARIAS-
# PERSONAS-1's own ranked list, item 3).
# ---------------------------------------------------------------------------


def test_remitente_confirmado_para_a_pero_no_para_b_solo_a_postea(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The SAME forwarding address, confirmed for person A, must never let
    person B's own `reenvio` source post mail Cuenta Duna has not confirmed
    for HER -- the gate is checked per-sub, never a single shared answer
    the first person to confirm it would silently open for everyone else."""
    config = _config(tmp_path)
    r2 = FakeR2(
        {
            "pendientes/token-a/1.eml": _correo_reenvio(),
            "pendientes/token-b/1.eml": _correo_reenvio(),
        }
    )
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)

    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")],
            SUB_B: [_fuente_reenvio_cuenta("fuente-b", "token-b")],
        },
        estados_remitente={SUB_A: "confirmado", SUB_B: "por_confirmar"},
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    capturadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        capturadas.append(request)
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(handler))

    assert cli.comando_sincronizar(config) == 0

    # Only A's message ever reached Finanzas, under A's own assertion.
    assert len(capturadas) == 1
    assert capturadas[0].headers.get("x-duna-asercion") == f"jwt-{SUB_A}"

    # The gate was asked once per person, each under HER OWN sub, never a
    # shared or omitted one.
    assert sorted(cuenta_fake.llamadas_remitente) == sorted(
        [(SUB_A, "quien-reenvia@gmail.com"), (SUB_B, "quien-reenvia@gmail.com")]
    )

    # A's object moved on; B's own is left exactly where it was -- held
    # pending, never discarded, never posted.
    assert "pendientes/token-a/1.eml" not in r2.objetos
    assert "procesados/token-a/1.eml" in r2.objetos
    assert "pendientes/token-b/1.eml" in r2.objetos

    salida = capsys.readouterr()
    assert "personas: listados=2 fallo_pull=0 fuentes_corridas=2 sin_reglas=0" in salida.out


# ---------------------------------------------------------------------------
# Decision 6 -- a whole mailbox (not `reenvio`) with no `reglas.json` is
# never even read: no provider call, counted `sin_reglas`, not a failure.
# ---------------------------------------------------------------------------


def test_fuente_google_sin_reglas_nunca_se_lee_y_se_cuenta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, con_r2=False)

    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A],
        fuentes_por_sub={
            SUB_A: [
                FuenteCuenta(
                    id="gmail-a", proveedor="google", direccion="a@gmail.com", access_token="tok", expira_en_segundos=3600
                )
            ]
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    def _nunca_construir_proveedor(*args, **kwargs):
        raise AssertionError("a whole mailbox with no reglas.json must never be read at all")

    monkeypatch.setattr(cli, "construir_proveedor", _nunca_construir_proveedor)

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "personas: listados=1 fallo_pull=0 fuentes_corridas=0 sin_reglas=1" in salida.out
    assert "cuenta-gmail-a" not in salida.out  # never even printed a summary line for it


# ---------------------------------------------------------------------------
# Decision 5 -- every outcome for person A while person B still delivers.
# ---------------------------------------------------------------------------


def test_usuario_no_existe_de_finanzas_para_a_no_detiene_a_b(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    r2 = FakeR2(
        {
            "pendientes/token-a/1.eml": _correo_reenvio(),
            "pendientes/token-b/1.eml": _correo_reenvio(),
        }
    )
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")],
            SUB_B: [_fuente_reenvio_cuenta("fuente-b", "token-b")],
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-duna-asercion") == f"jwt-{SUB_A}":
            return httpx.Response(404, json={"detail": "x", "motivo": "usuario_no_existe"})
        return httpx.Response(201, json={"id": "e-b", "duplicada": False, "adjuntos_omitidos": 0})

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(handler))

    # No unit failure: both are "already alerted" categories (usuario_no_existe
    # for A, a clean pass for B) -- exit 0.
    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "personas: listados=2 fallo_pull=0 fuentes_corridas=2 sin_reglas=0 esperando_finanzas=1" in salida.out
    # Person A's object stays in pendientes/ (never posted/moved).
    assert "pendientes/token-a/1.eml" in r2.objetos
    assert "pendientes/token-b/1.eml" not in r2.objetos


def test_cuenta_sin_acceso_para_a_es_el_mismo_esperando_finanzas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cuenta's own 403 `sin_acceso`/404 `persona_no_encontrada` while
    signing for ONE person is grouped under the SAME outcome as Finanzas'
    own 404 `usuario_no_existe` (decision 5)."""
    config = _config(tmp_path)
    r2 = FakeR2(
        {
            "pendientes/token-a/1.eml": _correo_reenvio(),
            "pendientes/token-b/1.eml": _correo_reenvio(),
        }
    )
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")],
            SUB_B: [_fuente_reenvio_cuenta("fuente-b", "token-b")],
        },
        fallos_asercion={SUB_A: CuentaPullError(paso="aserciones", http_status=403)},
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"id": "e-b", "duplicada": False, "adjuntos_omitidos": 0})

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(handler))

    assert cli.comando_sincronizar(config) == 0
    salida = capsys.readouterr()
    assert "esperando_finanzas=1" in salida.out
    assert "pendientes/token-b/1.eml" not in r2.objetos  # B still delivered


def test_cuenta_rechaza_el_cliente_detiene_el_resto_y_falla_la_unidad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cuenta refusing the `buzon` CLIENT itself (401/422) while signing
    for person A stops the REST of the varias-personas path (B never
    runs) and fails the unit -- decision 5's OTHER branch, never confused
    with `usuario_no_existe`."""
    config = _config(tmp_path)
    r2 = FakeR2(
        {
            "pendientes/token-a/1.eml": _correo_reenvio(),
            "pendientes/token-b/1.eml": _correo_reenvio(),
        }
    )
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")],
            SUB_B: [_fuente_reenvio_cuenta("fuente-b", "token-b")],
        },
        fallos_asercion={SUB_A: CuentaPullError(paso="aserciones", http_status=401)},
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)
    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(lambda request: httpx.Response(500)))

    assert cli.comando_sincronizar(config) == 1
    # Person B's object was never even reached.
    assert "pendientes/token-b/1.eml" in r2.objetos


# ---------------------------------------------------------------------------
# Decision 4 -- a person missing from a COMPLETE list is inactivated, and
# ONLY that person's sources -- never anyone else's (the loop's own test
# instruction).
# ---------------------------------------------------------------------------


def test_persona_ausente_de_lista_completa_se_inactiva_solo_a_ella(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, con_r2=False)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja-a",
            proveedor="google",
            direccion="a@gmail.com",
            etiqueta="a@gmail.com",
            token_finanzas_ref=SUB_A,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_A,
        ),
    )
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja-b",
            proveedor="google",
            direccion="b@gmail.com",
            etiqueta="b@gmail.com",
            token_finanzas_ref=SUB_B,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_B,
        ),
    )
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_B],  # A is gone from the complete list; B remains
        fuentes_por_sub={
            SUB_B: [
                FuenteCuenta(
                    id="vieja-b", proveedor="google", direccion="b@gmail.com", access_token="t", expira_en_segundos=1
                )
            ]
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    def _nunca_construir_proveedor(*args, **kwargs):
        raise AssertionError("no reglas.json -- never read")

    monkeypatch.setattr(cli, "construir_proveedor", _nunca_construir_proveedor)

    assert cli.comando_sincronizar(config) == 0

    assert cargar_fuente(str(tmp_path), "cuenta-vieja-a").activa is False
    assert cargar_fuente(str(tmp_path), "cuenta-vieja-b").activa is True


def test_pull_fallido_de_una_persona_no_toca_a_la_otra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, con_r2=False)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja-a",
            proveedor="google",
            direccion="a@gmail.com",
            etiqueta="a@gmail.com",
            token_finanzas_ref=SUB_A,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_A,
        ),
    )
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A, SUB_B],
        fuentes_por_sub={
            SUB_A: CuentaPullError(http_status=500),
            SUB_B: [],
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    assert cli.comando_sincronizar(config) == 0
    # A's failed pull never inactivates her existing source.
    assert cargar_fuente(str(tmp_path), "cuenta-vieja-a").activa is True
    salida = capsys.readouterr()
    assert "fallo_pull=1" in salida.out


# ---------------------------------------------------------------------------
# Decision 5 -- a retry uses a DIFFERENT assertion (count them).
# ---------------------------------------------------------------------------


def test_un_reintento_transitorio_pide_una_asercion_nueva_y_se_cuenta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path)
    r2 = FakeR2({"pendientes/token-a/1.eml": _correo_reenvio()})
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_A],
        fuentes_por_sub={SUB_A: [_fuente_reenvio_cuenta("fuente-a", "token-a")]},
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    intentos = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal intentos
        intentos += 1
        if intentos < 2:
            return httpx.Response(503, text="boom")
        return httpx.Response(201, json={"id": "e1", "duplicada": False, "adjuntos_omitidos": 0})

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(handler))
    # The real client's own `dormir` defaults to `time.sleep` -- avoid a
    # real sleep in the test by also stubbing it out via the same
    # construction site this module already uses for that.
    import time as modulo_time

    monkeypatch.setattr(modulo_time, "sleep", lambda segundos: None)

    assert cli.comando_sincronizar(config) == 0
    assert intentos == 2
    # A fresh assertion was fetched for EACH attempt, never reused.
    assert cuenta_fake.asersiones_pedidas == [SUB_A, SUB_A]
    salida = capsys.readouterr()
    assert "reintentos_finanzas=1" in salida.out


# ---------------------------------------------------------------------------
# Decision 3 -- a source id never changes person.
# ---------------------------------------------------------------------------


def test_mismo_id_bajo_otro_sub_se_rechaza_y_no_se_corre(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, con_r2=False)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-compartida",
            proveedor="google",
            direccion="a@gmail.com",
            etiqueta="a@gmail.com",
            token_finanzas_ref=SUB_A,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_A,
        ),
    )
    cuenta_fake = FakeCuentaVariasPersonas(
        personas=[SUB_B],
        fuentes_por_sub={
            SUB_B: [
                FuenteCuenta(
                    id="compartida",
                    proveedor="google",
                    direccion="b@gmail.com",
                    access_token="t",
                    expira_en_segundos=1,
                )
            ]
        },
    )
    monkeypatch.setattr(cli, "CuentaClient", cuenta_fake)

    def _nunca_construir_proveedor(*args, **kwargs):
        raise AssertionError("a conflicted source must never run")

    monkeypatch.setattr(cli, "construir_proveedor", _nunca_construir_proveedor)

    assert cli.comando_sincronizar(config) == 0
    # Never reparented to B -- still A's.
    assert cargar_fuente(str(tmp_path), "cuenta-compartida").cuenta_sub == SUB_A
    salida = capsys.readouterr()
    assert "conflictos=1" in salida.out


# ---------------------------------------------------------------------------
# BUZON-PERSONAS-RESPUESTA-RARA-1 -- a 200 from Cuenta whose body does not
# have the contract's shape is a FAILED call, end to end through the REAL
# `cuenta.CuentaClient` (never the hand-rolled `FakeCuentaVariasPersonas`
# above, which already assumes a well-shaped body): nobody is inactivated,
# a malformed per-person pull touches only that person, a malformed
# assertion is transient for that one source, and the pass still reaches
# the cleanup and the heartbeat either way.
# ---------------------------------------------------------------------------


def _config_real(tmp_path: Path, **overrides: str) -> Config:
    entorno = {
        "BUZON_GRAPH_CLIENT_ID": "cliente",
        "BUZON_CLAVE_CIFRADO": CLAVE_VALIDA_BASE64,
        "FINANZAS_BUZON_TOKEN": "token-propietario",
        "BUZON_DATOS": str(tmp_path),
        "BUZON_FINANZAS_URL": "http://127.0.0.1:8010",
        "BUZON_CUENTA_URL": "https://cuenta.duna.internal",
        "BUZON_CUENTA_CLIENT_ID": "buzon",
        "BUZON_CUENTA_CLIENT_SECRET": "secreto-cuenta",
        "BUZON_CUENTA_SUB": SUB_PROPIETARIO,
        "BUZON_VARIAS_PERSONAS": "1",
        "BUZON_ENVIAR_ESTADO_CUENTA": "1",
    }
    entorno.update(overrides)
    return Config.desde_entorno(entorno)


def _parchar_cliente_cuenta_real(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    """Replaces `cli.CuentaClient` with the REAL `cuenta.CuentaClient`,
    only injecting a `MockTransport` -- every call still runs through this
    slice's own validation helpers, never a fake that already assumes a
    well-shaped body."""
    from duna_buzon.cuenta import CuentaClient as _CuentaClienteReal

    def _construir(**kwargs: object) -> _CuentaClienteReal:
        kwargs["transport"] = httpx.MockTransport(handler)
        return _CuentaClienteReal(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "CuentaClient", _construir)


def test_listar_personas_forma_invalida_no_toca_a_nadie_y_llega_al_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config_real(tmp_path)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja-a",
            proveedor="google",
            direccion="a@gmail.com",
            etiqueta="a@gmail.com",
            token_finanzas_ref=SUB_A,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_A,
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/servicio/fuentes" and request.method == "GET":
            return httpx.Response(200, content=b'{"personas": null}')
        if request.url.path == f"/servicio/fuentes/{SUB_PROPIETARIO}":
            return httpx.Response(200, json={"fuentes": []})
        if request.url.path.startswith("/servicio/buzon/estado/"):
            return httpx.Response(204)
        raise AssertionError(f"ruta inesperada {request.method} {request.url.path}")

    _parchar_cliente_cuenta_real(monkeypatch, handler)

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "cuenta: cuenta personas error=RespuestaInvalida" in salida.err
    assert "null" not in salida.err  # the malformed body never leaked
    assert "personas:" not in salida.out  # the whole multi-person body never ran
    assert "cuenta: estado enviado" in salida.out  # the pass still reached the heartbeat
    assert cargar_fuente(str(tmp_path), "cuenta-vieja-a").activa is True


def test_listar_fuentes_de_una_persona_con_forma_invalida_solo_la_toca_a_ella(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config_real(tmp_path)
    guardar_fuente(
        str(tmp_path),
        FuenteConfig(
            id="cuenta-vieja-a",
            proveedor="google",
            direccion="a@gmail.com",
            etiqueta="a@gmail.com",
            token_finanzas_ref=SUB_A,
            activa=True,
            origen="cuenta",
            cuenta_sub=SUB_A,
        ),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/servicio/fuentes" and request.method == "GET":
            return httpx.Response(
                200, json={"personas": [{"sub": SUB_A}, {"sub": SUB_B}], "siguiente": None}
            )
        if request.url.path == f"/servicio/fuentes/{SUB_A}":
            # A row with no "id" -- the whole call fails, never a partial
            # list that could decide SOME of A's sources are gone.
            return httpx.Response(200, content=b'{"fuentes": [{"proveedor": "google"}]}')
        if request.url.path in (f"/servicio/fuentes/{SUB_B}", f"/servicio/fuentes/{SUB_PROPIETARIO}"):
            return httpx.Response(200, json={"fuentes": []})
        if request.url.path.startswith("/servicio/buzon/estado/"):
            return httpx.Response(204)
        raise AssertionError(f"ruta inesperada {request.method} {request.url.path}")

    _parchar_cliente_cuenta_real(monkeypatch, handler)

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "cuenta: persona pull cuenta fuentes error=RespuestaInvalida" in salida.err
    assert "fallo_pull=1" in salida.out
    assert "cuenta: estado enviado" in salida.out  # the pass still reached the heartbeat
    # A's existing source is untouched -- never inactivated by the
    # malformed pull.
    assert cargar_fuente(str(tmp_path), "cuenta-vieja-a").activa is True


def test_asercion_forma_invalida_es_transitoria_para_esa_fuente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config_real(tmp_path)
    r2 = FakeR2({"pendientes/token-a/1.eml": _correo_reenvio()})
    monkeypatch.setattr(cli, "R2Client", lambda **kw: r2)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/servicio/fuentes" and request.method == "GET":
            return httpx.Response(200, json={"personas": [{"sub": SUB_A}], "siguiente": None})
        if request.url.path == f"/servicio/fuentes/{SUB_A}":
            return httpx.Response(
                200,
                json={
                    "fuentes": [
                        {"id": "fuente-a", "proveedor": "reenvio", "direccion": "token-a@entrada.duna.solutions"}
                    ]
                },
            )
        if request.url.path == f"/servicio/fuentes/{SUB_PROPIETARIO}":
            return httpx.Response(200, json={"fuentes": []})
        if request.url.path == "/servicio/aserciones":
            return httpx.Response(200, content=b'{"asercion": ""}')
        if request.url.path.startswith("/servicio/buzon/estado/"):
            return httpx.Response(204)
        raise AssertionError(f"ruta inesperada {request.method} {request.url.path}")

    _parchar_cliente_cuenta_real(monkeypatch, handler)

    def _finanzas_nunca_llamado(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Finanzas must never be posted to when the assertion itself failed")

    monkeypatch.setattr(cli, "FinanzasClient", _finanzas_factory(_finanzas_nunca_llamado))

    assert cli.comando_sincronizar(config) == 0

    salida = capsys.readouterr()
    assert "cuenta: estado enviado" in salida.out  # the pass still reached the heartbeat
    # Transient for this one source -- the email is kept, never moved, so
    # the next pass can retry it once a real assertion is minted.
    assert "pendientes/token-a/1.eml" in r2.objetos
