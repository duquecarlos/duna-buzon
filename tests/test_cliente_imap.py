"""`ClienteImap` against an in-process fake IMAP server -- never a real
network, never a real mailbox. The fake server records every command it
receives, so these tests can prove from the outside that this client only
ever sends `EXAMINE` (never `SELECT`), `BODY.PEEK[...]` (never
`BODY[...]`), and no `STORE`/`COPY`/`MOVE`/`EXPUNGE` command at all --
against every folder the fake server advertises, not only `INBOX`
(BUZON-FUENTE-IMAP-CARPETAS-1).
"""

from __future__ import annotations

import datetime
import imaplib
import json
import re
import socket
import threading
from dataclasses import dataclass, field

import pytest

from duna_buzon.cliente_imap import (
    ClienteImap,
    ClienteImapAutenticacionError,
    ClienteImapConexionError,
    ClienteImapErrorTransitorio,
    ClienteImapMensajeAusenteError,
    DiagnosticoCarpeta,
    DiagnosticoCarpetaNoLeida,
)
from duna_buzon.finanzas import MetaEntrada, ResultadoEnvio
from duna_buzon.graph import AdjuntoMetadata, _REINTENTOS_MAXIMOS
from duna_buzon.proveedor_errores import ProveedorErrorTransitorio
from duna_buzon.reglas import Reglas
from duna_buzon.sincronizar import ejecutar_pasada

_MESES_INDICE = {
    mes: i + 1
    for i, mes in enumerate(
        ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    )
}


@dataclass
class _ParteFalsa:
    tipo: str
    subtipo: str
    contenido: bytes
    parametros: dict[str, str] = field(default_factory=dict)
    disposicion: tuple[str, dict[str, str]] | None = None
    codificacion: str = "7BIT"


@dataclass
class _MensajeFalso:
    uid: int
    internaldate: str
    headers: bytes
    partes: list[_ParteFalsa]
    # Overrides the FETCH response's own BODYSTRUCTURE text, in place of
    # `_bodystructure_mensaje(partes)` -- `None` (every message before this
    # slice) means today's behaviour exactly. Lets a test hand the fake
    # server a BODYSTRUCTURE shape `_bodystructure_mensaje`'s own one-level
    # nesting cannot build, such as a hostile, hundreds-deep multipart
    # nesting (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-T).
    bodystructure_cruda: str | None = None


def _mensaje_simple(
    uid: int,
    *,
    internaldate: str = "01-Mar-2026 10:00:00 +0000",
    remitente: str = "a@b.com",
    asunto: str = "hola",
    message_id: str | None = None,
    cuerpo: bytes = b"hola mundo",
) -> _MensajeFalso:
    mid = message_id or f"<m{uid}@mail.example>"
    headers = f"From: {remitente}\r\nSubject: {asunto}\r\nMessage-Id: {mid}\r\n\r\n".encode("utf-8")
    return _MensajeFalso(
        uid=uid,
        internaldate=internaldate,
        headers=headers,
        partes=[_ParteFalsa("TEXT", "PLAIN", cuerpo, parametros={"CHARSET": "utf-8"})],
    )


def _mensaje_con_adjunto(
    uid: int,
    *,
    internaldate: str = "01-Mar-2026 10:00:00 +0000",
    remitente: str = "a@b.com",
    asunto: str = "factura",
    nombre_adjunto: str = "factura.zip",
    contenido_adjunto: bytes = b"PK\x03\x04contenido-zip",
    cuerpo: bytes = b"ver adjunto",
    adjunto_en_linea: bool = False,
) -> _MensajeFalso:
    headers = f"From: {remitente}\r\nSubject: {asunto}\r\nMessage-Id: <m{uid}@mail.example>\r\n\r\n".encode(
        "utf-8"
    )
    disposicion = ("INLINE" if adjunto_en_linea else "ATTACHMENT", {"FILENAME": nombre_adjunto})
    return _MensajeFalso(
        uid=uid,
        internaldate=internaldate,
        headers=headers,
        partes=[
            _ParteFalsa("TEXT", "PLAIN", cuerpo, parametros={"CHARSET": "utf-8"}),
            _ParteFalsa(
                "APPLICATION",
                "ZIP",
                contenido_adjunto,
                parametros={"NAME": nombre_adjunto},
                disposicion=disposicion,
                codificacion="BASE64",
            ),
        ],
    )


def _mensaje_con_rfc822_anidado(
    uid: int,
    *,
    internaldate: str = "01-Mar-2026 10:00:00 +0000",
    remitente_exterior: str = "carlos@gmail.com",
    asunto_exterior: str = "FW: factura",
    rfc822_anidado: bytes,
    cuerpo_exterior: bytes = b"",
) -> _MensajeFalso:
    """BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- Outlook's own "forward
    as attachment": the outer message carries an ordinary `TEXT/PLAIN`
    body (often empty) plus one `MESSAGE/RFC822` part whose own raw
    content (`rfc822_anidado`) IS a complete, standalone RFC822 message --
    exactly what `BODY.PEEK[<n>]` on that part's own number returns over
    the wire (RFC 3501 S6.4.5: a message/rfc822 part's content is the
    entire encapsulated message)."""
    headers = (
        f"From: {remitente_exterior}\r\nSubject: {asunto_exterior}\r\n"
        f"Message-Id: <m{uid}@mail.example>\r\n\r\n"
    ).encode("utf-8")
    return _MensajeFalso(
        uid=uid,
        internaldate=internaldate,
        headers=headers,
        partes=[
            _ParteFalsa("TEXT", "PLAIN", cuerpo_exterior, parametros={"CHARSET": "utf-8"}),
            _ParteFalsa("MESSAGE", "RFC822", rfc822_anidado, codificacion="7BIT"),
        ],
    )


def _bodystructure_parte(parte: _ParteFalsa) -> str:
    if parte.parametros:
        params_str = "(" + " ".join(f'"{k}" "{v}"' for k, v in parte.parametros.items()) + ")"
    else:
        params_str = "NIL"
    disp_str = "NIL"
    if parte.disposicion:
        disp_tipo, disp_params = parte.disposicion
        disp_params_str = " ".join(f'"{k}" "{v}"' for k, v in disp_params.items())
        disp_str = f'("{disp_tipo}" ({disp_params_str}))'
    if parte.tipo.upper() == "TEXT":
        extra = " 1"
    elif parte.tipo.upper() == "MESSAGE" and parte.subtipo.upper() == "RFC822":
        # ENVELOPE, (nested) BODYSTRUCTURE, LINES -- three more fields
        # `_particionar_bodystructure`'s own `idx += 3` for this type
        # skips past (RFC 3501 S7.4.2); their own content is never read
        # for THIS leaf, only skipped over, so placeholder NILs suffice.
        extra = " NIL NIL 1"
    else:
        extra = ""
    return (
        f'("{parte.tipo}" "{parte.subtipo}" {params_str} NIL NIL "{parte.codificacion}" '
        f"{len(parte.contenido)}{extra} NIL {disp_str} NIL NIL)"
    )


def _bodystructure_mensaje(partes: list[_ParteFalsa]) -> str:
    if len(partes) == 1:
        return _bodystructure_parte(partes[0])
    hijos = "".join(_bodystructure_parte(p) for p in partes)
    return f'({hijos} "MIXED")'


@dataclass
class _CarpetaFalsa:
    """One IMAP folder the fake server knows about -- its own messages,
    its own UIDVALIDITY/UIDNEXT, and the SPECIAL-USE/other flags its
    `LIST` response carries (e.g. `("\\Trash",)`, or `()` for a plain
    folder with no SPECIAL-USE attribute at all)."""

    nombre: str
    mensajes: dict[int, _MensajeFalso] = field(default_factory=dict)
    banderas: tuple[str, ...] = ()
    uidvalidity: int = 1000
    uidnext: int | None = None

    def __post_init__(self) -> None:
        if self.uidnext is None:
            self.uidnext = max(self.mensajes, default=0) + 1


