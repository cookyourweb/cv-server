# Runbook: corte de Notion a Postgres (y la vuelta atrás)

Diseño: `openspec/changes/migracion-notion-neon/design.md`, fase B (R26-R31, R35). Se hace un
domingo por la tarde. **V** es Verónica, **A** la agente. Si una comprobación falla, se para: no
se pasa al paso siguiente.

El workflow de n8n se publicó una sola vez, en F1-7, y se queda como está. El corte y la vuelta
atrás ocurren en cv-server: una variable y un token.

## Antes del corte

Todo esto, o no hay corte:

- [ ] El workflow de F1-7 (publicado el 26-dic) y el calentamiento del PR #25 (publicado el
      27-dic) llevan al menos 3 días sin incidencias.
- [ ] cv-server #106, #107 y #108 están fusionados **y desplegados**.
- [ ] panel-empleo #9 (borrador) está listo. NO se fusiona todavía: entra en el paso 7.
- [ ] **Bloqueo:** los datos del perfil ya están en Neon: `cv_master_url`, teléfono, LinkedIn,
      `email_cv`, texto de perfil y `Evitar`. Se hace con «Perfil de las usuarias», abajo.
- [ ] F1-9 está fusionado y el ensayo sobre una rama de Neon (tarea 9.5), con la vuelta atrás
      incluida, salió bien.
- [ ] T-7 (V): `pg_dump` guardado fuera de Neon, rama `pre-0011` y `alembic current` en
      `0012_ofertas_notion_lapida` o posterior.
- [ ] T-1 (A, luego V): vaciar las tablas de la copia en una rama **nueva** de Neon (la sentencia
      del paso 3) y lanzar ahí el simulacro. Código de salida 0 e informe revisado juntas.

```bash
python scripts/migrar_notion.py --simulacro --veronica-email TU_EMAIL --eliminadas eliminadas.json
```

`eliminadas.json` es el fichero del panel local con lo que se eliminó allí.

## Perfil de las usuarias (antes del corte, una vez por base)

Migración `0013_ficha_usuaria` y copia solo de perfiles (D35). Primero en una rama de Neon y
después en producción. La migración va **antes** de desplegar el código: es solo aditiva, y el
código nuevo ya usa la tabla (baja de cuenta y `/cuenta/ficha`).

Se ejecuta desde una copia limpia de `main`, con el entorno virtual de cv-server:

```bash
CV=~/Desktop/proyectosActivosCookyourweb/sistema-buscartrabajo/cv-server
git -C "$CV" fetch -q origin
git -C "$CV" worktree add --detach ~/Desktop/cv-perfil origin/main
cd ~/Desktop/cv-perfil && source "$CV/.venv/bin/activate"
```

En la **rama** de Neon (`DATABASE_URL` = la rama, `DATABASE_URL_PRODUCCION` = producción):

```bash
read -rs DATABASE_URL; export DATABASE_URL
read -rs DATABASE_URL_PRODUCCION; export DATABASE_URL_PRODUCCION
read -rs NOTION_TOKEN_LECTURA; export NOTION_TOKEN_LECTURA
read -r NOTION_DB_USUARIOS; export NOTION_DB_USUARIOS
alembic upgrade head
alembic current
python scripts/migrar_notion.py --simulacro --solo-perfiles --veronica-email TU_EMAIL
python scripts/migrar_notion.py --aplicar --solo-perfiles --veronica-email TU_EMAIL
python scripts/migrar_notion.py --aplicar --solo-perfiles --veronica-email TU_EMAIL
```

**Comprobación:** `alembic current` dice `0013_ficha_usuaria`. El informe del simulacro lista en
`cambios` los campos que se van a escribir por cuenta (revisar los de búsqueda: `rol`, `stack`,
`ciudad`, `modalidad`, `salario_min`, `evitar` pisan lo que hubiera en `perfil`), `sin_cuenta`
vacío o esperado y `alias_sin_cuenta` en 0. La segunda `--aplicar` devuelve `"cambios": {}`.

**Si falla:** no seguir a producción. La copia es una sola transacción y la migración se deshace
con `alembic downgrade 0012_ofertas_notion_lapida`.

Después, en **producción** (mismo terminal):

