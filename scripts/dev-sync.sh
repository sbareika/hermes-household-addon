#!/bin/sh
# Copy the add-on to the HA server as a separate local add-on (slug
# hermes_household_dev), so it can be tried without a release.
# Usage: scripts/dev-sync.sh <ssh-host>
set -eu

host="${1:?usage: dev-sync.sh <ssh-host>}"
root="$(cd "$(dirname "$0")/.." && pwd)"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

cp -R "$root/hermes_household/." "$stage/"
chmod 755 "$stage"
sed -i.bak \
    -e 's/^slug: .*/slug: hermes_household_dev/' \
    -e 's/^name: .*/name: Hermes Household Agent (dev)/' \
    "$stage/config.yaml"
rm "$stage/config.yaml.bak"

# /addons (the local apps folder) is owned by root, so the remote side runs with sudo.
rsync -az --delete --rsync-path="sudo rsync" "$stage/" "$host:/addons/hermes_household_dev/"
echo "Synced. In HA: Add-on store > menu > Check for updates, then install or rebuild the dev add-on."
