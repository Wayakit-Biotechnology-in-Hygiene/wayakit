# wayakit_ksa_services_only: checklist de staging (odoo.sh, branch migration-20)

El módulo solo hace una cosa: redirigir con **301** las URLs viejas de la tienda de Odoo KSA (`/shop...`)
a la tienda Salla (`https://wayakit.sa`). Ya no tiene hook de instalación: la configuración del sitio KSA
(portada en citas, menús, productos y páginas de kits despublicados, correo de carrito abandonado apagado)
se aplicó una vez en prod y viaja con la base de datos.

Glosario rápido:
- **301**: respuesta del servidor que dice "esta página se mudó para siempre a otra dirección". El módulo le pone una caché de 1 día (`Cache-Control: max-age=86400`).
- **Selector de sitio web**: el desplegable con el nombre del sitio en la barra superior de la app Sitio web.

No crear usuarios de Odoo en ninguna prueba.

## Cómo llegar al sitio KSA en staging

En staging el dominio del sitio 2 sigue siendo el de prod, así que la URL de staging no pertenece a ningún sitio.

- Backend de staging › app **Sitio web** › elegir **KSA Website** en el selector. En **esa misma ventana del navegador**,
  las URLs de staging (`/`, `/shop`, ...) se sirven como sitio KSA.
- `curl` no es fiable en staging (no lleva la sesión con KSA elegido). Usar el navegador.
- DevTools (F12) › *Network* › **Disable cache** y **Preserve log**, abierto durante toda la prueba. KSA y México
  comparten la URL de staging; sin "Disable cache" el navegador seguiría mandando `/shop` de México a wayakit.sa 24 h.

## Criterios de aceptación (con KSA Website elegido)

1. El módulo instala y se actualiza sin errores (Apps › `wayakit_ksa_services_only`).
2. Estas URLs responden **301** hacia `https://wayakit.sa`: `/shop`, una categoría (`/shop/category/...`),
   una página de producto (`/shop/<producto>`), `/shop/cart`, `/shop/checkout`, y lo mismo con `/ar/` delante
   (p. ej. `/ar/shop`). En *Network*: Status `301`, `Location: https://wayakit.sa`, `Cache-Control: max-age=86400`.
3. La raíz `/` sigue mostrando la página de citas (appointments), no la tienda.
4. `/shop/payment*`, `/shop/confirmation` y `/shop/address` **no** se redirigen (un pedido ya pagado debe llegar a Odoo).
5. México no cambia: en el selector elegir el sitio de México, abrir `/shop` (con "Disable cache"): Status `200`.
6. Reservar un Car Wash de prueba desde el sitio KSA (datos inventados) sigue creando el evento en Calendario. Después borrarlo.
7. Resultado de cada paso (OK / falla + captura) en el ticket.

## Después del go-live en prod

En prod el dominio sí identifica al sitio, así que `curl` funciona sin sesión:
```
curl -sI "https://ksasystem.wayakit.com/shop" | grep -iE '^(HTTP|location|cache-control)'
```
Esperado: `HTTP/2 301`, `location: https://wayakit.sa`, `cache-control: max-age=86400`.
