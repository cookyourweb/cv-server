"""MCP remoto: trabajos de generacion de CV (estado, huella, reserva de cuota, resultado).

Revision ID: 0009_trabajos_cv
Revises: 0008_mcp_oauth
"""
from alembic import op

revision = "0009_trabajos_cv"
down_revision = "0008_mcp_oauth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Una fila por generacion pedida por el MCP. NUNCA se guarda la descripcion de la oferta ni el
    # contenido del CV: la entrada viaja en memoria hasta el ejecutor; aqui solo quedan la huella
    # (HMAC), datos cortos para listar, y el resultado (link, idioma, avisos).
    # reserva_id: SET NULL porque borrar la fila de cuota no debe borrar el historial del trabajo.
    op.execute("""
        CREATE TABLE IF NOT EXISTS trabajos_cv (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            usuario_id uuid NOT NULL REFERENCES usuarios (id) ON DELETE CASCADE,
            client_id text NOT NULL,
            huella text NOT NULL,
            estado text NOT NULL DEFAULT 'en_cola',
            empresa text,
            puesto text,
            idioma text,
            reserva_id uuid REFERENCES gastos_generacion (id) ON DELETE SET NULL,
            resultado jsonb,
            error_codigo text,
            instancia text,
            latido timestamptz,
            creado_en timestamptz NOT NULL DEFAULT now(),
            terminado_en timestamptz,
            CONSTRAINT trabajos_cv_estado_valido CHECK (
                estado IN ('en_cola', 'generando', 'listo', 'fallido', 'interrumpido', 'rechazado'))
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS trabajos_cv_usuario_idx ON trabajos_cv (usuario_id, creado_en DESC)")
    # Un solo trabajo en vuelo por usuaria y entrada: la base de datos impide el doble cobro aunque
    # dos peticiones lleguen a la vez.
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS trabajos_cv_en_vuelo_unico
            ON trabajos_cv (usuario_id, huella) WHERE estado IN ('en_cola', 'generando')""")
    # Barrido al arrancar: trabajos activos con el latido caducado.
    op.execute("CREATE INDEX IF NOT EXISTS trabajos_cv_estado_latido_idx ON trabajos_cv (estado, latido)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS trabajos_cv")
