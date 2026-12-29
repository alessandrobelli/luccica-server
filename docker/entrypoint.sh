#!/usr/bin/env bash
# First start: downloads the models (~20 GB, ~3 GB without narration) into /data. Later starts find them there and
# start in seconds. RACCONTAMI_SKIP_MODELS=1 leaves them out, for a server that only keeps the library, positions,
# notes and groups: a sync sent to it still works, and downloads what it needs then.
# With RACCONTAMI_PHONE_MODELS=1 it also builds the phone models, a second source for the app, which
# downloads them from GitHub (README, "Phone models").
set -e
mkdir -p /data/onnx
PY=/opt/raccontami/env/bin/python
ready=/data/.models-ready
[ "${RACCONTAMI_SKIP_NARRATION:-0}" = 0 ] || ready=/data/.models-ready-sync  # without the voices: they are fetched if wanted later
if [ "${RACCONTAMI_SKIP_MODELS:-0}" = 1 ]; then
  echo "the models are not downloaded now (RACCONTAMI_SKIP_MODELS)"
elif [ ! -f "$ready" ] && [ ! -f /data/.models-ready ]; then
  "$PY" tools/prefetch.py && touch "$ready"
fi
if [ "${RACCONTAMI_PHONE_MODELS:-0}" = 1 ]; then
  for m in facebook/wav2vec2-base-960h jonatasgrosman/wav2vec2-large-xlsr-53-italian; do
    [ -f "/data/onnx/${m##*/}.int8.onnx" ] || "$PY" tools/export_phone_model.py "$m" /data/onnx || true
  done
fi
exec "$PY" -m raccontami_sync.serve
