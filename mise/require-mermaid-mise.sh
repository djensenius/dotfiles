#!/usr/bin/env bash
# Preflight for install paths that include the repository's Mermaid declaration.
set -euo pipefail

mise_binary="${1:-mise}"
requirement="Mermaid requires mise >=2026.11.15 for scoped Node 24 binding. Upgrade mise explicitly, or skip this repository's mise tool installation; your mise is not changed."
if ! output="$("$mise_binary" --version 2>/dev/null)"; then
    printf '%s\n' "$requirement" >&2
    exit 1
fi
first_line="${output%%$'\n'*}"
# Reject unrecognized/prerelease versions rather than assuming option support.
if [[ ! "$first_line" =~ ^(mise[[:space:]]+)?([0-9]{4})\.([0-9]{1,2})\.([0-9]{1,5})([[:space:]]|$) ]]; then
    printf 'Cannot determine a stable mise version. %s\n' "$requirement" >&2
    exit 1
fi
year=$((10#${BASH_REMATCH[2]}))
month=$((10#${BASH_REMATCH[3]}))
patch=$((10#${BASH_REMATCH[4]}))
if (( month < 1 || month > 12 ||
      year < 2026 || (year == 2026 && (month < 11 || (month == 11 && patch < 15))) )); then
    printf '%s\n' "$requirement" >&2
    exit 1
fi
printf 'Mermaid mise preflight: %s.%s.%s supports scoped Node binding.\n' \
    "$year" "$month" "$patch"
