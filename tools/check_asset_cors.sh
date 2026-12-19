#!/usr/bin/env bash
set -Eeuo pipefail

BASE_URL="${1:-https://baldbrawlpub-zduaykdy.manus.game}"
REQUIRE_CORS="${REQUIRE_CORS:-1}"
shift || true

if (($# == 0)); then
  mapfile -t ASSETS < <(
    curl -fsSL "$BASE_URL/" |
      grep -oE "/[^\"' ]+\.(pck|wasm|js)(\?[^\"' ]*)?" |
      grep -vE '^//|^https?://' |
      sort -u
  )
else
  ASSETS=("$@")
fi

[[ ${#ASSETS[@]} -gt 0 ]] || { echo "Keine .pck/.wasm/.js-Assets gefunden." >&2; exit 2; }

failed=0
for asset in "${ASSETS[@]}"; do
  [[ "$asset" == http*://* ]] || asset="${BASE_URL%/}/${asset#/}"
  headers="$(curl -fsSL -D - -o /dev/null "$asset")" || {
    echo "FAIL  $asset (HTTP/Curl-Fehler)"
    failed=1
    continue
  }

  final_status="$(awk '/^HTTP\// { code=$2 } END { print code }' <<<"$headers")"
  cors="$(grep -i '^access-control-allow-origin:' <<<"$headers" | tail -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//' || true)"
  methods="$(grep -i '^access-control-allow-methods:' <<<"$headers" | tail -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//' || true)"
  cache="$(grep -i '^cache-control:' <<<"$headers" | tail -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//' || true)"
  content_type="$(grep -i '^content-type:' <<<"$headers" | tail -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//' || true)"
  is_wasm=0
  [[ "${asset%%\?*}" == *.wasm ]] && is_wasm=1
  wasm_type_ok=1
  [[ "$is_wasm" == 0 || "$content_type" == application/wasm* ]] || wasm_type_ok=0
  cors_ok=1
  [[ "$REQUIRE_CORS" == 0 || "$cors" == "*" ]] || cors_ok=0

  if [[ "$final_status" == 200 && "$cors_ok" == 1 && -n "$cache" && "$wasm_type_ok" == 1 ]]; then
    printf 'PASS  %-70s status=%s type=%s cors=%s cache=%s\n' "$asset" "$final_status" "$content_type" "$cors" "$cache"
  else
    printf 'FAIL  %-70s status=%s type=%s cors=%s cache=%s methods=%s\n' "$asset" "${final_status:-?}" "${content_type:-nicht gesetzt}" "${cors:-nicht gesetzt}" "${cache:-nicht gesetzt}" "${methods:-nicht gesetzt}"
    failed=1
  fi
done

exit "$failed"
