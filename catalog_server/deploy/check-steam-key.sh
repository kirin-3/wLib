#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Check the Steam Web API key in /etc/wlib-catalog/steam.env. Run as root.
# It runs like wlib-catalog.service, so the key never shows in a command line.
# One Steam app list request; prints "Steam key works" or the HTTP status.
set -euo pipefail
exec systemd-run --quiet --wait --pipe --collect \
    -p User=wlibcat -p Group=wlibcat \
    -p WorkingDirectory=/opt/wlib-catalog \
    -p EnvironmentFile=-/etc/wlib-catalog/steam.env \
    -E WLIB_CATALOG_DATA_DIR=/var/lib/wlib-catalog \
    -E PYTHONUNBUFFERED=1 \
    /opt/wlib-catalog/.venv/bin/python -m catalog_server check-steam-key
