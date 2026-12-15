#!/bin/bash
# Arranca el vigía y evita que la Mac se duerma mientras corre.
# Si se cae por cualquier motivo, se vuelve a levantar solo.
cd "$(dirname "$0")"
source .venv/bin/activate
while true; do
  caffeinate -dimsu python -m vigia run
  echo "⚠️  El vigía se detuvo. Reiniciando en 10 segundos (Ctrl+C dos veces para salir)…"
  sleep 10
done
