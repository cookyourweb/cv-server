# Secrets inventory

Names and consumers only. **Never write a value in this file.** Creating, adding or rotating a
credential updates this file in the same PR (R38). `tests/test_inventario_secretos.py` fails when a
secret of `.env.example` has no row.

"Render" is the environment of the `cv-server` service. "n8n" is a credential of the production
workflow (`buscartrabajo/workflows/PROD/credenciales/n8n.json`). "Local" is the untracked `.env`
on the owner's computer. **n8n never holds a database URL** (D4): it talks to cv-server over HTTP.

## Secrets

| Secret | Consumers (ALL of them) | How to check after rotating |
|---|---|---|
| `NOTION_TOKEN` | Render; n8n «Notion account 5» (unused once the F1-7 workflow is imported; delete it after 3 quiet days, task 7.9); Local (also `scripts/exportar_a_notion.py` on a rollback) | `GET /maquina/salud` from n8n and `/health` |
| `NOTION_TOKEN_LECTURA` | Local only, for `scripts/migrar_notion.py` (read only) | dry run of the copy |
| `DATABASE_URL` | Render; Local (migrations and copy scripts) | `GET /maquina/salud` with postgres, or `/me` |
| `DATABASE_URL_PRODUCCION` | Local only, guard of the copy dry run | dry run refuses the production URL |
| `DATABASE_URL_PRUEBAS` | Local and the CI container; a disposable database, never production | `pytest -q` |
| `NEON_BACKUP_URL` | GitHub Actions secret of `neon-backup.yml` | run the backup workflow by hand |
| `CLAVE_MAQUINA` | Render; n8n «cv-server clave de maquina» | `GET /maquina/salud` from n8n |
| `N8N_WEBHOOK_TOKEN` | Render (sends it); n8n webhook (checks it) | «buscar ahora» from the panel |
| `WEBHOOK_BUSCAR_AHORA` | Render (optional; the URL carries the webhook path) | «buscar ahora» from the panel |
| `BREVO_API_KEY` | Render (spend alarm); n8n «Brevo account» (all e-mails) | run a flow that sends an e-mail |
| `CLAUDE_API_KEY` | Render; Local | generate one CV |
| `ANTHROPIC_CLAVE_ALTA` | Render (extraction at sign-up only) | one extraction |
| `GEMINI_API_KEY` | Render; Local | generate with the fallback model |
| `GROQ_API_KEY` | Render; Local | generate one letter |
| `SERPAPI_KEY` | Render (job search) | run the job search |
| `GOOGLE_CLIENT_ID` | Render; Local (Drive OAuth) | upload a CV to Drive |
| `GOOGLE_CLIENT_SECRET` | Render; Local (Drive OAuth) | upload a CV to Drive |
| `GOOGLE_REFRESH_TOKEN` | Render; Local (Drive OAuth) | upload a CV to Drive |
| `CV_CLAVES` | Render. Keyring of stored CVs: keep old versions, losing one loses the data | read a stored CV |
| `BYOK_CLAVES` | Render. Keyring of users' own AI keys: same rule as `CV_CLAVES` | generate with a saved key |

Not secrets but needed by a backup: `AGE_PUBLIC_KEY` (GitHub Actions). Its private half lives only
in the owner's password manager and in no system.

## Rotation checklist

1. Read the consumers of the secret in the table above.
2. Update ALL of them with the new value.
3. Check each one: `GET /maquina/salud` run by hand from n8n, `/health` on Render, and the check of the row.
4. Only then revoke the old value.
5. Write the date in the log below.

## Rotation log

| Date | Secret | Note |
|---|---|---|
| 17-12-2026 | `NOTION_TOKEN` | Rotated in Render but not in n8n: the flows were broken for 5 days. This file exists for that. |
