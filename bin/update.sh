#!/bin/zsh
# Daily update: fetch new papers, score them, commit and push.
# Run by the com.paperfeed.update launchd agent; safe to run by hand too.
set -u
cd "$(dirname "$0")/.." || exit 1
REPO="$PWD"

# Scoring runs through your Claude Code login (`claude -p`); no API key needed.
# Optional extra environment (not committed) can go in ~/.paperfeed.env.
[ -f "$HOME/.paperfeed.env" ] && source "$HOME/.paperfeed.env"

echo "=== $(date '+%Y-%m-%d %H:%M:%S') starting update ==="

# Wait for the network; after a wake-from-sleep it isn't always up yet.
for i in 1 2 3 4 5 6 7 8 9 10; do
  curl -sf -m 10 -o /dev/null https://api.biorxiv.org/ && break
  echo "no network yet, retry $i/10 in 30s"; sleep 30
done

"$REPO/.venv/bin/python" -m pipeline.build --days 4
rc=$?
if [ $rc -ne 0 ]; then
  echo "build failed (exit $rc); leaving existing data in place"
  exit $rc
fi

# Back the data up to GitHub, if a remote is set up.
if git remote get-url origin >/dev/null 2>&1; then
  git add -A site/data config
  if git diff --cached --quiet; then
    echo "no changes to commit"
  else
    git -c user.name="paperfeed" -c user.email="paperfeed@localhost" \
        commit -q -m "data: $(date '+%Y-%m-%d')"
    git push -q origin HEAD 2>&1 || echo "push failed (offline?); will go out next time"
  fi
fi
echo "=== done ==="
