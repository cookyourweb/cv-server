"""Owner-scoped data access for the sign-up flow: profile, consent and account deletion.

`RepositorioDeUsuaria(conexion, usuario_id)` is built per request from the user id that
`@con_usuaria` resolved. Every statement filters by that id and no method accepts another
one, so a route cannot be written that reads or changes someone else's row (REQ-1.4).
A missing row is reported as None or False; the routes turn that into a 404 identical to
"does not exist".

The connection (and its transaction) belongs to the caller: nothing here commits.
"""
import re
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import text

# The consent text names every provider the CV may reach (Anthropic and Groq). When it
# changes in substance, bump the version: an older one stops authorising (REQ-2.2).
# The panel keeps the same constant in src/app/alta/dominio.ts.
# v2 (Oct 2026): the text now covers the generation of every CV and letter (not only the one-off
# extraction), says how to delete the CV or withdraw the consent, and asks for being of age.
# v3 (Dec 2026, D39): with her own AI key (D38) the extraction is repeatable and runs on her own
# Anthropic or Groq account, so the CV is no longer sent "once".
VERSION_DE_CONSENTIMIENTO = "v3"
TIPOS_DE_CONSENTIMIENTO = ("almacenar_cv", "enviar_cv_a_ia")

_Texto = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_Etiqueta = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
_Entero = Annotated[int, Field(strict=True)]
MAXIMO_EVITAR = 4000  # characters of `perfil.evitar`


def _mayusculas(valor):
    return valor.strip().upper() if isinstance(valor, str) else valor


def _tecnologias(valor):
    """The stack as she wrote it. A string is split on commas and newlines only; in a list each
    item is one technology. Items are trimmed, blanks dropped and repeats (ignoring case) keep
    the first spelling. Anything that is not text is left for the validation to reject."""
    if isinstance(valor, str):
        valor = re.split(r"[,\r\n]", valor)
    if not isinstance(valor, list):
        return valor
    vistas, limpias = set(), []
    for item in valor:
        if isinstance(item, str):
            item = item.strip()
            if not item or item.casefold() in vistas:
                continue
            vistas.add(item.casefold())
        limpias.append(item)
    return limpias


def _nula_es_vacia(valor):
    return [] if valor is None else valor


class PerfilEntrada(BaseModel):
    """The profile as the panel sends it (snake_case). Mirrors the CHECKs of `perfil`."""

    model_config = ConfigDict(extra="forbid")

    rol: _Texto
    anios_experiencia: Annotated[_Entero, Field(ge=0, le=60)]
    stack: Annotated[list[_Etiqueta], BeforeValidator(_tecnologias), Field(max_length=50)]
    idiomas: Annotated[list[_Etiqueta], Field(max_length=20)]
    ubicacion: _Texto
    modalidad: Annotated[list[Literal["remoto", "hibrido", "presencial"]], Field(max_length=3)]
    salario_min: Annotated[_Entero, Field(ge=0, le=100_000_000)]
    salario_moneda: Annotated[str, BeforeValidator(_mayusculas), Field(pattern=r"^[A-Z]{3}$")]
    # Optional: omitting one keeps what is stored; an explicit null (or []) clears it.
    regiones_remoto: Annotated[list[_Etiqueta], BeforeValidator(_nula_es_vacia),
                               Field(default_factory=list, max_length=50)]
    ciudades_hibrido: Annotated[list[_Etiqueta], BeforeValidator(_nula_es_vacia),
                                Field(default_factory=list, max_length=50)]
    tarifa_dia_min: Annotated[Optional[_Entero], Field(default=None, ge=0)] = None
    evitar: Optional[Annotated[str, StringConstraints(max_length=MAXIMO_EVITAR)]] = None


