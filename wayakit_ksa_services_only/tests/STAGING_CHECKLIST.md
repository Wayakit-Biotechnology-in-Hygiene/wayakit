# wayakit_ksa_services_only: checklist de staging (odoo.sh, rama mainTest)

Se hace a mano en el build de staging de mainTest. Staging = código de la rama + una copia
de la base de prod que **no** se refresca en cada push, y los módulos nuevos **no** se instalan solos.
No crear usuarios de Odoo en ninguna prueba.

Glosario rápido:
- **301**: respuesta del servidor que dice "esta página se mudó para siempre a otra dirección"; el navegador salta solo a la nueva. El módulo le pone una caché de 1 día (`Cache-Control: max-age=86400`): el navegador recuerda el salto 24 h.
- **Hook de instalación**: código que corre una sola vez al instalar el módulo y edita registros concretos por su id.
- **Log de instalación**: en odoo.sh, pestaña del build › *Logs* › `odoo.log`.
- **Selector de sitio web**: el desplegable con el nombre del sitio en la barra superior de la app Sitio web.

## Cómo llegar al sitio KSA en staging (leer antes de empezar)

En staging el dominio del sitio 2 sigue siendo el de prod (ksasystem.wayakit.com), así que la URL de
staging no pertenece a ningún sitio y Odoo no sabe solo que es KSA. Por eso:

- Entrar al backend de staging, abrir la app **Sitio web** y elegir **KSA Website** en el selector de sitio web
  (o Sitio web › Ir al sitio web con KSA Website seleccionado). A partir de ahí, en **esa misma ventana del
  navegador**, las URLs de staging (`/`, `/shop`, ...) se sirven como sitio KSA.
- `curl` desde la terminal **no es fiable en staging** (no lleva la sesión con KSA elegido; responde el sitio que Odoo use por defecto). Usar el navegador.
- Abrir DevTools (F12) › pestaña *Network* › marcar **Disable cache** y **Preserve log**, y dejarlo abierto
  durante toda la prueba. Importante: en staging KSA y México comparten la misma URL; sin "Disable cache",
  después de ver el 301 de KSA el navegador seguiría mandando `/shop` de México a wayakit.sa durante 24 h.

## A. Antes de instalar (solo mirar, sin cambiar nada)

1. Activar modo desarrollador (Ajustes › Activar modo desarrollador).
2. Apps: **website_appointment** (Citas en el sitio web) está instalado. Si no lo está, la instalación del
   módulo se detiene con un error a propósito (sin él, la portada de KSA seguiría siendo `/shop`).
3. Sitio web › Configuración › Sitios web: el id 2 se llama **KSA Website** y su compañía es la de KSA (id 1).
4. Sitio web › Configuración › Menús (filtrar por KSA Website):
   - menú id 38 = **Online Store**, URL `/shop` o `https://ksasystem.wayakit.com/shop`;
   - menú id 70 = URL `/linkedin-oauth-callback`.
   (Para ver el id: abrir el registro y mirar `id=` en la URL del navegador.)
5. Sitio web › Configuración › Páginas: id 22 = `/pet-kit`, id 23 = `/furniture-care-kit`, id 33 = `/kit-pets`, las tres del KSA Website.
6. Anotar cuántos productos publicados tiene el KSA Website (Sitio web › eCommerce › Productos, filtro Publicado + Sitio web = KSA Website).

Si algo de 3–5 no coincide, el hook se salta ese paso y deja un aviso: no es error, pero hay que hacerlo a mano después.

## B. Instalar

7. Apps › *Actualizar lista de aplicaciones* › buscar `wayakit_ksa_services_only` › Instalar.
8. En el log de instalación buscar `KSA services only`:
   - debe aparecer `unpublishing N products of website 2` con N = el número del paso 6;
   - debe aparecer `menu 38 ar_001 name ...: '...'` (anotar el texto árabe actual);
   - **no** debe aparecer ningún `skipped` ni `nothing changed`. Si aparece, anotar cuál y avisar.

## C. Criterios de aceptación (con KSA Website elegido, ver arriba)

9. Abrir la raíz `/` de staging → muestra la página de citas (appointments), no la tienda.
10. Comprobar que estas URLs responden **301** hacia `https://wayakit.sa`:
    `/shop`, una categoría (`/shop/category/...`), una página de producto (`/shop/<producto>`),
    `/shop/cart`, `/shop/checkout`, y lo mismo con `/ar/` delante (p. ej. `/ar/shop`).
    En *Network*, la primera fila de cada URL debe tener Status `301`, y en *Response Headers*
    `Location: https://wayakit.sa` y `Cache-Control: max-age=86400`.
11. México no cambia: en el selector elegir el sitio de México, abrir `/shop` (con "Disable cache" marcado):
    Status `200`, se ve la tienda, y una página de producto se ve normal.
12. Volver a elegir KSA Website. Menú en **inglés**: KSA Home Page · Shop (lleva a wayakit.sa) ·
    KAUST services booking (Car wash, HOME Deep Cleaning Care). Ya **no** aparece "LinkedIn OAuth Callback".
13. Menú en **árabe**: mismos elementos y sin LinkedIn. "Shop" conserva el texto árabe del paso 8 pero debe
    llevar a wayakit.sa; si el texto no sirve, corregirlo a mano
    (Sitio web › Configuración › Menús › menú 38 › icono de idioma junto al nombre).
14. 0 productos publicados en el KSA Website (mismo filtro del paso 6).
15. Páginas `/pet-kit`, `/furniture-care-kit`, `/kit-pets` aparecen como **no publicadas** en Sitio web › Configuración › Páginas.
16. `/linkedin-oauth-callback` sigue abriendo (se quitó solo el menú, no la página).
17. Sitio web › Configuración › Ajustes con KSA Website elegido: **"Enviar correo de carrito abandonado"**
    (abandoned cart e-mail) está **desactivado**. En el sitio de México sigue como estaba.
18. En la portada `/appointment` anotar qué tipos de cita aparecen (nombre de cada tarjeta).
    **Decisión pendiente, no corregir aquí:** en prod el tipo 2 "Ventas México - Tengamos una junta" está
    publicado sin sitio web asignado, así que también saldría en la portada KSA. Anotar si aparece y avisar.
19. Reservar en inglés un Car Wash de prueba desde el sitio KSA (datos inventados, p. ej. "Test Staging",
    `test@example.com`) y ver que se crea el evento en Odoo › Calendario. Después cancelarlo/borrarlo.
20. Resultado de cada paso (OK / falla + captura) en el ticket.

## D. Después del go-live en prod (referencia, no en staging)

En prod el dominio sí identifica al sitio, así que ahí `curl` funciona sin sesión:
```
curl -sI "https://ksasystem.wayakit.com/shop" | grep -iE '^(HTTP|location|cache-control)'
```
Esperado: `HTTP/2 301`, `location: https://wayakit.sa`, `cache-control: max-age=86400`.
