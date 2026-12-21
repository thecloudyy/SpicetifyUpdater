# Spicetify Updater

[**Download SpicetifyUpdater.exe**](https://github.com/thecloudyy/SpicetifyUpdater/releases/latest/download/SpicetifyUpdater.exe) · [Release notes and SHA-256](https://github.com/thecloudyy/SpicetifyUpdater/releases/latest)

Manage [Spicetify CLI](https://github.com/spicetify/cli) and [Marketplace](https://github.com/spicetify/marketplace) together on Windows. The app checks both components, detects when a Spotify update removes a patch, and offers the next action.

## Get started

1. Use Windows 10 or 11 with **.NET Framework 4.8 or newer**. Install [Spotify Desktop](https://www.spotify.com/download/windows/) from Spotify. The Microsoft Store edition is unsupported by this updater.
2. Open Spotify, sign in and let it create its preferences.
3. Run `SpicetifyUpdater.exe` as a regular user. Select **Install Spicetify**, **Complete installation**, **Update Spicetify** or **Reapply to Spotify** depending on the detected state.

**Upgrading from the Python build?** Replace the downloaded EXE. If you enabled background updates before, select **Remove** in the Background updates row and then **Enable** to replace the older Startup copy. This leaves your Spicetify setup in place.

## What changed in v3

| | Previous release | v3.0.0 |
| --- | ---: | ---: |
| EXE download | 38,135,708 bytes | 58,368 bytes (57 KiB) |
| App runtime | Bundled Python and Tk | Windows .NET Framework |
| Background checks | Local scan every 20 seconds | Spotify file events and a 30-minute release check |
| Routine downloads | Both packages | Only missing, outdated or unversioned packages |

The EXE is **99.85% smaller**. This measures the updater download. Spotify, the shared Windows runtime, Spicetify CLI and Marketplace are separate. The updater streams packages to a temporary folder and checks their layout before closing Spotify. It preserves your selected custom theme.

## Controls

- **Repair** downloads both packages again, refreshes the configuration and reapplies the patches.
- **Restore Spotify** reverts Spotify and keeps your Spicetify settings. If the watcher is enabled, the app asks to disable it so the patch stays removed.
- **Uninstall** asks for confirmation before removing the watcher, the default Spicetify folders, legacy `%USERPROFILE%\spicetify-cli`, and their user PATH entries. Back up any customizations first. Data in a custom CLI user directory stays in place.
- **Close and reopen Spotify automatically** restarts a running desktop player around changes. Clear this option to handle Spotify yourself.
- **View log** shows commands and errors. **Refresh** checks for local changes and upstream releases.

### Optional background updates

**Enable** copies the updater to `%LOCALAPPDATA%\SpicetifyUpdater`, registers the current user's Windows Startup entry and starts the watcher. **Remove** stops it and removes the entry. The watcher can close and reopen Spotify when updating or repairing it.

The watcher reacts to Spotify file replacements, waits five seconds for writes to settle, and checks GitHub every 30 minutes when a setup exists. It leaves a completely absent installation alone. The rotating log is in `%LOCALAPPDATA%\SpicetifyUpdater\background.log`.

## Command line

In PowerShell, pipe the Windows GUI executable's output to read the JSON status.

```powershell
.\SpicetifyUpdater.exe --status | ConvertFrom-Json
.\SpicetifyUpdater.exe --status --offline | ConvertFrom-Json
```

`--offline` skips GitHub. Remote version fields are null in this mode. The app queries GitHub release redirects first and falls back to the GitHub API. Version checks for CLI and Marketplace run concurrently.

`--background` runs the watcher. **`--background --once` can make changes** and exits after one update or repair cycle.

## Build and test

Clone this repository on Windows and run the following in PowerShell 7 with .NET Framework 4.8 installed.

```powershell
.\build.ps1 -Test
```

The script uses the Windows .NET Framework C# compiler and writes `dist\SpicetifyUpdater.exe`. There is no package restore. Omit `-Test` for a build only.

Tests use a temporary directory and a simulated CLI. They cover status, patch detection, version checks, archive handling, configuration, repair, restore, watcher notifications, and UI actions. To also validate real package layouts, place the Windows CLI ZIP at `build\cli.zip` and the Marketplace ZIP at `build\marketplace.zip` before testing.

See the [Spicetify getting started guide](https://spicetify.app/docs/getting-started) for upstream setup and compatibility information.
