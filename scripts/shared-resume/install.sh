#!/usr/bin/env bash
set -euo pipefail
umask 077
version=0.177.3
src=$(cd -- "$(dirname -- "$0")" && pwd)
base="${CODEX_SWITCH_HOME:-$HOME/.codex-switch}/engines"
cli=$(command -v codex)
python=$(command -v python3)
[[ $("$cli" --version) == "codex-cli $version" ]] || { echo "Requires Codex $version" >&2; exit 1; }
"$python" -c 'import sys; sys.exit(sys.version_info < (3,11))' || { echo "Requires Python 3.11+" >&2; exit 1; }
[[ ! -e "$base/$version" ]] || { echo "Engine already installed at $base/$version" >&2; exit 1; }
mkdir -p "$base"
stage=$(mktemp -d "$base/.install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/bin"
"$python" -m pip install --target "$stage/lib" --no-deps 'websockets==15.0.1'
ln -s "$cli" "$stage/official"
cp "$src/adapter.py" "$stage/"
cat > "$stage/bin/codex" <<'EOF'
#!/bin/sh
dir=$(dirname "$0")/..
exec "$dir/python" -I "$dir/adapter.py" "$@"
EOF
ln -s "$python" "$stage/python"
chmod 700 "$stage/bin/codex"
"$stage/bin/codex" --version
mv -T "$stage" "$base/$version"
echo "Enable launch.shared_local_resume in Settings, then run codex-switch doctor."
