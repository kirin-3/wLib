# SPDX-License-Identifier: GPL-3.0-or-later

# Processes the first Wine program in a prefix starts for the whole prefix.
# They join that program's process group and outlive it, and later games on
# the same prefix use them too.
WINE_BACKGROUND_NAMES = frozenset(
    {
        "wineserver",
        "services.exe",
        "winedevice.exe",
        "plugplay.exe",
        "explorer.exe",
        "svchost.exe",
        "rpcss.exe",
        "tabtip.exe",
        "conhost.exe",
        "winemenubuilder",
        "winemenubuilder.exe",
        # gamescope and its X server lead the group when the setting wraps
        # the launch; they close after the game, so they are not the game.
        "gamescope",
        "gamescope-wl",
        "xwayland",
        # gamescope 3.15+ starts the game through this reaper, in the same group.
        "gamescopereaper",
    }
)