```bash
export DATABASE_URL="$DATABASE_URL_PRODUCCION"; unset DATABASE_URL_PRODUCCION
alembic upgrade head
alembic current
python scripts/migrar_notion.py --aplicar --solo-perfiles --veronica-email TU_EMAIL
```

**Comprobación:** las mismas. Después, desplegar `main` en Render y quitar la copia:
`cd ~ && git -C "$CV" worktree remove ~/Desktop/cv-perfil`.

**Si falla:** no desplegar.

Hasta el corte manda Notion: la copia final del paso 3 repite la copia de perfiles y pisa lo que
se hubiera cambiado a mano en `/cuenta/ficha`. Después del corte **no** se vuelve a lanzar.

## Credenciales y variables

Se exportan en la terminal que ejecuta los scripts (`read -rs NOMBRE; export NOMBRE`, así el
valor no queda en el historial). Nunca se pasa un secreto como argumento ni se pega uno aquí.

| Nombre | Dónde está | Para qué |
|---|---|---|
| `DATABASE_URL` | Render; terminal local | la base de producción |
| `DATABASE_URL_PRODUCCION` | terminal local, solo en T-1 | el simulacro se niega a tocarla |
| `NOTION_TOKEN` | gestor de contraseñas (7 días), terminal local; sale de Render en el paso 5 | vuelta atrás |
| `NOTION_TOKEN_LECTURA` | terminal local | la copia final |
| `NOTION_DB_OFERTAS` | Render; terminal local | base de ofertas |
| `NOTION_DB_USUARIOS` | Render; terminal local | base de usuarios |
| `FUENTE_DATOS` | Render | `notion` antes, `postgres` después |
| `CLAVE_MAQUINA` | Render; n8n (ya la tiene) | `/maquina/salud` |

## Paso 1 — Pausar el workflow de n8n

**V**: poner el workflow en inactivo. No se toca nada más en n8n.

**Comprobación:** la lista de ejecuciones no muestra ninguna en curso ni en espera.

**Si falla:** esperar a que termine. Si alguna está atascada, hoy no se corta.

## Paso 2 — Foto previa: rama `pre-corte` y exportación de Notion

**V**: crear la rama `pre-corte` en Neon y exportar las bases de Notion (Markdown y CSV).

**Comprobación:** la rama aparece en Neon y el `.zip` se abre y contiene las ofertas.

**Si falla:** reactivar el workflow y parar. No ha cambiado nada.

## Paso 3 — Copia final

**A**. La copia nunca reescribe una fila que ya existe, y Neon todavía guarda la copia del
25-dic: ejecutada encima, el recuento se para en cada oferta que cambió en Notion desde
entonces. Por eso primero se vacían las tablas de la copia (se vuelven a copiar enteras desde
Notion y `eliminadas.json`; usuarios y CV maestros no se tocan; los perfiles se actualizan con lo
que diga Notion):

```sql
TRUNCATE ofertas, ofertas_embeddings, ofertas_usuaria, candidaturas, documentos, eventos, huellas_eliminadas, ofertas_notion;
```

Después se copia:

```bash
python scripts/migrar_notion.py --aplicar --veronica-email TU_EMAIL --eliminadas eliminadas.json --informe informe-corte.json
```

**Comprobación:** código de salida 0. El script escribe y recuenta en una sola transacción.

**Si falla:** no se ha escrito nada de la copia. Restaurar las ocho tablas desde la rama
`pre-corte` (el panel las lee), reactivar el workflow y parar. `FUENTE_DATOS` se queda como está.

## Paso 4 — Recuento y 10 fichas al azar

**A+V**: comparar los recuentos de `informe-corte.json` con Notion y después 10 ofertas al azar
campo a campo (estado, notas, fechas, enlace del CV, carta).

**Comprobación:** los recuentos por usuaria y estado cuadran y las 10 ofertas son idénticas.

**Si falla:** lanzar el `TRUNCATE` del paso 3, restaurar esas tablas desde `pre-corte`, reactivar
el workflow y parar.

## Paso 5 — Cambiar la fuente a Postgres y retirar el token de Render

**V**, en Render: poner `FUENTE_DATOS=postgres`, borrar `NOTION_TOKEN` y desplegar. El token se
guarda 7 días en el gestor de contraseñas. **Apuntar la hora con su desfase** (por ejemplo
`2027-01-03T18:00:00+01:00`): es el corte, y la vuelta atrás la necesita.

