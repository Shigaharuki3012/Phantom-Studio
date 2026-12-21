#!/bin/zsh
set -e
studio_dir="${0:A:h}"
studio_python="${PHANTOM_STUDIO_PYTHON:-/opt/homebrew/anaconda3/bin/python3}"
if [[ ! -x "$studio_python" ]]; then
    studio_python="$(command -v python3)"
fi
if ! command -v gfortran >/dev/null && [[ -x /opt/homebrew/bin/gfortran ]]; then
    export PATH="/opt/homebrew/bin:$PATH"
fi
exec "$studio_python" "$studio_dir/app.py" "$@"
