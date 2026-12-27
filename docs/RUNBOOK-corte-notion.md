# Runbook: cut from Notion to Postgres (and the way back)

Design: `openspec/changes/migracion-notion-neon/design.md`, phase B (R26-R31, R35). Do it on a
Sunday afternoon. **V** is Verónica, **A** the agent. If a check fails, stop: do not go on to the
next step.

The workflow of n8n was published once, in F1-7, and stays as it is. The cut and the way back both
happen in cv-server: one variable and one token.

## Antes del corte

All of these, or there is no cut:

- [ ] The F1-7 workflow (published 26-dic) and the warm-up of PR #25 (published 27-dic) have run
      at least 3 días without incidents.
- [ ] cv-server #106, #107 and #108 are merged **and deployed**.
- [ ] panel-empleo #9 (draft) is ready. Do NOT merge it yet: it goes in at step 7.
- [ ] **Blocker:** the profile data is already in Neon: `cv_master_url`, teléfono, LinkedIn,
      `email_cv`, texto de perfil and `Evitar`. Today Neon does not hold it, and CVs would be
      generated without it. It is solved apart from this runbook.
- [ ] F1-9 is merged and the rehearsal on a Neon branch (task 9.5), way back included, went well.
- [ ] T-7 (V): `pg_dump` kept outside Neon, branch `pre-0011`, `alembic current` shows at least
      `0012_ofertas_notion_lapida`.
- [ ] T-1 (A, then V): empty the copy tables of a **new** Neon branch (the statement of step 3) and
      run the dry run on it. Exit code 0 and the report reviewed together.

```bash
python scripts/migrar_notion.py --simulacro --veronica-email TU_EMAIL --eliminadas eliminadas.json
```

`eliminadas.json` is the file of the local panel with what was deleted there.

## Credenciales y variables

Export them in the shell that runs the scripts (`read -rs NOMBRE; export NOMBRE`, so the value
stays out of the history). Never pass a secret as an argument and never paste one here.

| Name | Where | Used for |
|---|---|---|
| `DATABASE_URL` | Render; local shell | the production database |
| `DATABASE_URL_PRODUCCION` | local shell, T-1 only | the dry run refuses to target it |
| `NOTION_TOKEN` | password manager (7 días), local shell; out of Render at step 5 | way back |
| `NOTION_TOKEN_LECTURA` | local shell | the final copy |
| `NOTION_DB_OFERTAS` | Render; local shell | offers database |
| `NOTION_DB_USUARIOS` | Render; local shell | users database |
| `FUENTE_DATOS` | Render | `notion` before, `postgres` after |
| `CLAVE_MAQUINA` | Render; n8n (already there) | `/maquina/salud` |

## Paso 1 — Pausar el workflow de n8n

**V**: switch the workflow to inactive. Nothing else in n8n is touched.

**Comprobación:** the executions list shows none running or waiting.

**Si falla:** wait for it to finish. If one is stuck, do not cut today.

## Paso 2 — Foto previa: rama `pre-corte` y exportación de Notion

**V**: create the Neon branch `pre-corte` and export the Notion databases (Markdown and CSV).

**Comprobación:** the branch is listed in Neon and the `.zip` opens and holds the offers.

**Si falla:** reactivate the workflow and stop. Nothing has changed.

## Paso 3 — Copia final

**A**. The copy never rewrites an existing row, and Neon still holds the copy of 25-dic: run
again on top of it, the recount stops on every offer that changed in Notion since. So empty the
copy tables first (they are all copied again from Notion and `eliminadas.json`; users, profiles
and CVs are not touched):

```sql
TRUNCATE ofertas, ofertas_embeddings, ofertas_usuaria, candidaturas, documentos, eventos, huellas_eliminadas, ofertas_notion;
```

Then copy:

```bash
python scripts/migrar_notion.py --aplicar --veronica-email TU_EMAIL --eliminadas eliminadas.json --informe informe-corte.json
```

**Comprobación:** exit code 0. The script writes and recounts in one transaction.

