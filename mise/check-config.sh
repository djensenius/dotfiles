#!/usr/bin/env bash
# Check and use a selected managed config without inherited discovery overrides.
set -euo pipefail

config="$1"
mise_binary="${2:-mise}"
operation="${3:-check}"
directory="$(cd "$(dirname "$config")" && pwd -P)"
config="$directory/$(basename "$config")"
case "$operation" in
    check|--trust|--install-mermaid) ;;
    *) printf 'Unknown managed-config operation: %s\n' "$operation" >&2; exit 1 ;;
esac

python3 - "$config" <<'PY'
import os
from pathlib import Path
import sys

home = Path(os.environ["HOME"])
expected = Path(sys.argv[1]).resolve()

def env_path(name, fallback):
    value = os.environ.get(name)
    if not value:
        return fallback
    path = Path(value)
    return home.joinpath(*path.parts[1:]) if path.parts and path.parts[0] == "~" else path

state = env_path("MISE_STATE_DIR",
                 env_path("XDG_STATE_HOME", home / ".local/state") / "mise")
try:
    entries = list((state / "ignored-configs").iterdir())
except FileNotFoundError:
    entries = []
for entry in entries:
    ignored = Path(os.readlink(entry) if entry.is_symlink() else entry.read_text())
    if not ignored.is_absolute():
        raise SystemExit("Non-absolute persisted ignore entry; refusing the operation.")
    # Selecting a file as global config changes mise's trust root to HOME.
    # Do not promote a previously refused file/project through that exemption.
    if ignored == expected or ignored in expected.parents:
        raise SystemExit("Selected managed config has a persisted ignore; "
                         "refusing the operation without clearing that state.")
PY

selected_mise() {
    local no_env="$1"
    shift
    # Pinned mise's early settings also come from miserc files. Explicit values
    # suppress those fallbacks; no parent environment or ignore/trust state is edited.
    env MISE_CONFIG_DIR="$directory" MISE_GLOBAL_CONFIG_FILE="$config" \
        MISE_CONFIG_FILE="$config" MISE_GLOBAL_CONFIG_ROOT="$HOME" \
        MISE_SYSTEM_CONFIG_FILE="$directory/.compatibility-system.toml" \
        MISE_SYSTEM_CONFIG_DIR="$directory/.compatibility-system" \
        MISE_SYSTEM_DIR="$directory/.compatibility-system" \
        MISE_IGNORED_CONFIG_PATHS= MISE_NO_CONFIG=false MISE_USE_TOML=true \
        MISE_NO_ENV="$no_env" MISE_ENV= MISE_AUTO_ENV=false MISE_ENV_CONF_D=false \
        MISE_OVERRIDE_CONFIG_FILENAMES=managed-mise-preflight-only.toml \
        MISE_DEFAULT_CONFIG_FILENAME=managed-mise-preflight-only.toml \
        MISE_OVERRIDE_TOOL_VERSIONS_FILENAMES=none \
        MISE_DEFAULT_TOOL_VERSIONS_FILENAME=managed-mise-preflight-only.tool-versions \
        MISE_CEILING_PATHS="$(pwd -P)" \
        "$mise_binary" "$@"
}

loaded="$(selected_mise true config ls --json)"
python3 - "$config" "$loaded" <<'PY'
import json
from pathlib import Path
import sys

expected = Path(sys.argv[1]).resolve()
records = json.loads(sys.argv[2])
if (not isinstance(records, list) or len(records) != 1
        or Path(records[0]["path"]).resolve() != expected
        or "npm:@mermaid-js/mermaid-cli" not in records[0]["tools"]):
    raise SystemExit("Selected managed config was not exclusively loaded with Mermaid; "
                     "refusing the operation. Persisted ignore state is not cleared.")
PY

tool_key='tools."npm:@mermaid-js/mermaid-cli"'
version="$(selected_mise true config get --global "$tool_key.version")"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    printf 'Mermaid must select an exact version, not latest or a template.\n' >&2
    exit 1
fi
tool="$(selected_mise true config get --global "$tool_key")"
version_count=0 node_count=0 builds_count=0
while IFS= read -r line; do
    case "$line" in
        "version = \"$version\"") version_count=$((version_count + 1)) ;;
        'node = "24"') node_count=$((node_count + 1)) ;;
        'allow_builds = ["puppeteer"]') builds_count=$((builds_count + 1)) ;;
        *) printf 'Unexpected Mermaid options; refusing the operation.\n' >&2; exit 1 ;;
    esac
done <<<"$tool"
if [ "$version_count" -ne 1 ] || [ "$node_count" -ne 1 ] || [ "$builds_count" -ne 1 ]; then
    printf 'Mermaid requires scoped Node 24 and only Puppeteer build approval.\n' >&2
    exit 1
fi
case "$operation" in
    --trust) selected_mise "${MISE_NO_ENV:-false}" trust "$config" ;;
    --install-mermaid)
        selected_mise "${MISE_NO_ENV:-false}" install npm:@mermaid-js/mermaid-cli ;;
esac
