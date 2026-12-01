#!/bin/bash
# Launches the Derivatives Pricer GUI (Linux, or Windows via WSL/WSLg).
#
#   launch_pricer.sh                 pricer only
#   launch_pricer.sh --with-claude   pricer + a Windows Terminal running Claude Code
#                                    in this folder (WSL only; skipped if one is already open here)
#
# Python: $PRICER_PYTHON if set, else the conda env "Qfin" if present, else python3.
PROJECT="$(dirname "$(readlink -f "$0")")"
cd "$PROJECT" || exit 1
mkdir -p "$HOME/.cache"
LOG="$HOME/.cache/derivpricer.log"

PY="${PRICER_PYTHON:-}"
if [ -z "$PY" ]; then
  for c in "$HOME/miniconda3/envs/Qfin/bin/python" "$HOME/anaconda3/envs/Qfin/bin/python"; do
    [ -x "$c" ] && PY="$c" && break
  done
fi
PY="${PY:-python3}"

claude_running_here() {
  for pid in $(pgrep -x claude); do
    [ "$(readlink -f /proc/$pid/cwd 2>/dev/null)" = "$PROJECT" ] && return 0
  done
  return 1
}

find_windows_terminal() {
  command -v wt.exe 2>/dev/null && return
  local appdata
  appdata=$(cd /mnt/c 2>/dev/null && cmd.exe /c "echo %LOCALAPPDATA%" 2>/dev/null | tr -d '\r')
  [ -n "$appdata" ] && wslpath "$appdata\\Microsoft\\WindowsApps\\wt.exe" 2>/dev/null
}

if [ "$1" = "--with-claude" ]; then
  WT="$(find_windows_terminal)"
  if claude_running_here; then
    echo "$(date '+%F %T') Claude Code already open in $PROJECT; not opening another" >> "$LOG"
  elif [ -n "$WT" ] && [ -e "$WT" ]; then
    # new Windows Terminal window -> this WSL distro -> login shell in the project -> claude
    (cd /mnt/c && "$WT" -w new --title "Claude Code - DerivativesPricer" \
        wsl.exe -d "${WSL_DISTRO_NAME:-Ubuntu}" --cd "$PROJECT" -- bash -lic claude \
        >> "$LOG" 2>&1 &)
  else
    echo "$(date '+%F %T') Windows Terminal (wt.exe) not found; Claude Code not opened" >> "$LOG"
  fi
fi

exec "$PY" -m derivpricer.gui.app >> "$LOG" 2>&1