def _desentrecomillar(texto: str) -> str:
    texto = texto.strip()
    if texto.startswith('"') and texto.endswith('"'):
        return texto[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return texto


@dataclass(frozen=True)
class _CorteConexion:
    """BUZON-IMAP-REINTENTO-TRANSITORIO-1 -- `_ServidorImapFalso`'s own
    instruction to simulate a dropped connection: the `(saltar+1)`-th
    through `(saltar+veces)`-th time the logical command `comando`
    (`LIST`/`EXAMINE`/`SEARCH`/`FETCH`) is seen, ACROSS EVERY connection
    this server ever accepts, it closes the raw socket instead of
    answering -- the client sees EOF/a reset, never a clean response.
    `saltar` lets a test let the FIRST N occurrences through untouched
    (e.g. a first message's own FETCH) before cutting a LATER one, to
    prove an already-yielded message is never re-sent by the retry."""

    comando: str
    veces: int = 1
    saltar: int = 0


@dataclass(frozen=True)
class _RespuestaTransitoria:
    """The clean, no-exception half of the same retryable class (RFC
    5530): the `(saltar+1)`-th through `(saltar+veces)`-th time `comando`
    is seen, answers `NO [<codigo>] ...` instead of its normal response."""

    comando: str
    codigo: str
    veces: int = 1
    saltar: int = 0


class _ServidorImapFalso:
    """A real TCP server speaking just enough IMAP4 to drive `ClienteImap`
    -- one thread, closed with the `with` block. Every command line it
    receives is recorded in `comandos`, in order. One folder (`INBOX`) by
    default, from `mensajes`; pass `carpetas` instead for a server with
    several, as `BUZON-FUENTE-IMAP-CARPETAS-1`'s own tests do.

    BUZON-IMAP-REINTENTO-TRANSITORIO-1: this server now accepts MORE THAN
    ONE connection in sequence (`conexiones_aceptadas` counts them) -- a
    retrying `ClienteImap` reconnects after a transient failure, so a test
    proving the retry actually happened needs a server that can be
    reconnected TO. Every test that never configures `interrumpir_en`/
    `responder_no_en` still only ever makes the one connection it always
    did."""

    def __init__(
        self,
        mensajes: list[_MensajeFalso] | None = None,
        *,
        uidvalidity: int = 1000,
        uidnext: int | None = None,
        fallar_login: bool = False,
        carpetas: list[_CarpetaFalsa] | None = None,
        delimitador: str = "/",
        carpetas_examine_falla: frozenset[str] = frozenset(),
        uids_fetch_falla: frozenset[int] = frozenset(),
        busqueda_since_falla_en: frozenset[str] = frozenset(),
        interrumpir_en: _CorteConexion | None = None,
        responder_no_en: _RespuestaTransitoria | None = None,
    ) -> None:
        self._delimitador = delimitador
        self._interrumpir_en = interrumpir_en
        self._interrumpir_vistos = 0
        self._responder_no_en = responder_no_en
        self._responder_no_vistos = 0
        self.conexiones_aceptadas = 0
        # BUZON-IMAP-MENSAJE-AISLADO-1: a named folder whose `EXAMINE`
        # always answers NO (a server-side problem with THAT folder, not a
        # connection failure), or a UID whose FETCH always answers NO --
        # proving one broken folder or message never blocks every other
        # one in the same pass.
        self._carpetas_examine_falla = carpetas_examine_falla
        self._uids_fetch_falla = uids_fetch_falla
        # BUZON-CARPETAS-CONTEO-NO-LEIDAS-1: a named folder whose `UID
        # SEARCH SINCE` always answers NO (the server itself refusing that
        # specific SEARCH, never a connection failure) -- proving the
        # 7-day Junk/Spam count says so rather than guessing when it
        # cannot be measured.
        self._busqueda_since_falla_en = busqueda_since_falla_en
        if carpetas is None:
            carpetas = [
                _CarpetaFalsa(
                    nombre="INBOX",
                    mensajes={m.uid: m for m in (mensajes or [])},
                    uidvalidity=uidvalidity,
                    uidnext=uidnext,
                )
            ]
        self.carpetas = {c.nombre: c for c in carpetas}
        self._carpeta_seleccionada: _CarpetaFalsa | None = None
        self.fallar_login = fallar_login
        self.comandos: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.puerto = self._sock.getsockname()[1]
        self._sock.listen(1)
        self._hilo = threading.Thread(target=self._atender, daemon=True)
        self._hilo.start()

    @property
    def host(self) -> str:
        return "127.0.0.1"

    def __enter__(self) -> "_ServidorImapFalso":
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            self._sock.close()
        except OSError:
            pass
        self._hilo.join(timeout=2)

    def _atender(self) -> None:
        while True:
            try:
                conexion, _ = self._sock.accept()
            except OSError:
                return
            self.conexiones_aceptadas += 1
            try:
                self._atender_una_conexion(conexion)
            except OSError:
                pass
            finally:
                try:
                    conexion.close()
                except OSError:
                    pass

    def _comando_logico(self, comando: str, resto2: str) -> str | None:
        """The name `interrumpir_en`/`responder_no_en` match against:
        `LIST`, `EXAMINE` (covers `SELECT` too -- this client never sends
        it, but a future caller might), or a `UID`'s own sub-command
        (`SEARCH`/`FETCH`). `None` for anything else (`CAPABILITY`,
        `LOGIN`, `LOGOUT`), which this mechanism never touches."""
        if comando in ("EXAMINE", "SELECT"):
            return "EXAMINE"
        if comando in ("LIST", "LOGIN", "LOGOUT", "CAPABILITY"):
            return comando if comando == "LIST" else None
        if comando == "UID":
            sub, _, _ = resto2.partition(" ")
            return sub.upper()
        return None

    def _debe_cortar(self, logico: str | None) -> bool:
        if logico is None or self._interrumpir_en is None or self._interrumpir_en.comando != logico:
            return False
        self._interrumpir_vistos += 1
        c = self._interrumpir_en
        return c.saltar < self._interrumpir_vistos <= c.saltar + c.veces

    def _codigo_no_transitorio(self, logico: str | None) -> str | None:
        if logico is None or self._responder_no_en is None or self._responder_no_en.comando != logico:
            return None
        self._responder_no_vistos += 1
        r = self._responder_no_en
        if r.saltar < self._responder_no_vistos <= r.saltar + r.veces:
            return r.codigo
        return None

    def _atender_una_conexion(self, conexion: socket.socket) -> None:
        archivo = conexion.makefile("rwb")

        def enviar_texto(linea: str) -> None:
            archivo.write(linea.encode("utf-8") + b"\r\n")
            archivo.flush()

        def enviar_bytes(datos: bytes) -> None:
            archivo.write(datos)
            archivo.flush()

        enviar_texto("* OK fake imap ready")
        while True:
            linea = archivo.readline()
            if not linea:
                break
            texto = linea.decode("utf-8", errors="replace").rstrip("\r\n")
            self.comandos.append(texto)
            tag, _, resto = texto.partition(" ")
            comando, _, resto2 = resto.partition(" ")
            comando = comando.upper()

            logico = self._comando_logico(comando, resto2)
            if self._debe_cortar(logico):
                # BUZON-IMAP-REINTENTO-TRANSITORIO-1 -- simulate a dropped
                # connection: close the raw socket without answering at
                # all, rather than send any response line.
                return
            codigo = self._codigo_no_transitorio(logico)
            if codigo is not None:
                enviar_texto(f"{tag} NO [{codigo}] try again")
                continue

            if comando == "CAPABILITY":
                enviar_texto("* CAPABILITY IMAP4rev1")
                enviar_texto(f"{tag} OK CAPABILITY completed")
            elif comando == "LOGIN":
                if self.fallar_login:
                    enviar_texto(f"{tag} NO LOGIN failed")
                else:
                    enviar_texto(f"{tag} OK LOGIN completed")
            elif comando == "LIST":
                for carpeta in self.carpetas.values():
                    banderas_str = " ".join(carpeta.banderas)
                    enviar_texto(f'* LIST ({banderas_str}) "{self._delimitador}" "{carpeta.nombre}"')
                enviar_texto(f"{tag} OK LIST completed")
            elif comando in ("EXAMINE", "SELECT"):
                nombre_carpeta = _desentrecomillar(resto2)
                carpeta = self.carpetas.get(nombre_carpeta)
                if nombre_carpeta in self._carpetas_examine_falla:
                    enviar_texto(f"{tag} NO [SERVERFAILURE] cannot examine this mailbox")
                elif carpeta is None:
                    enviar_texto(f"{tag} NO [NONEXISTENT] no such mailbox")
                else:
                    self._carpeta_seleccionada = carpeta
                    enviar_texto(f"* {len(carpeta.mensajes)} EXISTS")
                    enviar_texto(f"* OK [UIDVALIDITY {carpeta.uidvalidity}] UIDs valid")
                    enviar_texto(f"* OK [UIDNEXT {carpeta.uidnext}] Predicted next UID")
                    etiqueta = "READ-ONLY" if comando == "EXAMINE" else "READ-WRITE"
                    enviar_texto(f"{tag} OK [{etiqueta}] {comando} completed")
            elif comando == "UID":
                self._manejar_uid(tag, resto2, enviar_texto, enviar_bytes)
            elif comando == "LOGOUT":
                enviar_texto("* BYE logout")
                enviar_texto(f"{tag} OK LOGOUT completed")
                break
            else:
                enviar_texto(f"{tag} BAD unknown command")

    def _manejar_uid(self, tag: str, resto: str, enviar_texto, enviar_bytes) -> None:
        sub, _, resto2 = resto.partition(" ")
        sub = sub.upper()
        if sub == "SEARCH":
            carpeta_actual = (
                self._carpeta_seleccionada.nombre if self._carpeta_seleccionada is not None else None
            )
            if resto2.strip().upper().startswith("SINCE") and carpeta_actual in self._busqueda_since_falla_en:
                enviar_texto(f"{tag} NO [SERVERFAILURE] cannot search this mailbox")
                return
            uids = self._buscar(resto2)
            enviar_texto("* SEARCH " + " ".join(str(u) for u in uids))
            enviar_texto(f"{tag} OK UID SEARCH completed")
        elif sub == "FETCH":
            uid_str, _, items = resto2.partition(" ")
            self._fetch(tag, int(uid_str), items, enviar_texto, enviar_bytes)
        else:
            enviar_texto(f"{tag} BAD unknown UID command")

    @property
    def _mensajes_carpeta_actual(self) -> dict[int, _MensajeFalso]:
        if self._carpeta_seleccionada is None:
            return {}
        return self._carpeta_seleccionada.mensajes

    def _buscar(self, criterio: str) -> list[int]:
        mensajes = self._mensajes_carpeta_actual
        primero, _, resto = criterio.partition(" ")
        primero = primero.upper()
        if primero == "ALL":
            return sorted(mensajes)
        if primero == "SINCE":
            fecha = self._parsear_fecha(resto.strip())
            return sorted(uid for uid, mensaje in mensajes.items() if self._fecha_de(mensaje.internaldate) >= fecha)
        if primero == "UID":
            inicio_str = resto.split(":")[0]
            inicio = int(inicio_str)
            return sorted(uid for uid in mensajes if uid >= inicio)
        return []

    @staticmethod
    def _parsear_fecha(cadena: str) -> datetime.date:
        dia, mes_str, anio = cadena.split("-")
        return datetime.date(int(anio), _MESES_INDICE[mes_str], int(dia))

    @classmethod
    def _fecha_de(cls, internaldate: str) -> datetime.date:
        return cls._parsear_fecha(internaldate.split(" ")[0])

    def _fetch(self, tag: str, uid: int, items: str, enviar_texto, enviar_bytes) -> None:
        if uid in self._uids_fetch_falla:
            enviar_texto(f"{tag} NO [SERVERFAILURE] cannot fetch this message")
            return
        mensaje = self._mensajes_carpeta_actual.get(uid)
        if mensaje is None:
            enviar_texto(f"{tag} OK UID FETCH completed")
            return

        quiere_uid = "UID" in items
        quiere_internaldate = "INTERNALDATE" in items
        quiere_bodystructure = "BODYSTRUCTURE" in items
        quiere_header = "HEADER.FIELDS" in items
        coincidencia_seccion = re.search(r"BODY\.PEEK\[([0-9.]+)\]", items)

        prefijo_partes = []
        if quiere_uid:
            prefijo_partes.append(f"UID {uid}")
        if quiere_internaldate:
            prefijo_partes.append(f'INTERNALDATE "{mensaje.internaldate}"')
        prefijo = f"* {uid} FETCH (" + " ".join(prefijo_partes)

        if quiere_header:
            literal = mensaje.headers
            if prefijo_partes:
                prefijo += " "
            prefijo += f"BODY[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)] {{{len(literal)}}}"
            enviar_bytes(prefijo.encode("utf-8") + b"\r\n")
            enviar_bytes(literal)
            sufijo = (
                f" BODYSTRUCTURE {mensaje.bodystructure_cruda or _bodystructure_mensaje(mensaje.partes)})"
                if quiere_bodystructure
                else ")"
            )
            enviar_bytes(sufijo.encode("utf-8") + b"\r\n")
        elif coincidencia_seccion:
            literal = self._contenido_parte(mensaje, coincidencia_seccion.group(1))
            if prefijo_partes:
                prefijo += " "
            prefijo += f"BODY[{coincidencia_seccion.group(1)}] {{{len(literal)}}}"
            enviar_bytes(prefijo.encode("utf-8") + b"\r\n")
            enviar_bytes(literal)
            enviar_bytes(b")\r\n")
        else:
            if quiere_bodystructure:
                if prefijo_partes:
                    prefijo += " "
                prefijo += f"BODYSTRUCTURE {mensaje.bodystructure_cruda or _bodystructure_mensaje(mensaje.partes)}"
            enviar_bytes((prefijo + ")").encode("utf-8") + b"\r\n")

        enviar_texto(f"{tag} OK UID FETCH completed")

    @staticmethod
    def _contenido_parte(mensaje: _MensajeFalso, numero: str) -> bytes:
        parte = mensaje.partes[0] if len(mensaje.partes) == 1 else mensaje.partes[int(numero) - 1]
        if parte.codificacion == "BASE64":
            import base64

            return base64.b64encode(parte.contenido)
        return parte.contenido


def _conectar_a(servidor: _ServidorImapFalso):
    import imaplib

    def construir(host: str, puerto: int):
        return imaplib.IMAP4(servidor.host, servidor.puerto)

    return construir


def _cliente(
    servidor: _ServidorImapFalso,
    *,
    cursor_proveedor_inicial: str | None = None,
    carpetas: list[str] | None = None,
) -> ClienteImap:
    return ClienteImap(
        host=servidor.host,
        puerto=servidor.puerto,
        usuario="legal@duna.solutions",
        password="app-password",
        cursor_proveedor_inicial=cursor_proveedor_inicial,
        carpetas=carpetas,
        construir_conexion=_conectar_a(servidor),
        # BUZON-IMAP-REINTENTO-TRANSITORIO-1 -- no test here waits out a
        # real backoff; a retry (when one is provoked) sleeps zero seconds
        # instead of `ClienteImap`'s own real `time.sleep` default.
        dormir=lambda segundos: None,
    )


_DESDE = datetime.datetime(2026, 2, 1, tzinfo=datetime.UTC)


# ---------------------------------------------------------------------------
# Read-only, by construction: EXAMINE never SELECT, BODY.PEEK never BODY,
# and no STORE/COPY/MOVE/EXPUNGE anywhere this client talks.
# ---------------------------------------------------------------------------


def test_examine_nunca_select_y_ningun_comando_de_escritura() -> None:
    mensajes = [_mensaje_con_adjunto(1)]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        metadatos = cliente.listar_adjuntos_metadata("1")
        cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    verbos = [c.partition(" ")[2].split(" ")[0].upper() for c in servidor.comandos]
    assert "EXAMINE" in verbos
    assert "SELECT" not in verbos
    for prohibido in ("STORE", "COPY", "MOVE", "EXPUNGE"):
        assert prohibido not in verbos
    # Every content fetch uses BODY.PEEK[...], never a bare BODY[...].
    comandos_fetch = [c for c in servidor.comandos if " UID FETCH " in c]
    assert comandos_fetch, "no UID FETCH command was ever sent"
    for comando in comandos_fetch:
        if "BODY.PEEK[" in comando or "BODY[" not in comando:
            continue
        pytest.fail(f"a FETCH asked for BODY[...] without .PEEK: {comando}")


def test_cerrar_sin_conectar_nunca_es_un_error() -> None:
    # __init__ does no I/O at all -- closing a client that was never used
    # must be a safe no-op (so `construir_proveedor` + `cerrar()` never
    # raises outside `sincronizar.py`'s own try/except).
    cliente = ClienteImap(
        host="127.0.0.1", puerto=1, usuario="x", password="y", construir_conexion=lambda h, p: None
    )
    cliente.cerrar()


# ---------------------------------------------------------------------------
# Listing, metadata and content.
# ---------------------------------------------------------------------------


def test_listar_mensajes_simple_sin_adjuntos() -> None:
    mensajes = [_mensaje_simple(1, remitente="notificaciones@banco-ejemplo.com", asunto="factura")]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert len(resultado) == 1
    mensaje = resultado[0]
    assert mensaje.id == "1"
    assert mensaje.remitente == "notificaciones@banco-ejemplo.com"
    assert mensaje.asunto == "factura"
    assert mensaje.tiene_adjuntos is False
    assert mensaje.recibido_en == datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.UTC)
    assert mensaje.internet_message_id == "<m1@mail.example>"
    assert json.loads(mensaje.cursor_proveedor) == {"INBOX": "1000:1"}


