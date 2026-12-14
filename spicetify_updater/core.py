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
    NOT_APPLIED = "not_applied"
    UP_TO_DATE = "up_to_date"


@dataclass
class SpotifyInfo:
    desktop_installed: bool
    store_installed: bool
    exe_path: Optional[Path]
    prefs_exists: bool
    version: Optional[str] = None
    spicetify_applied: bool = False

    @property
    def ready_for_spicetify(self) -> bool:
        return self.desktop_installed and self.prefs_exists


@dataclass
class SpicetifyStatus:
    state: InstallState
    cli_installed: bool
    marketplace_installed: bool
    marketplace_registered: bool
    applied_to_spotify: bool
    spotify_updated: bool
    cli_version: Optional[str]
    latest_cli_version: Optional[str]
    marketplace_version: Optional[str]
    latest_marketplace_version: Optional[str]
    spicetify_exe: Optional[Path]
    userdata_dir: Path
    spotify: SpotifyInfo
    is_admin: bool
    uac_elevated: bool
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


def is_uac_enabled() -> bool:
    """Return True if Windows UAC (EnableLUA) is enabled."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "EnableLUA")
            return bool(val)
    except Exception:
        return True


def is_uac_elevated() -> bool:
    """Return True only when UAC is enabled AND this process was elevated to Administrator.

    When UAC (EnableLUA) is disabled system-wide, every normal app runs with an
    admin token, so we shouldn't falsely warn the user to relaunch as non-admin.
    """
    return is_running_as_admin() and is_uac_enabled()


def relaunch_as_normal_user() -> None:
    """Relaunch the current app without Administrator (UAC) elevation on Windows."""
    import sys

    windir = os.environ.get("WINDIR", r"C:\Windows")
    explorer_exe = os.path.join(windir, "explorer.exe")
    runas_exe = os.path.join(windir, "System32", "runas.exe")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    if getattr(sys, "frozen", False):
        exe_path = os.path.abspath(sys.executable)
        if os.path.isfile(explorer_exe):
            subprocess.Popen([explorer_exe, exe_path], close_fds=True)
            return
        if os.path.isfile(runas_exe):
            subprocess.Popen(
                [runas_exe, "/trustlevel:0x20000", f'"{exe_path}"'],
                creationflags=creationflags,
                close_fds=True,
            )
            return
        raise RuntimeError("Could not find explorer.exe or runas.exe to relaunch normally.")

    # Running from Python source
    script_path = os.path.abspath(sys.argv[0])
    python_exe = sys.executable
    if python_exe.lower().endswith("python.exe"):
        pythonw = python_exe[:-10] + "pythonw.exe"
        if os.path.isfile(pythonw):
            python_exe = pythonw
    if os.path.isfile(runas_exe):
        subprocess.Popen(
            [runas_exe, "/trustlevel:0x20000", f'"{python_exe}" "{script_path}"'],
            creationflags=creationflags,
            close_fds=True,
        )
        return
    raise RuntimeError("Could not find runas.exe to relaunch as a normal user.")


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


def _get_file_version(exe_path: Path) -> Optional[str]:
    """Read Windows PE file version string (e.g. '1.3.13.2972') without spawning a shell."""
    try:
        path_str = str(exe_path)
        size = ctypes.windll.version.GetFileVersionInfoSizeW(path_str, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(path_str, 0, size, buf):
            return None

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", ctypes.c_uint32),
                ("dwStrucVersion", ctypes.c_uint32),
                ("dwFileVersionMS", ctypes.c_uint32),
                ("dwFileVersionLS", ctypes.c_uint32),
                ("dwProductVersionMS", ctypes.c_uint32),
                ("dwProductVersionLS", ctypes.c_uint32),
                ("dwFileFlagsMask", ctypes.c_uint32),
                ("dwFileFlags", ctypes.c_uint32),
                ("dwFileOS", ctypes.c_uint32),
                ("dwFileType", ctypes.c_uint32),
                ("dwFileSubtype", ctypes.c_uint32),
                ("dwFileDateMS", ctypes.c_uint32),
                ("dwFileDateLS", ctypes.c_uint32),
            ]

        ptr = ctypes.POINTER(VS_FIXEDFILEINFO)()
        length = ctypes.c_uint(0)
        if not ctypes.windll.version.VerQueryValueW(
            buf, "\\", ctypes.byref(ptr), ctypes.byref(length)
        ):
            return None
        info = ptr.contents
        ms, ls = info.dwProductVersionMS, info.dwProductVersionLS
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return None


def _is_spicetify_applied_to_spotify(spotify_dir: Path) -> bool:
    """Check whether Spicetify + Marketplace patches are currently active in Spotify's Apps/xpui."""
    apps_dir = spotify_dir / "Apps"
    xpui_spa = apps_dir / "xpui.spa"
    xpui_dir = apps_dir / "xpui"
    xpui_index = xpui_dir / "index.html"
    spotify_exe = spotify_dir / "Spotify.exe"

    # When Spotify updates or is restored, xpui.spa returns and/or patched xpui files are wiped
    if xpui_spa.is_file() or not xpui_index.is_file():
        return False

    # Verify Spicetify helper + Marketplace app & extension files exist inside patched xpui
    if not (xpui_dir / "helper" / "spicetifyWrapper.js").is_file():
        return False
    has_marketplace = (
        (xpui_dir / "extensions" / "marketplace" / "extension.js").is_file()
        and (xpui_dir / "spicetify-routes-marketplace.js").is_file()
    )
    if not has_marketplace:
        return False

    # If Spotify.exe was updated after xpui/index.html was last patched, Spicetify needs reapply
    try:
        if spotify_exe.is_file():
            if spotify_exe.stat().st_mtime > xpui_index.stat().st_mtime + 60:
                return False
    except OSError:
        pass

    try:
        html = xpui_index.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return (
        ("spicetifyWrapper.js" in html or "Spicetify.Config" in html)
        and "marketplace" in html
    )


