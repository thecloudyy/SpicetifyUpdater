# Spicetify Updater

[**Download SpicetifyUpdater.exe**](https://github.com/thecloudyy/SpicetifyUpdater/releases/latest/download/SpicetifyUpdater.exe) · [Release notes and SHA-256](https://github.com/thecloudyy/SpicetifyUpdater/releases/latest)

Manage [Spicetify CLI](https://github.com/spicetify/cli) and [Marketplace](https://github.com/spicetify/marketplace) together on Windows. The app checks both components, detects when a Spotify update removes a patch, and offers the next action.

## Get started

1. Run `SpicetifyUpdater.exe` as a regular user on Windows 10 or 11 with **.NET Framework 4.8 or newer**.
2. If Spotify is missing, choose **Install Spotify Desktop**. If you use the Microsoft Store edition, choose **Switch to Spotify Desktop** and confirm the change. Skip this step if the desktop edition is already installed.
3. Finish Spotify setup and sign in. The updater checks for the desktop app and its preferences for up to five minutes. Click **Refresh** if you finish later.
4. Choose **Install Spicetify**, **Complete installation**, **Update Spicetify** or **Reapply to Spotify**.

### Switching from Microsoft Store Spotify

The updater downloads [SpotifySetup.exe](https://download.scdn.co/SpotifySetup.exe) directly from Spotify. It checks that Windows trusts the signature and that the publisher is Spotify AB before removing the Store edition or starting setup. A failed download or signature check leaves the Store app in place.

**Switching removes the Store app for your Windows account.** Spotify may close, and you may lose offline downloads and local settings. If desktop setup fails after removal, select **Check installation** and retry **Install Spotify Desktop**. You can also use the direct download above.

If both editions are installed, **Remove Store edition** is optional and keeps Spotify Desktop. Store removal always requires confirmation in the app. The background updater never installs Spotify or removes the Store app.

**Upgrading from the Python build?** Replace the downloaded EXE. If you enabled background updates before, select **Remove** in the Background updates row and then **Enable** to replace the older Startup copy. This leaves your Spicetify setup in place.

## What changed in v3

| | Original Python release | v3.2.0 |
| --- | ---: | ---: |
| EXE download | 38,135,708 bytes | 78,848 bytes (77.0 KiB) |
| App runtime | Bundled Python and Tk | Windows .NET Framework |
| Background checks | Local scan every 20 seconds | Spotify file events and a 30-minute release check |
| Routine downloads | Both packages | Only missing, outdated or unversioned packages |

The EXE is **99.79% smaller**. This measures the updater download. Spotify, the shared Windows runtime, Spicetify CLI and Marketplace are separate. The updater streams packages to a temporary folder and checks their layout before closing Spotify. It preserves your selected custom theme.

## Controls

- **Repair** downloads both packages again, refreshes the configuration and reapplies the patches.
- **Restore Spotify** reverts Spotify and keeps your Spicetify settings. If the watcher is enabled, the app asks to disable it so the patch stays removed.
- **Uninstall** asks for confirmation before removing the watcher, the default Spicetify folders, legacy `%USERPROFILE%\spicetify-cli`, and their user PATH entries. Back up any customizations first. Data in a custom CLI user directory stays in place.
- **Close and reopen Spotify automatically** restarts a running desktop player around changes. Clear this option to handle Spotify yourself.
- **View log** shows commands and errors. **Refresh** checks for local changes and upstream releases.

### Optional background updates

**Enable** copies the updater to `%LOCALAPPDATA%\SpicetifyUpdater`, registers the current user's Windows Startup entry, clears any disabled Windows Startup approval flag, and starts the watcher. **Remove** stops it and removes the startup entries. If Windows Startup disabled the entry, the watcher is not running, or an older background copy is active, the app shows a **Fix**, **Start**, or **Update** action alongside **Remove**. The watcher can close and reopen Spotify when updating or repairing it.

The watcher reacts to Spotify file replacements and in-place writes, waits until file activity settles for five seconds, checks GitHub for newer CLI and Marketplace releases when Spotify updates or every 30 minutes (with quick retries after boot if offline), and leaves a completely absent installation alone. If an update or repair does not activate Spicetify, it waits for a new Spotify or Spicetify version instead of restarting Spotify repeatedly. The rotating log is in `%LOCALAPPDATA%\SpicetifyUpdater\background.log`.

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

Tests use temporary files, a simulated CLI and simulated Store removal. They cover Spotify setup, status, patch detection, version checks, archive handling, configuration, repair, restore, watcher notifications and UI actions. Optional fixtures include `build\cli.zip`, `build\marketplace.zip` and `build\SpotifySetup.exe`. Tests verify the Spotify installer signature without launching setup.

See the [Spicetify getting started guide](https://spicetify.app/docs/getting-started) for upstream setup and compatibility information.
