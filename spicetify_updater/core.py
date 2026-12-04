"""Core logic for detecting, installing, updating, repairing, and uninstalling
Spicetify (CLI + Marketplace together as a single unified installation).

Follows the official Spicetify documentation and Windows install scripts:
- https://spicetify.app/docs/getting-started
- https://raw.githubusercontent.com/spicetify/cli/main/install.ps1
- https://raw.githubusercontent.com/spicetify/marketplace/main/resources/install.ps1
"""

from __future__ import annotations

import configparser
import ctypes
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import winreg
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

import psutil
import requests
from packaging.version import InvalidVersion, Version

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[float, str], None]

CLI_LATEST_URL = "https://github.com/spicetify/cli/releases/latest"
CLI_API_LATEST_URL = "https://api.github.com/repos/spicetify/cli/releases/latest"
MP_LATEST_URL = "https://github.com/spicetify/marketplace/releases/latest"
MP_API_LATEST_URL = "https://api.github.com/repos/spicetify/marketplace/releases/latest"
MP_ZIP_URL = "https://github.com/spicetify/marketplace/releases/latest/download/marketplace.zip"
MP_COLOR_INI_URL = "https://raw.githubusercontent.com/spicetify/marketplace/main/resources/color.ini"

REQUEST_TIMEOUT = 25
USER_AGENT = "SpicetifyUpdater/2.0"

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_SPINNER_LINE_RE = re.compile(r"^[-\\|/⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s+")


def _clean_spicetify_output(raw: str) -> list[str]:
    """Strip ANSI escape codes, spinner animation frames, and blank padding lines."""
    cleaned = _ANSI_ESCAPE_RE.sub("", raw)
    lines: list[str] = []
    for line in cleaned.splitlines():
        text = line.strip()
        if not text:
            continue
        if _SPINNER_LINE_RE.match(text):
            continue
        # Collapse extra internal spaces left by ANSI badge padding (e.g. "info  Msg")
        text = re.sub(r"\s{2,}", " ", text)
        lines.append(text)
    return lines


class InstallState(Enum):
    NOT_INSTALLED = "not_installed"
    INCOMPLETE = "incomplete"
    UPDATE_AVAILABLE = "update_available"
    UP_TO_DATE = "up_to_date"


@dataclass
class SpotifyInfo:
    desktop_installed: bool
    store_installed: bool
    exe_path: Optional[Path]
    prefs_exists: bool

    @property
    def ready_for_spicetify(self) -> bool:
        return self.desktop_installed and self.prefs_exists


@dataclass
class SpicetifyStatus:
    state: InstallState
    cli_installed: bool
    marketplace_installed: bool
    marketplace_registered: bool
    cli_version: Optional[str]
    latest_cli_version: Optional[str]
    marketplace_version: Optional[str]
    latest_marketplace_version: Optional[str]
    spicetify_exe: Optional[Path]
    userdata_dir: Path
    spotify: SpotifyInfo
    is_admin: bool
    network_error: Optional[str] = None

    @property
    def is_installed(self) -> bool:
        """Spicetify counts as installed ONLY when both CLI and Marketplace are installed."""
        return self.cli_installed and self.marketplace_installed and self.marketplace_registered

    @property
    def cli_update_available(self) -> bool:
        return _is_newer(self.latest_cli_version, self.cli_version)

    @property
    def marketplace_update_available(self) -> bool:
        if not self.marketplace_version or not self.latest_marketplace_version:
            return False
        return _is_newer(self.latest_marketplace_version, self.marketplace_version)


def is_running_as_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def get_spicetify_bin_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app_data) / "spicetify"


def get_old_spicetify_dir() -> Path:
    return Path.home() / "spicetify-cli"


def get_default_userdata_dir() -> Path:
    app_data = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(app_data) / "spicetify"


def get_windows_arch() -> str:
    arch = (os.environ.get("PROCESSOR_ARCHITECTURE") or platform.machine()).upper()
    if "AMD64" in arch or "X86_64" in arch:
        return "x64"
    if "ARM64" in arch:
        return "arm64"
    return "x32"