def _read_backup_spotify_version(userdata_dir: Path) -> Optional[str]:
    config_file = userdata_dir / "config-xpui.ini"
    if not config_file.is_file():
        return None
    try:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(config_file, encoding="utf-8")
        raw = parser.get("Backup", "version", fallback="").strip()
        if not raw:
            return None
        m = re.match(r"(\d+\.\d+\.\d+\.\d+)", raw)
        return m.group(1) if m else raw
    except Exception:
        return None


def detect_spotify() -> SpotifyInfo:
    app_data = Path(os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming"))
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))

    spotify_dir = app_data / "Spotify"
    spotify_exe = spotify_dir / "Spotify.exe"
    prefs_file = spotify_dir / "prefs"

    desktop_installed = spotify_exe.is_file()
    prefs_exists = prefs_file.is_file()
    version = _get_file_version(spotify_exe) if desktop_installed else None
    spicetify_applied = _is_spicetify_applied_to_spotify(spotify_dir) if desktop_installed else False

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
        version=version,
        spicetify_applied=spicetify_applied,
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
    backup_ver = _read_backup_spotify_version(userdata_dir) if cli_installed else None
    version_mismatch = bool(
        spotify.version and backup_ver and spotify.version != backup_ver
    )
    applied_to_spotify = spotify.spicetify_applied and not version_mismatch
    spotify_updated = version_mismatch

    if both_installed:
        cli_needs_update = _is_newer(latest_cli, cli_version)
        mp_needs_update = bool(marketplace_version and _is_newer(latest_mp, marketplace_version))
        if cli_needs_update or mp_needs_update:
            state = InstallState.UPDATE_AVAILABLE
        elif spotify.ready_for_spicetify and not applied_to_spotify:
            state = InstallState.NOT_APPLIED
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
        applied_to_spotify=applied_to_spotify,
        spotify_updated=spotify_updated,
        cli_version=cli_version,
        latest_cli_version=latest_cli,
        marketplace_version=marketplace_version,
        latest_marketplace_version=latest_mp,
        spicetify_exe=spicetify_exe,
        userdata_dir=userdata_dir,
        spotify=spotify,
        is_admin=is_running_as_admin(),
        uac_elevated=is_uac_elevated(),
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
    # Stop & remove background auto-updater first so it doesn't reinstall Spicetify
    if get_background_updater_status().installed or get_background_updater_status().running:
        uninstall_background_updater(log=log)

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


