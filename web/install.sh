#!/bin/sh
# Copy the multisite map plugin into a WordPress installation (must-use plugin; no theme edits).
# The Kaligandaki AI plugin files (kali-*.php, kali-assets/) are not touched.
#   WP_ROOT=/home/ACCOUNT/public_html sh web/install.sh
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
: "${WP_ROOT:?Set WP_ROOT to the WordPress directory (the one that contains wp-load.php)}"
[ -f "$WP_ROOT/wp-load.php" ] || { echo "ERROR: wp-load.php not found in $WP_ROOT" >&2; exit 1; }
MU="$WP_ROOT/wp-content/mu-plugins"
mkdir -p "$MU/msai-assets"
if [ -f "$MU/msai-map.php" ]; then
    BACKUP="$HOME/msai-backup-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$BACKUP"
    cp "$MU/msai-map.php" "$BACKUP"/ && cp -r "$MU/msai-assets" "$BACKUP"/
    echo "Previous version saved to $BACKUP"
fi
cp "$HERE/mu-plugins/msai-map.php" "$MU/"
cp "$HERE/mu-plugins/msai-assets/"* "$MU/msai-assets/"
chmod 644 "$MU/msai-map.php" "$MU"/msai-assets/*
if command -v php >/dev/null 2>&1; then php -l "$MU/msai-map.php"; fi
echo "Installed in $MU"
echo "Bridge key: WordPress admin > Tools > Multisite InSAR AI Bridge"