class ConsentimientoEntrada(BaseModel):
    """A consent as the panel posts it. Only the current version is accepted: an old
    client must not record a consent that would never authorise anything (REQ-2.2)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    tipo: Literal["almacenar_cv", "enviar_cv_a_ia"]
    version: str

    @field_validator("version")
    @classmethod
    def _version_vigente(cls, version: str) -> str:
        if version != VERSION_DE_CONSENTIMIENTO:
            raise ValueError("unknown consent version")
        return version


def _vacio_es_nada(valor):
    """Blank text counts as "not given" (the panel sends an empty field as a string)."""
    if isinstance(valor, str):
        return valor.strip() or None
    return valor


class InteresEntrada(BaseModel):
    """The "tell me about packs / access through my academy" lead. Nothing else is accepted:
    no message, no contact data (the account already has the email)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    tipo: Literal["paquetes", "academia"]
    organizacion: Annotated[Optional[Annotated[str, StringConstraints(max_length=120)]],
                            BeforeValidator(_vacio_es_nada)] = None


_CAMPOS = ("rol", "anios_experiencia", "stack", "idiomas", "ubicacion", "modalidad",
           "salario_min", "salario_moneda", "regiones_remoto", "ciudades_hibrido",
           "tarifa_dia_min", "evitar")
# `ficha_usuaria` (D35): what only the Notion record used to hold.
CAMPOS_DE_FICHA = ("nombre_cv", "email_cv", "telefono", "linkedin", "perfil_texto", "cv_master_url",
                   "cv_master_url_es", "cv_master_file_id", "activo")


# Tablas del MCP remoto con `usuario_id` que `borrar_cuenta` vacia (cambio mcp-remoto-oauth).
TABLAS_MCP = ("trabajos_cv", "mcp_tokens", "mcp_codigos")