# ---------------------------------------------------------------------------
# Background Auto-Updater (Windows Startup + Silent Watcher)
# ---------------------------------------------------------------------------

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_VALUE = "SpicetifyUpdaterBackground"
BG_MUTEX_NAME = "Local\\SpicetifyUpdater_BackgroundWatcher"
BG_LOCAL_CHECK_INTERVAL = 20        # seconds — checks if Spotify wiped Spicetify
BG_REMOTE_CHECK_INTERVAL = 1800     # 30 minutes — checks GitHub for CLI/Marketplace updates
BG_ERROR_COOLDOWN = 300             # 5 minutes after an error before retrying
BG_MAX_LOG_BYTES = 256 * 1024


@dataclass
class BackgroundUpdaterStatus:
    installed: bool
    running: bool
    command: Optional[str]
    log_path: Path


def get_background_updater_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app_data) / "SpicetifyUpdater"


def _get_bg_pid_file() -> Path:
    return get_background_updater_dir() / "background.pid"


def _get_bg_log_file() -> Path:
    return get_background_updater_dir() / "background.log"


def _get_startup_command() -> Optional[str]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_REG_VALUE)
            return str(val).strip() if val else None
    except FileNotFoundError:
        return None
    except OSError:
        return None


def _find_background_processes() -> list[psutil.Process]:
    my_pid = os.getpid()
    found: list[psutil.Process] = []
    seen_pids: set[int] = set()

    pid_file = _get_bg_pid_file()
    if pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if pid != my_pid and psutil.pid_exists(pid):
                proc = psutil.Process(pid)
                cmdline = " ".join(proc.cmdline()).lower()
                if "--background" in cmdline:
                    found.append(proc)
                    seen_pids.add(pid)
        except Exception:
            pass

    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = proc.info.get("pid")
            if not pid or pid == my_pid or pid in seen_pids:
                continue
            name = (proc.info.get("name") or "").lower()
            if name not in ("spicetifyupdater.exe", "python.exe", "pythonw.exe"):
                continue
            cmdline_list = proc.info.get("cmdline") or []
            if "--background" not in cmdline_list:
                continue
            cmdline = " ".join(cmdline_list).lower()
            if "spicetifyupdater" in cmdline or "main.py" in cmdline:
                found.append(proc)
                seen_pids.add(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def get_background_updater_status() -> BackgroundUpdaterStatus:
    cmd = _get_startup_command()
    running = bool(_find_background_processes())
    return BackgroundUpdaterStatus(
        installed=bool(cmd),
        running=running,
        command=cmd,
        log_path=_get_bg_log_file(),
    )


def _stop_background_processes(log: Optional[LogCallback] = None) -> None:
    procs = _find_background_processes()
    if not procs:
        return
    if log:
        log("Stopping running background updater...")
    for proc in procs:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(procs, timeout=4)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _get_bg_pid_file().unlink(missing_ok=True)


def install_background_updater(log: Optional[LogCallback] = None) -> BackgroundUpdaterStatus:
    """Install SpicetifyUpdater in per-user Windows Startup (`--background`) and start it now."""
    import sys

    bg_dir = get_background_updater_dir()
    bg_dir.mkdir(parents=True, exist_ok=True)

    _stop_background_processes(log=log)

    if getattr(sys, "frozen", False):
        src_exe = Path(sys.executable).resolve()
        dst_exe = (bg_dir / "SpicetifyUpdater.exe").resolve()
        if src_exe != dst_exe:
            if log:
                log(f"Copying SpicetifyUpdater.exe to {dst_exe}...")
            last_err: Optional[Exception] = None
            for _ in range(5):
                try:
                    shutil.copy2(src_exe, dst_exe)
                    last_err = None
                    break
                except OSError as exc:
                    last_err = exc
                    time.sleep(0.4)
            if last_err:
                raise last_err
        launch_args = [str(dst_exe), "--background"]
        reg_cmd = f'"{dst_exe}" --background'
    else:
        script_path = Path(sys.argv[0]).resolve()
        python_exe = Path(sys.executable).resolve()
        if python_exe.name.lower() == "python.exe":
            pythonw = python_exe.with_name("pythonw.exe")
            if pythonw.is_file():
                python_exe = pythonw
        launch_args = [str(python_exe), str(script_path), "--background"]
        reg_cmd = f'"{python_exe}" "{script_path}" --background'

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        RUN_REG_PATH,
        0,
        winreg.KEY_READ | winreg.KEY_WRITE,
    ) as key:
        winreg.SetValueEx(key, RUN_REG_VALUE, 0, winreg.REG_SZ, reg_cmd)

    if log:
        log("Registered background auto-updater in Windows Startup.")

    flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    )
    subprocess.Popen(launch_args, creationflags=flags, close_fds=True)
    time.sleep(0.6)

    if log:
        log("Background auto-updater started.")
    return get_background_updater_status()


