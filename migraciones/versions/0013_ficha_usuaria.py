"""The profile data only the Notion record had (migracion-notion-neon, D35; blocker of F1-10).

One row per account, apart from `perfil` (the search preferences): contact data must not create
a search profile, which `/yo` reads as "signed up". Everything is optional text with a length cap;
format is checked where it is typed (the API), so a value Notion holds is never refused.
`Evitar` is not here: it already is `perfil.evitar` (0005).

Additive: nothing existing is touched.

Revision ID: 0013_ficha_usuaria
Revises: 0012_ofertas_notion_lapida
"""
from alembic import op
from sqlalchemy import text

revision = "0013_ficha_usuaria"
down_revision = "0012_ofertas_notion_lapida"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE ficha_usuaria (
  usuario_id uuid PRIMARY KEY REFERENCES usuarios (id) ON DELETE CASCADE,
  nombre_cv text CHECK (char_length(nombre_cv) <= 200),
  email_cv text CHECK (char_length(email_cv) <= 254),
  telefono text CHECK (char_length(telefono) <= 100),
  linkedin text CHECK (char_length(linkedin) <= 2000),
  perfil_texto text CHECK (char_length(perfil_texto) <= 10000),
  cv_master_url text CHECK (char_length(cv_master_url) <= 2000),
  cv_master_url_es text CHECK (char_length(cv_master_url_es) <= 2000),
  cv_master_file_id text CHECK (char_length(cv_master_file_id) <= 200),
  activo boolean NOT NULL DEFAULT true,
  actualizado_en timestamptz NOT NULL DEFAULT now())""")


def downgrade() -> None:
    # Dropping personal data is only safe while it belongs to a single user (as in 0010 and 0011).
    varias = op.get_bind().execute(text("SELECT count(*) FROM ficha_usuaria")).scalar_one()
    if varias > 1:
        raise RuntimeError(f"ficha_usuaria has rows of {varias} users (more than one user); "
                           "downgrade would lose data")
    op.execute("DROP TABLE ficha_usuaria")
