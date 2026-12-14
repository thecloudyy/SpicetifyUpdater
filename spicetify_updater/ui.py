"""Clean, user-friendly CustomTkinter UI for Spicetify Updater."""

from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image

from . import APP_NAME, SPICETIFY_DOCS_URL, SPOTIFY_DOWNLOAD_URL
from .core import (
    BackgroundUpdaterStatus,
    InstallState,
    SpicetifyStatus,
    check_status,
    get_background_updater_status,
    install_background_updater,
    install_or_update_spicetify,
    reapply_spicetify,
    relaunch_as_normal_user,
    restore_spotify,
    uninstall_background_updater,
    uninstall_spicetify,
)

# Color palette
BG_DARK = "#121214"
CARD_BG = "#1C1C20"
CARD_BORDER = "#2B2B32"
SUBTLE_BG = "#25252B"
SUBTLE_HOVER = "#32323A"
TEXT_PRIMARY = "#F4F4F6"
TEXT_MUTED = "#9E9EA8"

ACCENT_ORANGE = "#FF6B35"
ACCENT_ORANGE_HOVER = "#E85A25"
ACCENT_GREEN = "#1DB954"
ACCENT_GREEN_HOVER = "#179E46"
ACCENT_AMBER = "#F59E0B"
ACCENT_RED = "#E5484D"
ACCENT_RED_HOVER = "#C7363B"

WINDOW_WIDTH = 520


