#!/usr/bin/env bash
set -euo pipefail

: "${ZAP_TARGET_URL:?Set ZAP_TARGET_URL to a deployed staging URL}"
mkdir -p /tmp/citramac-zap

docker run --rm -v /tmp/citramac-zap:/zap/wrk/:rw \
  ghcr.io/zaproxy/zaproxy:stable \
  zap-baseline.py -t "$ZAP_TARGET_URL" -r citramac-zap-baseline.html -J citramac-zap-baseline.json