def test_listar_mensajes_con_adjunto_marca_tiene_adjuntos() -> None:
    mensajes = [_mensaje_con_adjunto(1)]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado[0].tiene_adjuntos is True


def test_listar_mensajes_expone_uidnext_por_carpeta_examinada() -> None:
    # BUZON-SILENCIO-SIN-CORREO-NUEVO-1 -- `cli.py` reads this attribute
    # the same way it already reads `omitidos_por_error_proveedor`, to
    # tell "the provider has nothing new" apart from "something is wrong".
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1)}, uidvalidity=1000, uidnext=36)
    newsletter = _CarpetaFalsa(nombre="Newsletter", mensajes={1: _mensaje_simple(1)}, uidvalidity=2000, uidnext=2)
    with _ServidorImapFalso(carpetas=[inbox, newsletter]) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert cliente.carpetas_uidnext == {"INBOX": 36, "Newsletter": 2}


def test_carpeta_cuyo_examine_falla_nunca_aparece_en_carpetas_uidnext() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1)}, uidvalidity=1000, uidnext=36)
    facturas = _CarpetaFalsa(nombre="Facturas", mensajes={1: _mensaje_simple(1)})
    with _ServidorImapFalso(
        carpetas=[inbox, facturas], carpetas_examine_falla=frozenset({"Facturas"})
    ) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert cliente.carpetas_uidnext == {"INBOX": 36}


def test_listar_adjuntos_metadata_y_obtener_mensaje_completo() -> None:
    mensajes = [
        _mensaje_con_adjunto(
            1, nombre_adjunto="factura.zip", contenido_adjunto=b"PK\x03\x04contenido-zip", cuerpo=b"ver adjunto"
        )
    ]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        assert len(metadatos) == 1
        assert metadatos[0].nombre == "factura.zip"
        assert metadatos[0].es_en_linea is False

        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert completo.cuerpo_html == "ver adjunto"
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "factura.zip"
    assert completo.adjuntos[0].contenido == b"PK\x03\x04contenido-zip"


def test_charset_de_cuerpo_desconocido_no_bloquea_la_pasada() -> None:
    """A BODYSTRUCTURE `CHARSET` parameter that is not a codec Python
    recognises (a typo, or a name this client has simply never seen, on
    the sender's own `Content-Type` header) must never crash `obtener_
    mensaje_completo`: before this slice `crudo.decode(charset, ...)`
    raised `LookupError` straight out of this call, uncaught by
    `sincronizar.ejecutar_pasada`'s own loop, which stopped the WHOLE
    pass on this one message's body and, since the datetime cursor is
    never advanced past a message that keeps failing, retried and failed
    identically on every future pass. Falls back to UTF-8, recovering the
    body correctly here because the bytes themselves ARE valid UTF-8 --
    only the declared charset NAME is bogus."""
    mensaje = _MensajeFalso(
        uid=1,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=b"From: a@b.com\r\nSubject: hola\r\nMessage-Id: <m1@mail.example>\r\n\r\n",
        partes=[
            _ParteFalsa(
                "TEXT", "PLAIN", "café ☕".encode("utf-8"), parametros={"CHARSET": "bogus-charset-xyz"}
            )
        ],
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert completo.cuerpo_html == "café ☕"


def test_adjunto_sobre_el_limite_de_tamano_no_se_descarga() -> None:
    """BUZON-ADJUNTO-TAMANO-PREFILTRO-1 -- BODYSTRUCTURE already carries
    this part's own octet count; a file already known to be over `adjuntos.
    LIMITE_TAMANO_ARCHIVO_BYTES` must never reach the `BODY.PEEK` fetch at
    all."""
    from duna_buzon.adjuntos import LIMITE_TAMANO_ARCHIVO_BYTES

    mensajes = [
        _mensaje_con_adjunto(
            1,
            nombre_adjunto="grande.zip",
            contenido_adjunto=b"PK\x03\x04" + b"0" * LIMITE_TAMANO_ARCHIVO_BYTES,
        )
    ]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        assert metadatos[0].tamano == LIMITE_TAMANO_ARCHIVO_BYTES + 4

        completo = cliente.obtener_mensaje_completo("1", metadatos)
        comandos_antes_de_cerrar = len(servidor.comandos)
        cliente.cerrar()

    assert not completo.adjuntos
    assert completo.adjuntos_descartados_por_tamano == 1
    comandos_fetch_seccion = [
        c for c in servidor.comandos[:comandos_antes_de_cerrar] if "BODY.PEEK[2]" in c
    ]
    assert not comandos_fetch_seccion


def test_adjunto_en_linea_se_lista_pero_nunca_se_descarga() -> None:
    mensajes = [_mensaje_con_adjunto(1, nombre_adjunto="logo.png", adjunto_en_linea=True)]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        assert metadatos[0].es_en_linea is True

        completo = cliente.obtener_mensaje_completo("1", metadatos)
        comandos_antes_de_cerrar = len(servidor.comandos)
        cliente.cerrar()

    # The inline part's own BODY.PEEK[<n>] is never fetched.
    assert not completo.adjuntos
    comandos_fetch_seccion = [
        c for c in servidor.comandos[:comandos_antes_de_cerrar] if "BODY.PEEK[2]" in c
    ]
    assert not comandos_fetch_seccion


def test_adjunto_en_linea_con_nombre_financiero_se_descarga_de_todos_modos() -> None:
    """A bank that marks a real PDF/XML/ZIP statement `Content-Disposition:
    inline` must not have it silently dropped -- that same filename is
    exactly why `reglas.coincide` matched the message in the first place
    (BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-G)."""
    mensajes = [
        _mensaje_con_adjunto(
            1,
            nombre_adjunto="extracto.pdf",
            contenido_adjunto=b"%PDF-extracto",
            adjunto_en_linea=True,
        )
    ]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        assert metadatos[0].es_en_linea is True

        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].nombre == "extracto.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-extracto"
    assert completo.adjuntos_en_linea_incluidos == 1


