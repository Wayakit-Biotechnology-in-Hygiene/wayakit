# wayakit_kaust_api

Las 8 rutas que usa la app de KAUST para reservar citas. Antes vivían dentro del código de
`muk_rest/controllers/common.py`; se movieron aquí **sin cambiar lógica, URLs ni respuestas**
(el cuerpo de cada función es idéntico al original, solo cambia el archivo donde están).
Sigue usando el login OAuth2 de MuK REST (`protected=True`), por eso depende de `muk_rest`.

| Método | URL (`/api/v2` + ...) | Función |
|---|---|---|
| GET | `/Serviceprovider` | proveedores y horarios |
| GET | `/Services` | servicios con extras y preguntas |
| POST | `/services/availableslots` | horarios libres de un día |
| POST | `/services/availableslots/daterange/` | horarios libres de un rango de fechas |
| POST | `/services/<int:serviceid>/book` | reservar (contacto por KAUST ID + cita + orden de venta) |
| POST | `/services/<int:service_id>/cancel/<int:booking_id>` | cancelar |
| GET | `/customerbookings/<customer_email>` | citas de un cliente |
| POST | `/feedback` | calificación y comentarios |

Los campos que leen y escriben (`api_service`, `api_description`, `api_question`,
`customer_kaust_id`, `extra_ids`, `booking_date`, `total_cost_vat_inclusive`, `sale_order_id`,
`customer_feedback`, `customer_rating`, `is_service_provider`, `working_schedule_specialdays_id`)
están definidos en `wayakit_customization`.

## Orden de despliegue (importante)

Si `muk_rest` todavía tiene las rutas **y** este módulo está instalado, hay rutas duplicadas
(Odoo no falla: responde la primera que encuentra, y el código es idéntico). Para no dejar la API
caída ni un minuto en prod:

1. Subir primero solo este módulo (commit 1 del PR), instalarlo en Apps. Las rutas quedan duplicadas pero iguales.
2. Probar con `tests/STAGING_CHECKLIST.md`.
3. Subir después la limpieza de `muk_rest` (commit 2). A partir de ahí solo responde este módulo.

En staging se pueden subir ambos commits juntos e instalar el módulo enseguida.

## Para v20

Este módulo se porta a v20 junto con MuK REST v20 (comprado). Ver `tests/STAGING_CHECKLIST.md`,
sección "Contra la v20".
