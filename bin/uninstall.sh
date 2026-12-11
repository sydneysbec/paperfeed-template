#!/bin/zsh
# Stop and remove paperfeed's background jobs. Your config and papers are left alone.
for label in com.paperfeed.update com.paperfeed.serve; do
  launchctl bootout "gui/$UID/$label" 2>/dev/null && echo "stopped $label"
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
done
echo "Background jobs removed. Delete this folder too if you're done with paperfeed."