def test_adjunto_con_nombre_rfc2231_continuado_se_decodifica() -> None:
    """RFC 2231 continuation (`FILENAME*0*`, `FILENAME*1*`, ...) is a real,
    common shape for a non-ASCII attachment name -- `_particionar_body
    structure`'s own plain `FILENAME` lookup never matched any of these
    keys, so the name was silently lost and every attachment fell back to
    the generic `"adjunto"` (`_particionar_bodystructure`'s own `nombre or
    "adjunto"`), even though the bytes themselves were always fetched and
    forwarded intact (BUZON-IMAP-FILENAME-RFC2231-1)."""
    mensaje = _MensajeFalso(
        uid=1,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=b"From: a@b.com\r\nSubject: factura\r\nMessage-Id: <m1@mail.example>\r\n\r\n",
        partes=[
            _ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"}),
            _ParteFalsa(
                "APPLICATION",
                "PDF",
                b"%PDF-contenido",
                parametros={"NAME": "comprobante.pdf"},
                disposicion=(
                    "ATTACHMENT",
                    {"FILENAME*0*": "UTF-8''comprobante_", "FILENAME*1*": "ni%C3%B1o.pdf"},
                ),
                codificacion="BASE64",
            ),
        ],
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        assert metadatos[0].nombre == "comprobante_niño.pdf"

        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert completo.adjuntos[0].nombre == "comprobante_niño.pdf"
    assert completo.adjuntos[0].contenido == b"%PDF-contenido"


def test_adjunto_con_nombre_rfc2231_extendido_sin_continuacion_se_decodifica() -> None:
    """The single-segment extended form (`FILENAME*`, no digit) is RFC
    2231's own shortest shape: the whole value already fits in one
    parameter, so no `*0*`/`*1*` continuation is needed."""
    mensaje = _MensajeFalso(
        uid=1,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=b"From: a@b.com\r\nSubject: factura\r\nMessage-Id: <m1@mail.example>\r\n\r\n",
        partes=[
            _ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"}),
            _ParteFalsa(
                "APPLICATION",
                "PDF",
                b"%PDF-contenido",
                disposicion=("ATTACHMENT", {"FILENAME*": "UTF-8''extracto_%E2%82%AC.pdf"}),
                codificacion="BASE64",
            ),
        ],
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        cliente.cerrar()

    assert metadatos[0].nombre == "extracto_€.pdf"


def test_adjunto_con_nombre_rfc2231_en_content_type_name_sin_disposicion() -> None:
    """The same RFC 2231 continuation also appears on the Content-Type
    `NAME` parameter -- `_particionar_bodystructure`'s own fallback path,
    used whenever a message carries no Content-Disposition filename at
    all, needs the identical decoding, not a second, divergent one."""
    mensaje = _MensajeFalso(
        uid=1,
        internaldate="01-Mar-2026 10:00:00 +0000",
        headers=b"From: a@b.com\r\nSubject: factura\r\nMessage-Id: <m1@mail.example>\r\n\r\n",
        partes=[
            _ParteFalsa("TEXT", "PLAIN", b"ver adjunto", parametros={"CHARSET": "utf-8"}),
            _ParteFalsa(
                "APPLICATION",
                "PDF",
                b"%PDF-contenido",
                parametros={"NAME*0*": "UTF-8''se%C3%B1a_", "NAME*1*": "de_pago.pdf"},
                codificacion="BASE64",
            ),
        ],
    )
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        cliente.cerrar()

    assert metadatos[0].nombre == "seña_de_pago.pdf"


def test_listar_mensajes_seguido_de_metadata_y_completo_no_repite_bodystructure() -> None:
    """BUZON-IMAP-BODYSTRUCTURE-CACHE-1: the real flow (`sincronizar.
    ejecutar_pasada`) always calls `listar_adjuntos_metadata`/
    `obtener_mensaje_completo` for the exact message `listar_mensajes` just
    yielded, before asking this generator for another one -- so the
    BODYSTRUCTURE that combined FETCH already parsed is reused for both,
    never fetched a second or third time over the wire."""
    mensajes = [
        _mensaje_con_adjunto(
            1, nombre_adjunto="factura.zip", contenido_adjunto=b"PK\x03\x04contenido-zip", cuerpo=b"ver adjunto"
        )
    ]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        resumenes = list(cliente.listar_mensajes(_DESDE))
        assert len(resumenes) == 1
        metadatos = cliente.listar_adjuntos_metadata(resumenes[0].id)
        completo = cliente.obtener_mensaje_completo(resumenes[0].id, metadatos)
        cliente.cerrar()

    assert completo.cuerpo_html == "ver adjunto"
    assert len(completo.adjuntos) == 1
    assert completo.adjuntos[0].contenido == b"PK\x03\x04contenido-zip"

    # A standalone "(BODYSTRUCTURE)"-only FETCH (never combined with
    # HEADER.FIELDS) is what `listar_adjuntos_metadata`/
    # `obtener_mensaje_completo` issued before this slice, every time --
    # now neither does, for this exact message.
    fetch_bodystructure_solo = [
        c for c in servidor.comandos if "UID FETCH" in c and c.rstrip().endswith("(BODYSTRUCTURE)")
    ]
    assert fetch_bodystructure_solo == []


def test_listar_adjuntos_metadata_standalone_sin_listar_mensajes_sigue_funcionando() -> None:
    """The cache is a pure optimization, never a requirement: called on
    its own (no `listar_mensajes` ever run on this client), both methods
    still fetch BODYSTRUCTURE fresh and return the right answer, exactly
    as before this slice (`test_listar_adjuntos_metadata_y_obtener_mensaje_
    completo` already covers the same shape; this one also asserts the
    fetch actually happened, unaffected by any cache)."""
    mensajes = [_mensaje_con_adjunto(1, nombre_adjunto="factura.zip")]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos = cliente.listar_adjuntos_metadata("1")
        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert len(metadatos) == 1
    assert len(completo.adjuntos) == 1
    fetch_bodystructure_solo = [
        c for c in servidor.comandos if "UID FETCH" in c and c.rstrip().endswith("(BODYSTRUCTURE)")
    ]
    assert len(fetch_bodystructure_solo) == 2


def test_mensaje_mas_antiguo_que_desde_se_descarta_en_el_filtro_since() -> None:
    # The SINCE fallback only has day granularity -- a message from the
    # SAME day but before the exact `desde` timestamp must still be
    # excluded, exactly like Graph's own precise `$filter` would exclude
    # it.
    desde = datetime.datetime(2026, 3, 1, 9, 0, tzinfo=datetime.UTC)
    mensajes = [_mensaje_simple(1, internaldate="01-Mar-2026 08:00:00 +0000")]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(desde))
        cliente.cerrar()

    assert resultado == []


# ---------------------------------------------------------------------------
# The cursor: (UIDVALIDITY, UID).
# ---------------------------------------------------------------------------


def test_sin_cursor_previo_usa_since_por_fecha() -> None:
    mensajes = [_mensaje_simple(1), _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000")]
    with _ServidorImapFalso(mensajes, uidvalidity=1000) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial=None)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"1", "2"}
    assert any("UID SEARCH SINCE" in c for c in servidor.comandos)


def test_cursor_con_misma_uidvalidity_reanuda_por_uid() -> None:
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000"),
        _mensaje_simple(3, internaldate="03-Mar-2026 10:00:00 +0000"),
    ]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=4) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"2", "3"}
    assert any("UID SEARCH UID 2:*" in c for c in servidor.comandos)
    assert not any("SINCE" in c for c in servidor.comandos)


def test_cursor_al_dia_no_emite_ninguna_busqueda() -> None:
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=2) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado == []
    assert not any("UID SEARCH" in c for c in servidor.comandos)


def test_uidvalidity_distinta_cae_de_nuevo_a_since() -> None:
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes, uidvalidity=2000, uidnext=2) as servidor:
        # The stored cursor names a UIDVALIDITY the server no longer has
        # -- it must be treated as unusable, never blindly resumed from.
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:50")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"1"}
    assert any("UID SEARCH SINCE" in c for c in servidor.comandos)
    assert json.loads(resultado[0].cursor_proveedor) == {"INBOX": "2000:1"}


# ---------------------------------------------------------------------------
# BUZON-IMAP-FECHA-DROP-VISIBLE-1: the UID watermark, never the date, is
# the truth about "new in this folder" -- a UID past the stored watermark
# is forwarded whatever its own INTERNALDATE says, and a message the
# SINCE-date fallback itself skips is counted and still advances the
# watermark, never a bare, silent `continue`.
# ---------------------------------------------------------------------------


def test_mensaje_con_fecha_antigua_pero_uid_nuevo_en_resumen_se_ve_y_se_reenvia_una_vez() -> None:
    # UID 2 is past the stored watermark (UID 1) -- genuinely new in this
    # folder -- even though its own INTERNALDATE is long before `desde`,
    # exactly like a server-side filing rule (e.g. Zoho moving a message
    # into a different folder) can leave it. Before this slice this was
    # silently dropped on the date check alone, uncounted, and the
    # watermark never advanced past it, so it repeated forever.
    desde = datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        _mensaje_simple(2, internaldate="01-Jan-2026 09:00:00 +0000", asunto="archivado"),
    ]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=3) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(desde))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"2"}
    assert resultado[0].asunto == "archivado"
    assert cliente.omitidos_por_fecha_proveedor == 0
    cursor_final = json.loads(resultado[-1].cursor_proveedor)
    assert cursor_final == {"INBOX": "1000:2"}

    # A second pass, resuming from the now-advanced watermark, never sees
    # it again -- the cursor and watermark both moved past it for good.
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=3) as servidor2:
        cliente2 = _cliente(servidor2, cursor_proveedor_inicial=json.dumps(cursor_final))
        resultado2 = list(cliente2.listar_mensajes(desde))
        cliente2.cerrar()

    assert resultado2 == []


def test_fecha_antigua_en_fallback_since_se_cuenta_y_avanza_el_cursor() -> None:
    # No usable stored cursor for "INBOX" (first-ever pass) -- the
    # SINCE-date fallback is used, and its own day granularity still
    # excludes a message from before `desde`. That skip is now counted
    # (`omitidos_por_fecha_proveedor`), never a bare `continue`, and the
    # watermark advances past it anyway -- proven here by "Zeta" (sorted
    # after "INBOX", so examined second) yielding a message whose own
    # `cursor_proveedor` snapshot already carries INBOX's advanced
    # watermark, even though INBOX itself never yielded anything this pass.
    desde = datetime.datetime(2026, 3, 1, 9, 0, tzinfo=datetime.UTC)
    inbox = _CarpetaFalsa(
        nombre="INBOX",
        mensajes={1: _mensaje_simple(1, internaldate="01-Mar-2026 08:00:00 +0000")},
        uidvalidity=1000,
        uidnext=2,
    )
    zeta = _CarpetaFalsa(
        nombre="Zeta",
        mensajes={1: _mensaje_simple(1, internaldate="02-Mar-2026 10:00:00 +0000", asunto="nueva")},
        uidvalidity=2000,
        uidnext=2,
    )
    with _ServidorImapFalso(carpetas=[inbox, zeta]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(desde))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"nueva"}
    assert cliente.omitidos_por_fecha_proveedor == 1
    cursor_final = json.loads(resultado[-1].cursor_proveedor)
    assert cursor_final == {"INBOX": "1000:1", "Zeta": "2000:1"}


# ---------------------------------------------------------------------------
# Multiple folders (BUZON-FUENTE-IMAP-CARPETAS-1): discovery, SPECIAL-USE
# and name-based exclusion, a per-folder cursor, and a per-folder
# UIDVALIDITY change.
# ---------------------------------------------------------------------------


def test_carpeta_trash_excluida_por_special_use_nunca_se_examina() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    trash = _CarpetaFalsa(
        nombre="Trash",
        banderas=("\\Trash",),
        mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")},
    )
    with _ServidorImapFalso(carpetas=[inbox, trash]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"INBOX"' in c for c in comandos_examine)
    assert not any('"Trash"' in c for c in comandos_examine)


def test_carpeta_excluida_por_nombre_cuando_special_use_esta_ausente() -> None:
    # No `\Spam`/`\Junk` flag at all -- the server never advertised
    # SPECIAL-USE for this folder, so the name fallback applies.
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    spam = _CarpetaFalsa(nombre="Spam", mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")})
    with _ServidorImapFalso(carpetas=[inbox, spam]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    assert not any('"Spam"' in c for c in servidor.comandos if "EXAMINE" in c)


def test_carpeta_con_otro_special_use_nunca_cae_al_nombre() -> None:
    # Named exactly like a folder the name list would exclude, but the
    # server marks it `\Archive` -- a DIFFERENT SPECIAL-USE attribute, so
    # the server already answered "not Trash" and the name is never
    # consulted.
    archivo = _CarpetaFalsa(
        nombre="Trash", banderas=("\\Archive",), mensajes={1: _mensaje_simple(1, asunto="debe aparecer")}
    )
    with _ServidorImapFalso(carpetas=[archivo]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    assert any('"Trash"' in c for c in servidor.comandos if "EXAMINE" in c)


def test_carpeta_no_seleccionable_nunca_se_examina() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1)})
    contenedor = _CarpetaFalsa(nombre="[Gmail]", banderas=("\\Noselect",), mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, contenedor]) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert not any('"[Gmail]"' in c for c in servidor.comandos)


