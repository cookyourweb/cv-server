"""Shared offer catalogue + per-user layer (candidaturas, documentos, eventos).

Additive only: nothing existing is touched. `ofertas` has no owner; every personal fact lives in
`ofertas_usuaria` and its children, tied together with composite FKs (id, usuario_id) so a row of
user A can never point at a row of user B. No partial index on 'Aprobado' (D20).

Revision ID: 0011_catalogo_y_capa_usuaria
Revises: 0010_embeddings_clave_usuaria
"""
from alembic import op
from sqlalchemy import text

revision = "0011_catalogo_y_capa_usuaria"
down_revision = "0010_embeddings_clave_usuaria"
branch_labels = None
depends_on = None

# Reverse dependency order.
TABLAS = ("ofertas_notion", "huellas_eliminadas", "eventos", "documentos", "candidaturas",
          "ofertas_usuaria", "ofertas_embeddings", "ofertas")


def upgrade() -> None:
    op.execute("""
CREATE TABLE ofertas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  url_normalizada text NOT NULL UNIQUE, url text,
  empresa text NOT NULL, puesto text NOT NULL, descripcion text NOT NULL DEFAULT '',
  ubicacion text, modalidad text CHECK (modalidad IN ('Remoto','Hibrido','Presencial')),
  salario_publicado text, tipo_contrato text, idioma text CHECK (idioma IN ('es','en')),
  fuente text, fecha_publicacion date,
  contacto_nombre text, contacto_email text, contacto_telefono text,
  creado_en timestamptz NOT NULL DEFAULT now())""")
    op.execute("""
CREATE TABLE ofertas_embeddings (
  oferta_id uuid NOT NULL REFERENCES ofertas ON DELETE CASCADE, modelo text NOT NULL,
  huella text NOT NULL, vector vector(768) NOT NULL, creado_en timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (oferta_id, modelo))""")
    op.execute("CREATE INDEX ofertas_embeddings_hnsw ON ofertas_embeddings "
               "USING hnsw (vector vector_cosine_ops)")
    op.execute("""
CREATE TABLE ofertas_usuaria (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  usuario_id uuid NOT NULL REFERENCES usuarios ON DELETE CASCADE,
  oferta_id uuid NOT NULL REFERENCES ofertas ON DELETE RESTRICT,
  estado text NOT NULL DEFAULT 'Pendiente' CHECK (estado IN ('Pendiente','Aprobado','En proceso',
    'Enviado','Enviado a empresa','Entrevista','Rechazado','Descartado','Caducada','Contactada directamente')),
  intento_envio uuid,
  CHECK ((intento_envio IS NULL) OR estado = 'Enviado a empresa'),
  encaje integer, avisos text[] NOT NULL DEFAULT '{}', correcciones jsonb NOT NULL DEFAULT '{}',
  notas text, fase text, seguimiento date, fecha_entrevista date, formato_tecnico text,
  palabras_clave text, verificada boolean NOT NULL DEFAULT false, link_prep text,
  creado_en timestamptz NOT NULL DEFAULT now(), actualizado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (usuario_id, oferta_id),
  UNIQUE (id, usuario_id))""")
    op.execute("CREATE INDEX ofertas_usuaria_estado ON ofertas_usuaria (usuario_id, estado, creado_en DESC)")
    op.execute("CREATE INDEX ofertas_usuaria_oferta ON ofertas_usuaria (oferta_id)")
    op.execute("""
CREATE TABLE candidaturas (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  usuario_id uuid NOT NULL, oferta_usuaria_id uuid NOT NULL UNIQUE,
  via_envio text, modo_contratacion text, fecha_envio date, email_enviado text,
  creado_en timestamptz NOT NULL DEFAULT now(), actualizado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, usuario_id),
  FOREIGN KEY (oferta_usuaria_id, usuario_id) REFERENCES ofertas_usuaria (id, usuario_id) ON DELETE CASCADE)""")
    op.execute("""
CREATE TABLE documentos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), usuario_id uuid NOT NULL, candidatura_id uuid NOT NULL,
  tipo text NOT NULL CHECK (tipo IN ('cv','carta')), link_drive text, nombre text, texto text,
  aviso_autonoma boolean NOT NULL DEFAULT false, creado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (candidatura_id, tipo),
  FOREIGN KEY (candidatura_id, usuario_id) REFERENCES candidaturas (id, usuario_id) ON DELETE CASCADE)""")
    op.execute("""
CREATE TABLE eventos (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(), usuario_id uuid NOT NULL, candidatura_id uuid NOT NULL,
  tipo text NOT NULL, fecha date NOT NULL, detalle text, creado_en timestamptz NOT NULL DEFAULT now(),
  UNIQUE (candidatura_id, tipo, fecha),
  FOREIGN KEY (candidatura_id, usuario_id) REFERENCES candidaturas (id, usuario_id) ON DELETE CASCADE)""")
    op.execute("""
CREATE TABLE huellas_eliminadas (
  usuario_id uuid NOT NULL REFERENCES usuarios ON DELETE CASCADE,
  url_normalizada text NOT NULL, copia jsonb NOT NULL, eliminada_en timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (usuario_id, url_normalizada))""")
    op.execute("""
CREATE TABLE ofertas_notion (
  notion_page_id text PRIMARY KEY CHECK (notion_page_id ~ '^[0-9a-f]{32}$'),
  usuario_id uuid, oferta_usuaria_id uuid, ambigua boolean NOT NULL DEFAULT false,
  CHECK ((oferta_usuaria_id IS NULL) = ambigua),
  FOREIGN KEY (oferta_usuaria_id, usuario_id) REFERENCES ofertas_usuaria (id, usuario_id) ON DELETE SET NULL)""")


def downgrade() -> None:
    # Dropping the personal layer is only safe while it belongs to a single user (as in 0010).
    varias = op.get_bind().execute(text(
        "SELECT count(DISTINCT usuario_id) FROM ofertas_usuaria")).scalar_one()
    if varias > 1:
        raise RuntimeError(f"ofertas_usuaria has rows of {varias} users (more than one user); "
                           "downgrade would lose data")
    for tabla in TABLAS:
        op.execute(f"DROP TABLE {tabla}")
