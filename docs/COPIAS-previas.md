# Copias previas a la migración 0011

Vero confirmó **«copias hechas» el 2026-12-23**. Sin esto no se aplica `0011` en Neon (R20b).

## Copias

| Copia | Detalle |
|---|---|
| Volcado de Neon | `neon-pre-0011.dump` (`pg_dump -Fc`, 18 tablas con datos). Guardado fuera de Neon: Escritorio de Vero, carpeta `copias-migracion`. |
| Rama de Neon | `pre-0011` (padre: producción; borrado automático: nunca). |
| Exportación de Notion | Página BuscarTrabajo, formato Markdown y CSV, vista por defecto, con subpáginas. |

## Recuentos de la exportación de Notion

Ofertas: **833** filas. Users: **3** filas.

| Estado | Fichas |
|---|---|
| Pendiente | 276 |
| Caducada | 185 |
| Enviado | 128 |
| Descartado | 89 |
| Rechazado | 62 |
| Enviado a empresa | 54 |
| En proceso | 24 |
| Entrevista | 10 |
| Contactada directamente | 5 |

No hay fichas en `Aprobado`. Todos los estados observados están en el `CHECK` de
`ofertas_usuaria.estado` (lo vigila `tests/test_copias_previas.py`).