def test_tres_carpetas_con_trash_y_cambio_de_uidvalidity() -> None:
    inbox = _CarpetaFalsa(
        nombre="INBOX",
        mensajes={1: _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000")},
        uidvalidity=1000,
        uidnext=2,
    )
    facturas = _CarpetaFalsa(
        nombre="Facturas",
        mensajes={
            5: _mensaje_simple(5, internaldate="02-Mar-2026 10:00:00 +0000", asunto="factura antigua"),
            6: _mensaje_simple(6, internaldate="03-Mar-2026 10:00:00 +0000", asunto="factura nueva"),
        },
        # The server's own UIDVALIDITY for this folder today, DIFFERENT
        # from the 1500 the stored cursor below remembers.
        uidvalidity=2000,
        uidnext=7,
    )
    trash = _CarpetaFalsa(
        nombre="Trash",
        banderas=("\\Trash",),
        mensajes={1: _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000", asunto="nunca debe aparecer")},
        uidvalidity=1,
        uidnext=2,
    )
    cursor_inicial = json.dumps({"INBOX": "1000:1", "Facturas": "1500:3"})

    with _ServidorImapFalso(carpetas=[inbox, facturas, trash]) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial=cursor_inicial)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    # INBOX's cursor is already at UIDNEXT -- nothing new, no search
    # issued for it at all. Facturas' UIDVALIDITY changed (1500 -> 2000)
    # -- it restarts from the date cursor and returns BOTH its messages,
    # not just the one past UID 3. Trash is never examined.
    assert {m.id for m in resultado} == {"5", "6"}
    assert all(m.asunto != "nunca debe aparecer" for m in resultado)
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"INBOX"' in c for c in comandos_examine)
    assert any('"Facturas"' in c for c in comandos_examine)
    assert not any('"Trash"' in c for c in comandos_examine)
    assert not any("UID SEARCH UID" in c for c in servidor.comandos)  # Facturas never resumed by UID

    cursor_final = json.loads(resultado[-1].cursor_proveedor)
    assert cursor_final == {"INBOX": "1000:1", "Facturas": "2000:6"}
    assert "Trash" not in cursor_final


def test_cursor_proveedor_formato_antiguo_se_lee_como_inbox() -> None:
    # A source that synced under BUZON-FUENTE-IMAP-1, before this slice,
    # persisted the bare "<uidvalidity>:<uid>" pair -- read as INBOX's own
    # cursor, since INBOX was the only folder that format could ever have
    # come from.
    inbox = _CarpetaFalsa(
        nombre="INBOX", mensajes={1: _mensaje_simple(1)}, uidvalidity=1000, uidnext=2
    )
    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado == []
    assert not any("UID SEARCH" in c for c in servidor.comandos)


# ---------------------------------------------------------------------------
# `diagnosticar_carpeta` (BUZON-CARPETAS-CONTEO-1): the `carpetas` operator
# command's own counts -- never used by `listar_mensajes`.
# ---------------------------------------------------------------------------


def test_diagnosticar_carpeta_con_marca_cuenta_los_uids_por_encima() -> None:
    mensajes = [_mensaje_simple(1), _mensaje_simple(2), _mensaje_simple(3), _mensaje_simple(4)]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=5) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:2")
        diagnostico = cliente.diagnosticar_carpeta("INBOX")
        cliente.cerrar()

    assert diagnostico == DiagnosticoCarpeta(
        mensajes=4, uidnext=5, uidvalidity=1000, marca=(1000, 2), nuevos=2
    )


def test_diagnosticar_carpeta_sin_marca_es_sin_marca() -> None:
    mensajes = [_mensaje_simple(1), _mensaje_simple(2)]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=3) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial=None)
        diagnostico = cliente.diagnosticar_carpeta("INBOX")
        cliente.cerrar()

    assert diagnostico.mensajes == 2
    assert diagnostico.uidnext == 3
    assert diagnostico.uidvalidity == 1000
    assert diagnostico.marca is None
    assert diagnostico.nuevos is None


def test_diagnosticar_carpeta_con_uidvalidity_distinta_no_cuenta() -> None:
    # The stored watermark names a UIDVALIDITY the server no longer has --
    # counting UIDs against it would mean nothing, since a live pass would
    # fall back to the date cursor instead of comparing UIDs. The stale
    # pair is still reported as `marca`, just never counted.
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes, uidvalidity=2000, uidnext=2) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:50")
        diagnostico = cliente.diagnosticar_carpeta("INBOX")
        cliente.cerrar()

    assert diagnostico.marca == (1000, 50)
    assert diagnostico.nuevos is None


def test_diagnosticar_carpeta_al_dia_no_emite_busqueda() -> None:
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=2) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        diagnostico = cliente.diagnosticar_carpeta("INBOX")
        cliente.cerrar()

    assert diagnostico.nuevos == 0
    assert not any("UID SEARCH" in c for c in servidor.comandos)


# ---------------------------------------------------------------------------
# `diagnosticar_carpeta_no_leida` (BUZON-CARPETAS-CONTEO-NO-LEIDAS-1): the
# `carpetas` operator command's own report for a folder this source does
# NOT read -- never used by `listar_mensajes`, never advances any cursor.
# ---------------------------------------------------------------------------


def test_diagnosticar_carpeta_no_leida_reporta_mensajes_y_uidnext() -> None:
    trash = _CarpetaFalsa(
        nombre="Trash",
        banderas=("\\Trash",),
        mensajes={1: _mensaje_simple(1), 2: _mensaje_simple(2)},
        uidvalidity=1000,
        uidnext=3,
    )
    with _ServidorImapFalso(carpetas=[trash]) as servidor:
        cliente = _cliente(servidor)
        diagnostico = cliente.diagnosticar_carpeta_no_leida("Trash", ("\\Trash",), desde_7_dias=_DESDE)
        cliente.cerrar()

    assert diagnostico == DiagnosticoCarpetaNoLeida(
        mensajes=2, uidnext=3, es_spam=False, ultimos_7_dias=None, ultimos_7_dias_error=None
    )
    # Not Junk/Spam -- the 7-day count is never even asked for.
    assert not any("UID SEARCH" in c for c in servidor.comandos)


def test_diagnosticar_carpeta_no_leida_cuenta_llegados_en_spam_por_bandera() -> None:
    spam = _CarpetaFalsa(
        nombre="Spam",
        banderas=("\\Junk",),
        mensajes={
            1: _mensaje_simple(1, internaldate="01-Feb-2026 10:00:00 +0000"),  # older than 7 days
            2: _mensaje_simple(2, internaldate="09-Mar-2026 10:00:00 +0000"),  # within 7 days
            3: _mensaje_simple(3, internaldate="10-Mar-2026 09:00:00 +0000"),  # within 7 days
        },
    )
    desde_7_dias = datetime.datetime(2026, 3, 3, tzinfo=datetime.UTC)
    with _ServidorImapFalso(carpetas=[spam]) as servidor:
        cliente = _cliente(servidor)
        diagnostico = cliente.diagnosticar_carpeta_no_leida(
            "Spam", ("\\Junk",), desde_7_dias=desde_7_dias
        )
        cliente.cerrar()

    assert diagnostico.es_spam is True
    assert diagnostico.ultimos_7_dias == 2
    assert diagnostico.ultimos_7_dias_error is None
    assert any("UID SEARCH SINCE" in c for c in servidor.comandos)


def test_diagnosticar_carpeta_no_leida_detecta_spam_por_nombre_sin_bandera() -> None:
    carpeta = _CarpetaFalsa(nombre="Junk Email", mensajes={})
    with _ServidorImapFalso(carpetas=[carpeta]) as servidor:
        cliente = _cliente(servidor)
        diagnostico = cliente.diagnosticar_carpeta_no_leida("Junk Email", (), desde_7_dias=_DESDE)
        cliente.cerrar()

    assert diagnostico.es_spam is True
    assert diagnostico.ultimos_7_dias == 0


def test_diagnosticar_carpeta_no_leida_otro_special_use_nunca_es_spam_por_nombre() -> None:
    # A folder named "Spam" but flagged with a DIFFERENT known SPECIAL-USE
    # attribute -- the server already answered the question, so the name
    # fallback is never consulted.
    carpeta = _CarpetaFalsa(nombre="Spam", banderas=("\\Archive",), mensajes={})
    with _ServidorImapFalso(carpetas=[carpeta]) as servidor:
        cliente = _cliente(servidor)
        diagnostico = cliente.diagnosticar_carpeta_no_leida("Spam", ("\\Archive",), desde_7_dias=_DESDE)
        cliente.cerrar()

    assert diagnostico.es_spam is False
    assert diagnostico.ultimos_7_dias is None


def test_diagnosticar_carpeta_no_leida_examine_fallido_propaga_error() -> None:
    trash = _CarpetaFalsa(nombre="Trash", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(carpetas=[trash], carpetas_examine_falla=frozenset({"Trash"})) as servidor:
        cliente = _cliente(servidor)
        with pytest.raises(ClienteImapErrorTransitorio):
            cliente.diagnosticar_carpeta_no_leida("Trash", ("\\Trash",), desde_7_dias=_DESDE)
        cliente.cerrar()


def test_diagnosticar_carpeta_no_leida_busqueda_since_fallida_no_adivina() -> None:
    spam = _CarpetaFalsa(nombre="Spam", banderas=("\\Junk",), mensajes={1: _mensaje_simple(1)})
    with _ServidorImapFalso(carpetas=[spam], busqueda_since_falla_en=frozenset({"Spam"})) as servidor:
        cliente = _cliente(servidor)
        diagnostico = cliente.diagnosticar_carpeta_no_leida("Spam", ("\\Junk",), desde_7_dias=_DESDE)
        cliente.cerrar()

    # MESSAGES/UIDNEXT are still good -- only the 7-day count itself failed.
    assert diagnostico.mensajes == 1
    assert diagnostico.es_spam is True
    assert diagnostico.ultimos_7_dias is None
    assert diagnostico.ultimos_7_dias_error is not None


def test_dos_carpetas_mismo_uid_no_colisionan_en_internet_message_id() -> None:
    # Two different folders can each have their own UID 1 under the same
    # UIDVALIDITY -- the Message-Id fallback must stay unique across them.
    def _sin_message_id(uid: int) -> _MensajeFalso:
        return _MensajeFalso(
            uid=uid,
            internaldate="01-Mar-2026 10:00:00 +0000",
            headers=b"From: a@b.com\r\nSubject: factura\r\n\r\n",
            partes=[_ParteFalsa("TEXT", "PLAIN", b"cuerpo")],
        )

    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _sin_message_id(1)}, uidvalidity=1000)
    facturas = _CarpetaFalsa(nombre="Facturas", mensajes={1: _sin_message_id(1)}, uidvalidity=1000)
    with _ServidorImapFalso(carpetas=[inbox, facturas]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert len({m.internet_message_id for m in resultado}) == 2


# ---------------------------------------------------------------------------
# `carpetas` narrowing (BUZON-IMAP-CARPETAS-INCLUIDAS-1): a shared-mailbox
# IMAP source reads ONLY the folders its own `fuente.json` names, never the
# signed-in account's own personal folders alongside them.
# ---------------------------------------------------------------------------


def test_sin_carpetas_configuradas_lee_todo_lo_no_excluido() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="personal")})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1, asunto="compartida")})
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        cliente = _cliente(servidor, carpetas=None)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"personal", "compartida"}


