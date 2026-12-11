#!/bin/zsh
# One-time setup: Python environment, Claude check, daily automation, first build.
#
#   ./bin/setup.sh                    # interactive, with the defaults below
#   ./bin/setup.sh --port 8800 --time 06:30
#   ./bin/setup.sh --no-launchd       # just the Python environment, no background jobs
#   ./bin/setup.sh --yes              # don't ask anything; accept every default
#
# Safe to re-run: it updates what's there instead of duplicating it.
set -u
cd "$(dirname "$0")/.." || exit 1
REPO="$PWD"

PORT=8787
TIME="07:15"
LAUNCHD=1
ASSUME_YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --time) TIME="$2"; shift 2 ;;
    --no-launchd) LAUNCHD=0; shift ;;
    -y|--yes) ASSUME_YES=1; shift ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1  (try --help)"; exit 2 ;;
  esac
done

# ── pretty output ────────────────────────────────────────────────────────────
if [ -t 1 ]; then
  B=$'\e[1m'; D=$'\e[2m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; X=$'\e[0m'
else
  B=; D=; G=; Y=; R=; C=; X=
fi
step() { print -r -- ""; print -r -- "${B}${C}▸ $1${X}"; }
ok()   { print -r -- "  ${G}✓${X} $1"; }
warn() { print -r -- "  ${Y}!${X} $1"; }
die()  { print -r -- "  ${R}✗ $1${X}"; exit 1; }
ask()  {  # ask "question" -> 0 for yes
  [ $ASSUME_YES -eq 1 ] && return 0
  [ -t 0 ] || return 1
  local a; read "a?  $1 [Y/n] "; [[ -z "$a" || "$a" == [Yy]* ]]
}

print -r -- ""
print -r -- "${B}  📄 paperfeed setup${X}"
print -r -- "${D}  $REPO${X}"

# ── validate options ─────────────────────────────────────────────────────────
[[ "$PORT" == <1024-65535> ]] || die "--port must be a number from 1024 to 65535"
[[ "$TIME" =~ '^([01]?[0-9]|2[0-3]):[0-5][0-9]$' ]] || die "--time must look like 07:15"
HOUR=$(( 10#${TIME%%:*} )); MINUTE=$(( 10#${TIME##*:} ))

# ── 1. Python ────────────────────────────────────────────────────────────────
step "Python environment"
PY=$(command -v python3) || die "python3 not found. Install it from python.org or with Homebrew (brew install python)."
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' \
  || die "Python 3.9 or newer is needed (found $("$PY" -V 2>&1))."
ok "$("$PY" -V 2>&1)"
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv || die "couldn't create .venv"
  ok "created .venv"
fi
.venv/bin/python -m pip install -q --upgrade pip >/dev/null 2>&1
.venv/bin/python -m pip install -q -r requirements.txt || die "pip install failed (see above)"
ok "installed requirements"

# ── 2. Claude Code ───────────────────────────────────────────────────────────
step "Claude Code (for relevance scoring)"
CLAUDE=$(.venv/bin/python -c 'from pipeline.score import find_claude; print(find_claude() or "")')
if [ -n "$CLAUDE" ]; then
  ok "found ${CLAUDE/#$HOME/~}"
  print -r -- "  ${D}Scoring uses your Claude Code login. If you've never run it, run ${X}claude${D} once to log in.${X}"
else
  warn "Claude Code isn't installed, so papers won't be scored (everything else works)."
  print -r -- "  ${D}Install it from https://claude.com/claude-code, run ${X}claude${D} once to log in,"
  print -r -- "  and the next update starts scoring.${X}"
fi

# ── 3. Your config ───────────────────────────────────────────────────────────
step "Your settings"
PROFILE_SET=$(.venv/bin/python -c 'from pathlib import Path; from pipeline.score import profile_text; print(1 if profile_text(Path("config/profile.md")) else 0)')
if [ "$PROFILE_SET" = 1 ]; then
  ok "config/profile.md is filled in"
else
  warn "config/profile.md is still empty. Describe your research there to turn on scoring."
fi
NTOPICS=$(.venv/bin/python -c 'import yaml; print(len((yaml.safe_load(open("config/topics.yaml")) or {}).get("topics") or []))')
ok "config/topics.yaml has $NTOPICS topic(s)"

# ── 4. Background jobs ───────────────────────────────────────────────────────
AGENTS="$HOME/Library/LaunchAgents"
if [ $LAUNCHD -eq 1 ] && [ "$(uname)" != "Darwin" ]; then
  warn "Not macOS, so skipping the background jobs. Run ./bin/update.sh from cron instead."
  LAUNCHD=0
fi
if [ $LAUNCHD -eq 1 ]; then
  step "Background jobs (launchd)"
  mkdir -p "$AGENTS" "$HOME/Library/Logs"
  chmod +x bin/update.sh
  for name in update serve; do
    label="com.paperfeed.$name"
    sed -e "s|__REPO__|$REPO|g" -e "s|__HOME__|$HOME|g" -e "s|__PORT__|$PORT|g" \
        -e "s|__HOUR__|$HOUR|g" -e "s|__MINUTE__|$MINUTE|g" \
        "launchd/$label.plist.template" > "$AGENTS/$label.plist"
    launchctl bootout "gui/$UID/$label" 2>/dev/null
    launchctl bootstrap "gui/$UID" "$AGENTS/$label.plist" || die "couldn't load $label"
  done
  ok "daily update at $(printf '%02d:%02d' $HOUR $MINUTE)  ${D}(com.paperfeed.update)${X}"
  ok "website at http://localhost:$PORT  ${D}(com.paperfeed.serve, starts at login)${X}"
fi

# ── 5. First build ───────────────────────────────────────────────────────────
step "First build"
if [ -s site/data/papers.json ]; then
  ok "already have papers; the next daily update adds to them"
elif ask "Fetch the last 7 days of papers now? (takes a few minutes)"; then
  .venv/bin/python -m pipeline.build --days 7 || warn "the build hit a problem (see above); try ./bin/update.sh later"
else
  print -r -- "  ${D}Skipped. Run ${X}./bin/update.sh${D} whenever you're ready.${X}"
fi

# ── done ─────────────────────────────────────────────────────────────────────
print -r -- ""
print -r -- "${B}${G}  All set.${X}"
print -r -- ""
[ $LAUNCHD -eq 1 ] && print -r -- "  Open           ${B}http://localhost:$PORT${X}"
[ $LAUNCHD -eq 0 ] && print -r -- "  Open           ${B}.venv/bin/python -m http.server $PORT -d site${X}, then http://localhost:$PORT"
print -r -- "  Your settings  ${B}config/${X}  ${D}(profile.md, topics.yaml, people.yaml, sources.yaml)${X}"
print -r -- "  Update now     ${B}./bin/update.sh${X}"
[ $LAUNCHD -eq 1 ] && print -r -- "  Logs           ${B}~/Library/Logs/paperfeed.log${X}"
print -r -- ""
