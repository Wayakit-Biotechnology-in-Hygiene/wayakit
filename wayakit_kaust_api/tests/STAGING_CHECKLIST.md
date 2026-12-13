# wayakit_kaust_api: checklist de staging (odoo.sh, rama mainTest)

Se hace a mano en el build de staging de mainTest. Staging = código de la rama + una copia de la base de prod
que **no** se refresca en cada push, y los módulos nuevos **no** se instalan solos.
Las pruebas con `curl` se hacen desde tu terminal; los tokens se quedan en tu terminal (variables de entorno),
nunca en archivos del repo ni en chats.

Glosario rápido:
- **Token (bearer)**: la llave temporal que da el login OAuth2 de MuK REST; la app de KAUST manda una en cada llamada.
- **Baseline**: respuestas guardadas *antes* del cambio, para comparar con las de *después*.
- **Slot**: un horario libre de una cita (`from`/`to`).

Scripts (en esta carpeta): `kaust_api_smoke.sh` (hace las llamadas y guarda las respuestas) y `compare.sh` (compara dos carpetas).
Ninguno imprime respuestas en pantalla, porque pueden traer datos de clientes.

## A. Preparación (antes de subir nada)

1. Conseguir un token de **staging** y otro de **prod** haciendo el login OAuth2 igual que la app de KAUST
   (con un cliente OAuth de pruebas; no lo compartas conmigo ni lo pegues en ningún archivo).
   Exportar solo en la terminal: `export TOKEN_STG=...` y `export TOKEN_PROD=...`.
2. Elegir datos de prueba y exportarlos: `SERVICE_ID` (id de un tipo de cita con "Api Service" activo; sale de la
   respuesta de `/Services`), `EXTRA_ID` (id de una variante/extra de ese servicio, opcional), `TEST_DATE`
   (un día futuro con slots libres, formato `ddmmyyyy`), `TEST_KAUST_ID` (inventado, p. ej. `TESTSTAGING01`).
3. En staging, Ajustes › Técnico › Correo saliente: confirmar que **no hay servidor activo** (odoo.sh lo neutraliza al
   crear el staging). Revisar también que WhatsApp y las automatizaciones de car wash no manden mensajes reales
   (cuentas de WhatsApp desactivadas en staging). Si no puedes confirmarlo, **no corras la parte `write`**.

## B. Baseline (staging con el código actual, antes de este PR)

4. Solo lectura contra **prod** (seguro): 
   `BASE=https://ksasystem.wayakit.com TOKEN=$TOKEN_PROD SERVICE_ID=… EXTRA_ID=… TEST_DATE=… ./kaust_api_smoke.sh out/prod`
5. Lectura + escritura contra **staging** (URL `*.dev.odoo.com` del build):
   `BASE=https://<build>.dev.odoo.com TOKEN=$TOKEN_STG SERVICE_ID=… EXTRA_ID=… TEST_DATE=… TEST_KAUST_ID=… ./kaust_api_smoke.sh out/antes write`
   (el script se niega a escribir si la URL no es de staging).
6. `./compare.sh out/prod out/antes`: los archivos de lectura (1 a 8) deben ser IGUAL salvo diferencias de datos
   porque staging es una copia más vieja. Si hay DIFERENTE, abrir ambos y confirmar que es solo de datos.
7. En Odoo (staging) revisar lo que creó la prueba: contacto con ese KAUST ID, cita en Calendario, orden de venta
   ligada a la cita, y que la cita quedó cancelada con su orden cancelada. Borrar contacto, cita y orden de prueba.

## C. Subir y instalar

8. Merge del PR a mainTest → build de staging. **Desde aquí hasta el paso 10 la API de staging no responde las 8 rutas**
   (las quitó muk_rest y el módulo nuevo aún no está instalado). Es solo staging.
9. Apps › *Actualizar lista de aplicaciones* › `wayakit_kaust_api` › Instalar. Debe instalar sin error ni advertencias.
   En `odoo.log` buscar `wayakit_kaust_api` y `ERROR`/`WARNING` (no debe haber de este módulo).
10. Apps: `muk_rest` y `wayakit_customization` siguen instalados y sin actualización pendiente.

## D. Criterios de aceptación

11. Repetir el paso 5 pero a `out/despues` (mismos `SERVICE_ID`, `EXTRA_ID`, `TEST_DATE`, **otro** `TEST_KAUST_ID`
    para no chocar con el contacto anterior, o borrar el anterior).
12. `./compare.sh out/antes out/despues`: **los 12 archivos IGUAL** (el script ya ignora el id de la reserva).
    Si alguno sale DIFERENTE, abrirlos: la diferencia no debe ser de forma (llaves, tipos, textos de error).
    En especial los casos de error (archivos 5 a 8) devuelven texto plano en el original; deben seguir igual.
13. Misma revisión de datos del paso 7: contacto por KAUST ID, cita, orden de venta, feedback visible en el chatter de
    la cita (Rating y Comment), cancelación con su orden cancelada. Borrar lo de prueba.
14. `https://<build>.dev.odoo.com/rest/docs`: aparecen las 8 rutas de KAUST una sola vez cada una y la página
    carga sin error (los esquemas `Services`, `CancelBooking`, `ReviewBooking`, `Feedback` se movieron al módulo nuevo).
15. Las demás rutas de MuK siguen: `GET /api/v2/database` responde, y `GET /api/v2/ruta-que-no-existe` da 404.
16. Con `muk_rest` actualizado (Apps › muk_rest › Actualizar): sin errores y las 8 rutas siguen respondiendo igual.
17. Anotar OK / falla (con captura) de cada paso en el ticket.

## E. Para prod (go-live del cambio en v17, referencia)

Orden para no dejar la API caída: primero un PR con **solo** `wayakit_kaust_api` (rutas duplicadas pero idénticas,
Odoo responde la primera que encuentra) → instalar en prod → repetir D en lectura (paso 4 contra prod) →
luego un segundo PR con la limpieza de `muk_rest/controllers/common.py`. Pedir OK antes de tocar `main`.
Después del segundo PR: el paso 4 contra prod debe seguir IGUAL a la carpeta `out/prod` anterior.

## F. Contra la v20 (después de portar)

El mismo juego de archivos sirve: `out/antes` (v17) vs `out/v20` en el staging con el upgrade hecho y MuK REST v20.
Ojo: confirmar que MuK v20 sigue exponiendo `core.http.rest_route`, `build_route` y la autenticación `protected=True`
con el mismo prefijo `/api/v2`; si cambió algo, se rompe `controllers/kaust_api.py` completo.
Revisar también que `_get_appointment_slots` y `_prepare_calendar_event_values` de `appointment` conserven la firma
(la v20 puede haberla cambiado): esas dos llamadas son el punto más frágil del port.