def test_carpetas_con_coincidencia_exacta() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="personal, nunca debe aparecer")})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    with _ServidorImapFalso(carpetas=[inbox, legal]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"Legal"' in c for c in comandos_examine)
    assert not any('"INBOX"' in c for c in comandos_examine)


def test_carpetas_anidada_con_delimitador_barra() -> None:
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    legal_facturas = _CarpetaFalsa(
        nombre="Legal/Facturas", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")}
    )
    otra = _CarpetaFalsa(nombre="Otra", mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")})
    with _ServidorImapFalso(carpetas=[legal, legal_facturas, otra], delimitador="/") as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"Legal/Facturas"' in c for c in comandos_examine)
    assert any('"Legal"' in c for c in comandos_examine)
    assert not any('"Otra"' in c for c in comandos_examine)


def test_carpetas_anidada_con_delimitador_punto() -> None:
    legal_facturas = _CarpetaFalsa(
        nombre="Legal.Facturas", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")}
    )
    otra = _CarpetaFalsa(nombre="Otra", mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")})
    with _ServidorImapFalso(carpetas=[legal_facturas, otra], delimitador=".") as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"Legal.Facturas"' in c for c in comandos_examine)


def test_carpetas_un_nombre_que_solo_empieza_igual_nunca_coincide() -> None:
    # "Legales" must never be mistaken for a child of "Legal" -- without
    # the delimiter boundary, a bare prefix match would wrongly include it.
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    legales = _CarpetaFalsa(nombre="Legales", mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")})
    with _ServidorImapFalso(carpetas=[legal, legales]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert not any('"Legales"' in c for c in comandos_examine)


def test_carpetas_coincide_sin_importar_mayusculas_o_minusculas() -> None:
    # BUZON-IMAP-CARPETAS-CASEFOLD-1: `carpetas` names "legal" (lowercase)
    # but the server's own folder is "Legal" -- `_carpeta_en_lista` must
    # casefold both sides, the same as `_carpeta_excluida` already does.
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    otra = _CarpetaFalsa(nombre="Otra", mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")})
    with _ServidorImapFalso(carpetas=[legal, otra]) as servidor:
        cliente = _cliente(servidor, carpetas=["legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"Legal"' in c for c in comandos_examine)
    assert not any('"Otra"' in c for c in comandos_examine)


def test_carpetas_hijo_anidado_coincide_sin_importar_mayusculas_o_minusculas() -> None:
    # Same casefold, now across the delimiter boundary: `carpetas` names
    # "LEGAL" and the server's child folder is "Legal/Facturas".
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    legal_facturas = _CarpetaFalsa(
        nombre="Legal/Facturas", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")}
    )
    with _ServidorImapFalso(carpetas=[legal, legal_facturas], delimitador="/") as servidor:
        cliente = _cliente(servidor, carpetas=["LEGAL"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    comandos_examine = [c for c in servidor.comandos if "EXAMINE" in c]
    assert any('"Legal/Facturas"' in c for c in comandos_examine)


def test_carpetas_excluida_por_special_use_nunca_se_incluye_aunque_coincida_el_nombre() -> None:
    # The exclusion rules apply FIRST -- `carpetas` can only narrow further,
    # never pull a Trash/Junk/Sent/Drafts/All-Mail folder back in.
    trash = _CarpetaFalsa(
        nombre="Legal", banderas=("\\Trash",), mensajes={1: _mensaje_simple(1, asunto="nunca debe aparecer")}
    )
    with _ServidorImapFalso(carpetas=[trash]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado == []
    assert not any('"Legal"' in c for c in servidor.comandos if "EXAMINE" in c)


def test_carpetas_configuradas_sin_coincidencia_antes_de_cualquier_pasada_es_vacio() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        assert cliente.carpetas_configuradas_sin_coincidencia() == ()
        cliente.cerrar()


def test_carpetas_configuradas_sin_coincidencia_sin_filtro_es_siempre_vacio() -> None:
    # No `carpetas` filter at all (`self._carpetas is None`) means nothing
    # was ever configured to miss, even after a real pass.
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="personal")})
    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor, carpetas=None)
        list(cliente.listar_mensajes(_DESDE))
        assert cliente.carpetas_configuradas_sin_coincidencia() == ()
        cliente.cerrar()


def test_carpetas_configuradas_sin_coincidencia_todas_coinciden_es_vacio() -> None:
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    with _ServidorImapFalso(carpetas=[legal]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        list(cliente.listar_mensajes(_DESDE))
        assert cliente.carpetas_configuradas_sin_coincidencia() == ()
        cliente.cerrar()


def test_carpetas_configuradas_sin_coincidencia_detecta_la_carpeta_renombrada() -> None:
    # BUZON-CARPETAS-RENOMBRADA-TRAS-SYNC-1 -- two configured entries,
    # "Bancos" renamed/deleted on the server while "Facturas" still exists
    # and still sees mail: the real gap named by this follow-up is that
    # NEITHER the silence alert (vistos > 0, because of "Facturas") NOR the
    # entrar-time check (only "Bancos" is gone, "Facturas" still matches,
    # so `any(...)` there would have stayed quiet too) ever surfaces this.
    facturas = _CarpetaFalsa(nombre="Facturas", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    with _ServidorImapFalso(carpetas=[facturas]) as servidor:
        cliente = _cliente(servidor, carpetas=["Facturas", "Bancos"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        faltantes = cliente.carpetas_configuradas_sin_coincidencia()
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    assert faltantes == ("Bancos",)


def test_carpetas_configuradas_sin_coincidencia_detecta_la_carpeta_excluida_por_bandera() -> None:
    # The narrower gap `-AC`'s own follow-up #1 named: "Bancos" keeps its
    # EXACT name on the server's own `LIST`, so a name-only check would stay
    # quiet, but it now also carries an excluded SPECIAL-USE flag
    # (`\\Trash`) -- `_incluida` would reject it, so this must be reported
    # exactly like a renamed-away folder, not silently swallowed.
    facturas = _CarpetaFalsa(nombre="Facturas", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    bancos_excluida = _CarpetaFalsa(nombre="Bancos", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(carpetas=[facturas, bancos_excluida]) as servidor:
        cliente = _cliente(servidor, carpetas=["Facturas", "Bancos"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        faltantes = cliente.carpetas_configuradas_sin_coincidencia()
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    assert faltantes == ("Bancos",)


def test_carpetas_configuradas_sin_coincidencia_se_recupera_si_la_carpeta_vuelve() -> None:
    # The signal is read fresh from the LAST pass's own `LIST`, never
    # sticky: once the folder is back (or `fijar-carpetas` corrects the
    # filter), the next pass's own fresh `LIST` clears it on its own, with
    # no separate reset step needed anywhere.
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    with _ServidorImapFalso(carpetas=[legal]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal", "Bancos"])
        list(cliente.listar_mensajes(_DESDE))
        assert cliente.carpetas_configuradas_sin_coincidencia() == ("Bancos",)

        servidor.carpetas["Bancos"] = _CarpetaFalsa(nombre="Bancos", mensajes={})
        list(cliente.listar_mensajes(_DESDE))
        assert cliente.carpetas_configuradas_sin_coincidencia() == ()
        cliente.cerrar()


def test_listar_carpetas_con_estado_marca_cada_carpeta() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1)})
    legal = _CarpetaFalsa(nombre="Legal", mensajes={})
    trash = _CarpetaFalsa(nombre="Trash", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, legal, trash]) as servidor:
        cliente = _cliente(servidor, carpetas=["Legal"])
        listado = cliente.listar_carpetas_con_estado()
        cliente.cerrar()

    assert listado == [
        ("INBOX", (), False),
        ("Legal", (), True),
        ("Trash", ("\\Trash",), False),
    ]


def test_listar_carpetas_con_estado_sin_carpetas_configuradas_incluye_todo_lo_no_excluido() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={})
    trash = _CarpetaFalsa(nombre="Trash", banderas=("\\Trash",), mensajes={})
    with _ServidorImapFalso(carpetas=[inbox, trash]) as servidor:
        cliente = _cliente(servidor, carpetas=None)
        listado = cliente.listar_carpetas_con_estado()
        cliente.cerrar()

    assert listado == [("INBOX", (), True), ("Trash", ("\\Trash",), False)]


def test_listar_carpetas_con_estado_nunca_examina_ni_escribe() -> None:
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1)})
    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor)
        cliente.listar_carpetas_con_estado()
        cliente.cerrar()

    verbos = [c.partition(" ")[2].split(" ")[0].upper() for c in servidor.comandos]
    assert "LIST" in verbos
    for prohibido in ("EXAMINE", "SELECT", "STORE", "COPY", "MOVE", "EXPUNGE", "FETCH"):
        assert prohibido not in verbos


def test_cursor_se_recorta_a_las_carpetas_que_siguen_incluidas() -> None:
    # A source that used to read INBOX and Legal now only reads Legal --
    # INBOX's stored cursor must be dropped, not carried forward forever.
    legal = _CarpetaFalsa(
        nombre="Legal",
        mensajes={5: _mensaje_simple(5, internaldate="02-Mar-2026 10:00:00 +0000")},
        uidvalidity=2000,
        uidnext=6,
    )
    cursor_inicial = json.dumps({"INBOX": "1000:1", "Legal": "2000:4"})
    with _ServidorImapFalso(carpetas=[legal]) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial=cursor_inicial, carpetas=["Legal"])
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"5"}
    cursor_final = json.loads(resultado[-1].cursor_proveedor)
    assert cursor_final == {"Legal": "2000:5"}
    assert "INBOX" not in cursor_final


# ---------------------------------------------------------------------------
# Failures: lazy connect, authentication, transient.
# ---------------------------------------------------------------------------


def test_login_fallido_es_autenticacion_y_nunca_conecta_en_init() -> None:
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes, fallar_login=True) as servidor:
        cliente = _cliente(servidor)
        # __init__ above did not raise -- the failure only surfaces once
        # the generator is actually iterated.
        with pytest.raises(ClienteImapAutenticacionError):
            list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    # BUZON-IMAP-REINTENTO-TRANSITORIO-1 -- authentication is NEVER
    # retried: `_conexion_activa`'s own login call is outside
    # `_invocar_con_reintento` entirely.
    assert cliente.reintentos_usados == 0


def test_fallo_de_conexion_es_transitorio() -> None:
    def construir_que_falla(host: str, puerto: int):
        raise ConnectionRefusedError("no listener")

    cliente = ClienteImap(
        host="127.0.0.1",
        puerto=1,
        usuario="legal@duna.solutions",
        password="app-password",
        construir_conexion=construir_que_falla,
    )
    with pytest.raises(ClienteImapErrorTransitorio):
        list(cliente.listar_mensajes(_DESDE))
    cliente.cerrar()


def test_asunto_con_palabras_codificadas_se_decodifica() -> None:
    mensajes = [
        _MensajeFalso(
            uid=1,
            internaldate="01-Mar-2026 10:00:00 +0000",
            headers=(
                b"From: a@b.com\r\n"
                b"Subject: =?UTF-8?B?ZmFjdHVyYSBjb24gYWNlbnRvIG9wdGltbw==?=\r\n"
                b"Message-Id: <m1@mail.example>\r\n\r\n"
            ),
            partes=[_ParteFalsa("TEXT", "PLAIN", b"cuerpo")],
        )
    ]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado[0].asunto == "factura con acento optimo"


def test_mensaje_sin_adjuntos_satisface_metadata_vacia() -> None:
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(mensajes) as servidor:
        cliente = _cliente(servidor)
        metadatos: list[AdjuntoMetadata] = cliente.listar_adjuntos_metadata("1")
        completo = cliente.obtener_mensaje_completo("1", metadatos)
        cliente.cerrar()

    assert metadatos == []
    assert completo.cuerpo_html == "hola mundo"
    assert completo.adjuntos == ()


# ---------------------------------------------------------------------------
# BUZON-GRAPH-TIMEOUT-1 -- the production connection builder names an
# explicit socket timeout, never imaplib's own default (none at all).
# ---------------------------------------------------------------------------


def test_conexion_ssl_real_usa_el_timeout_explicito(monkeypatch: pytest.MonkeyPatch) -> None:
    import imaplib

    from duna_buzon import temporizadores
    from duna_buzon.cliente_imap import _construir_conexion_ssl_real

    capturado: dict[str, object] = {}

    class _FalsoIMAP4SSL:
        def __init__(self, host: str, puerto: int, timeout: float | None = None) -> None:
            capturado["host"] = host
            capturado["puerto"] = puerto
            capturado["timeout"] = timeout

    monkeypatch.setattr(imaplib, "IMAP4_SSL", _FalsoIMAP4SSL)
    _construir_conexion_ssl_real("imap.zoho.com", 993)

    assert capturado == {
        "host": "imap.zoho.com",
        "puerto": 993,
        "timeout": temporizadores.TIMEOUT_IMAP_SEGUNDOS,
    }


# ---------------------------------------------------------------------------
# BUZON-IMAP-MENSAJE-AISLADO-1: one broken folder or one unparseable
# message is skipped and counted, never kills the rest of the pass.
# ---------------------------------------------------------------------------


def test_mensaje_con_internaldate_invalida_se_omite_y_no_bloquea_el_resto() -> None:
    # UID 2's own INTERNALDATE names a month this provider cannot parse --
    # before this slice, `_parsear_internaldate` raised straight out of the
    # generator, so UID 3 (newer, perfectly fine) would never even be
    # attempted. A cursor is given so `_buscar_uids` resumes BY UID, never
    # touching the fake server's own date comparisons.
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        _mensaje_simple(2, internaldate="01-Xyz-2026 10:00:00 +0000", asunto="rota"),
        _mensaje_simple(3, internaldate="03-Mar-2026 10:00:00 +0000", asunto="buena"),
    ]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=4) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"3"}
    assert resultado[0].asunto == "buena"
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["INBOX:1000:2"]


def test_fallo_de_fetch_en_un_mensaje_no_bloquea_los_siguientes() -> None:
    # The server answers NO to UID 2's own FETCH -- a message-specific
    # problem, never a connection failure -- while UID 3 fetches fine.
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000", asunto="rota"),
        _mensaje_simple(3, internaldate="03-Mar-2026 10:00:00 +0000", asunto="buena"),
    ]
    with _ServidorImapFalso(
        mensajes, uidvalidity=1000, uidnext=4, uids_fetch_falla=frozenset({2})
    ) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"3"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["INBOX:1000:2"]


