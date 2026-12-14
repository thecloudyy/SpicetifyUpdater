# Spicetify Updater

A clean, user-friendly Windows desktop app written in Python that installs, updates, repairs, and manages **[Spicetify CLI](https://spicetify.app)** and **[Spicetify Marketplace](https://github.com/spicetify/marketplace)** together as a single unified setup.

## Download

Download **`SpicetifyUpdater.exe`** from the [Releases page](https://github.com/thecloudyy/SpicetifyUpdater/releases/latest) and run it — no Python or terminal required.

## Features

- **Unified Installation (CLI + Marketplace together)** — Spicetify is only counted as installed when **both** Spicetify CLI and Spicetify Marketplace are installed and enabled. No separate downloads or split steps.
- **Simple, Clutter-Free UI** — Built with CustomTkinter. Shows a single status card with one clear primary action (`Install Spicetify`, `Update Spicetify`, or `Reapply to Spotify`), plus quick `Repair`, `Restore Spotify`, and `Uninstall` actions and a collapsible activity log.
- **Follows Official Spicetify Docs** — Mirrors the official [Spicetify Windows installation guide](https://spicetify.app/docs/getting-started):
  - Checks for classic Desktop Spotify (warns if Microsoft Store Spotify is detected or if Spotify hasn't been opened once yet).
  - Installs Spicetify CLI into `%LOCALAPPDATA%\spicetify` and adds it to your user `PATH`.
  - Installs Spicetify Marketplace into `%APPDATA%\spicetify\CustomApps\marketplace`, adds the placeholder `color.ini` theme (without overwriting your existing custom theme), registers `marketplace` in `custom_apps`, sets `inject_css 1` and `replace_colors 1`, and runs `spicetify backup apply`.
  - Uninstall runs `spicetify restore`, removes `%APPDATA%\spicetify` and `%LOCALAPPDATA%\spicetify`, and cleans up your user `PATH`.
- **Detects Missing/Wiped Patches** — Detects when Spotify auto-updates and wipes Spicetify/Marketplace, prompting a one-click reapply.
- **Optional Background Auto-Updater** — One-click **Install** / **Remove** in the UI registers a lightweight per-user Windows Startup watcher (`--background`) that automatically updates or repairs Spicetify whenever a new release drops or Spotify wipes it.
- **Auto-close & Reopen Spotify** — Automatically closes Spotify before patching and reopens it afterward.
- **Zero GitHub API Quota Usage** — Checks latest versions via GitHub release redirects, falling back to the API only if needed.

## Running from Source

```bash
pip install -r requirements.txt
python main.py
```

To print the detected installation status as JSON without opening the GUI:

```bash
python main.py --status
```

## Building the Standalone `.exe`

```bash
python build_exe.py
```

The standalone executable is written to `dist\SpicetifyUpdater.exe`.

## Project Layout

- `main.py` — Entry point (`python main.py` or `python main.py --status`)
- `spicetify_updater/core.py` — Detection, GitHub release lookups, Spotify management, and official Spicetify CLI + Marketplace install/update/repair/restore/uninstall logic
- `spicetify_updater/ui.py` — CustomTkinter desktop UI
- `assets/` — Application icon (`icon.ico`, `icon64.png`)
- `build_exe.py` — PyInstaller one-file executable build script
- `requirements.txt` — Python dependencies