**Comprobación:** esto responde `"fuente_datos": "postgres"` (`CV_SERVER_URL` es la URL de Render):

```bash
curl -s -H "x-clave-maquina: $CLAVE_MAQUINA" "$CV_SERVER_URL/maquina/salud"
```

**Si falla:** poner `FUENTE_DATOS=notion`, volver a añadir `NOTION_TOKEN`, desplegar, reactivar
el workflow y parar.

## Paso 6 — Notion a solo lectura

**V**: en la integración de Notion dejar solo «Read content» (sin actualizar ni insertar).

**Comprobación:** un `PATCH` de prueba sobre una oferta cualquiera con ese token responde 403.

**Si falla:** corregir los permisos y repetir. No se reactiva nada mientras el token antiguo
pueda escribir.

## Paso 7 — Prueba de humo

**V**: fusionar panel-empleo #9 y esperar a que despliegue. **A+V**: después comprobar

1. un enlace antiguo de Aprobar: abrirlo no cambia nada, confirmarlo sí;
2. pulsar «Mandar» dos veces envía un solo correo;
3. el panel muestra solo sus ofertas y una edición sigue ahí al recargar;
4. una URL ya conocida no se vuelve a descargar ni a embeber.

**Comprobación:** las cuatro se cumplen tal como están escritas.

**Si falla:** ir a «Vuelta atrás».

## Paso 8 — Reanudar n8n

**V**: volver a activar el workflow. Desde aquí el cron de 15 min queda ocioso hasta F1-11b (en
Postgres su lista sale vacía, y es lo que permite volver atrás sin tocar n8n). No se invita a
nadie hasta que pasen los 7 días y ella lo confirme.

**Comprobación:** la ejecución de las 9:00 del día siguiente crea filas en Postgres y no repite
ofertas.

**Si falla:** ir a «Vuelta atrás».

## Vuelta atrás

Posible durante 7 días: la variable, el token y el exportador. **n8n no se toca.**

1. **V**: devolver a la integración de Notion «Read», «Update» e «Insert content» (el paso 6 le
   quitó los dos últimos).
2. **A**: con el `NOTION_TOKEN` del gestor de contraseñas en la terminal, simulacro y lectura del
   informe:

```bash
python scripts/exportar_a_notion.py --corte <HORA_DEL_PASO_5> --veronica-email TU_EMAIL --simulacro
```

3. **A**: exportar. Un código de salida 1 significa que alguna oferta aparece en `fallidas`: se
   corrige y se repite (una segunda ejecución no duplica nada).

```bash
python scripts/exportar_a_notion.py --corte <HORA_DEL_PASO_5> --veronica-email TU_EMAIL --aplicar
```

4. **V**, en Render: `FUENTE_DATOS=notion`, volver a añadir `NOTION_TOKEN` y desplegar.
   `/maquina/salud` responde `notion`.
5. **A**: lanzar otra vez el comando con `--aplicar`, por lo que se haya escrito entre el 3 y el
   4. Hasta que termine, nadie edita en Notion ni en el panel.

Lo que la vuelta atrás **no** hace:

- La fuente corregida a mano no vuelve: Notion no tiene esa propiedad. El informe la lista en
  `fuente_no_exportada`.
- Lo que se edite del perfil (`/cuenta/ficha`, `PUT /perfil`) después del corte no vuelve a
  Notion: se copia a mano.
- Los avisos, la fase, la vía o la modalidad de contratación escritos con una coma llegan con
  «;»: Notion no admite comas en esas opciones.
- Una fecha de envío escrita a mano se exporta también como `Fecha Envio Empresa` cuando la
  oferta llegó a la empresa, para que se vea la suya y no la del envío automático.
- Las ofertas eliminadas después del corte siguen en Notion. El informe las lista en
  `eliminadas_tras_el_corte`: se borran a mano.
- Solo se exporta la cuenta de `--veronica-email`. Los cambios hechos con otra cuenta necesitan
  su propia ejecución con esa dirección.
- Los botones de los correos enviados después del corte llevan identificadores de Postgres, que
  Notion no conoce: en su lugar se usa la ficha en Notion.
- Con `FUENTE_DATOS=notion` no se edita desde el panel del #9: escribe en Neon, no en Notion.
