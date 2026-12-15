#!/usr/bin/env bash
set -euo pipefail
set +x

if [ "$#" -ne 2 ]; then
    printf 'Usage: %s <gateway-relative-lightwell-path> <output-file>\n' "$0" >&2
    exit 2
fi

path="$1"
output="$2"

lightwell_origin=$(python3 - <<'PY'
import os
import re
from urllib.parse import urlsplit

endpoint = os.environ.get("EXECUTOR_HTTP_URL", "")
if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/executor/execute", endpoint):
    raise SystemExit("Expected the HTTPS services gateway executor endpoint")
try:
    route = urlsplit(endpoint)
    if route.port == 0 or not all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in route.hostname.split(".")
    ):
        raise ValueError
except ValueError:
    raise SystemExit("Invalid services gateway origin") from None

placeholder = r"openshell:resolve:" r"env:[A-Za-z0-9_]+"
if not re.fullmatch(placeholder, os.environ.get("EXECUTOR_TOKEN", "")):
    raise SystemExit("Missing or invalid OpenShell executor placeholder")
print(f"https://{route.netloc}")
PY
) || exit 1

case "$path" in
    /packages-redhat/lightwell/python/validated/*|/packages-redhat/api/pypi/*|/packages-redhat/api/pulp-content/*) ;;
    *) printf '%s\n' 'Expected a gateway-relative Lightwell path' >&2; exit 1 ;;
esac

temporary=$(mktemp -- "${output}.XXXXXX") || exit 1
response=""
curl_bin="${LIGHTWELL_CURL_BIN:-/usr/bin/curl}"

if response=$("$curl_bin" --disable --silent --show-error --globoff \
    --proto '=https' --proto-redir '=https' --location --max-redirs 5 \
    --connect-timeout 15 --max-time 120 \
    --header "Authorization: Bearer $EXECUTOR_TOKEN" \
    --output "$temporary" --write-out '%{http_code} %{url_effective}' \
    --url "$lightwell_origin$path") && [ "${response%% *}" = 200 ]; then
    if [[ "${response#* }" == "$lightwell_origin/packages-redhat/"* ]]; then
        mv -- "$temporary" "$output"
        exit 0
    fi
    printf '%s\n' 'Lightwell gateway redirected outside its package paths' >&2
else
    status="${response%% *}"
    [ -n "$status" ] || status="curl-error"
    printf 'Lightwell gateway download failed (HTTP %s)\n' "$status" >&2
fi

rm -f -- "$temporary"
exit 1
