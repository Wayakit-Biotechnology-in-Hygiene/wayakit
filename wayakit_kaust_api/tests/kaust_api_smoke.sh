#!/usr/bin/env bash
# Prueba de humo de las 8 rutas de wayakit_kaust_api con curl.
# Guarda cada respuesta normalizada en una carpeta para compararla con `diff -r`.
#
#   BASE=https://<host>  TOKEN=<access token>  SERVICE_ID=<id> EXTRA_ID=<id> TEST_DATE=ddmmyyyy \
#     ./kaust_api_smoke.sh <carpeta_salida> [write]
#
# - El TOKEN se pasa solo por variable de entorno; el script NO lo guarda ni lo imprime.
# - Sin "write" solo hace llamadas de lectura (seguras contra prod).
# - Con "write" tambien reserva, califica y cancela una cita de prueba. SOLO staging:
#   el script se niega si BASE no termina en .dev.odoo.com. Requiere TEST_KAUST_ID
#   (un ID inventado, p. ej. TESTSTAGING01) y que el staging NO mande correos/WhatsApp reales.
# - No imprime respuestas en pantalla (pueden traer datos de clientes); solo estado y archivo.
set -u
OUT="${1:?uso: $0 <carpeta_salida> [write]}"
MODE="${2:-read}"
: "${BASE:?falta BASE}" "${TOKEN:?falta TOKEN}" "${SERVICE_ID:?falta SERVICE_ID}" "${TEST_DATE:?falta TEST_DATE (ddmmyyyy)}"
EXTRA_ID="${EXTRA_ID:-}"
END_DATE="${END_DATE:-$TEST_DATE}"
API="${BASE%/}/api/v2"
mkdir -p "$OUT"
trap 'rm -f "$OUT"/.*.raw' EXIT   # los .raw pueden traer datos de clientes
EXTRAS_JSON="[]"; [ -n "$EXTRA_ID" ] && EXTRAS_JSON="[$EXTRA_ID]"

call() {  # call <nombre> <METODO> <ruta> [cuerpo_json]
  local name="$1" method="$2" path="$3" body="${4:-}" raw="$OUT/.$1.raw" code ctype
  if [ -n "$body" ]; then
    code=$(curl -sS -o "$raw" -w '%{http_code} %{content_type}' -X "$method" \
      -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "$body" "$API$path")
  else
    code=$(curl -sS -o "$raw" -w '%{http_code} %{content_type}' -X "$method" \
      -H "Authorization: Bearer $TOKEN" "$API$path")
  fi
  {
    echo "# $method $path -> $code"
    python3 -I - "$raw" <<'PY'
import json, re, sys
t = open(sys.argv[1], encoding='utf-8', errors='replace').read()
try:
    print(json.dumps(json.loads(t), indent=1, sort_keys=True, ensure_ascii=False))
except ValueError:
    print(t)
PY
  } > "$OUT/$name.txt"
  echo "$name: $code  ->  $OUT/$name.txt"
}

# --- Lectura ---
call 1_serviceprovider GET  /Serviceprovider
call 2_services        GET  /Services
call 3_slots_dia       POST /services/availableslots \
  "{\"serviceid\": $SERVICE_ID, \"extrasid\": $EXTRAS_JSON, \"Date\": \"$TEST_DATE\"}"
call 4_slots_rango     POST /services/availableslots/daterange/ \
  "{\"serviceid\": $SERVICE_ID, \"extrasid\": $EXTRAS_JSON, \"startDate\": \"$TEST_DATE\", \"endDate\": \"$END_DATE\"}"
# Casos de error (deben dar el mismo texto/estado antes y despues)
call 5_slots_sin_datos POST /services/availableslots '{}'
call 6_slots_fecha_mala POST /services/availableslots/daterange/ \
  "{\"serviceid\": $SERVICE_ID, \"startDate\": \"99999999\", \"endDate\": \"$END_DATE\"}"
call 7_cancel_inexistente POST "/services/$SERVICE_ID/cancel/0"
call 8_bookings_sin_cliente GET /customerbookings/no-existe-staging@example.invalid

[ "$MODE" = "write" ] || { echo "Modo lectura: listo. (Para reservar/calificar/cancelar: segundo argumento 'write', solo staging)"; exit 0; }

# --- Escritura (solo staging) ---
case "$BASE" in
  *.dev.odoo.com*) ;;
  *) echo "ABORTO: modo write solo en staging de odoo.sh (*.dev.odoo.com)"; exit 2;;
esac
: "${TEST_KAUST_ID:?falta TEST_KAUST_ID (ID inventado)}"
SLOT=$(python3 -I - "$OUT/.3_slots_dia.raw" <<'PY'
import json, sys
try:
    s = json.load(open(sys.argv[1]))["availableslots"][0]
    print(json.dumps([{"from": s["from"], "to": s["to"]}]))
except Exception:
    print("")
PY
)
[ -n "$SLOT" ] || { echo "ABORTO: no hay slots libres ese dia; probar otro TEST_DATE"; exit 3; }

EXTRAS_BODY="[]"; [ -n "$EXTRA_ID" ] && EXTRAS_BODY="[{\"id\": $EXTRA_ID, \"quantity\": 1}]"
call 9_book POST "/services/$SERVICE_ID/book" \
  "{\"customerkaustid\": \"$TEST_KAUST_ID\", \"customername\": \"Test Staging\", \"customeremail\": \"test-staging@example.invalid\", \"customerphone\": \"0000000000\", \"totalcostvatinclusive\": 0, \"extrasid\": $EXTRAS_BODY, \"slot\": $SLOT, \"Date\": \"$TEST_DATE\", \"questions\": []}"
BOOKING_ID=$(python3 -I - "$OUT/.9_book.raw" <<'PY'
import json, sys
try: print(json.load(open(sys.argv[1]))["bookingid"])
except Exception: print("")
PY
)
[ -n "$BOOKING_ID" ] || { echo "ABORTO: la reserva no devolvio bookingid (ver $OUT/9_book.txt)"; exit 4; }
echo "bookingid de prueba creado en staging: $BOOKING_ID"
call 10_bookings_cliente GET "/customerbookings/test-staging@example.invalid"
call 11_feedback POST /feedback \
  "{\"bookingid\": $BOOKING_ID, \"Comments\": \"prueba staging\", \"Ratings\": 5, \"customername\": \"Test Staging\", \"customerkaustid\": \"$TEST_KAUST_ID\"}"
call 12_cancel POST "/services/$SERVICE_ID/cancel/$BOOKING_ID"
echo "Listo. Revisar en Odoo (staging) la cita $BOOKING_ID, su orden de venta y el contacto $TEST_KAUST_ID; borrarlos al terminar."
