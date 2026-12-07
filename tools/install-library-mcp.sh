#!/usr/bin/env bash
# Render the library MCP bundle for THIS machine, then install it.
#
#   bash tools/install-library-mcp.sh
#   LIBRARY_PYTHON=/opt/venv/bin/python LIBRARY_ROOT=/srv/lib bash tools/install-library-mcp.sh
#
# Same idea as tools/install-library-mcp.ps1: absolute paths are written into
# dsh/library-mcp/cordis.patch.yml, never into the repository itself.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=${LIBRARY_ROOT:-$(dirname "$here")}
db=${LIBRARY_DB:-$root/catalog/knowledge.sqlite3}
source_dir=${LIBRARY_SOURCE:-}

if [ -z "${LIBRARY_PYTHON:-}" ]; then
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then LIBRARY_PYTHON=$(command -v "$candidate"); break; fi
  done
fi
[ -n "${LIBRARY_PYTHON:-}" ] || { echo "no python found; set LIBRARY_PYTHON" >&2; exit 1; }

mcp="$root/tools/knowledge_mcp.py"
for path in "$LIBRARY_PYTHON" "$mcp" "$db"; do
  [ -e "$path" ] || { echo "missing: $path" >&2; exit 1; }
done

bundle="$root/dsh/library-mcp"
template="$bundle/cordis.patch.template.yml"
target="$bundle/cordis.patch.yml"
[ -e "$template" ] || { echo "missing template: $template" >&2; exit 1; }

t2w_root=${T2W_ROOT:-}
t2w_exe=${T2W_EXE:-}
if [ -z "$t2w_exe" ] && [ -n "$t2w_root" ] && [ -x "$t2w_root/dist/cli/t2w.exe" ]; then
  t2w_exe="$t2w_root/dist/cli/t2w.exe"
fi

sed -e "s|__PYTHON__|$LIBRARY_PYTHON|g" \
    -e "s|__MCP_SCRIPT__|$mcp|g" \
    -e "s|__ROOT__|$root|g" \
    -e "s|__DB__|$db|g" \
    -e "s|__SOURCE__|$source_dir|g" \
    -e "s|__T2W_MCP_SCRIPT__|$root/tools/t2w_mcp.py|g" \
    -e "s|__T2W_ROOT__|$t2w_root|g" \
    -e "s|__T2W_EXE__|$t2w_exe|g" \
    -e "s|__T2W_PYTHON__|$LIBRARY_PYTHON|g" \
    "$template" > "$target"

echo "wrote $target"
echo "  python : $LIBRARY_PYTHON"
echo "  script : $mcp"
echo "  root   : $root"
echo "  db     : $db"
echo "  source : ${source_dir:-<unset>}"
echo "  t2w    : ${t2w_root:-<unset>}"
echo
echo "Next: install (or re-install) the bundle, then reload the session:"
echo "  plugin_manager action=install_bundle target=\"file:$bundle\""
