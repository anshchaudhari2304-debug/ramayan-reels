#!/bin/bash
git config user.name "HinduStories Bot"
git config user.email "bot@users.noreply.github.com"
for f in autopost/status.json autopost/posted.txt autopost/posted_noon.txt; do [ -f "$f" ] && git add "$f"; done
git diff --cached --quiet && exit 0
git commit -qm "autopost log"
for i in 1 2 3; do git pull -q --rebase && git push -q && exit 0; sleep 5; done
exit 1