def test_bodystructure_ilegible_se_omite_y_no_bloquea_el_resto() -> None:
    # A message whose own BODYSTRUCTURE this provider's hand-written parser
    # cannot walk (an empty parenthesized list -- `valor[0]` raises
    # `IndexError`) must not take the rest of the folder down with it.
    roto = _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000", asunto="rota")
    roto.partes = []  # `_bodystructure_mensaje` below renders this as `()`.
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        roto,
        _mensaje_simple(3, internaldate="03-Mar-2026 10:00:00 +0000", asunto="buena"),
    ]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=4) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"3"}
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["INBOX:1000:2"]


def _bodystructure_bomba(profundidad: int) -> str:
    """A BODYSTRUCTURE nesting `multipart/mixed` `profundidad` levels deep
    -- a shape `_bodystructure_mensaje`'s own one-level nesting cannot
    build (it only ever wraps a flat list of leaves once), but nothing
    IMAP's own grammar forbids a real server from reporting for a message
    whose actual MIME structure nests that deep."""
    hoja = _bodystructure_parte(_ParteFalsa("TEXT", "PLAIN", b"x", parametros={"CHARSET": "utf-8"}))
    anidado = hoja
    for _ in range(profundidad):
        anidado = f'({anidado} "MIXED")'
    return anidado


def test_bodystructure_con_anidamiento_extremo_se_omite_y_no_bloquea_el_resto() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-T -- a hostile message whose
    # MIME structure nests multipart/mixed hundreds of levels deep makes
    # this provider's own hand-written recursive-descent BODYSTRUCTURE
    # parser raise `RecursionError`. Before this slice that was NOT one of
    # `_ERRORES_DE_CONTENIDO_AISLABLES`'s own isolable errors: it escaped
    # `listar_mensajes` entirely, stopping this whole pass -- UID 3 (newer,
    # perfectly fine) would never even be attempted, and the SAME crash
    # would repeat identically on every future pass since the watermark
    # never advances past a message that failed. Confirmed uncaught before
    # this slice's own fix (`RecursionError` not yet in the tuple):
    # `_particionar_bodystructure(_parsear_bodystructure("BODYSTRUCTURE " +
    # _bodystructure_bomba(800)))` raised `RecursionError` directly, not
    # caught by the OLD tuple.
    hostil = _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000", asunto="bomba")
    hostil.bodystructure_cruda = _bodystructure_bomba(800)
    mensajes = [
        _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000"),
        hostil,
        _mensaje_simple(3, internaldate="03-Mar-2026 10:00:00 +0000", asunto="buena"),
    ]
    with _ServidorImapFalso(mensajes, uidvalidity=1000, uidnext=4) as servidor:
        cliente = _cliente(servidor, cursor_proveedor_inicial="1000:1")
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.id for m in resultado} == {"3"}
    assert cliente.omitidos_por_error_proveedor == 1


def test_examine_fallido_en_una_carpeta_no_bloquea_las_demas() -> None:
    # "Facturas" always answers NO to EXAMINE (a server-side problem with
    # THAT folder -- the SAME shape `carpetas <id>` would never surface,
    # since `LIST` never calls `EXAMINE` at all), while INBOX is perfectly
    # healthy. Before this slice, the one `ClienteImapErrorTransitorio`
    # this raised killed `listar_mensajes` outright, so INBOX's own mail
    # never even got a chance -- in whichever order the two folders sort.
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="debe aparecer")})
    facturas = _CarpetaFalsa(nombre="Facturas", mensajes={1: _mensaje_simple(1, asunto="nunca se ve")})
    with _ServidorImapFalso(
        carpetas=[inbox, facturas], carpetas_examine_falla=frozenset({"Facturas"})
    ) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert {m.asunto for m in resultado} == {"debe aparecer"}
    assert cliente.omitidos_por_error_proveedor == 1


def test_mensaje_desaparecido_entre_listar_y_obtener_cuerpo_no_es_transitorio() -> None:
    # BUZON-SIGUIENTE-SEGUIMIENTO-2026-12-04-AB -- the account's own owner
    # can move, archive or delete a message AFTER `listar_mensajes`'s own
    # `UID SEARCH` already put it in this pass's candidate list and its own
    # combined header/BODYSTRUCTURE FETCH already succeeded (both run
    # inside `listar_mensajes` itself, before this message is ever
    # yielded) -- but BEFORE `obtener_mensaje_completo`'s own LATER fetch
    # of its body, which `sincronizar.ejecutar_pasada` only issues once
    # this message is already in hand. The server answers that later
    # FETCH `OK`, with no data at all for a UID it no longer has.
    inbox = _CarpetaFalsa(nombre="INBOX", mensajes={1: _mensaje_simple(1, asunto="se movera")})
    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        assert [m.id for m in resultado] == ["1"]

        del inbox.mensajes[1]

        with pytest.raises(ClienteImapMensajeAusenteError) as info:
            cliente.obtener_mensaje_completo("1", [])
        cliente.cerrar()

    # NOT `ClienteImapErrorTransitorio`, and never a `ProveedorErrorTransitorio`
    # at all: `sincronizar.py`'s own per-message `try` re-raises every
    # `ProveedorErrorTransitorio` unchanged, meant for a genuine,
    # possibly-recurring protocol problem -- a vanished message is neither,
    # and misclassifying it that way stops the WHOLE pass over one email
    # the owner simply moved while this pass was reading it.
    assert not isinstance(info.value, ClienteImapErrorTransitorio)
    assert not isinstance(info.value, ProveedorErrorTransitorio)


def test_mensaje_desaparecido_a_mitad_de_pasada_no_detiene_las_demas() -> None:
    """The same vanish, end to end: a REAL `sincronizar.ejecutar_pasada`
    over a REAL `ClienteImap`, with two messages in the same folder. The
    first vanishes in the exact window named above; the second is
    untouched. Before this slice, the first message's vanish raised
    `ClienteImapErrorTransitorio` from inside `obtener_mensaje_completo` --
    `ejecutar_pasada`'s own per-message `try` re-raises any
    `ProveedorErrorTransitorio` rather than isolating it -- so the pass
    stopped right there and the second, perfectly healthy message was
    never even attempted."""
    inbox = _CarpetaFalsa(
        nombre="INBOX",
        mensajes={
            1: _mensaje_simple(1, internaldate="01-Mar-2026 10:00:00 +0000", asunto="se movera"),
            2: _mensaje_simple(2, internaldate="02-Mar-2026 10:00:00 +0000", asunto="factura"),
        },
    )
    reglas = Reglas(desde=_DESDE, remitentes=("a@b.com",), palabras=())

    class _FinanzasFalso:
        def __init__(self) -> None:
            self.asuntos_recibidos: list[str | None] = []

        def enviar_entrada(
            self, meta: MetaEntrada, adjuntos: object, *, obtener_asercion=None
        ) -> ResultadoEnvio:
            self.asuntos_recibidos.append(meta.asunto)
            return ResultadoEnvio(estado="forwarded")

    with _ServidorImapFalso(carpetas=[inbox]) as servidor:
        cliente = _cliente(servidor)

        obtener_real = cliente.obtener_mensaje_completo

        def _obtener_con_desaparicion_del_primero(
            id_mensaje: str, metadatos_adjuntos: object
        ) -> object:
            # The owner's own action lands right here: AFTER this provider
            # already handed `ejecutar_pasada` the first message, but
            # BEFORE it fetches that message's own content -- exactly the
            # ordering a real pass follows, one message start to finish
            # before the next is even looked at.
            if id_mensaje == "1":
                del inbox.mensajes[1]
            return obtener_real(id_mensaje, metadatos_adjuntos)

        cliente.obtener_mensaje_completo = _obtener_con_desaparicion_del_primero  # type: ignore[method-assign]

        finanzas = _FinanzasFalso()
        resultado = ejecutar_pasada(
            proveedor=cliente,
            cliente_finanzas=finanzas,  # type: ignore[arg-type]
            reglas=reglas,
            cursor_inicial=_DESDE,
        )
        cliente.cerrar()

    assert resultado.detenida_por_error_transitorio is False
    assert resultado.motivo is None
    assert finanzas.asuntos_recibidos == ["factura"]
    assert resultado.contadores.omitidos_por_413_422 == 1
    assert resultado.contadores.reenviados == 1


