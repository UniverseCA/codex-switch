#!/bin/sh
# Alias this script in an interactive shell. Keep the real codex-switch on PATH.
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
case ${1-} in
    reconnect)
        shift
        exec "$here/reconnect.py" "$@"
        ;;
    resume)
        if [ -t 0 ] && [ -t 1 ]; then
            for arg do
                case "$arg" in
                    -h|--help|--json|--json-pretty) exec codex-switch "$@" ;;
                esac
            done
            # A site-specific launcher may already handle the same hook.
            if [ -n "${CS_RESUME_SAVED_PATH-}" ]; then exec codex-switch "$@"; fi
            CS_RESUME_CLI=$(command -v codex) || { echo 'codex not found' >&2; exit 127; }
            CS_RESUME_SAVED_PATH=$PATH
            if [ "$CS_RESUME_CLI" -ef "$here/resume-bin/codex" ]; then
                echo 'Remove resume-bin from your permanent PATH.' >&2
                exit 1
            fi
            PATH="$here/resume-bin:$PATH"
            export CS_RESUME_CLI CS_RESUME_SAVED_PATH PATH
        fi
        ;;
esac
exec codex-switch "$@"