**Si falla:** nothing of the copy was written. Restore the eight tables from the `pre-corte`
branch (the panel reads them), reactivate the workflow and stop. `FUENTE_DATOS` stays as it is.

## Paso 4 — Recuento y 10 fichas al azar

**A+V**: compare the counts of `informe-corte.json` with Notion, then 10 random offers field by
field (state, notes, dates, CV link, letter).

**Comprobación:** counts per user and state match and the 10 offers are identical.

**Si falla:** run the `TRUNCATE` of step 3, restore those tables from `pre-corte`, reactivate the
workflow and stop.

## Paso 5 — Cambiar la fuente a Postgres y retirar el token de Render

**V**, in Render: set `FUENTE_DATOS=postgres`, delete `NOTION_TOKEN`, deploy. Keep the token in
the password manager for 7 días. **Write down the time, with its offset** (for example
`2027-01-03T18:00:00+01:00`): it is the cut, and the way back needs it.

**Comprobación:** this answers `"fuente_datos": "postgres"` (`CV_SERVER_URL` is the Render URL):

```bash
curl -s -H "x-clave-maquina: $CLAVE_MAQUINA" "$CV_SERVER_URL/maquina/salud"
```

**Si falla:** set `FUENTE_DATOS=notion`, put `NOTION_TOKEN` back, deploy, reactivate the workflow
and stop.

## Paso 6 — Notion a solo lectura

**V**: in the Notion integration leave only «Read content» (no update, no insert).

**Comprobación:** a test `PATCH` on any offer with that token answers 403.

**Si falla:** fix the capabilities and try again. Do not reactivate anything while the old token
can still write.

## Paso 7 — Prueba de humo

**V**: merge panel-empleo #9 and wait for its deploy. **A+V**: then check

1. an old approval link: opening it changes nothing, confirming it does;
2. «Mandar» clicked twice sends one e-mail;
3. the panel shows only her offers, and an edit survives a reload;
4. a known URL is neither downloaded nor embedded again.

**Comprobación:** the four behave as written.

**Si falla:** go to «Vuelta atrás».

## Paso 8 — Reanudar n8n

**V**: switch the workflow back to active. From here el cron de 15 min queda ocioso hasta F1-11b
(its list is empty on Postgres, and it is what makes the way back possible without touching n8n).
No guests are invited until the 7 días are over and she says so.

**Comprobación:** the 9:00 run of the next day creates rows in Postgres and repeats no offer.

**Si falla:** go to «Vuelta atrás».

## Vuelta atrás

Possible for 7 días: the variable, the token and the exporter. **n8n no se toca.**

1. **V**: give the Notion integration «Read», «Update» and «Insert content» again (step 6 took
   the last two away).
2. **A**: with `NOTION_TOKEN` from the password manager in the shell, dry run, and read the report:

```bash
python scripts/exportar_a_notion.py --corte <HORA_DEL_PASO_5> --veronica-email TU_EMAIL --simulacro
```

3. **A**: export. Exit code 1 means some offer is listed in `fallidas`: fix it and run it again
   (a second run duplicates nothing).

```bash
python scripts/exportar_a_notion.py --corte <HORA_DEL_PASO_5> --veronica-email TU_EMAIL --aplicar
```

4. **V**, in Render: `FUENTE_DATOS=notion`, put `NOTION_TOKEN` back, deploy. `/maquina/salud`
   answers `notion`.
5. **A**: run the `--aplicar` command once more, for what was written between 3 and 4. Until it
   ends, nobody edits Notion or the panel.

What the way back does **not** do:

- Offers deleted after the cut stay in Notion. The report lists them in
  `eliminadas_tras_el_corte`: delete them by hand.
- Only the account of `--veronica-email` is exported. Changes made with another account need
  their own run with that address.
- Buttons of e-mails sent after the cut carry Postgres ids, which Notion does not know: use the
  card in Notion instead.
- With `FUENTE_DATOS=notion`, do not edit from the panel of #9: it writes to Neon, not to Notion.
