#!/bin/sh
# Push one approved commit to the public repo as refs/heads/main, as the Ars-Paulina account.
#   scripts/push.sh <commit>            gate + push that exact commit
#   scripts/push.sh --create <commit>   create github.com/Ars-Paulina/Track (public, no push) first
# Never switches the machine-wide gh account, never prints the token, no tags, no other refs.
set -eu
EXPECTED_URL="https://github.com/Ars-Paulina/Track.git"
GH=/usr/bin/gh   # the real gh, not a wrapper that may swap tokens
create=0
if [ "${1:-}" = "--create" ]; then create=1; shift; fi
commit="${1:?usage: push.sh [--create] <commit>}"
sha="$(git rev-parse --verify "$commit^{commit}")"
top="$(git rev-parse --show-toplevel)"

check_urls() {
  url="$(git remote get-url origin 2>/dev/null || true)"
  if [ "$url" != "$EXPECTED_URL" ]; then
    echo "push.sh: refused: origin URL must be exactly $EXPECTED_URL (no token, no SSH)" >&2; exit 1
  fi
  # pushurl can differ from the fetch URL; every push URL must be the expected one too
  purls="$(git remote get-url --push --all origin)" || {
    echo "push.sh: refused: could not read origin push URLs" >&2; exit 1; }
  [ -n "$purls" ] || { echo "push.sh: refused: could not read origin push URLs (none listed)" >&2; exit 1; }
  for purl in $purls; do
    if [ "$purl" != "$EXPECTED_URL" ]; then
      echo "push.sh: refused: origin push URL must be exactly $EXPECTED_URL" >&2; exit 1
    fi
  done
}

if git remote get-url origin >/dev/null 2>&1 || [ "$create" = 0 ]; then check_urls; fi
[ "${PUSH_SH_URL_CHECK_ONLY:-0}" = 1 ] && { echo "push.sh: url ok"; exit 0; }

python3 "$top/scripts/privacy_check.py" scan --commit "$sha" || { echo "push.sh: refused: privacy gate failed" >&2; exit 1; }

# The remote is added only after the gate passed.
if ! git remote get-url origin >/dev/null 2>&1; then git remote add origin "$EXPECTED_URL"; fi
check_urls

set +x  # never trace the lines that hold the token
token="$("$GH" auth token -u Ars-Paulina)"
login="$(GH_TOKEN="$token" "$GH" api user -q .login)"
[ "$login" = "Ars-Paulina" ] || { echo "push.sh: refused: token belongs to '$login', not Ars-Paulina" >&2; exit 1; }

if [ "$create" = 1 ]; then
  GH_TOKEN="$token" "$GH" repo create Ars-Paulina/Track --public --description "Claude Code plugin: project tracking docs and a per-folder keep list"
fi
# The push uses this token and nothing else: `credential.helper=` clears every configured helper (the
# URL-scoped ones too), then a one-line helper answers from PUSH_TOKEN, which only this git command gets.
PUSH_TOKEN="$token" git -c credential.helper= -c 'credential.helper=!f() { test "$1" = get && echo username=Ars-Paulina && echo "password=$PUSH_TOKEN"; }; f' \
  -c push.followTags=false push --no-follow-tags origin "$sha:refs/heads/main"
echo "push.sh: pushed $sha to refs/heads/main"
"$GH" auth status 2>&1 | grep -E "Active account: true" -B2 | grep -oE "account [A-Za-z0-9-]+" | head -1