def _normalize_version(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    match = re.search(r"(\d+\.\d+\.\d+(?:-[\w.]+)?)", raw.strip())
    return match.group(1) if match else None


def _is_newer(latest: Optional[str], current: Optional[str]) -> bool:
    if not latest or not current:
        return False
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return latest.strip() != current.strip()


def find_spicetify_exe() -> Optional[Path]:
    primary = get_spicetify_bin_dir() / "spicetify.exe"
    if primary.is_file():
        return primary
    which = shutil.which("spicetify")
    if which and Path(which).is_file():
        return Path(which)
    return None


def _run_spicetify(
    args: list[str],
    exe: Optional[Path] = None,
    log: Optional[LogCallback] = None,
    timeout: int = 120,
) -> tuple[int, str]:
    spicetify_exe = exe or find_spicetify_exe()
    if not spicetify_exe or not spicetify_exe.is_file():
        return 1, "spicetify.exe not found"

    cmd = [str(spicetify_exe)]
    if is_running_as_admin():
        cmd.append("--bypass-admin")
    cmd.extend(args)

    env = os.environ.copy()
    bin_dir = str(get_spicetify_bin_dir())
    if bin_dir.lower() not in env.get("PATH", "").lower():
        env["PATH"] = f"{bin_dir};{env.get('PATH', '')}"

    if log:
        log(f"> spicetify {' '.join(args)}")

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
            creationflags=creationflags,
        )
        raw_combined = "\n".join(
            part for part in (proc.stdout, proc.stderr) if part
        )
        cleaned_lines = _clean_spicetify_output(raw_combined)
        combined = "\n".join(cleaned_lines)
        if log and cleaned_lines:
            for line in cleaned_lines:
                log(f"  {line}")
        return proc.returncode, combined
    except subprocess.TimeoutExpired:
        msg = f"Command timed out: spicetify {' '.join(args)}"
        if log:
            log(f"  [ERROR] {msg}")
        return 1, msg
    except Exception as exc:
        msg = f"Failed to run spicetify: {exc}"
        if log:
            log(f"  [ERROR] {msg}")
        return 1, msg


def detect_spotify() -> SpotifyInfo:
    app_data = Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))

    spotify_dir = app_data / "Spotify"
    spotify_exe = spotify_dir / "Spotify.exe"
    prefs_file = spotify_dir / "prefs"

    desktop_installed = spotify_exe.is_file()
    prefs_exists = prefs_file.is_file()

    store_installed = False
    packages_dir = local_app_data / "Packages"
    if packages_dir.is_dir():
        try:
            for entry in packages_dir.iterdir():
                if entry.name.startswith("SpotifyAB.SpotifyMusic"):
                    store_installed = True
                    break
        except OSError:
            pass

    return SpotifyInfo(
        desktop_installed=desktop_installed,
        store_installed=store_installed,
        exe_path=spotify_exe if desktop_installed else None,
        prefs_exists=prefs_exists,
    )


def is_spotify_running() -> bool:
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() == "spotify.exe":
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def stop_spotify(log: Optional[LogCallback] = None) -> bool:
    """Stop Spotify if running. Returns True if Spotify was running."""
    was_running = False
    targets = []
    for proc in psutil.process_iter(["name"]):
        try:
            if (proc.info.get("name") or "").lower() == "spotify.exe":
                was_running = True
                targets.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if not targets:
        return False

    if log:
        log("Closing Spotify...")
    for proc in targets:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    _, alive = psutil.wait_procs(targets, timeout=5)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    time.sleep(0.6)
    return was_running


def launch_spotify(spotify: SpotifyInfo, log: Optional[LogCallback] = None) -> None:
    if not spotify.exe_path or not spotify.exe_path.is_file():
        return
    if log:
        log("Reopening Spotify...")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
    )
    try:
        subprocess.Popen(
            [str(spotify.exe_path)],
            creationflags=flags,
            close_fds=True,
        )
    except Exception as exc:
        if log:
            log(f"  Could not reopen Spotify automatically: {exc}")


def _fetch_latest_tag(latest_url: str, api_url: str) -> Optional[str]:
    headers = {"User-Agent": USER_AGENT}
    try:
        resp = requests.get(
            latest_url,
            headers=headers,
            allow_redirects=False,
            timeout=REQUEST_TIMEOUT,
        )
        location = resp.headers.get("Location", "")
        if "/tag/" in location:
            tag = location.rsplit("/tag/", 1)[-1].split("?", 1)[0].strip()
            ver = _normalize_version(tag)
            if ver:
                return ver
    except requests.RequestException:
        pass

    try:
        resp = requests.get(api_url, headers=headers, timeout=REQUEST_TIMEOUT)
        if resp.ok:
            tag = resp.json().get("tag_name", "")
            return _normalize_version(tag)
    except Exception:
        pass
    return None


