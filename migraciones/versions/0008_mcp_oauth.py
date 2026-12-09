"""MCP remoto: clientes OAuth, solicitudes/codigos y tokens (solo hashes).

Revision ID: 0008_mcp_oauth
Revises: 0007_stack_lowercase
"""
from alembic import op

revision = "0008_mcp_oauth"
down_revision = "0007_stack_lowercase"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Clientes que se dieron a conocer solos (CIMD o registro dinamico); los prerregistrados
    # viven en el entorno, no aqui.
    op.execute("""
        CREATE TABLE IF NOT EXISTS mcp_clientes (
            client_id text PRIMARY KEY,
            origen text NOT NULL,
            metadatos jsonb NOT NULL,
            cimd_caduca_en timestamptz,
            usado_en timestamptz,
            creado_en timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT mcp_clientes_origen_valido CHECK (origen IN ('cimd', 'dcr'))
        )""")
    # Solicitud de autorizacion en curso y, cuando se emite, su codigo (solo el hash).
    op.execute("""
        CREATE TABLE IF NOT EXISTS mcp_codigos (
            solicitud_hash text PRIMARY KEY,
            client_id text NOT NULL,
            redirect_uri text NOT NULL,
            redirect_explicito boolean NOT NULL DEFAULT true,
            code_challenge text NOT NULL,
            state_cliente text,
            alcances text[] NOT NULL DEFAULT '{}',
            recurso text NOT NULL,
            google_verifier text,
            usuario_id uuid REFERENCES usuarios (id) ON DELETE CASCADE,
            codigo_hash text UNIQUE,
            estado text NOT NULL DEFAULT 'pendiente',
            familia_id uuid,
            caduca_en timestamptz NOT NULL,
            creado_en timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT mcp_codigos_estado_valido CHECK (estado IN ('pendiente', 'emitido', 'canjeado'))
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS mcp_codigos_caduca_idx ON mcp_codigos (caduca_en)")
    # Tokens de acceso y de refresco (solo el hash); la familia permite revocar en bloque.
    op.execute("""
        CREATE TABLE IF NOT EXISTS mcp_tokens (
            hash text PRIMARY KEY,
            tipo text NOT NULL,
            familia_id uuid NOT NULL,
            usuario_id uuid NOT NULL REFERENCES usuarios (id) ON DELETE CASCADE,
            client_id text NOT NULL,
            alcances text[] NOT NULL DEFAULT '{}',
            recurso text NOT NULL,
            caduca_en timestamptz NOT NULL,
            usado_en timestamptz,
            revocado_en timestamptz,
            creado_en timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT mcp_tokens_tipo_valido CHECK (tipo IN ('acceso', 'refresco'))
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS mcp_tokens_familia_idx ON mcp_tokens (familia_id)")
    op.execute("CREATE INDEX IF NOT EXISTS mcp_tokens_usuario_idx ON mcp_tokens (usuario_id)")
    op.execute("CREATE INDEX IF NOT EXISTS mcp_tokens_caduca_idx ON mcp_tokens (caduca_en)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mcp_tokens")
    op.execute("DROP TABLE IF EXISTS mcp_codigos")
    op.execute("DROP TABLE IF EXISTS mcp_clientes")
