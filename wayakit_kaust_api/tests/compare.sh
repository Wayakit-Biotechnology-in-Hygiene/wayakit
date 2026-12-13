#!/usr/bin/env bash
# Compara dos carpetas de kaust_api_smoke.sh (p. ej. staging antes vs despues, o prod vs staging).
# Ignora ids de reserva y fechas de hoy que cambian entre corridas. No muestra el contenido de los
# archivos, solo cuales difieren (pueden traer datos de clientes); abrirlos a mano para ver el detalle.
set -u
A="${1:?uso: $0 <carpeta_A> <carpeta_B>}"; B="${2:?}"
norm() { sed -E 's/"bookingid": [0-9]+/"bookingid": <ID>/; s#(cancel/)[0-9]+#\1<ID>#' "$1"; }
rc=0
for f in "$A"/*.txt; do
  n=$(basename "$f")
  if [ ! -f "$B/$n" ]; then echo "FALTA en B: $n"; rc=1; continue; fi
  if diff -q <(norm "$f") <(norm "$B/$n") >/dev/null; then echo "IGUAL      $n"; else echo "DIFERENTE  $n"; rc=1; fi
done
exit $rc