def _get_userdata_dir(spicetify_exe: Optional[Path]) -> Path:
    if spicetify_exe and spicetify_exe.is_file():
        code, out = _run_spicetify(["path", "userdata"], exe=spicetify_exe)
        if code == 0 and out:
            candidate = Path(out.splitlines()[0].strip())
            if candidate.exists() or candidate.parent.exists():
                return candidate
    return get_default_userdata_dir()


def _is_marketplace_registered(userdata_dir: Path, spicetify_exe: Optional[Path]) -> bool:
    config_file = userdata_dir / "config-xpui.ini"
    if config_file.is_file():
        try:
            parser = configparser.ConfigParser(interpolation=None)
            parser.read(config_file, encoding="utf-8")
            raw = parser.get("AdditionalOptions", "custom_apps", fallback="")
            apps = [a.strip().lower() for a in raw.split("|") if a.strip()]
            if "marketplace" in apps:
                return True
        except Exception:
            pass

    if spicetify_exe and spicetify_exe.is_file():
        code, out = _run_spicetify(["config", "custom_apps"], exe=spicetify_exe)
        if code == 0 and out:
            apps = [a.strip().lower() for a in re.split(r"[\s|]+", out) if a.strip()]
            return "marketplace" in apps
    return False


def _read_marketplace_version(market_dir: Path) -> Optional[str]:
    ver_file = market_dir / ".marketplace-version"
    if ver_file.is_file():
        try:
            return _normalize_version(ver_file.read_text(encoding="utf-8"))
        except OSError:
            pass
    return None


def check_status(check_remote: bool = True) -> SpicetifyStatus:
    """Inspect local Spicetify CLI + Marketplace + Spotify state, and optionally fetch latest versions."""
    spotify = detect_spotify()
    spicetify_exe = find_spicetify_exe()

    cli_version: Optional[str] = None
    cli_installed = False
    if spicetify_exe:
        code, out = _run_spicetify(["-v"], exe=spicetify_exe)
        if code == 0:
            cli_version = _normalize_version(out)
            cli_installed = cli_version is not None

    userdata_dir = _get_userdata_dir(spicetify_exe if cli_installed else None)
    market_dir = userdata_dir / "CustomApps" / "marketplace"
    marketplace_files_ok = market_dir.is_dir() and (
        (market_dir / "manifest.json").is_file() or (market_dir / "index.js").is_file()
    )
    marketplace_registered = _is_marketplace_registered(
        userdata_dir, spicetify_exe if cli_installed else None
    )
    marketplace_version = _read_marketplace_version(market_dir) if marketplace_files_ok else None

    latest_cli: Optional[str] = None
    latest_mp: Optional[str] = None
    network_error: Optional[str] = None
    if check_remote:
        latest_cli = _fetch_latest_tag(CLI_LATEST_URL, CLI_API_LATEST_URL)
        latest_mp = _fetch_latest_tag(MP_LATEST_URL, MP_API_LATEST_URL)
        if not latest_cli and not latest_mp:
            network_error = "Could not reach GitHub to check for the latest versions."

    both_installed = cli_installed and marketplace_files_ok and marketplace_registered
    if both_installed:
        cli_needs_update = _is_newer(latest_cli, cli_version)
        mp_needs_update = bool(marketplace_version and _is_newer(latest_mp, marketplace_version))
        if cli_needs_update or mp_needs_update:
            state = InstallState.UPDATE_AVAILABLE
        else:
            state = InstallState.UP_TO_DATE
    elif cli_installed or marketplace_files_ok:
        state = InstallState.INCOMPLETE
    else:
        state = InstallState.NOT_INSTALLED

    return SpicetifyStatus(
        state=state,
        cli_installed=cli_installed,
        marketplace_installed=marketplace_files_ok,
        marketplace_registered=marketplace_registered,
        cli_version=cli_version,
        latest_cli_version=latest_cli,
        marketplace_version=marketplace_version,
        latest_marketplace_version=latest_mp,
        spicetify_exe=spicetify_exe,
        userdata_dir=userdata_dir,
        spotify=spotify,
        is_admin=is_running_as_admin(),
        network_error=network_error,
    )


def _broadcast_env_change() -> None:
    try:
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            "Environment",
            SMTO_ABORTIFHUNG,
            2000,
            None,
        )
    except Exception:
        pass


