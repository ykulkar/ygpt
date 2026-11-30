#!/bin/sh
# Tell the phone the morning job failed (separate script: quotes in a unit file's ExecStart are fragile)
curl -s -m 20 -X POST http://127.0.0.1:2586 -H "Content-Type: application/json" \
  -d '{"topic":"trip-YOUR-TOPIC","priority":4,"title":"⚠️ Morning comic/reel job failed","message":"The nightly job stopped. Ask Claude to rerun it."}' >/dev/null
