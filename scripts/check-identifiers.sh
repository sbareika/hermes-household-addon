#!/bin/sh
# Release check: look for household data and secrets in the tracked files.
# Household-specific patterns (names, addresses, IDs) are kept outside the
# repository in ~/.config/hermes-household/identifiers.txt, one regex per line.
set -eu

cd "$(dirname "$0")/.."
extra="${HERMES_HOUSEHOLD_IDENTIFIERS:-$HOME/.config/hermes-household/identifiers.txt}"
found=0

# Email addresses, Telegram-style bot tokens, long numeric IDs, key-looking strings.
generic='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|[0-9]{8,}:[A-Za-z0-9_-]{30,}|(^|[^0-9.])-?[0-9]{9,}([^0-9]|$)|AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9]{20,}'
# Addresses on reserved example, .test and .invalid domains are placeholders in docs and test fixtures.
placeholders='@([A-Za-z0-9-]+\.)*(example(\.(com|org|net))?|test|invalid)([^A-Za-z0-9.-]|$)'

hits="$(git grep -nIE "$generic" -- . ':!scripts/check-identifiers.sh' | grep -vE "$placeholders" || true)"
if [ -n "$hits" ]; then
    echo "$hits"
    found=1
fi

if [ -f "$extra" ]; then
    # Blank lines would match everything and comments are not patterns, so drop both.
    patterns="$(mktemp)"
    trap 'rm -f "$patterns"' EXIT
    grep -vE '^[[:space:]]*(#|$)' "$extra" > "$patterns" || true
    if [ ! -s "$patterns" ]; then
        echo "note: $extra has no patterns yet; only generic patterns were checked" >&2
    elif git grep -nIiE -f "$patterns" -- . ':!scripts/check-identifiers.sh'; then
        found=1
    fi
else
    echo "note: no household identifier list at $extra; only generic patterns were checked" >&2
fi

if [ "$found" -eq 1 ]; then
    echo "Possible household data found above. Review before releasing." >&2
    exit 1
fi
echo "No household identifiers found."
