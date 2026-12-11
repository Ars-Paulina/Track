#!/bin/sh
# Install .git/hooks/pre-push as a small wrapper around the versioned scripts/githooks/pre-push.
# Leaves core.hooksPath alone, so a global hooks path that chains to .git/hooks keeps working.
set -eu
top="$(git rev-parse --show-toplevel)"
hook="$(git rev-parse --git-dir)/hooks/pre-push"
mkdir -p "$(dirname "$hook")"
printf '#!/bin/sh\nexec "%s/scripts/githooks/pre-push" "$@"\n' "$top" > "$hook"
chmod 755 "$hook"
echo "installed $hook"