def _update_user_path(bin_dir: Path, remove: bool = False, log: Optional[LogCallback] = None) -> None:
    target = str(bin_dir)
    old_dir = str(get_old_spicetify_dir())
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            "Environment",
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        ) as key:
            try:
                current_path, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_path, reg_type = "", winreg.REG_EXPAND_SZ

            parts = [p.strip() for p in current_path.split(";") if p.strip()]
            cleaned = [
                p
                for p in parts
                if p.rstrip("\\").lower() != old_dir.rstrip("\\").lower()
                and (not remove or p.rstrip("\\").lower() != target.rstrip("\\").lower())
            ]
            if not remove:
                if not any(p.rstrip("\\").lower() == target.rstrip("\\").lower() for p in cleaned):
                    cleaned.append(target)

            new_path = ";".join(cleaned)
            if new_path != current_path:
                winreg.SetValueEx(key, "Path", 0, reg_type, new_path)
                _broadcast_env_change()
                if log:
                    action = "Removed Spicetify from" if remove else "Added Spicetify to"
                    log(f"{action} your user PATH.")
    except Exception as exc:
        if log:
            log(f"Warning: could not update user PATH: {exc}")

    if not remove and target.lower() not in os.environ.get("PATH", "").lower():
        os.environ["PATH"] = f"{target};{os.environ.get('PATH', '')}"


def _download_file(
    url: str,
    dest: Path,
    progress: Optional[ProgressCallback] = None,
    p_start: float = 0.0,
    p_end: float = 1.0,
    label: str = "Downloading...",
) -> None:
    headers = {"User-Agent": USER_AGENT}
    with requests.get(url, headers=headers, stream=True, timeout=REQUEST_TIMEOUT) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length", "0") or 0)
        downloaded = 0
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                f.write(chunk)
                downloaded += len(chunk)
                if progress:
                    if total > 0:
                        frac = p_start + (p_end - p_start) * min(downloaded / total, 1.0)
                        pct = int(min(downloaded / total, 1.0) * 100)
                        progress(frac, f"{label} ({pct}%)")
                    else:
                        progress(p_start, label)


def _migrate_old_spicetify_folder(log: Optional[LogCallback] = None) -> None:
    old_dir = get_old_spicetify_dir()
    new_dir = get_spicetify_bin_dir()
    if old_dir.is_dir():
        if log:
            log(f"Migrating legacy folder {old_dir} -> {new_dir}...")
        new_dir.mkdir(parents=True, exist_ok=True)
        for item in old_dir.iterdir():
            dest = new_dir / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dest)
        shutil.rmtree(old_dir, ignore_errors=True)


