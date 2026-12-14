"""Entry point for Spicetify Updater."""

from __future__ import annotations

import argparse
import json
import sys

from spicetify_updater.core import (
    check_status,
    get_background_updater_status,
    run_background_watcher,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Spicetify Updater (CLI + Marketplace)")
    parser.add_argument(
        "--status",
        action="store_true",
        help="Print detected Spicetify & Spotify status as JSON and exit.",
    )
    parser.add_argument(
        "--background",
        action="store_true",
        help="Run silently in the background, auto-updating and repairing Spicetify.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="With --background, run a single check/repair cycle and exit.",
    )
    args = parser.parse_args()

    if args.background:
        return run_background_watcher(once=args.once)

    if args.status:
        st = check_status(check_remote=True)
        bg = get_background_updater_status()
        payload = {
            "state": st.state.value,
            "is_installed": st.is_installed,
            "applied_to_spotify": st.applied_to_spotify,
            "spotify_updated": st.spotify_updated,
            "cli_installed": st.cli_installed,
            "cli_version": st.cli_version,
            "latest_cli_version": st.latest_cli_version,
            "marketplace_installed": st.marketplace_installed,
            "marketplace_registered": st.marketplace_registered,
            "marketplace_version": st.marketplace_version,
            "latest_marketplace_version": st.latest_marketplace_version,
            "spotify_desktop": st.spotify.desktop_installed,
            "spotify_version": st.spotify.version,
            "spotify_store": st.spotify.store_installed,
            "spotify_prefs": st.spotify.prefs_exists,
            "is_admin": st.is_admin,
            "uac_elevated": st.uac_elevated,
            "background_updater_installed": bg.installed,
            "background_updater_running": bg.running,
            "network_error": st.network_error,
        }
        print(json.dumps(payload, indent=2))
        return 0

    from spicetify_updater.ui import run_app

    run_app()
    return 0


if __name__ == "__main__":
    sys.exit(main())