class RepositorioDeUsuaria:
    def __init__(self, conexion, usuario_id):
        self._c = conexion
        self._usuario_id = usuario_id

    @property
    def usuario_id(self):
        return self._usuario_id

    # --- profile -------------------------------------------------------------------------

    def obtener_perfil(self):
        """The profile in the wire format, or None when there is none."""
        fila = self._c.execute(
            text(f"SELECT {', '.join(_CAMPOS)} FROM perfil WHERE usuario_id = :u"),
            {"u": self._usuario_id}).mappings().first()
        return None if fila is None else {campo: fila[campo] for campo in _CAMPOS}

    def guardar_perfil(self, perfil: PerfilEntrada) -> None:
        """Create or update the profile. An optional field the request does not name keeps its
        stored value."""
        asignadas = ", ".join(
            f"{campo} = EXCLUDED.{campo}" for campo in _CAMPOS
            if PerfilEntrada.model_fields[campo].is_required() or campo in perfil.model_fields_set)
        self._c.execute(text(f"""
            INSERT INTO perfil (usuario_id, rol, anios_experiencia, stack, idiomas, ubicacion,
                                modalidad, salario_min, salario_moneda, regiones_remoto,
                                ciudades_hibrido, tarifa_dia_min, evitar)
            VALUES (:u, :rol, :anios_experiencia, CAST(:stack AS text[]), CAST(:idiomas AS text[]),
                    :ubicacion, CAST(:modalidad AS text[]), :salario_min, :salario_moneda,
                    CAST(:regiones_remoto AS text[]), CAST(:ciudades_hibrido AS text[]),
                    :tarifa_dia_min, :evitar)
            ON CONFLICT (usuario_id) DO UPDATE SET {asignadas}, actualizado_en = now()"""),
            {"u": self._usuario_id, **perfil.model_dump()})

    def guardar_evitar(self, evitar: Optional[str]) -> bool:
        """False when there is no search profile: it is not created just to hold this."""
        return self._c.execute(
            text("UPDATE perfil SET evitar = :e, actualizado_en = now() WHERE usuario_id = :u"),
            {"u": self._usuario_id, "e": evitar}).rowcount == 1

    # --- contact data and CV master links (D35) -----------------------------------------------

    def existe(self) -> bool:
        return self._c.execute(text("SELECT 1 FROM usuarios WHERE id = :u"),
                               {"u": self._usuario_id}).first() is not None

    def obtener_ficha(self) -> Optional[dict]:
        fila = self._c.execute(
            text(f"SELECT {', '.join(CAMPOS_DE_FICHA)} FROM ficha_usuaria WHERE usuario_id = :u"),
            {"u": self._usuario_id}).mappings().first()
        return None if fila is None else dict(fila)

    def guardar_ficha(self, cambios: dict) -> None:
        """Write the given columns, creating the row if needed. Names are checked against the list."""
        columnas = [c for c in CAMPOS_DE_FICHA if c in cambios]
        if len(columnas) != len(cambios):
            raise ValueError("unknown column of ficha_usuaria")
        self._c.execute(text(
            f"INSERT INTO ficha_usuaria (usuario_id, {', '.join(columnas)}) "
            f"VALUES (:u, {', '.join(':' + c for c in columnas)}) ON CONFLICT (usuario_id) DO UPDATE SET "
            f"{', '.join(f'{c} = EXCLUDED.{c}' for c in columnas)}, actualizado_en = now()"),
            {**cambios, "u": self._usuario_id})

    def correos(self) -> list[str]:
        """Every mailbox of her account."""
        return list(self._c.execute(text("SELECT email FROM usuario_emails WHERE usuario_id = :u"),
                                    {"u": self._usuario_id}).scalars())

    # --- consent ---------------------------------------------------------------------------

    def registrar_consentimiento(self, tipo: str, version: str) -> None:
        """Record a consent; recording the same (type, version) again changes nothing, unless it
        was revoked: then it is given afresh (`otorgado_en` restarts, `revocado_en` clears)."""
        self._c.execute(
            text("INSERT INTO consentimientos (usuario_id, tipo, version) VALUES (:u, :t, :v) "
                 "ON CONFLICT (usuario_id, tipo, version) DO UPDATE SET "
                 "otorgado_en = now(), revocado_en = NULL WHERE consentimientos.revocado_en IS NOT NULL"),
            {"u": self._usuario_id, "t": tipo, "v": version})

    def revocar_consentimiento(self, tipo: str) -> None:
        """Withdraw her consent of `tipo` (every version still active). Idempotent: revoking a
        consent that was never given, or already revoked, changes nothing.

        Revoking `almacenar_cv` also deletes every stored CV, in the same transaction: the text
        promises that withdrawing the consent to keep the CV removes it.
        """
        self._c.execute(
            text("UPDATE consentimientos SET revocado_en = now() "
                 "WHERE usuario_id = :u AND tipo = :t AND revocado_en IS NULL"),
            {"u": self._usuario_id, "t": tipo})
        if tipo == "almacenar_cv":
            self.borrar_todos_los_cvs()

    def tiene_consentimiento(self, tipo: str) -> bool:
        """True only for a consent of the CURRENT version that was not revoked."""
        return self._c.execute(
            text("SELECT 1 FROM consentimientos WHERE usuario_id = :u AND tipo = :t AND version = :v "
                 "AND revocado_en IS NULL"),
            {"u": self._usuario_id, "t": tipo, "v": VERSION_DE_CONSENTIMIENTO}).first() is not None

    # --- CV master (stored encrypted; the content never leaves this class in plaintext) ----------

    def guardar_cv(self, idioma: str, formato: str, clave_version: int, nonce: bytes, cifrado: bytes,
                   caracteres: int) -> None:
        """Create or replace the master of one language."""
        self._c.execute(text("""
            INSERT INTO cv_master (usuario_id, idioma, formato, clave_version, nonce, cifrado, caracteres)
            VALUES (:u, :idioma, :formato, :clave_version, :nonce, :cifrado, :caracteres)
            ON CONFLICT (usuario_id, idioma) DO UPDATE SET
                formato = EXCLUDED.formato, clave_version = EXCLUDED.clave_version,
                nonce = EXCLUDED.nonce, cifrado = EXCLUDED.cifrado,
                caracteres = EXCLUDED.caracteres, subido_en = now()"""),
            {"u": self._usuario_id, "idioma": idioma, "formato": formato, "clave_version": clave_version,
             "nonce": nonce, "cifrado": cifrado, "caracteres": caracteres})

    def listar_cvs(self) -> list:
        """Metadata of her masters. Never the content, not even encrypted."""
        filas = self._c.execute(
            text("SELECT idioma, formato, subido_en FROM cv_master WHERE usuario_id = :u ORDER BY idioma"),
            {"u": self._usuario_id}).all()
        return [{"idioma": f.idioma, "formato": f.formato, "subido_en": f.subido_en.isoformat()} for f in filas]

    def cv_mas_reciente(self):
        """The encrypted row of her latest upload (idioma, clave_version, nonce, cifrado, caracteres), or None."""
        return self._c.execute(
            text("SELECT idioma, clave_version, nonce, cifrado, caracteres FROM cv_master "
                 "WHERE usuario_id = :u ORDER BY subido_en DESC, idioma LIMIT 1"),
            {"u": self._usuario_id}).first()

    def obtener_cv(self, idioma: str):
        """The encrypted row of her master in `idioma` (clave_version, nonce, cifrado), or None."""
        return self._c.execute(
            text("SELECT clave_version, nonce, cifrado FROM cv_master WHERE usuario_id = :u AND idioma = :i"),
            {"u": self._usuario_id, "i": idioma}).first()

    def borrar_cv(self, idioma: str) -> bool:
        """Delete her master in `idioma`. False when she has none."""
        resultado = self._c.execute(
            text("DELETE FROM cv_master WHERE usuario_id = :u AND idioma = :i"),
            {"u": self._usuario_id, "i": idioma})
        return resultado.rowcount == 1

    def borrar_todos_los_cvs(self) -> int:
        """Delete her masters in every language. Returns how many there were."""
        return self._c.execute(text("DELETE FROM cv_master WHERE usuario_id = :u"),
                               {"u": self._usuario_id}).rowcount

    # --- interest leads --------------------------------------------------------------------

    def registrar_interes(self, tipo: str, organizacion: Optional[str]) -> Optional[str]:
        """Record (or repeat) her interest of one kind; returns the organisation now stored.

        One row per user and kind. Repeating it is harmless, and a repeat without an
        organisation keeps the one she gave before.
        """
        return self._c.execute(
            text("INSERT INTO intereses (usuario_id, tipo, organizacion) VALUES (:u, :t, :o) "
                 "ON CONFLICT (usuario_id, tipo) DO UPDATE SET "
                 "organizacion = coalesce(EXCLUDED.organizacion, intereses.organizacion) "
                 "RETURNING organizacion"),
            {"u": self._usuario_id, "t": tipo, "o": organizacion}).scalar_one()

    def listar_intereses(self) -> list:
        """Her interests as (tipo, organizacion) pairs, by kind."""
        filas = self._c.execute(
            text("SELECT tipo, organizacion FROM intereses WHERE usuario_id = :u ORDER BY tipo"),
            {"u": self._usuario_id}).all()
        return [(f.tipo, f.organizacion) for f in filas]

    # --- account deletion ----------------------------------------------------------------------

    # --- BYOK: clave de IA propia ----------------------------------------------------------

    def guardar_clave_api(self, proveedor: str, api_key: str) -> None:
        if proveedor not in {"anthropic", "groq"}:
            raise ValueError("proveedor invalido")
        import byok
        if not byok.validar_api_key(proveedor, api_key):
            raise ValueError("api key invalida")

        version, nonce, cifrado = byok.cifrar_api_key(self._usuario_id, proveedor, api_key)
        self._c.execute(
            text("""
                INSERT INTO claves_api (usuario_id, proveedor, clave_version, nonce, cifrado)
                VALUES (:u, :proveedor, :version, :nonce, :cifrado)
                ON CONFLICT (usuario_id, proveedor) DO UPDATE SET
                    clave_version = EXCLUDED.clave_version,
                    nonce = EXCLUDED.nonce,
                    cifrado = EXCLUDED.cifrado,
                    actualizado_en = now()
            """),
            {
                "u": self._usuario_id,
                "proveedor": proveedor,
                "version": version,
                "nonce": nonce,
                "cifrado": cifrado,
            },
        )

    def obtener_clave_api(self, proveedor: str) -> str | None:
        fila = self._c.execute(
            text("SELECT clave_version, nonce, cifrado FROM claves_api WHERE usuario_id = :u AND proveedor = :p"),
            {"u": self._usuario_id, "p": proveedor},
        ).first()
        if fila is None:
            return None
        import byok
        version, nonce, cifrado = fila[0], fila[1], fila[2]
        return byok.descifrar_api_key(self._usuario_id, proveedor, version, bytes(nonce), bytes(cifrado))

    def tiene_clave_api(self, proveedor: str) -> bool:
        return self._c.execute(
            text("SELECT 1 FROM claves_api WHERE usuario_id = :u AND proveedor = :p"),
            {"u": self._usuario_id, "p": proveedor},
        ).first() is not None

    def proveedor_de_clave_reciente(self) -> str | None:
        """Provider of the key she saved last (None without keys): the one she chose most recently."""
        return self._c.execute(
            text("SELECT proveedor FROM claves_api WHERE usuario_id = :u "
                 "ORDER BY actualizado_en DESC, proveedor LIMIT 1"),
            {"u": self._usuario_id}).scalar()

    def trial_restante(self) -> int:
        return self._c.execute(
            text("SELECT trial_generaciones FROM usuarios WHERE id = :u"),
            {"u": self._usuario_id},
        ).scalar_one()

    def consumir_trial(self) -> bool:
        # One atomic statement: no row back means the trial is exhausted (no read-then-write race).
        fila = self._c.execute(
            text("UPDATE usuarios SET trial_generaciones = trial_generaciones - 1 "
                 "WHERE id = :u AND trial_generaciones > 0 RETURNING trial_generaciones"),
            {"u": self._usuario_id},
        ).first()
        return fila is not None

    def borrar_clave_api(self, proveedor: str) -> None:
        """Delete her stored encrypted key for this provider (idempotent)."""
        self._c.execute(
            text("DELETE FROM claves_api WHERE usuario_id = :u AND proveedor = :p"),
            {"u": self._usuario_id, "p": proveedor},
        )

    # --- account deletion ----------------------------------------------------------------------

    def borrar_cuenta(self) -> bool:
        """Delete the user and everything she owns, in the caller's transaction.

        Each owned table is cleared explicitly and the user row last, so the result does
        not depend only on the FK cascade settings. Her invitations (they keep her email) are
        deleted with her mailboxes. Ledger rows (`extracciones` and
        `gastos_generacion`) are not deleted: the foreign key sets their `usuario_id` to
        NULL, which leaves an anonymous aggregate that keeps the spend caps (and the
        one-extraction rule) honest (REQ-2.4). Returns False when the user no longer exists.
        """
        for tabla in ("consentimientos", "cv_master", "perfil", "ficha_usuaria", "intereses", "embeddings_oferta"):
            self._c.execute(text(f"DELETE FROM {tabla} WHERE usuario_id = :u"), {"u": self._usuario_id})
        # Her invitations hold her mailbox in the clear: they go before the mailboxes do (the
        # subquery needs them). Those she consumed (`usada_por`) go too.
        self._c.execute(
            text("DELETE FROM invitaciones WHERE usada_por = :u OR email IN "
                 "(SELECT email FROM usuario_emails WHERE usuario_id = :u)"), {"u": self._usuario_id})
        self._c.execute(text("DELETE FROM usuario_emails WHERE usuario_id = :u"), {"u": self._usuario_id})
        self._borrar_lo_del_mcp()
        return self._eliminar_usuaria()

    def _borrar_lo_del_mcp(self) -> None:
        """Trabajos, tokens y codigos del MCP remoto (R28). La FK en cascada ya lo haria; se hace explicito
        como el resto. Una tabla que aun no existe (0008/0009 sin aplicar) se salta: la cuenta se borra igual."""
        existentes = set(self._c.execute(
            text("SELECT t FROM unnest(CAST(:t AS text[])) AS t WHERE to_regclass(t) IS NOT NULL"),
            {"t": list(TABLAS_MCP)}).scalars())
        for tabla in TABLAS_MCP:
            if tabla in existentes:
                self._c.execute(text(f"DELETE FROM {tabla} WHERE usuario_id = :u"), {"u": self._usuario_id})

    def _eliminar_usuaria(self) -> bool:
        resultado = self._c.execute(text("DELETE FROM usuarios WHERE id = :u"), {"u": self._usuario_id})
        return resultado.rowcount == 1