class _ConexionQueRompe:
    """A fake `ConexionImapProtocolo` whose own commands answer fine except
    for ONE, which raises either a raw `OSError` or `imaplib.IMAP4.abort` --
    the two genuine connection-level failures `_invocar_conexion` translates
    (BUZON-IMAP-CONEXION-ROTA-1)."""

    def __init__(self, falla_en: str, excepcion: type[Exception] = OSError) -> None:
        self._falla_en = falla_en
        self._excepcion = excepcion

    def _romper_si_corresponde(self, paso: str) -> None:
        if paso == self._falla_en:
            raise self._excepcion("connection reset")

    def list(self, *a: object, **k: object) -> tuple[str, list[object]]:
        self._romper_si_corresponde("list")
        return "OK", [b'() "/" "INBOX"']

    def select(self, *a: object, **k: object) -> tuple[str, list[object]]:
        self._romper_si_corresponde("select")
        return "OK", [b"1"]

    def response(self, nombre: str) -> tuple[str, list[object]]:
        if nombre == "UIDVALIDITY":
            return "UIDVALIDITY", [b"1000"]
        return "UIDNEXT", [b"5"]

    def uid(self, comando: str, *a: object, **k: object) -> tuple[str, list[object]]:
        if comando == "SEARCH":
            self._romper_si_corresponde("search")
            return "OK", [b"2"]
        self._romper_si_corresponde("fetch")
        return "OK", [b"1"]

    def login(self, *a: object, **k: object) -> tuple[str, list[object]]:
        return "OK", [b""]

    def logout(self) -> tuple[str, list[object]]:
        return "OK", [b""]


@pytest.mark.parametrize("excepcion", [OSError, imaplib.IMAP4.abort])
@pytest.mark.parametrize(
    "falla_en,paso_esperado",
    [("list", "list"), ("select", "examinar"), ("search", "buscar"), ("fetch", "fetch")],
)
def test_fallo_de_conexion_se_traduce_y_sigue_deteniendo_toda_la_pasada(
    falla_en: str, paso_esperado: str, excepcion: type[Exception]
) -> None:
    # A genuine, PERSISTENT transport failure (never a clean NO/BAD
    # response) must still propagate and stop the whole pass -- this
    # slice only isolates a protocol- or content-level problem with ONE
    # folder or message, never a broken connection. `_ConexionQueRompe`
    # fails the SAME named step on every connection `construir_conexion`
    # builds (a fresh instance each time, always configured the same way),
    # so BUZON-IMAP-REINTENTO-TRANSITORIO-1's own in-pass retry exhausts
    # its budget here too -- proving a PERSISTENT drop still gives up with
    # exactly the pre-existing error shape, after spending the retry
    # budget (`reintentos_usados`), never stopping on the very first blip.
    # The TYPE it propagates as is this module's own, never imaplib's raw
    # exception, so nothing outside this module ever has to print or log
    # the server's own raw response text.
    cliente = ClienteImap(
        host="127.0.0.1",
        puerto=1,
        usuario="legal@duna.solutions",
        password="app-password",
        cursor_proveedor_inicial="1000:1",
        construir_conexion=lambda h, p: _ConexionQueRompe(falla_en, excepcion),
        dormir=lambda segundos: None,
    )

    with pytest.raises(ClienteImapConexionError) as info:
        list(cliente.listar_mensajes(_DESDE))

    assert isinstance(info.value, ProveedorErrorTransitorio)
    assert info.value.paso == paso_esperado
    assert info.value.detalle == excepcion.__name__
    # Never the raw exception's own text, never a traceback-worthy surprise:
    # exactly the class-name-only shape every other failure path produces.
    assert str(info.value) == f"imap {paso_esperado} detalle={excepcion.__name__}"
    assert cliente.omitidos_por_error_proveedor == 0
    assert cliente.omitidos_por_fecha_proveedor == 0
    assert cliente.reintentos_usados == _REINTENTOS_MAXIMOS
    cliente.cerrar()


# ---------------------------------------------------------------------------
# BUZON-IMAP-REINTENTO-TRANSITORIO-1: a TRANSIENT connection drop, or a
# clean NO/BAD carrying [UNAVAILABLE]/[INUSE], is retried in-pass --
# reconnect, re-EXAMINE, retry the same command -- and recovers, rather
# than stopping the whole pass on the very first blip.
# ---------------------------------------------------------------------------


def test_reintento_tras_corte_de_conexion_completa_la_pasada_sin_duplicar() -> None:
    # The server cuts the raw connection on the SECOND `FETCH` only (the
    # first message's own UID 1 is fetched and yielded normally) --
    # proving BOTH that a transient drop recovers (UID 2 still gets
    # fetched and yielded after a reconnect) AND that the retry never
    # re-sends UID 1 (sweep F's own per-message checkpoint: nothing about
    # reconnecting restarts this folder's own UID walk).
    mensajes = [_mensaje_simple(1), _mensaje_simple(2, asunto="segundo")]
    with _ServidorImapFalso(mensajes, interrumpir_en=_CorteConexion("FETCH", saltar=1, veces=1)) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert [m.id for m in resultado] == ["1", "2"]
    assert cliente.omitidos_por_error_proveedor == 0
    assert cliente.reintentos_usados == 1
    # Exactly one reconnect: the first connection fetched UID 1 and broke
    # on UID 2's own FETCH; the second fetched UID 2 and finished the pass.
    assert servidor.conexiones_aceptadas == 2
    cursor_final = json.loads(resultado[-1].cursor_proveedor)
    assert cursor_final == {"INBOX": "1000:2"}


@pytest.mark.parametrize("codigo", ["UNAVAILABLE", "INUSE"])
def test_reintento_tras_no_transitoria_completa_la_pasada(codigo: str) -> None:
    # A clean `NO [UNAVAILABLE]`/`[INUSE]` on `UID SEARCH` -- never an
    # exception -- is retried exactly like a connection-level failure:
    # reconnect, re-EXAMINE, retry the SAME SEARCH.
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(
        mensajes, responder_no_en=_RespuestaTransitoria("SEARCH", codigo, veces=1)
    ) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert [m.id for m in resultado] == ["1"]
    assert cliente.reintentos_usados == 1
    assert servidor.conexiones_aceptadas == 2


def test_no_permanente_no_se_reintenta_y_se_aisla_como_antes() -> None:
    # A `NO` WITHOUT `[UNAVAILABLE]`/`[INUSE]` (`[SERVERFAILURE]`, the
    # same code `carpetas_examine_falla` already uses) is never retried --
    # it falls straight through to the existing per-folder isolation
    # (BUZON-IMAP-MENSAJE-AISLADO-1), exactly as before this slice.
    legal = _CarpetaFalsa(nombre="Legal", mensajes={1: _mensaje_simple(1)})
    with _ServidorImapFalso(carpetas=[legal], carpetas_examine_falla=frozenset({"Legal"})) as servidor:
        cliente = _cliente(servidor)
        resultado = list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert resultado == []
    assert cliente.omitidos_por_error_proveedor == 1
    assert cliente.mensajes_aislados == ["carpeta:Legal"]
    assert cliente.reintentos_usados == 0
    assert servidor.conexiones_aceptadas == 1


def test_reintento_agota_el_cupo_y_detiene_toda_la_pasada_via_reconexion() -> None:
    # A PERSISTENT drop -- the server cuts every single `FETCH`, forever
    # -- exhausts the retry budget and gives up exactly like
    # BUZON-IMAP-CONEXION-ROTA-1 already did: `ClienteImapConexionError`,
    # the whole pass stopped, never isolated to one message. This is the
    # SAME shape `test_fallo_de_conexion_se_traduce_y_sigue_deteniendo_
    # toda_la_pasada` already proves against the simple fake connection;
    # this one proves it against the real reconnect-and-reselect path.
    mensajes = [_mensaje_simple(1)]
    with _ServidorImapFalso(
        mensajes, interrumpir_en=_CorteConexion("FETCH", veces=_REINTENTOS_MAXIMOS + 1)
    ) as servidor:
        cliente = _cliente(servidor)
        with pytest.raises(ClienteImapConexionError) as info:
            list(cliente.listar_mensajes(_DESDE))
        cliente.cerrar()

    assert info.value.paso == "fetch"
    assert cliente.reintentos_usados == _REINTENTOS_MAXIMOS
    assert servidor.conexiones_aceptadas == _REINTENTOS_MAXIMOS + 1


# ---------------------------------------------------------------------------
# BUZON-REMITENTE-ORIGINAL-ADJUNTO-RFC822-1 -- the nested `message/rfc822`
# "forward as attachment" shape: `es_mensaje_anidado` detection and
# `obtener_adjunto_crudo`'s own safe-failure contract.
# ---------------------------------------------------------------------------

_RFC822_ANIDADO = b"From: banco@ejemplo.com\r\nSubject: hola\r\n\r\ncuerpo"


def test_listar_adjuntos_metadata_marca_mensaje_anidado() -> None:
    mensaje = _mensaje_con_rfc822_anidado(1, rfc822_anidado=_RFC822_ANIDADO)
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        metadatos = cliente.listar_adjuntos_metadata("1")
        cliente.cerrar()

    assert len(metadatos) == 1
    assert metadatos[0].es_mensaje_anidado is True


def test_obtener_adjunto_crudo_devuelve_el_mensaje_completo_sin_segunda_bodystructure() -> None:
    mensaje = _mensaje_con_rfc822_anidado(1, rfc822_anidado=_RFC822_ANIDADO)
    with _ServidorImapFalso([mensaje]) as servidor:
        cliente = _cliente(servidor)
        list(cliente.listar_mensajes(_DESDE))
        metadatos = cliente.listar_adjuntos_metadata("1")
        metadato = next(m for m in metadatos if m.es_mensaje_anidado)

        comandos_antes = len(servidor.comandos)
        crudo = cliente.obtener_adjunto_crudo("1", metadato)
        comandos_bodystructure_extra = [
            c for c in servidor.comandos[comandos_antes:] if "BODYSTRUCTURE" in c
        ]
        cliente.cerrar()

    assert crudo == _RFC822_ANIDADO
    # BUZON-IMAP-BODYSTRUCTURE-CACHE-1's own cache is reused -- no second
    # BODYSTRUCTURE round trip just to find this leaf again.
    assert not comandos_bodystructure_extra


def test_obtener_adjunto_crudo_fetch_fallido_devuelve_none_nunca_lanza() -> None:
    mensaje = _mensaje_con_rfc822_anidado(1, rfc822_anidado=_RFC822_ANIDADO)
    with _ServidorImapFalso([mensaje], uids_fetch_falla=frozenset({1})) as servidor:
        cliente = _cliente(servidor)
        from duna_buzon.graph import AdjuntoMetadata

        metadato = AdjuntoMetadata(
            id="2", nombre="mensaje.eml", tamano=0, es_en_linea=False, tipo_odata="message/rfc822",
            es_mensaje_anidado=True,
        )
        crudo = cliente.obtener_adjunto_crudo("1", metadato)
        cliente.cerrar()

    assert crudo is None