def get_asset_path(filename: str) -> Path:
    """Resolve bundled asset path for both source runs and PyInstaller onefile exe."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / filename


class SpicetifyUpdaterApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        self.title(APP_NAME)
        self.configure(fg_color=BG_DARK)
        self.resizable(False, False)

        self._status: Optional[SpicetifyStatus] = None
        self._bg_status: Optional[BackgroundUpdaterStatus] = None
        self._busy = False
        self._details_visible = False
        self._centered_once = False

        self._set_window_icon()
        self._build_ui()
        self._fit_window_height(center=True)

        # Start initial status check immediately
        self.after(80, self.refresh_status)

    def _set_window_icon(self) -> None:
        ico_path = get_asset_path("icon.ico")
        if ico_path.is_file():
            try:
                self.iconbitmap(str(ico_path))
            except Exception:
                pass

    def _fit_window_height(self, center: bool = False) -> None:
        """Resize window height dynamically to fit visible content cleanly at any DPI."""
        self.update_idletasks()
        scaling = ctk.ScalingTracker.get_window_scaling(self) or 1.0
        # container.winfo_reqheight() excludes its own outer pady=(20, 20)
        req_h = int(round(self.container.winfo_reqheight() / scaling)) + 44
        height = max(req_h, 300)

        if center or not self._centered_once:
            self._centered_once = True
            phys_w = int(round(WINDOW_WIDTH * scaling))
            phys_h = int(round(height * scaling))
            x = max((self.winfo_screenwidth() - phys_w) // 2, 0)
            y = max((self.winfo_screenheight() - phys_h) // 2, 0)
            self.geometry(f"{WINDOW_WIDTH}x{height}+{x}+{y}")
        else:
            x = self.winfo_x()
            y = self.winfo_y()
            self.geometry(f"{WINDOW_WIDTH}x{height}+{x}+{y}")

    def _build_ui(self) -> None:
        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.pack(fill="both", expand=True, padx=22, pady=20)

        # --- Header ---
        header = ctk.CTkFrame(self.container, fg_color="transparent")
        header.pack(fill="x", pady=(0, 16))

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.pack(side="left")

        icon_png = get_asset_path("icon64.png")
        if icon_png.is_file():
            try:
                self._icon_image = ctk.CTkImage(Image.open(icon_png), size=(36, 36))
                ctk.CTkLabel(brand, image=self._icon_image, text="").pack(
                    side="left", padx=(0, 10)
                )
            except Exception:
                pass

        ctk.CTkLabel(
            brand,
            text=APP_NAME,
            font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left", anchor="center")

        header_actions = ctk.CTkFrame(header, fg_color="transparent")
        header_actions.pack(side="right", anchor="center")

        self.docs_btn = ctk.CTkButton(
            header_actions,
            text="Docs",
            width=56,
            height=30,
            corner_radius=8,
            fg_color=SUBTLE_BG,
            hover_color=SUBTLE_HOVER,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=lambda: webbrowser.open(SPICETIFY_DOCS_URL),
        )
        self.docs_btn.pack(side="left", padx=(0, 6))

        self.refresh_btn = ctk.CTkButton(
            header_actions,
            text="Refresh",
            width=76,
            height=30,
            corner_radius=8,
            fg_color=SUBTLE_BG,
            hover_color=SUBTLE_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self.refresh_status,
        )
        self.refresh_btn.pack(side="left")

        # --- Main Unified Status Card ---
        self.card = ctk.CTkFrame(
            self.container,
            fg_color=CARD_BG,
            border_color=CARD_BORDER,
            border_width=1,
            corner_radius=14,
        )
        self.card.pack(fill="x")

        self.card_inner = ctk.CTkFrame(self.card, fg_color="transparent")
        self.card_inner.pack(fill="x", padx=20, pady=18)

        # Status badge + version row
        top_row = ctk.CTkFrame(self.card_inner, fg_color="transparent")
        top_row.pack(fill="x", pady=(0, 10))

        self.status_badge_frame = ctk.CTkFrame(
            top_row,
            corner_radius=10,
            fg_color=SUBTLE_BG,
        )
        self.status_badge_frame.pack(side="left")

        self.status_badge = ctk.CTkLabel(
            self.status_badge_frame,
            text="Checking...",
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
        )
        self.status_badge.pack(padx=12, pady=3)

        self.version_label = ctk.CTkLabel(
            top_row,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        )
        self.version_label.pack(side="right")

        # Friendly summary message
        self.summary_label = ctk.CTkLabel(
            self.card_inner,
            text="Checking Spicetify CLI, Marketplace, and Spotify...",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            text_color=TEXT_PRIMARY,
            justify="left",
            wraplength=420,
        )
        self.summary_label.pack(anchor="w", pady=(0, 12))

        # Compact status indicators (CLI, Marketplace, Spotify)
        pills = ctk.CTkFrame(self.card_inner, fg_color="#161619", corner_radius=10)
        pills.pack(fill="x", pady=(0, 14))

        pills_inner = ctk.CTkFrame(pills, fg_color="transparent")
        pills_inner.pack(fill="x", padx=12, pady=8)
        pills_inner.grid_columnconfigure((0, 1, 2), weight=1)

        self.cli_pill = ctk.CTkLabel(
            pills_inner,
            text="• CLI",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        )
        self.cli_pill.grid(row=0, column=0, sticky="w")

        self.mp_pill = ctk.CTkLabel(
            pills_inner,
            text="• Marketplace",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        )
        self.mp_pill.grid(row=0, column=1)

        self.spotify_pill = ctk.CTkLabel(
            pills_inner,
            text="• Spotify",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        )
        self.spotify_pill.grid(row=0, column=2, sticky="e")

        # Optional Spotify / Admin warning banner (hidden unless needed)
        self.warning_frame = ctk.CTkFrame(
            self.card_inner,
            fg_color="#2B1F14",
            border_color="#6B421D",
            border_width=1,
            corner_radius=10,
        )
        self.warning_label = ctk.CTkLabel(
            self.warning_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#FBBF24",
            justify="left",
            wraplength=400,
        )
        self.warning_label.pack(anchor="w", padx=12, pady=(8, 4))

        self.download_spotify_btn = ctk.CTkButton(
            self.warning_frame,
            text="Download Spotify Desktop",
            height=26,
            corner_radius=6,
            fg_color="#6B421D",
            hover_color="#855223",
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=lambda: webbrowser.open(SPOTIFY_DOWNLOAD_URL),
        )

        self.relaunch_normal_btn = ctk.CTkButton(
            self.warning_frame,
            text="Run as Normal User",
            height=26,
            corner_radius=6,
            fg_color="#6B421D",
            hover_color="#855223",
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._on_relaunch_normal_click,
        )

        # Big Primary Action Button
        self.primary_btn = ctk.CTkButton(
            self.card_inner,
            text="Install Spicetify",
            height=44,
            corner_radius=10,
            fg_color=ACCENT_ORANGE,
            hover_color=ACCENT_ORANGE_HOVER,
            text_color="#FFFFFF",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            command=self._on_primary_click,
        )
        self.primary_btn.pack(fill="x", pady=(2, 0))

        # Active-only progress area (hidden when idle — no idle bar or "Ready" text)
        self.progress_frame = ctk.CTkFrame(self.card_inner, fg_color="transparent")
        self.progress_bar = ctk.CTkProgressBar(
            self.progress_frame,
            height=6,
            corner_radius=3,
            fg_color="#2A2A32",
            progress_color=ACCENT_ORANGE,
        )
        self.progress_bar.pack(fill="x")

        self.progress_label = ctk.CTkLabel(
            self.progress_frame,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
        )
        self.progress_label.pack(anchor="w", pady=(6, 0))

        # Optional subtle error note (hidden unless a network/action error occurs)
        self.notice_label = ctk.CTkLabel(
            self.card_inner,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=ACCENT_AMBER,
            justify="left",
            wraplength=420,
        )

        # --- Secondary Actions Row ---
        secondary = ctk.CTkFrame(self.container, fg_color="transparent")
        secondary.pack(fill="x", pady=(14, 10))
        secondary.grid_columnconfigure((0, 1, 2), weight=1)

        self.repair_btn = ctk.CTkButton(
            secondary,
            text="Repair",
            height=34,
            corner_radius=9,
            fg_color=SUBTLE_BG,
            hover_color=SUBTLE_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._on_repair_click,
        )
        self.repair_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        self.restore_btn = ctk.CTkButton(
            secondary,
            text="Restore Spotify",
            height=34,
            corner_radius=9,
            fg_color=SUBTLE_BG,
            hover_color=SUBTLE_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._on_restore_click,
        )
        self.restore_btn.grid(row=0, column=1, sticky="ew", padx=5)

        self.uninstall_btn = ctk.CTkButton(
            secondary,
            text="Uninstall",
            height=34,
            corner_radius=9,
            fg_color=SUBTLE_BG,
            hover_color=ACCENT_RED_HOVER,
            text_color="#F87171",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._on_uninstall_click,
        )
        self.uninstall_btn.grid(row=0, column=2, sticky="ew", padx=(5, 0))

        # --- Background Auto-Updater Bar ---
        bg_card = ctk.CTkFrame(
            self.container,
            fg_color=CARD_BG,
            border_color=CARD_BORDER,
            border_width=1,
            corner_radius=12,
        )
        bg_card.pack(fill="x", pady=(0, 10))

        bg_inner = ctk.CTkFrame(bg_card, fg_color="transparent")
        bg_inner.pack(fill="x", padx=14, pady=10)

        bg_text_box = ctk.CTkFrame(bg_inner, fg_color="transparent")
        bg_text_box.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.bg_title_label = ctk.CTkLabel(
            bg_text_box,
            text="Background Auto-Updater",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        self.bg_title_label.pack(anchor="w")

        self.bg_desc_label = ctk.CTkLabel(
            bg_text_box,
            text="Auto-updates & repairs Spicetify when it's gone or outdated",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
        )
        self.bg_desc_label.pack(anchor="w")

        self.bg_toggle_btn = ctk.CTkButton(
            bg_inner,
            text="Install",
            width=92,
            height=30,
            corner_radius=8,
            fg_color=SUBTLE_BG,
            hover_color=SUBTLE_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_bg_toggle_click,
        )
        self.bg_toggle_btn.pack(side="right", anchor="center")

        # --- Options & Details Toggle ---
        footer = ctk.CTkFrame(self.container, fg_color="transparent")
        footer.pack(fill="x", pady=(2, 0))

        self.auto_spotify_var = ctk.BooleanVar(value=True)
        self.auto_spotify_chk = ctk.CTkCheckBox(
            footer,
            text="Auto-close & reopen Spotify",
            variable=self.auto_spotify_var,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
            fg_color=ACCENT_ORANGE,
            hover_color=ACCENT_ORANGE_HOVER,
            border_color="#44444E",
            checkbox_width=18,
            checkbox_height=18,
        )
        self.auto_spotify_chk.pack(side="left")

        self.details_btn = ctk.CTkButton(
            footer,
            text="Show Details ▾",
            width=96,
            height=26,
            fg_color="transparent",
            hover_color=SUBTLE_BG,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._toggle_details,
        )
        self.details_btn.pack(side="right")

        # --- Collapsible Activity Log ---
        self.log_box = ctk.CTkTextbox(
            self.container,
            height=150,
            corner_radius=10,
            fg_color="#0D0D0F",
            border_color=CARD_BORDER,
            border_width=1,
            text_color="#C8C8D0",
            font=ctk.CTkFont(family="Consolas", size=11),
            state="disabled",
        )

    def _show_progress(self, value: float, text: str) -> None:
        self.notice_label.pack_forget()
        if not self.progress_frame.winfo_ismapped():
            self.progress_frame.pack(fill="x", pady=(12, 0))
            self._fit_window_height()
        self.progress_bar.set(max(0.02, min(1.0, value)))
        self.progress_label.configure(text=text)

    def _hide_progress(self) -> None:
        if self.progress_frame.winfo_ismapped():
            self.progress_frame.pack_forget()
            self._fit_window_height()

    def _show_notice(self, text: Optional[str]) -> None:
        if text:
            self.notice_label.configure(text=text)
            if not self.notice_label.winfo_ismapped():
                self.notice_label.pack(anchor="w", pady=(10, 0))
                self._fit_window_height()
        elif self.notice_label.winfo_ismapped():
            self.notice_label.pack_forget()
            self._fit_window_height()

    def _toggle_details(self, force_open: bool = False) -> None:
        if force_open and self._details_visible:
            return
        self._details_visible = True if force_open else not self._details_visible
        if self._details_visible:
            self.log_box.pack(fill="x", pady=(10, 0))
            self.details_btn.configure(text="Hide Details ▴")
        else:
            self.log_box.pack_forget()
            self.details_btn.configure(text="Show Details ▾")
        self._fit_window_height()

    def _append_log(self, message: str) -> None:
        def _do() -> None:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", message + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.after(0, _do)

    def _set_progress(self, value: float, text: str) -> None:
        self.after(0, lambda: self._show_progress(value, text))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.primary_btn.configure(state=state)
        self.refresh_btn.configure(state=state)
        self.repair_btn.configure(state=state)
        self.restore_btn.configure(state=state)
        self.uninstall_btn.configure(state=state)
        self.bg_toggle_btn.configure(state=state)

    def refresh_status(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._hide_progress()
        self.refresh_btn.configure(text="Checking...")

        def worker() -> None:
            status = check_status(check_remote=True)
            bg_status = get_background_updater_status()
            self.after(0, lambda: self._apply_status(status, bg_status))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_status(
        self,
        status: SpicetifyStatus,
        bg_status: Optional[BackgroundUpdaterStatus] = None,
    ) -> None:
        self._status = status
        self._bg_status = bg_status or get_background_updater_status()
        self._hide_progress()
        self.refresh_btn.configure(text="Refresh")
        self._set_busy(False)
        self._update_bg_ui(self._bg_status)

        # Update component pills
        if status.cli_installed:
            self.cli_pill.configure(
                text=f"✓ CLI v{status.cli_version}",
                text_color=ACCENT_GREEN,
            )
        else:
            self.cli_pill.configure(text="✕ CLI", text_color="#F87171")

        if status.marketplace_installed and status.marketplace_registered:
            mp_ver = f" v{status.marketplace_version}" if status.marketplace_version else ""
            self.mp_pill.configure(text=f"✓ Marketplace{mp_ver}", text_color=ACCENT_GREEN)
        elif status.marketplace_installed:
            self.mp_pill.configure(text="! Marketplace", text_color=ACCENT_AMBER)
        else:
            self.mp_pill.configure(text="✕ Marketplace", text_color="#F87171")

        if status.spotify.ready_for_spicetify:
            if status.is_installed and not status.applied_to_spotify:
                self.spotify_pill.configure(text="! Needs Reapply", text_color=ACCENT_AMBER)
            else:
                self.spotify_pill.configure(text="✓ Spotify Desktop", text_color=ACCENT_GREEN)
        elif status.spotify.desktop_installed:
            self.spotify_pill.configure(text="! Open Spotify once", text_color=ACCENT_AMBER)
        elif status.spotify.store_installed:
            self.spotify_pill.configure(text="✕ MS Store Spotify", text_color="#F87171")
        else:
            self.spotify_pill.configure(text="✕ Spotify Missing", text_color="#F87171")

        # Spotify / Admin prerequisite warning banner
        warning_msg = None
        show_dl_btn = False
        show_relaunch_btn = False
        if not status.spotify.desktop_installed:
            if status.spotify.store_installed:
                warning_msg = (
                    "Microsoft Store Spotify detected. Per Spicetify docs, please uninstall it "
                    "and install the classic Desktop version instead."
                )
            else:
                warning_msg = (
                    "Spotify Desktop was not found. Install it and open it once before "
                    "installing Spicetify."
                )
            show_dl_btn = True
        elif not status.spotify.prefs_exists:
            warning_msg = (
                "Open Spotify at least once and sign in so it generates its config files "
                "before applying Spicetify."
            )
        elif status.uac_elevated:
            warning_msg = (
                "Running as Administrator. Spicetify docs recommend running normally "
                "(without admin) to avoid permission issues."
            )
            show_relaunch_btn = True

        if warning_msg:
            self.warning_label.configure(text=warning_msg)
            if show_dl_btn:
                if not self.download_spotify_btn.winfo_ismapped():
                    self.download_spotify_btn.pack(anchor="w", padx=12, pady=(0, 8))
            else:
                self.download_spotify_btn.pack_forget()
            if show_relaunch_btn:
                if not self.relaunch_normal_btn.winfo_ismapped():
                    self.relaunch_normal_btn.pack(anchor="w", padx=12, pady=(0, 8))
            else:
                self.relaunch_normal_btn.pack_forget()
            if not self.warning_frame.winfo_ismapped():
                self.warning_frame.pack(fill="x", pady=(0, 12), before=self.primary_btn)
        else:
            self.warning_frame.pack_forget()

        # Unified Status Card state
        latest_text = (
            f"Latest CLI v{status.latest_cli_version}" if status.latest_cli_version else ""
        )
        self.version_label.configure(text=latest_text)

        if status.state == InstallState.UP_TO_DATE:
            self.status_badge_frame.configure(fg_color="#143320")
            self.status_badge.configure(text="✓ Up to Date", text_color=ACCENT_GREEN)
            self.summary_label.configure(
                text="Spicetify (CLI + Marketplace) is installed, up to date, and active in Spotify."
            )
            self.primary_btn.configure(
                text="Reapply to Spotify",
                fg_color=ACCENT_GREEN,
                hover_color=ACCENT_GREEN_HOVER,
            )
        elif status.state == InstallState.NOT_APPLIED:
            self.status_badge_frame.configure(fg_color="#382510")
            self.status_badge.configure(text="! Not Applied to Spotify", text_color=ACCENT_AMBER)
            if status.spotify_updated:
                msg = (
                    "Spotify updated and removed Spicetify. "
                    "Click below to reapply Spicetify to Spotify."
                )
            else:
                msg = (
                    "Spicetify is installed, but is currently missing from Spotify "
                    "(e.g. after a Spotify update or restore). Click below to reapply it."
                )
            self.summary_label.configure(text=msg)
            self.primary_btn.configure(
                text="Reapply to Spotify",
                fg_color=ACCENT_ORANGE,
                hover_color=ACCENT_ORANGE_HOVER,
            )
        elif status.state == InstallState.UPDATE_AVAILABLE:
            self.status_badge_frame.configure(fg_color="#382510")
            self.status_badge.configure(text="↑ Update Available", text_color=ACCENT_AMBER)
            details = []
            if status.cli_update_available:
                details.append(f"CLI v{status.cli_version} → v{status.latest_cli_version}")
            if status.marketplace_update_available:
                details.append(
                    f"Marketplace v{status.marketplace_version} → v{status.latest_marketplace_version}"
                )
            detail_str = f" ({', '.join(details)})" if details else ""
            self.summary_label.configure(
                text=f"A newer Spicetify release is ready{detail_str}. "
                "Update both CLI and Marketplace in one click."
            )
            self.primary_btn.configure(
                text="Update Spicetify",
                fg_color=ACCENT_ORANGE,
                hover_color=ACCENT_ORANGE_HOVER,
            )
        elif status.state == InstallState.INCOMPLETE:
            self.status_badge_frame.configure(fg_color="#382510")
            self.status_badge.configure(text="! Incomplete Install", text_color=ACCENT_AMBER)
            if not status.cli_installed:
                missing = "Spicetify CLI is missing"
            elif not status.marketplace_installed:
                missing = "Spicetify Marketplace is missing"
            else:
                missing = "Marketplace is not enabled in Spicetify config"
            self.summary_label.configure(
                text=f"{missing}. Both CLI and Marketplace are required — "
                "click below to complete your Spicetify installation."
            )
            self.primary_btn.configure(
                text="Complete Spicetify Install",
                fg_color=ACCENT_ORANGE,
                hover_color=ACCENT_ORANGE_HOVER,
            )
        else:
            self.status_badge_frame.configure(fg_color="#2D1B1E")
            self.status_badge.configure(text="Not Installed", text_color="#F87171")
            self.summary_label.configure(
                text="Spicetify is not installed yet. Click below to install both "
                "Spicetify CLI and Marketplace together automatically."
            )
            self.primary_btn.configure(
                text="Install Spicetify",
                fg_color=ACCENT_ORANGE,
                hover_color=ACCENT_ORANGE_HOVER,
            )

        # Enable/disable secondary buttons cleanly based on local state
        has_any_spicetify = status.cli_installed or status.marketplace_installed
        self.restore_btn.configure(state="normal" if status.cli_installed else "disabled")
        self.uninstall_btn.configure(state="normal" if has_any_spicetify else "disabled")
        self.repair_btn.configure(
            state="normal" if status.spotify.ready_for_spicetify else "disabled"
        )

        self._show_notice(status.network_error)
        self._fit_window_height()
        self.after(30, self._fit_window_height)

    def _run_task(self, label: str, fn: Callable[[], None]) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._show_progress(0.05, label)
        self._append_log(f"--- {label} ---")

        def worker() -> None:
            error_msg: Optional[str] = None
            try:
                fn()
            except Exception as exc:
                error_msg = str(exc)
                self._append_log(f"[ERROR] {error_msg}")

            def finish() -> None:
                self._hide_progress()
                self._set_busy(False)
                if error_msg:
                    self._show_notice("Action failed — see details below.")
                    self._toggle_details(force_open=True)
                    messagebox.showerror(APP_NAME, error_msg)
                else:
                    self.refresh_status()

            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    def _on_primary_click(self) -> None:
        if not self._status:
            return
        close_sp = self.auto_spotify_var.get()

        if self._status.state in (InstallState.UP_TO_DATE, InstallState.NOT_APPLIED):
            self._run_task(
                "Reapplying Spicetify to Spotify...",
                lambda: reapply_spicetify(
                    close_spotify=close_sp,
                    log=self._append_log,
                    progress=self._set_progress,
                ),
            )
        else:
            action = (
                "Updating Spicetify (CLI + Marketplace)..."
                if self._status.state == InstallState.UPDATE_AVAILABLE
                else "Installing Spicetify (CLI + Marketplace)..."
            )
            self._run_task(
                action,
                lambda: install_or_update_spicetify(
                    close_spotify=close_sp,
                    repair=False,
                    log=self._append_log,
                    progress=self._set_progress,
                ),
            )

    def _on_repair_click(self) -> None:
        close_sp = self.auto_spotify_var.get()
        self._run_task(
            "Repairing Spicetify (CLI + Marketplace)...",
            lambda: install_or_update_spicetify(
                close_spotify=close_sp,
                repair=True,
                log=self._append_log,
                progress=self._set_progress,
            ),
        )

    def _on_restore_click(self) -> None:
        close_sp = self.auto_spotify_var.get()
        self._run_task(
            "Restoring original Spotify...",
            lambda: restore_spotify(
                close_spotify=close_sp,
                log=self._append_log,
                progress=self._set_progress,
            ),
        )

    def _on_uninstall_click(self) -> None:
        confirmed = messagebox.askyesno(
            "Uninstall Spicetify",
            "This will restore Spotify to its original state and completely remove "
            "Spicetify CLI, Marketplace, and your Spicetify configuration folders.\n\n"
            "Continue?",
        )
        if not confirmed:
            return
        close_sp = self.auto_spotify_var.get()
        self._run_task(
            "Uninstalling Spicetify...",
            lambda: uninstall_spicetify(
                close_spotify=close_sp,
                log=self._append_log,
                progress=self._set_progress,
            ),
        )


    def _update_bg_ui(self, bg: BackgroundUpdaterStatus) -> None:
        if bg.installed and bg.running:
            self.bg_title_label.configure(
                text="● Background Auto-Updater (Active)",
                text_color=ACCENT_GREEN,
            )
            self.bg_desc_label.configure(
                text="Watches in the background and auto-updates or repairs Spicetify"
            )
            self.bg_toggle_btn.configure(
                text="Remove",
                fg_color=SUBTLE_BG,
                hover_color=ACCENT_RED_HOVER,
                text_color="#F87171",
            )
        elif bg.installed:
            self.bg_title_label.configure(
                text="● Background Auto-Updater (Startup On)",
                text_color=ACCENT_AMBER,
            )
            self.bg_desc_label.configure(
                text="Starts with Windows — click Remove to disable"
            )
            self.bg_toggle_btn.configure(
                text="Remove",
                fg_color=SUBTLE_BG,
                hover_color=ACCENT_RED_HOVER,
                text_color="#F87171",
            )
        else:
            self.bg_title_label.configure(
                text="Background Auto-Updater",
                text_color=TEXT_PRIMARY,
            )
            self.bg_desc_label.configure(
                text="Auto-updates & repairs Spicetify when it's gone or outdated"
            )
            self.bg_toggle_btn.configure(
                text="Install",
                fg_color=SUBTLE_BG,
                hover_color=SUBTLE_HOVER,
                text_color=TEXT_PRIMARY,
            )

    def _on_bg_toggle_click(self) -> None:
        if self._bg_status and self._bg_status.installed:
            self._run_task(
                "Removing background auto-updater...",
                lambda: uninstall_background_updater(log=self._append_log),
            )
        else:
            self._run_task(
                "Installing background auto-updater...",
                lambda: install_background_updater(log=self._append_log),
            )

    def _on_relaunch_normal_click(self) -> None:
        try:
            relaunch_as_normal_user()
            self.destroy()
        except Exception as exc:
            messagebox.showerror(
                APP_NAME,
                f"Could not relaunch as a normal user:\n{exc}\n\n"
                "Please close this window and open Spicetify Updater normally.",
            )


def run_app() -> None:
    app = SpicetifyUpdaterApp()
    app.mainloop()