def uninstall_background_updater(log: Optional[LogCallback] = None) -> BackgroundUpdaterStatus:
    """Stop the background auto-updater and remove it from Windows Startup."""
    _stop_background_processes(log=log)
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_REG_PATH,
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        ) as key:
            try:
                winreg.DeleteValue(key, RUN_REG_VALUE)
                if log:
                    log("Removed background auto-updater from Windows Startup.")
            except FileNotFoundError:
                pass
    except OSError as exc:
        if log:
            log(f"Warning: could not update Windows Startup registry: {exc}")

    return get_background_updater_status()


def _bg_log(msg: str) -> None:
    log_file = _get_bg_log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if log_file.is_file() and log_file.stat().st_size > BG_MAX_LOG_BYTES:
            tail = log_file.read_text(encoding="utf-8", errors="ignore")[-BG_MAX_LOG_BYTES // 2 :]
            log_file.write_text(tail, encoding="utf-8")
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {msg}\n")
    except OSError:
        pass


def _run_background_cycle(check_remote: bool) -> bool:
    """Inspect Spicetify state once and auto-update / auto-repair if needed. Returns True if OK."""
    status = check_status(check_remote=check_remote)
    if not status.spotify.ready_for_spicetify:
        return True

    if status.state in (InstallState.UPDATE_AVAILABLE, InstallState.INCOMPLETE):
        _bg_log(f"Detected state={status.state.value}; running auto-update/install...")
        try:
            install_or_update_spicetify(close_spotify=True, repair=False, log=_bg_log)
            _bg_log("Auto-update/install succeeded.")
            return True
        except Exception as exc:
            _bg_log(f"Auto-update failed ({exc}); retrying with full repair...")
            install_or_update_spicetify(close_spotify=True, repair=True, log=_bg_log)
            _bg_log("Auto-repair succeeded.")
            return True

    if status.state == InstallState.NOT_APPLIED:
        _bg_log("Spicetify is missing from Spotify (likely after a Spotify update); waiting 5s...")
        time.sleep(5)
        try:
            reapply_spicetify(close_spotify=True, log=_bg_log)
            _bg_log("Auto-reapply succeeded.")
            return True
        except Exception as exc:
            _bg_log(f"Auto-reapply failed ({exc}); running full repair...")
            install_or_update_spicetify(close_spotify=True, repair=True, log=_bg_log)
            _bg_log("Auto-repair succeeded.")
            return True

    return True


def run_background_watcher(once: bool = False) -> int:
    """Silent background loop that auto-updates and auto-repairs Spicetify."""
    ERROR_ALREADY_EXISTS = 183
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, BG_MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)
        return 0

    pid_file = _get_bg_pid_file()
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass

    _bg_log(f"Background auto-updater started (pid={os.getpid()}, once={once}).")
    last_remote_check = 0.0
    cooldown_until = 0.0

    try:
        while True:
            now = time.monotonic()
            if now >= cooldown_until:
                need_remote = (now - last_remote_check) >= BG_REMOTE_CHECK_INTERVAL or last_remote_check == 0.0
                try:
                    _run_background_cycle(check_remote=need_remote)
                    if need_remote:
                        last_remote_check = time.monotonic()
                except Exception as exc:
                    _bg_log(f"[ERROR] Background cycle failed: {exc}")
                    cooldown_until = time.monotonic() + BG_ERROR_COOLDOWN
            if once:
                return 0
            time.sleep(BG_LOCAL_CHECK_INTERVAL)
    except KeyboardInterrupt:
        return 0
    finally:
        _bg_log("Background auto-updater stopped.")
        pid_file.unlink(missing_ok=True)
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)
