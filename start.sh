#!/bin/sh
# The installed command is a symlink. BSD readlink has no portable -f option.
set -eu
script=$0
while [ -L "$script" ]; do
    link=$(readlink "$script")
    case "$link" in
        /*) script=$link ;;
        *) script=$(dirname "$script")/$link ;;
    esac
done
here=$(CDPATH='' cd -P "$(dirname "$script")" && pwd)
python=python3
mode=windowed
if [ -f "$here/.orbit-runtime" ]; then
    { read -r python; read -r mode; } < "$here/.orbit-runtime"
    export PATH="$PATH:$(dirname "$python"):$HOME/.local/bin"
    if [ "$(uname -s)" = Darwin ]; then
        export PATH="$(dirname "$python"):/opt/homebrew/bin:/usr/local/bin:$PATH"
    fi
elif [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]; then
    mode=hyprland
fi
export PYTHONDONTWRITEBYTECODE=1
case "${1:-}" in
    --browser) shift; exec "$python" "$here/scripts/browser.py" "$@" ;;
    --uninstall) shift; exec "$python" "$here/uninstall.py" "$@" ;;
    --check) exec "$python" "$here/install.py" "$@" ;;
    --help|-h)
        echo 'Usage: orbit [--windowed | --browser BROWSER [ID] | --check | --uninstall | --help]'
        exit 0 ;;
    --windowed) mode=windowed; shift ;;
esac
if [ "$(uname -s)" = Linux ] && [ -z "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
    echo 'Start Orbit in a graphical Linux session.' >&2
    exit 1
fi
if [ "$mode" = hyprland ] && [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] && [ -n "${WAYLAND_DISPLAY:-}" ]; then
    export LD_PRELOAD="libgtk4-layer-shell.so.0${LD_PRELOAD:+:$LD_PRELOAD}"
    export GDK_BACKEND=wayland
else
    mode=windowed
fi
export ORBIT_MODE="$mode"
export PYTHONPATH="$here/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONSAFEPATH=1
exec "$python" -m orbit "$@"