def _install_cli(
    target_version: str,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> Path:
    _migrate_old_spicetify_folder(log)
    arch = get_windows_arch()
    bin_dir = get_spicetify_bin_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)

    url = (
        f"https://github.com/spicetify/cli/releases/download/"
        f"v{target_version}/spicetify-{target_version}-windows-{arch}.zip"
    )
    if log:
        log(f"Downloading Spicetify CLI v{target_version} ({arch})...")

    with tempfile.TemporaryDirectory(prefix="spicetify_cli_") as tmp:
        zip_path = Path(tmp) / "spicetify.zip"
        _download_file(
            url,
            zip_path,
            progress=progress,
            p_start=0.08,
            p_end=0.38,
            label=f"Downloading Spicetify CLI v{target_version}",
        )
        if progress:
            progress(0.42, "Extracting Spicetify CLI...")
        if log:
            log(f"Extracting Spicetify CLI to {bin_dir}...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(bin_dir)

    _update_user_path(bin_dir, remove=False, log=log)
    exe = bin_dir / "spicetify.exe"
    if not exe.is_file():
        raise RuntimeError("spicetify.exe was not found after extraction.")
    return exe


def _install_marketplace(
    spicetify_exe: Path,
    latest_mp_version: Optional[str],
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    userdata_dir = _get_userdata_dir(spicetify_exe)
    config_file = userdata_dir / "config-xpui.ini"
    if not config_file.is_file():
        if log:
            log("Initializing Spicetify configuration...")
        _run_spicetify([], exe=spicetify_exe, log=log)
        userdata_dir = _get_userdata_dir(spicetify_exe)

    market_app_dir = userdata_dir / "CustomApps" / "marketplace"
    market_theme_dir = userdata_dir / "Themes" / "marketplace"

    if market_app_dir.exists():
        shutil.rmtree(market_app_dir, ignore_errors=True)
    market_app_dir.mkdir(parents=True, exist_ok=True)
    market_theme_dir.mkdir(parents=True, exist_ok=True)

    if log:
        ver_label = f" v{latest_mp_version}" if latest_mp_version else ""
        log(f"Downloading Spicetify Marketplace{ver_label}...")

    with tempfile.TemporaryDirectory(prefix="spicetify_mp_") as tmp:
        zip_path = Path(tmp) / "marketplace.zip"
        _download_file(
            MP_ZIP_URL,
            zip_path,
            progress=progress,
            p_start=0.46,
            p_end=0.72,
            label="Downloading Spicetify Marketplace",
        )
        if progress:
            progress(0.75, "Installing Spicetify Marketplace...")
        if log:
            log(f"Extracting Marketplace to {market_app_dir}...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(market_app_dir)

    # Official marketplace.zip extracts into a `marketplace-dist` subfolder
    dist_sub = market_app_dir / "marketplace-dist"
    if dist_sub.is_dir():
        for item in dist_sub.iterdir():
            dest = market_app_dir / item.name
            if dest.exists():
                if dest.is_dir():
                    shutil.rmtree(dest, ignore_errors=True)
                else:
                    dest.unlink(missing_ok=True)
            shutil.move(str(item), str(dest))
        shutil.rmtree(dist_sub, ignore_errors=True)

    if latest_mp_version:
        try:
            (market_app_dir / ".marketplace-version").write_text(
                latest_mp_version, encoding="utf-8"
            )
        except OSError:
            pass

    if log:
        log("Downloading Marketplace placeholder theme (color.ini)...")
    _download_file(
        MP_COLOR_INI_URL,
        market_theme_dir / "color.ini",
        progress=progress,
        p_start=0.77,
        p_end=0.80,
        label="Downloading Marketplace theme",
    )

    # Configure per official marketplace/resources/install.ps1
    if progress:
        progress(0.82, "Configuring Spicetify...")
    _run_spicetify(["config", "custom_apps", "spicetify-marketplace-", "-q"], exe=spicetify_exe, log=log)
    code, out = _run_spicetify(["config", "custom_apps", "marketplace"], exe=spicetify_exe, log=log)
    if code != 0:
        raise RuntimeError(f"Failed to register Marketplace custom app: {out}")

    _run_spicetify(
        ["config", "inject_css", "1", "replace_colors", "1"],
        exe=spicetify_exe,
        log=log,
    )

    # Only set current_theme to marketplace if user doesn't already have another custom theme active
    _, current_theme = _run_spicetify(["config", "current_theme"], exe=spicetify_exe)
    current_theme_clean = current_theme.strip().lower()
    if current_theme_clean in ("", "spicetifydefault", "marketplace"):
        _run_spicetify(["config", "current_theme", "marketplace"], exe=spicetify_exe, log=log)


def _apply_to_spotify(
    spicetify_exe: Path,
    restore_first: bool = False,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    if restore_first:
        if progress:
            progress(0.85, "Restoring original Spotify files...")
        _run_spicetify(["restore"], exe=spicetify_exe, log=log)

    if progress:
        progress(0.90, "Backing up & applying Spicetify to Spotify...")
    code, out = _run_spicetify(["backup", "apply"], exe=spicetify_exe, log=log)
    if code != 0:
        # Fallback: try apply directly if backup already exists and is up to date
        if "already backed up" in out.lower() or "backup" in out.lower():
            code2, out2 = _run_spicetify(["apply"], exe=spicetify_exe, log=log)
            if code2 == 0:
                return
            raise RuntimeError(out2 or out or "spicetify apply failed.")
        raise RuntimeError(out or "spicetify backup apply failed.")


def install_or_update_spicetify(
    close_spotify: bool = True,
    repair: bool = False,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    """Unified one-click install / update / repair for BOTH Spicetify CLI and Marketplace."""
    spotify = detect_spotify()
    if not spotify.desktop_installed:
        if spotify.store_installed:
            raise RuntimeError(
                "Microsoft Store Spotify is not supported by Spicetify. "
                "Please uninstall it and install the classic desktop version from spotify.com/download/windows."
            )
        raise RuntimeError(
            "Spotify desktop was not found. Please install Spotify from spotify.com/download/windows "
            "and open it once before installing Spicetify."
        )
    if not spotify.prefs_exists:
        raise RuntimeError(
            "Spotify needs to be opened at least once before installing Spicetify "
            "(missing %APPDATA%\\Spotify\\prefs). Open Spotify, log in, then try again."
        )

    if progress:
        progress(0.03, "Checking latest Spicetify releases...")
    latest_cli = _fetch_latest_tag(CLI_LATEST_URL, CLI_API_LATEST_URL)
    if not latest_cli:
        raise RuntimeError("Could not fetch the latest Spicetify CLI version from GitHub.")
    latest_mp = _fetch_latest_tag(MP_LATEST_URL, MP_API_LATEST_URL)

    was_running = False
    if close_spotify:
        was_running = stop_spotify(log=log)

    try:
        spicetify_exe = _install_cli(latest_cli, log=log, progress=progress)
        _install_marketplace(spicetify_exe, latest_mp, log=log, progress=progress)
        _apply_to_spotify(spicetify_exe, restore_first=repair, log=log, progress=progress)
        if progress:
            progress(1.0, "Spicetify CLI & Marketplace are ready!")
        if log:
            log("Done! Spicetify CLI and Marketplace have been installed and applied.")
    finally:
        if close_spotify and was_running:
            launch_spotify(spotify, log=log)


def reapply_spicetify(
    close_spotify: bool = True,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    """Reapply Spicetify to Spotify (uses `apply`, falling back to `backup apply` if Spotify updated)."""
    spotify = detect_spotify()
    spicetify_exe = find_spicetify_exe()
    if not spicetify_exe:
        raise RuntimeError("Spicetify is not installed yet.")

    was_running = stop_spotify(log=log) if close_spotify else False
    try:
        if progress:
            progress(0.40, "Applying Spicetify to Spotify...")
        code, out = _run_spicetify(["apply"], exe=spicetify_exe, log=log)
        if code != 0:
            if progress:
                progress(0.70, "Spotify updated — backing up & applying...")
            code2, out2 = _run_spicetify(["backup", "apply"], exe=spicetify_exe, log=log)
            if code2 != 0:
                raise RuntimeError(out2 or out or "spicetify apply failed.")
        if progress:
            progress(1.0, "Spicetify reapplied successfully!")
        if log:
            log("Spicetify reapplied to Spotify.")
    finally:
        if close_spotify and was_running:
            launch_spotify(spotify, log=log)


def restore_spotify(
    close_spotify: bool = True,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    """Revert Spotify back to its original unmodded state (`spicetify restore`)."""
    spotify = detect_spotify()
    spicetify_exe = find_spicetify_exe()
    if not spicetify_exe:
        raise RuntimeError("Spicetify CLI not found.")

    was_running = stop_spotify(log=log) if close_spotify else False
    try:
        if progress:
            progress(0.45, "Restoring vanilla Spotify...")
        code, out = _run_spicetify(["restore"], exe=spicetify_exe, log=log)
        if code != 0:
            raise RuntimeError(out or "spicetify restore failed.")
        if progress:
            progress(1.0, "Spotify restored to original state.")
        if log:
            log("Spotify has been restored to its original state.")
    finally:
        if close_spotify and was_running:
            launch_spotify(spotify, log=log)


def uninstall_spicetify(
    close_spotify: bool = True,
    log: Optional[LogCallback] = None,
    progress: Optional[ProgressCallback] = None,
) -> None:
    """Completely uninstall Spicetify CLI & Marketplace per official Spicetify docs."""
    spotify = detect_spotify()
    spicetify_exe = find_spicetify_exe()
    userdata_dir = _get_userdata_dir(spicetify_exe)
    bin_dir = get_spicetify_bin_dir()

    was_running = stop_spotify(log=log) if close_spotify else False
    try:
        if spicetify_exe and spicetify_exe.is_file():
            if progress:
                progress(0.25, "Restoring Spotify before uninstall...")
            _run_spicetify(["restore"], exe=spicetify_exe, log=log)

        if progress:
            progress(0.55, "Removing Spicetify config & Marketplace files...")
        for folder in (userdata_dir, get_default_userdata_dir()):
            if folder.is_dir():
                if log:
                    log(f"Removing {folder}...")
                shutil.rmtree(folder, ignore_errors=True)

        if progress:
            progress(0.80, "Removing Spicetify CLI...")
        for folder in (bin_dir, get_old_spicetify_dir()):
            if folder.is_dir():
                if log:
                    log(f"Removing {folder}...")
                shutil.rmtree(folder, ignore_errors=True)

        _update_user_path(bin_dir, remove=True, log=log)

        if progress:
            progress(1.0, "Spicetify has been completely uninstalled.")
        if log:
            log("Uninstall complete.")
    finally:
        if close_spotify and was_running:
            launch_spotify(spotify, log=log)
