"""
DODO — ui/control_panel.py
Main desktop window — teal dark theme, chat-first layout with icon sidebar.

Layout:
  ┌──────┬──────────────────────────────────┐
  │ Logo │  DODO  ● Online   [Model ▾]     │
  │  ⌂   │──────────────────────────────────│
  │  ◯   │                                  │
  │  ◇   │    Chat / Home / Memory content  │
  │  ⚙   │                                  │
  │      │──────────────────────────────────│
  │  ●   │  [📎][ Ask DODO anything... ][➤][🎤]│
  └──────┴──────────────────────────────────┘
"""

import os
import json
import time
import queue
import threading
import tkinter as tk
from tkinter import messagebox, filedialog
from typing import Optional
import customtkinter as ctk
from PIL import Image, ImageDraw
import pystray
import keyboard

from ui.widgets import PulsingOrb, ChatBubble, LogEntry, ToggleSwitch
from core.memory import load_config, get_user_name

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


# ── Teal palette ──────────────────────────────────────────────────────────────

BG          = "#0a0e14"
SIDEBAR     = "#0d1117"
SURFACE     = "#151b25"
SURFACE_ALT = "#1c2433"
ACCENT      = "#00d4aa"
ACCENT_SOFT = "#0d3d35"
TEXT        = "#e0e6f0"
MUTED       = "#5a6580"
DANGER      = "#ff4f7b"
GOLD        = "#ffd700"


class ControlPanel(ctk.CTk):
    """DODO's main desktop window — teal dark theme."""

    STATUS_LABELS = {
        "IDLE":        ("● IDLE",        ACCENT),
        "LISTENING":   ("◉ LISTENING",   "#00aaff"),
        "PROCESSING":  ("⟳ PROCESSING",  "#9b4fff"),
        "SPEAKING":    ("▷ SPEAKING",    "#00ffcc"),
        "CALIBRATING": ("◈ CALIBRATING", "#ffaa00"),
        "MIC_ERROR":   ("✕ MIC ERROR",   DANGER),
    }

    def __init__(self, command_queue: queue.Queue,
                 voice_engine=None, on_exit=None):
        super().__init__()

        self.command_queue = command_queue
        self.voice_engine  = voice_engine
        self.on_exit       = on_exit
        self._tray_icon    = None
        self._ui_queue: queue.Queue = queue.Queue()
        self._config       = load_config()
        self.user_name     = get_user_name()
        hotkey             = self._config.get("hotkey", "ctrl+alt+d")

        # ── Attachment state ───────────────────────────────────────────────────
        self._pending_attachment: Optional[str] = None
        self._attachment_frame: Optional[ctk.CTkFrame] = None

        # ── Model switcher state ───────────────────────────────────────────────
        self._model_btn: Optional[ctk.CTkButton] = None
        self._model_panel: Optional[ctk.CTkToplevel] = None
        self._current_model_id: Optional[str] = None

        # ── Window ────────────────────────────────────────────────────────────
        self.title("DODO")
        self.geometry("920x660")
        self.minsize(700, 500)
        self.configure(fg_color=BG)
        try:
            self.iconbitmap(self._get_icon_path())
        except Exception:
            pass
        try:
            keyboard.add_hotkey(hotkey, self._hotkey_show)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._minimize_to_tray)
        self._start_tray()

        # ── Build skeleton ────────────────────────────────────────────────────
        self._build_sidebar()
        self._content = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self._content.pack(side="left", fill="both", expand=True)

        # Refs to per-view widgets (cleared on view switch)
        self._chat_scroll  = None
        self._log_scroll   = None
        self._orb          = None
        self._hero_status  = None
        self._header_status= None
        self._input_box    = None
        self._mic_btn      = None

        # Persistent message buffers — survive tab switches
        self._chat_messages: list[tuple[str, str]] = []   # [(text, sender), ...]
        self._log_messages:  list[tuple[str, str]] = []   # [(action_type, text), ...]

        self._active_view = "chat"
        self._show_view("chat")
        self._poll_queue()

    # ══════════════════════════════════════════════════════════════════════════
    # SIDEBAR — slim 64 px icon rail
    # ══════════════════════════════════════════════════════════════════════════

    def _build_sidebar(self):
        sb = ctk.CTkFrame(self, width=64, fg_color=SIDEBAR, corner_radius=0)
        sb.pack(side="left", fill="y")
        sb.pack_propagate(False)

        # Logo
        ctk.CTkLabel(sb, text="◈", font=ctk.CTkFont("Segoe UI", 26),
                     text_color=ACCENT).pack(pady=(20, 28))

        # Nav icons
        self._nav_buttons = {}
        for key, icon in [("home", "⌂"), ("chat", "◯"), ("reminders", "⏰"), ("memory", "◇"), ("settings", "⚙")]:
            btn = ctk.CTkButton(
                sb, text=icon, width=42, height=42,
                font=ctk.CTkFont("Segoe UI", 18),
                fg_color="transparent", hover_color=SURFACE_ALT,
                text_color=MUTED, corner_radius=10,
                command=lambda v=key: self._show_view(v),
            )
            btn.pack(pady=3)
            self._nav_buttons[key] = btn

        # Status dot
        self._side_status = ctk.CTkLabel(
            sb, text="●", font=ctk.CTkFont("Segoe UI", 14), text_color=ACCENT
        )
        self._side_status.pack(side="bottom", pady=18)

    # ══════════════════════════════════════════════════════════════════════════
    # VIEW SWITCHING
    # ══════════════════════════════════════════════════════════════════════════

    def _clear_content(self):
        for w in self._content.winfo_children():
            w.destroy()
        # Invalidate refs to destroyed widgets
        self._chat_scroll = self._log_scroll = None
        self._orb = self._hero_status = self._header_status = None
        self._input_box = self._mic_btn = None
        self._attachment_frame = None
        self._model_btn = None

    def _show_view(self, view: str):
        self._active_view = view
        self._clear_content()
        for k, b in self._nav_buttons.items():
            b.configure(
                fg_color=ACCENT_SOFT if k == view else "transparent",
                text_color=ACCENT if k == view else MUTED,
            )
        builders = {
            "home": self._build_home, "chat": self._build_chat_view,
            "reminders": self._build_reminders,
            "memory": self._build_memory, "settings": self._build_settings,
        }
        builders.get(view, self._build_chat_view)()

    # ══════════════════════════════════════════════════════════════════════════
    # SHARED COMPONENTS
    # ══════════════════════════════════════════════════════════════════════════

    def _build_header(self, parent):
        hdr = ctk.CTkFrame(parent, fg_color=SIDEBAR, height=52, corner_radius=0)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(hdr, text="DODO", font=ctk.CTkFont("Consolas", 16, "bold"),
                     text_color=TEXT).pack(side="left", padx=(20, 8))
        self._header_status = ctk.CTkLabel(
            hdr, text="● Online", font=ctk.CTkFont("Segoe UI", 11), text_color=ACCENT
        )
        self._header_status.pack(side="left")

        # ── Model switcher button ──────────────────────────────────────────────
        model_label = self._get_current_model_label()
        self._model_btn = ctk.CTkButton(
            hdr,
            text=f"⬡ {model_label} ▾",
            width=180, height=30, corner_radius=8,
            fg_color=SURFACE_ALT, hover_color="#253040",
            text_color=TEXT, font=ctk.CTkFont("Segoe UI", 11),
            command=self._open_model_panel,
        )
        self._model_btn.pack(side="right", padx=20)

    def _get_current_model_label(self) -> str:
        """Return abbreviated current model name instantly (no blocking network probes)."""
        if self._current_model_id:
            return self._abbreviate_model(self._current_model_id)
        try:
            import core.model_manager as mm
            model_id = mm.get_cached_active_model_id()
            if model_id:
                self._current_model_id = model_id
                return self._abbreviate_model(model_id)
        except Exception:
            pass
        provider = self._config.get("ai_provider", "groq")
        fallbacks = {
            "groq": "gpt-oss-20b",
            "gemini": "gemini-3.1-flash-lite",
            "nvidia": "nemotron-3.5",
            "openai": "gpt-4o-mini",
            "anthropic": "claude-sonnet-4-5",
        }
        return fallbacks.get(provider, "gpt-oss-20b")

    @staticmethod
    def _abbreviate_model(model_id: str) -> str:
        """Shorten a model ID for header display (strip provider prefix)."""
        if not model_id:
            return "unknown"
        # e.g. "openai/gpt-oss-20b" → "gpt-oss-20b"
        if "/" in model_id:
            model_id = model_id.split("/")[-1]
        # Cap length
        if len(model_id) > 22:
            model_id = model_id[:20] + "…"
        return model_id

    def _open_model_panel(self):
        """Open floating model selector panel with capabilities & what you can do."""
        if self._model_panel and self._model_panel.winfo_exists():
            self._model_panel.destroy()
            self._model_panel = None
            return

        panel = ctk.CTkToplevel(self)
        panel.title("Available Models & Capabilities")
        panel.geometry("580x520")
        panel.resizable(False, True)
        panel.configure(fg_color=BG)
        panel.attributes("-topmost", True)
        self._model_panel = panel

        try:
            bx = max(20, self._model_btn.winfo_rootx() - 360)
            by = self._model_btn.winfo_rooty() + self._model_btn.winfo_height() + 4
            panel.geometry(f"+{bx}+{by}")
        except Exception:
            pass

        # Title row
        title_row = ctk.CTkFrame(panel, fg_color=SIDEBAR, height=44, corner_radius=0)
        title_row.pack(fill="x")
        title_row.pack_propagate(False)
        ctk.CTkLabel(
            title_row, text="Available Models",
            font=ctk.CTkFont("Consolas", 13, "bold"), text_color=ACCENT,
        ).pack(side="left", padx=16, pady=10)

        refresh_btn = ctk.CTkButton(
            title_row, text="↻ Probe Keys", width=100, height=28, corner_radius=6,
            fg_color=SURFACE_ALT, hover_color=ACCENT_SOFT, text_color=ACCENT,
            font=ctk.CTkFont("Segoe UI", 11),
            command=lambda: self._refresh_models(scroll_frame, status_lbl, cap_lbl),
        )
        refresh_btn.pack(side="right", padx=12, pady=8)

        # Active model capability banner ("What you can do with this model")
        cap_card = ctk.CTkFrame(panel, fg_color=SURFACE, corner_radius=10)
        cap_card.pack(fill="x", padx=12, pady=(10, 4))
        cap_lbl = ctk.CTkLabel(
            cap_card, text="", justify="left", anchor="w", wraplength=530,
            font=ctk.CTkFont("Segoe UI", 11), text_color=TEXT,
        )
        cap_lbl.pack(fill="x", padx=12, pady=8)

        # Status line
        status_lbl = ctk.CTkLabel(
            panel, text="Loading models…",
            font=ctk.CTkFont("Segoe UI", 10), text_color=MUTED,
        )
        status_lbl.pack(anchor="w", padx=16, pady=(4, 2))

        # Scrollable model list
        scroll_frame = ctk.CTkScrollableFrame(panel, fg_color="transparent")
        scroll_frame.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self._populate_model_list(scroll_frame, status_lbl, cap_lbl)

    def _populate_model_list(self, scroll_frame: ctk.CTkScrollableFrame,
                             status_lbl: ctk.CTkLabel,
                             cap_lbl: Optional[ctk.CTkLabel] = None):
        """Fill the model list and active-model capability guide from model_manager."""
        if not scroll_frame.winfo_exists():
            return
        for w in scroll_frame.winfo_children():
            w.destroy()

        try:
            import core.model_manager as mm
            models = mm.get_available_models()
            active_id = mm.get_cached_active_model_id() or self._current_model_id or ""
        except Exception as e:
            ctk.CTkLabel(scroll_frame, text=f"⚠ Could not load models: {e}",
                         text_color=DANGER, font=ctk.CTkFont("Segoe UI", 11)).pack(pady=20)
            if status_lbl.winfo_exists():
                status_lbl.configure(text="Error loading models")
            return

        if cap_lbl and cap_lbl.winfo_exists():
            if active_id:
                try:
                    guide = mm.get_model_usage_guide(active_id)
                    cap_lbl.configure(
                        text=f"Active: {self._abbreviate_model(active_id)}\n" + "\n".join(guide)
                    )
                except Exception:
                    cap_lbl.configure(text=f"Active: {active_id}")
            else:
                cap_lbl.configure(text="No active model — add an API key in Settings → AI Keys.")

        if not models:
            ctk.CTkLabel(scroll_frame, text="No models found. Add API keys in Settings → AI Keys.",
                         text_color=MUTED, font=ctk.CTkFont("Segoe UI", 12)).pack(pady=30)
            if status_lbl.winfo_exists():
                status_lbl.configure(text="0 models found")
            return

        providers = set(m.get("provider", "unknown") for m in models)
        if status_lbl.winfo_exists():
            status_lbl.configure(
                text=f"{len(models)} model(s) across {len(providers)} provider(s)  ·  Click any row to switch"
            )

        for model in models:
            mid   = model.get("id", "")
            prov  = model.get("provider", "?").upper()
            caps  = model.get("capabilities", [])
            lat   = model.get("latency_ms")
            desc  = model.get("description", "")
            is_active = (mid == active_id)

            row = ctk.CTkFrame(
                scroll_frame,
                fg_color=ACCENT_SOFT if is_active else SURFACE,
                corner_radius=8,
            )
            row.pack(fill="x", pady=3, padx=2)

            inner = ctk.CTkFrame(row, fg_color="transparent")
            inner.pack(fill="x", padx=12, pady=8)

            top_line = ctk.CTkFrame(inner, fg_color="transparent")
            top_line.pack(fill="x")

            if is_active:
                ctk.CTkLabel(top_line, text="●", text_color=ACCENT,
                             font=ctk.CTkFont("Segoe UI", 10)).pack(side="left", padx=(0, 4))

            badge = ctk.CTkLabel(
                top_line, text=prov, width=66, height=20, corner_radius=4,
                fg_color=SURFACE_ALT, text_color=ACCENT,
                font=ctk.CTkFont("Segoe UI", 9, "bold"),
            )
            badge.pack(side="left", padx=(0, 8))

            name_lbl = ctk.CTkLabel(
                top_line,
                text=self._abbreviate_model(mid),
                font=ctk.CTkFont("Segoe UI", 12, "bold" if is_active else "normal"),
                text_color=ACCENT if is_active else TEXT,
                anchor="w",
            )
            name_lbl.pack(side="left", fill="x", expand=True)

            cap_icons = []
            if "vision" in caps: cap_icons.append("👁️")
            if "tools"  in caps: cap_icons.append("🔧")
            if "fast"   in caps: cap_icons.append("⚡")
            if "smart"  in caps: cap_icons.append("🧠")
            if cap_icons:
                ctk.CTkLabel(top_line, text=" ".join(cap_icons),
                             font=ctk.CTkFont("Segoe UI", 11), text_color=TEXT).pack(side="left", padx=6)

            if lat:
                lat_text = f"{lat/1000:.1f}s" if lat >= 1000 else f"{lat}ms"
                ctk.CTkLabel(top_line, text=lat_text, width=48,
                             font=ctk.CTkFont("Segoe UI", 10), text_color=MUTED).pack(side="left", padx=4)

            sub_lbl = ctk.CTkLabel(
                inner,
                text=desc or "Chat",
                font=ctk.CTkFont("Segoe UI", 10),
                text_color=MUTED, anchor="w",
            )
            sub_lbl.pack(fill="x", padx=(4, 0), pady=(2, 0))

            def _select(model_id=mid):
                self._switch_model(model_id)

            for w in (row, inner, top_line, name_lbl, badge, sub_lbl):
                w.bind("<Button-1>", lambda e, fn=_select: fn())

    def _refresh_models(self, scroll_frame: ctk.CTkScrollableFrame,
                        status_lbl: ctk.CTkLabel,
                        cap_lbl: Optional[ctk.CTkLabel] = None):
        """Call discover_all_async and safely update UI when done."""
        if status_lbl.winfo_exists():
            status_lbl.configure(text="⟳ Probing live models across all keys…", text_color=ACCENT)
        try:
            import core.model_manager as mm
            def _done(_models):
                def _ui():
                    if scroll_frame.winfo_exists():
                        self._populate_model_list(scroll_frame, status_lbl, cap_lbl)
                    mid = mm.get_cached_active_model_id()
                    if mid:
                        self._current_model_id = mid
                        if self._model_btn and self._model_btn.winfo_exists():
                            self._model_btn.configure(text=f"⬡ {self._abbreviate_model(mid)} ▾")
                self.after(0, _ui)
            mm.discover_all_async(_done)
        except Exception as e:
            if status_lbl.winfo_exists():
                status_lbl.configure(text=f"Error: {e}", text_color=DANGER)

    def _switch_model(self, model_id: str):
        """Switch active model, close popup, and report capabilities in chat."""
        caps_line = ""
        guide_lines = []
        try:
            import core.model_manager as mm
            mm.switch_model(model_id)
            caps_line = mm.get_model_capabilities_text(model_id)
            guide_lines = mm.get_model_usage_guide(model_id)
        except Exception as e:
            print(f"[DODO] switch_model error: {e}")

        self._current_model_id = model_id
        self._config = load_config()
        try:
            if self._model_btn and self._model_btn.winfo_exists():
                self._model_btn.configure(text=f"⬡ {self._abbreviate_model(model_id)} ▾")
        except Exception:
            pass
        try:
            if self._model_panel and self._model_panel.winfo_exists():
                self._model_panel.destroy()
                self._model_panel = None
        except Exception:
            pass
        if caps_line:
            msg = f"Switched to {model_id}\n{caps_line}"
            if guide_lines:
                msg += "\n" + "\n".join(guide_lines)
            self.add_chat(msg, "dodo")
            self.add_log("system_command", f"Model: {self._abbreviate_model(model_id)}")

    def _build_input_bar(self, parent):
        """Build the bottom input bar with attachment chip support."""
        bar_container = ctk.CTkFrame(parent, fg_color=SIDEBAR, corner_radius=0)
        bar_container.pack(side="bottom", fill="x")

        # ── Attachment chip row (hidden by default) ───────────────────────────
        self._attachment_frame = ctk.CTkFrame(
            bar_container, fg_color="transparent", height=32
        )
        # Don't pack it yet — shown when file selected

        # ── Input row ─────────────────────────────────────────────────────────
        bar = ctk.CTkFrame(bar_container, fg_color="transparent", height=64)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=10)

        # 📎 Attachment button (leftmost)
        attach_btn = ctk.CTkButton(
            inner, text="📎", width=40, height=40, corner_radius=20,
            fg_color=SURFACE_ALT, hover_color=ACCENT_SOFT,
            text_color=ACCENT, font=ctk.CTkFont("Segoe UI", 16),
            command=self._on_attach_click,
        )
        attach_btn.pack(side="left", padx=(0, 6))

        self._input_box = ctk.CTkTextbox(
            inner, height=40, width=200,
            fg_color=SURFACE, border_color=SURFACE_ALT, border_width=1,
            text_color=TEXT, font=ctk.CTkFont("Segoe UI", 13),
            corner_radius=12, wrap="word",
        )
        self._input_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        # Enter sends, Shift+Enter makes new line
        self._input_box.bind("<Return>", self._on_enter_key)
        self._input_box.bind("<Shift-Return>", self._on_shift_enter)

        ctk.CTkButton(
            inner, text="➤", width=40, height=40, corner_radius=20,
            fg_color=ACCENT, hover_color="#00b894",
            text_color=BG, font=ctk.CTkFont("Segoe UI", 16, "bold"),
            command=self._on_text_submit,
        ).pack(side="left", padx=(0, 6))

        self._mic_btn = ctk.CTkButton(
            inner, text="🎤", width=40, height=40, corner_radius=20,
            fg_color=SURFACE_ALT, hover_color="#253040",
            text_color=ACCENT, font=ctk.CTkFont("Segoe UI", 16),
            command=self._on_mic_btn_click,
        )
        self._mic_btn.pack(side="left", padx=(0, 6))

        self._cam_btn = ctk.CTkButton(
            inner, text="📷", width=40, height=40, corner_radius=20,
            fg_color=SURFACE_ALT, hover_color="#253040",
            text_color=ACCENT, font=ctk.CTkFont("Segoe UI", 16),
            command=lambda: self._inject_command("look through my camera and recognize objects"),
        )
        self._cam_btn.pack(side="left", padx=(0, 6))

        self._ss_btn = ctk.CTkButton(
            inner, text="📸", width=40, height=40, corner_radius=20,
            fg_color=SURFACE_ALT, hover_color="#253040",
            text_color=ACCENT, font=ctk.CTkFont("Segoe UI", 16),
            command=self._show_screenshot_hud,
        )
        self._ss_btn.pack(side="left")

    # ══════════════════════════════════════════════════════════════════════════
    # FILE ATTACHMENT
    # ══════════════════════════════════════════════════════════════════════════

    def _on_attach_click(self):
        """Open file dialog to pick an attachment."""
        path = filedialog.askopenfilename(
            parent=self,
            title="Attach a file",
            filetypes=[
                ("All supported", "*.pdf *.docx *.txt *.md *.py *.js *.csv *.json *.xml *.html *.jpg *.jpeg *.png *.gif *.webp *.bmp"),
                ("PDF files",     "*.pdf"),
                ("Word documents","*.docx"),
                ("Images",        "*.jpg *.jpeg *.png *.gif *.webp *.bmp"),
                ("Text files",    "*.txt *.md *.py *.js *.csv *.json *.xml *.html"),
                ("All files",     "*.*"),
            ],
        )
        if not path:
            return
        self._pending_attachment = path
        self._show_attachment_chip(path)

    def _show_attachment_chip(self, path: str):
        """Display a teal chip above the input box showing the selected file."""
        if not self._attachment_frame:
            return
        # Clear old chip content
        for w in self._attachment_frame.winfo_children():
            w.destroy()

        filename = os.path.basename(path)
        # Determine icon
        try:
            import skills.file_reader as fr
            icon = fr.get_file_icon(path)
        except Exception:
            icon = "📎"

        chip = ctk.CTkFrame(
            self._attachment_frame,
            fg_color=ACCENT_SOFT, corner_radius=8,
            border_color=ACCENT, border_width=1,
        )
        chip.pack(side="left", padx=(16, 0), pady=4)

        ctk.CTkLabel(
            chip, text=f"{icon} {filename}",
            font=ctk.CTkFont("Segoe UI", 11), text_color=ACCENT,
        ).pack(side="left", padx=(10, 4), pady=4)

        ctk.CTkButton(
            chip, text="✕", width=20, height=20, corner_radius=10,
            fg_color="transparent", hover_color=DANGER,
            text_color=MUTED, font=ctk.CTkFont("Segoe UI", 10, "bold"),
            command=self._clear_attachment,
        ).pack(side="left", padx=(0, 6), pady=4)

        # Show the chip row
        self._attachment_frame.pack(fill="x", before=self._attachment_frame.master.winfo_children()[-1])

    def _clear_attachment(self):
        """Remove the pending attachment."""
        self._pending_attachment = None
        if self._attachment_frame:
            self._attachment_frame.pack_forget()
            for w in self._attachment_frame.winfo_children():
                w.destroy()

    # ══════════════════════════════════════════════════════════════════════════
    # HOME VIEW — orb + greeting + quick actions
    # ══════════════════════════════════════════════════════════════════════════

    def _build_home(self):
        self._build_header(self._content)

        body = ctk.CTkScrollableFrame(self._content, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=20)

        # Greeting
        ctk.CTkLabel(body, text="GOOD TO SEE YOU", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(body, text=f"What should we do, {self.user_name}?",
                     font=ctk.CTkFont("Segoe UI", 26, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(4, 0))
        ctk.CTkLabel(body, text="Speak naturally or choose a quick action.",
                     font=ctk.CTkFont("Segoe UI", 12),
                     text_color=MUTED).pack(anchor="w", pady=(4, 24))

        # Orb hero card
        orb_card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=14)
        orb_card.pack(fill="x", pady=(0, 20))
        orb_inner = ctk.CTkFrame(orb_card, fg_color="transparent")
        orb_inner.pack(fill="x", padx=22, pady=18)

        self._orb = PulsingOrb(orb_inner, size=120, bg=SURFACE)
        self._orb.pack(side="left", padx=(0, 22))

        info = ctk.CTkFrame(orb_inner, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        self._hero_status = ctk.CTkLabel(
            info, text="● IDLE", font=ctk.CTkFont("Consolas", 18, "bold"), text_color=ACCENT
        )
        self._hero_status.pack(anchor="w")
        ctk.CTkLabel(info, text="DODO is ready for your next move.",
                     font=ctk.CTkFont("Segoe UI", 12), text_color=MUTED
        ).pack(anchor="w", pady=(4, 0))
        ctk.CTkButton(
            info, text="Start listening", width=140, height=36, corner_radius=18,
            fg_color=ACCENT, hover_color="#00b894", text_color=BG,
            font=ctk.CTkFont("Segoe UI", 12, "bold"), command=self._on_mic_btn_click,
        ).pack(anchor="w", pady=(14, 0))

        # Quick actions
        ctk.CTkLabel(body, text="QUICK ACTIONS", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", pady=(0, 8))
        qa = ctk.CTkFrame(body, fg_color="transparent")
        qa.pack(fill="x")
        actions = [
            ("📸  Screenshot", self._show_screenshot_hud),
            ("🔍  Detect Objects", lambda: self._inject_command("recognize objects in camera")),
            ("🎥  Live Camera", lambda: self._inject_command("show camera preview")),
            ("🔋  Battery", lambda: self._inject_command("battery status")),
            ("🔒  Lock", lambda: self._inject_command("lock screen"))
        ]
        for label, cmd_fn in actions:
            ctk.CTkButton(
                qa, text=label, width=130, height=38, corner_radius=10,
                fg_color=SURFACE, hover_color=SURFACE_ALT,
                text_color=TEXT, font=ctk.CTkFont("Segoe UI", 11),
                command=cmd_fn,
            ).pack(side="left", padx=(0, 8))

        self._build_input_bar(self._content)

    # ══════════════════════════════════════════════════════════════════════════
    # CHAT VIEW — default, full-height conversation
    # ══════════════════════════════════════════════════════════════════════════

    def _build_chat_view(self):
        self._build_header(self._content)

        # Chat area
        self._chat_scroll = ctk.CTkScrollableFrame(
            self._content, fg_color=BG, corner_radius=0
        )
        self._chat_scroll.pack(fill="both", expand=True, padx=12, pady=(8, 0))

        # Restore buffered chat messages
        for text, sender in self._chat_messages:
            bubble = ChatBubble(self._chat_scroll, text, sender)
            bubble.pack(fill="x", padx=(80, 6) if sender == "user" else (6, 80), pady=4)
        self.after(50, lambda: self._safe_scroll(self._chat_scroll))

        # Activity log strip
        log_strip = ctk.CTkFrame(self._content, fg_color=SURFACE, height=75, corner_radius=0)
        log_strip.pack(fill="x")
        log_strip.pack_propagate(False)
        ctk.CTkLabel(log_strip, text="ACTIVITY", font=ctk.CTkFont("Consolas", 9, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=16, pady=(6, 0))
        self._log_scroll = ctk.CTkScrollableFrame(log_strip, fg_color="transparent", height=36)
        self._log_scroll.pack(fill="both", expand=True, padx=8, pady=(2, 4))

        # Restore buffered log messages
        for action_type, text in self._log_messages:
            entry = LogEntry(self._log_scroll, action_type, text)
            entry.pack(fill="x", padx=4, pady=2)
        self.after(50, lambda: self._safe_scroll(self._log_scroll))

        self._build_input_bar(self._content)

    # ══════════════════════════════════════════════════════════════════════════
    # MEMORY VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def _build_memory(self):
        self._build_header(self._content)
        body = ctk.CTkScrollableFrame(self._content, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=20)

        ctk.CTkLabel(body, text="PERSONAL CONTEXT", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(body, text="What DODO remembers",
                     font=ctk.CTkFont("Segoe UI", 22, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(4, 16))

        try:
            from core.memory import load_facts
            facts = load_facts()
        except Exception:
            facts = []

        if not facts:
            ctk.CTkLabel(body, text="No facts stored yet. Tell DODO something to remember!",
                         text_color=MUTED, font=ctk.CTkFont("Segoe UI", 13)).pack(pady=30)
        else:
            for fact in facts:
                row = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=10)
                row.pack(fill="x", pady=3)
                ctk.CTkLabel(row, text="◇", text_color=ACCENT,
                             font=ctk.CTkFont("Segoe UI", 16)).pack(side="left", padx=(14, 8), pady=10)
                ctk.CTkLabel(row, text=fact, text_color=TEXT, justify="left", anchor="w",
                             wraplength=600, font=ctk.CTkFont("Segoe UI", 12)
                ).pack(side="left", fill="x", expand=True, padx=(0, 14), pady=10)

        self._build_input_bar(self._content)

    # ══════════════════════════════════════════════════════════════════════════
    # REMINDERS VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def _build_reminders(self):
        self._build_header(self._content)
        body = ctk.CTkScrollableFrame(self._content, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=20)

        # Title & Subtitle
        ctk.CTkLabel(body, text="TIME & PRODUCTIVITY", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=ACCENT).pack(anchor="w")

        top_row = ctk.CTkFrame(body, fg_color="transparent")
        top_row.pack(fill="x", pady=(4, 14))

        ctk.CTkLabel(top_row, text="Reminders & Timers",
                     font=ctk.CTkFont("Segoe UI", 22, "bold"),
                     text_color=TEXT).pack(side="left")

        # Filter buttons on the right
        filter_frame = ctk.CTkFrame(top_row, fg_color="transparent")
        filter_frame.pack(side="right")

        current_filter = getattr(self, "_reminder_filter", "pending")
        for f_key, f_lbl in [("pending", "Pending"), ("today", "Today"), ("completed", "Completed"), ("all", "All")]:
            is_active = (current_filter == f_key)
            btn = ctk.CTkButton(
                filter_frame, text=f_lbl, width=70, height=28, corner_radius=14,
                font=ctk.CTkFont("Segoe UI", 11, "bold" if is_active else "normal"),
                fg_color=ACCENT if is_active else SURFACE,
                text_color=BG if is_active else MUTED,
                hover_color="#00b894" if is_active else SURFACE_ALT,
                command=lambda k=f_key: self._set_reminder_filter(k),
            )
            btn.pack(side="left", padx=3)

        # ── Quick Add Reminder Card ──
        add_card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=12)
        add_card.pack(fill="x", pady=(0, 18), padx=2)

        add_inner = ctk.CTkFrame(add_card, fg_color="transparent")
        add_inner.pack(fill="x", padx=16, pady=14)

        ctk.CTkLabel(add_inner, text="➕  ADD NEW REMINDER", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=ACCENT).pack(anchor="w", pady=(0, 8))

        # Task Text Input
        self._rem_text_entry = ctk.CTkEntry(
            add_inner, placeholder_text="What do you want DODO to remind you about? (e.g. Drink water, Call mom, Meeting)",
            height=38, fg_color=SURFACE_ALT, border_color="#253040", border_width=1,
            text_color=TEXT, font=ctk.CTkFont("Segoe UI", 13), corner_radius=8
        )
        self._rem_text_entry.pack(fill="x", pady=(0, 10))

        # Config Row: Time Presets, Custom Time, Priority, Repeat, Submit
        opts_row = ctk.CTkFrame(add_inner, fg_color="transparent")
        opts_row.pack(fill="x")

        # Time entry
        self._rem_time_entry = ctk.CTkEntry(
            opts_row, placeholder_text="Time (e.g. 15m, 5pm, tomorrow 9am)",
            width=210, height=34, fg_color=SURFACE_ALT, border_color="#253040", border_width=1,
            text_color=TEXT, font=ctk.CTkFont("Segoe UI", 12), corner_radius=8
        )
        self._rem_time_entry.insert(0, "15m")
        self._rem_time_entry.pack(side="left", padx=(0, 8))

        # Quick preset buttons
        for preset_label, preset_val in [("+10m", "10m"), ("+30m", "30m"), ("+1h", "1 hour"), ("Tomorrow", "tomorrow 9am")]:
            ctk.CTkButton(
                opts_row, text=preset_label, width=54, height=32, corner_radius=8,
                fg_color=SURFACE_ALT, hover_color="#2a3548", text_color=TEXT,
                font=ctk.CTkFont("Segoe UI", 11),
                command=lambda val=preset_val: self._apply_time_preset(val)
            ).pack(side="left", padx=(0, 4))

        # Priority option
        self._rem_prio_menu = ctk.CTkOptionMenu(
            opts_row, values=["Normal", "Urgent", "Low"], width=95, height=34,
            corner_radius=8, fg_color=SURFACE_ALT, button_color="#2a3548",
            button_hover_color=ACCENT, text_color=TEXT, font=ctk.CTkFont("Segoe UI", 11)
        )
        self._rem_prio_menu.set("Normal")
        self._rem_prio_menu.pack(side="left", padx=(6, 6))

        # Repeat option
        self._rem_repeat_menu = ctk.CTkOptionMenu(
            opts_row, values=["None", "Daily", "Weekdays", "Weekly", "Hourly"], width=105, height=34,
            corner_radius=8, fg_color=SURFACE_ALT, button_color="#2a3548",
            button_hover_color=ACCENT, text_color=TEXT, font=ctk.CTkFont("Segoe UI", 11)
        )
        self._rem_repeat_menu.set("None")
        self._rem_repeat_menu.pack(side="left", padx=(0, 8))

        # Add button
        ctk.CTkButton(
            opts_row, text="Add Reminder", width=120, height=34, corner_radius=8,
            fg_color=ACCENT, hover_color="#00b894", text_color=BG,
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=self._on_add_reminder_clicked,
        ).pack(side="right")

        # Status feedback label
        self._rem_status_lbl = ctk.CTkLabel(
            add_inner, text="", font=ctk.CTkFont("Segoe UI", 11), text_color=ACCENT
        )
        self._rem_status_lbl.pack(anchor="w", pady=(4, 0))

        # ── Reminders List ──
        try:
            import skills.reminders as rm
            items = rm.get_reminders(current_filter)
        except Exception:
            items = []

        if not items:
            empty_box = ctk.CTkFrame(body, fg_color="transparent")
            empty_box.pack(fill="x", pady=30)
            ctk.CTkLabel(empty_box, text="✨", font=ctk.CTkFont("Segoe UI", 32)).pack()
            ctk.CTkLabel(empty_box, text=f"No {current_filter} reminders.",
                         font=ctk.CTkFont("Segoe UI", 15, "bold"), text_color=TEXT).pack(pady=(6, 2))
            ctk.CTkLabel(empty_box, text="Create a reminder above or simply speak to DODO!",
                         font=ctk.CTkFont("Segoe UI", 12), text_color=MUTED).pack()
        else:
            for r in items:
                r_id = r.get("id")
                r_text = r.get("text", "")
                r_due = r.get("due", "")
                r_priority = r.get("priority", "normal")
                r_repeat = r.get("repeat", "none")
                is_done = r.get("done", False)

                card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=10)
                card.pack(fill="x", pady=4, padx=2)

                row = ctk.CTkFrame(card, fg_color="transparent")
                row.pack(fill="x", padx=14, pady=10)

                # Priority indicator dot
                dot_color = DANGER if r_priority in ("urgent", "high") else (ACCENT if r_priority == "normal" else "#00aaff")
                ctk.CTkLabel(row, text="●", text_color=dot_color, font=ctk.CTkFont("Segoe UI", 14)).pack(side="left", padx=(0, 8))

                # Text and time subframe
                text_col = ctk.CTkFrame(row, fg_color="transparent")
                text_col.pack(side="left", fill="x", expand=True)

                title_font = ctk.CTkFont("Segoe UI", 13, "overstrike" if is_done else "bold")
                title_color = MUTED if is_done else TEXT
                ctk.CTkLabel(text_col, text=r_text, font=title_font, text_color=title_color, anchor="w", justify="left").pack(anchor="w")

                # Format time string
                try:
                    from skills.reminders import format_time_relative
                    from datetime import datetime
                    dt = datetime.fromisoformat(r_due)
                    rel_time = format_time_relative(dt)
                    sub_info = f"{rel_time} ({dt.strftime('%b %d, %I:%M %p')})"
                except Exception:
                    sub_info = r_due

                if r_repeat != "none":
                    sub_info += f"  •  🔁 {r_repeat.capitalize()}"
                if r_priority in ("urgent", "high"):
                    sub_info += "  •  🔴 Urgent"

                ctk.CTkLabel(text_col, text=sub_info, font=ctk.CTkFont("Segoe UI", 10), text_color=MUTED, anchor="w").pack(anchor="w", pady=(2, 0))

                # Action buttons
                btn_box = ctk.CTkFrame(row, fg_color="transparent")
                btn_box.pack(side="right")

                if not is_done:
                    # Complete button
                    ctk.CTkButton(
                        btn_box, text="✓ Done", width=62, height=28, corner_radius=6,
                        fg_color=ACCENT_SOFT, hover_color=ACCENT, text_color=ACCENT,
                        font=ctk.CTkFont("Segoe UI", 11, "bold"),
                        command=lambda rid=r_id: self._complete_reminder(rid),
                    ).pack(side="left", padx=3)

                    # Snooze button
                    ctk.CTkButton(
                        btn_box, text="💤 +10m", width=64, height=28, corner_radius=6,
                        fg_color=SURFACE_ALT, hover_color="#2a3548", text_color=TEXT,
                        font=ctk.CTkFont("Segoe UI", 11),
                        command=lambda rid=r_id: self._snooze_reminder(rid, 10),
                    ).pack(side="left", padx=3)

                # Delete / Cancel button
                ctk.CTkButton(
                    btn_box, text="✕", width=32, height=28, corner_radius=6,
                    fg_color="transparent", hover_color=DANGER, text_color=MUTED,
                    font=ctk.CTkFont("Segoe UI", 12),
                    command=lambda rid=r_id: self._delete_reminder(rid),
                ).pack(side="left", padx=3)

        # Clear completed button if on completed/all tab
        if current_filter in ("completed", "all"):
            bot_actions = ctk.CTkFrame(body, fg_color="transparent")
            bot_actions.pack(fill="x", pady=15)
            ctk.CTkButton(
                bot_actions, text="Clear Completed Reminders", width=190, height=30,
                corner_radius=8, fg_color=SURFACE, hover_color=DANGER, text_color=MUTED,
                font=ctk.CTkFont("Segoe UI", 11),
                command=self._clear_completed_reminders
            ).pack(side="right")

        self._build_input_bar(self._content)

    def _apply_time_preset(self, val: str):
        if hasattr(self, "_rem_time_entry") and self._rem_time_entry:
            self._rem_time_entry.delete(0, "end")
            self._rem_time_entry.insert(0, val)

    def _set_reminder_filter(self, f_key: str):
        self._reminder_filter = f_key
        self._show_view("reminders")

    def _on_add_reminder_clicked(self):
        text = self._rem_text_entry.get().strip() if self._rem_text_entry else ""
        if not text:
            if hasattr(self, "_rem_status_lbl"):
                self._rem_status_lbl.configure(text="Please enter a reminder description.", text_color=DANGER)
            return

        time_val = self._rem_time_entry.get().strip() if self._rem_time_entry else "5m"
        prio_val = self._rem_prio_menu.get().lower() if self._rem_prio_menu else "normal"
        if "urgent" in prio_val:
            prio_val = "urgent"
        repeat_val = self._rem_repeat_menu.get().lower() if self._rem_repeat_menu else "none"

        try:
            import skills.reminders as rm
            rm.set_reminder(text=text, minutes=time_val, priority=prio_val, repeat=repeat_val)
            self._show_view("reminders")
        except Exception as e:
            if hasattr(self, "_rem_status_lbl"):
                self._rem_status_lbl.configure(text=f"Error: {e}", text_color=DANGER)

    def _complete_reminder(self, reminder_id: int):
        try:
            import skills.reminders as rm
            rm.complete_reminder(reminder_id)
            self._show_view("reminders")
        except Exception:
            pass

    def _snooze_reminder(self, reminder_id: int, minutes: int = 10):
        try:
            import skills.reminders as rm
            rm.snooze_reminder(reminder_id, minutes)
            self._show_view("reminders")
        except Exception:
            pass

    def _delete_reminder(self, reminder_id: int):
        try:
            import skills.reminders as rm
            rm.cancel_reminder(reminder_id)
            self._show_view("reminders")
        except Exception:
            pass

    def _clear_completed_reminders(self):
        try:
            import skills.reminders as rm
            rm.clear_reminders("completed")
            self._show_view("reminders")
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════════════════
    # SETTINGS VIEW
    # ══════════════════════════════════════════════════════════════════════════

    def _build_settings(self):
        self._build_header(self._content)
        body = ctk.CTkScrollableFrame(self._content, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=30, pady=20)

        ctk.CTkLabel(body, text="CONTROL ROOM", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=ACCENT).pack(anchor="w")
        ctk.CTkLabel(body, text="Settings", font=ctk.CTkFont("Segoe UI", 22, "bold"),
                     text_color=TEXT).pack(anchor="w", pady=(4, 16))

        # ── General card ──────────────────────────────────────────────────────
        card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=14)
        card.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(card, text="GENERAL", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(14, 8))
        self._s_name  = self._settings_entry(card, "Your name",  self._config.get("user_name", ""))
        self._s_wake  = self._settings_entry(card, "Wake word",  self._config.get("wake_word", "dodo"))
        self._s_hotkey= self._settings_entry(card, "Hotkey",     self._config.get("hotkey", "ctrl+alt+d"))

        tog = ctk.CTkFrame(card, fg_color="transparent")
        tog.pack(fill="x", padx=18, pady=(6, 14))
        self._tog_mic = ToggleSwitch(tog, "Microphone",
                                     self._config.get("mic_enabled", True), self._on_mic_toggle)
        self._tog_mic.pack(side="left", padx=(0, 28))
        self._tog_online = ToggleSwitch(tog, "Online mode",
                                        self._config.get("online_mode", True), self._on_online_toggle)
        self._tog_online.pack(side="left")

        # ── AI Model card ─────────────────────────────────────────────────────
        ai = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=14)
        ai.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(ai, text="AI MODEL", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(14, 8))

        prov = ctk.CTkFrame(ai, fg_color="transparent")
        prov.pack(fill="x", padx=18, pady=(0, 8))
        self._provider_var = tk.StringVar(value=self._config.get("ai_provider", "groq"))
        ctk.CTkRadioButton(prov, text="Gemini (Google)", variable=self._provider_var,
                           value="gemini", text_color=TEXT, fg_color=ACCENT,
                           hover_color=ACCENT).pack(side="left", padx=(0, 16))
        ctk.CTkRadioButton(prov, text="Groq", variable=self._provider_var,
                           value="groq", text_color=TEXT, fg_color=ACCENT,
                           hover_color=ACCENT).pack(side="left", padx=(0, 16))
        ctk.CTkRadioButton(prov, text="NVIDIA (Kimi K3)", variable=self._provider_var,
                           value="nvidia", text_color=TEXT, fg_color=ACCENT,
                           hover_color=ACCENT).pack(side="left")

        self._s_gemini = self._settings_entry(ai, "Gemini API key",
                                              self._config.get("gemini_api_key", ""), show="•")
        self._s_groq   = self._settings_entry(ai, "Groq API key",
                                              self._config.get("groq_api_key", ""), show="•")
        self._s_nvidia = self._settings_entry(ai, "NVIDIA API key",
                                              self._config.get("nvidia_api_key", ""), show="•")
        ctk.CTkLabel(ai, text="💡 Add any API key(s) below — Gemini (free), OpenAI (GPT-4o), or Anthropic unlock 👁️ Vision",
                     font=ctk.CTkFont("Segoe UI", 10), text_color=MUTED
                     ).pack(anchor="w", padx=18, pady=(2, 8))

        # ── AI Keys section ───────────────────────────────────────────────────
        self._build_ai_keys_section(body)

        # Save
        ctk.CTkButton(
            body, text="Save settings", width=160, height=38, corner_radius=10,
            fg_color=ACCENT, hover_color="#00b894", text_color=BG,
            font=ctk.CTkFont("Segoe UI", 12, "bold"), command=self._save_settings,
        ).pack(anchor="w", pady=(4, 20))

    def _build_ai_keys_section(self, body: ctk.CTkScrollableFrame):
        """Build the AI Keys card in Settings — extra API keys + discover."""
        keys_card = ctk.CTkFrame(body, fg_color=SURFACE, corner_radius=14)
        keys_card.pack(fill="x", pady=(0, 14))

        ctk.CTkLabel(keys_card, text="AI KEYS", font=ctk.CTkFont("Consolas", 10, "bold"),
                     text_color=MUTED).pack(anchor="w", padx=18, pady=(14, 4))
        ctk.CTkLabel(keys_card, text="Add more providers to unlock additional models.",
                     font=ctk.CTkFont("Segoe UI", 10), text_color=MUTED
                     ).pack(anchor="w", padx=18, pady=(0, 10))

        # Key fields
        self._s_openai    = self._settings_entry(keys_card, "OpenAI API key",
                                                  self._config.get("openai_api_key", ""), show="•")
        self._s_anthropic = self._settings_entry(keys_card, "Anthropic API key",
                                                  self._config.get("anthropic_api_key", ""), show="•")
        # (Groq, Gemini, NVIDIA already above in AI Model card — just show refs here)

        # ── Custom endpoint expander ──────────────────────────────────────────
        self._custom_ep_visible = False
        self._custom_ep_frame = ctk.CTkFrame(keys_card, fg_color="transparent")

        add_ep_btn = ctk.CTkButton(
            keys_card, text="＋ Add Custom Endpoint", width=180, height=30, corner_radius=8,
            fg_color=SURFACE_ALT, hover_color=ACCENT_SOFT, text_color=ACCENT,
            font=ctk.CTkFont("Segoe UI", 11),
            command=lambda: self._toggle_custom_endpoint(self._custom_ep_frame, keys_card),
        )
        add_ep_btn.pack(anchor="w", padx=18, pady=(4, 0))

        # Custom endpoint fields (initially hidden)
        self._s_ep_name   = None
        self._s_ep_url    = None
        self._s_ep_key    = None

        # ── Discover & status ─────────────────────────────────────────────────
        disc_row = ctk.CTkFrame(keys_card, fg_color="transparent")
        disc_row.pack(fill="x", padx=18, pady=(12, 6))

        self._discover_status = ctk.CTkLabel(
            disc_row, text="", font=ctk.CTkFont("Segoe UI", 11), text_color=ACCENT
        )
        self._discover_status.pack(side="left", fill="x", expand=True)

        ctk.CTkButton(
            disc_row, text="🔍 Test & Discover Models", width=200, height=34, corner_radius=8,
            fg_color=ACCENT, hover_color="#00b894", text_color=BG,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._on_discover_models,
        ).pack(side="right")

        # Save AI keys button
        ctk.CTkButton(
            keys_card, text="💾 Save API Keys", width=140, height=32, corner_radius=8,
            fg_color=SURFACE_ALT, hover_color=ACCENT_SOFT, text_color=ACCENT,
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=self._save_ai_keys,
        ).pack(anchor="w", padx=18, pady=(2, 14))

    def _toggle_custom_endpoint(self, frame: ctk.CTkFrame, parent: ctk.CTkFrame):
        """Show/hide the custom endpoint fields."""
        self._custom_ep_visible = not self._custom_ep_visible
        if self._custom_ep_visible:
            frame.pack(fill="x", padx=18, pady=(4, 0))
            self._s_ep_name = self._settings_entry(frame, "Name",     "")
            self._s_ep_url  = self._settings_entry(frame, "Base URL", "https://")
            self._s_ep_key  = self._settings_entry(frame, "API Key",  "", show="•")
        else:
            frame.pack_forget()
            for w in frame.winfo_children():
                w.destroy()
            self._s_ep_name = self._s_ep_url = self._s_ep_key = None

    def _save_ai_keys(self):
        """Save all provider keys (Gemini, Groq, NVIDIA, OpenAI, Anthropic, Custom) and reset cache."""
        if hasattr(self, "_s_gemini") and self._s_gemini:
            self._config["gemini_api_key"] = self._s_gemini.get().strip()
        if hasattr(self, "_s_groq") and self._s_groq:
            self._config["groq_api_key"] = self._s_groq.get().strip()
        if hasattr(self, "_s_nvidia") and self._s_nvidia:
            self._config["nvidia_api_key"] = self._s_nvidia.get().strip()
        if hasattr(self, "_s_openai") and self._s_openai:
            self._config["openai_api_key"] = self._s_openai.get().strip()
        if hasattr(self, "_s_anthropic") and self._s_anthropic:
            self._config["anthropic_api_key"] = self._s_anthropic.get().strip()

        # Custom endpoint
        if self._custom_ep_visible and self._s_ep_name and self._s_ep_url and self._s_ep_key:
            ep_name = self._s_ep_name.get().strip()
            ep_url  = self._s_ep_url.get().strip()
            ep_key  = self._s_ep_key.get().strip()
            if ep_name and ep_url and ep_key:
                extra = self._config.get("extra_keys", [])
                extra = [e for e in extra if e.get("name") != ep_name]
                extra.append({"name": ep_name, "base_url": ep_url, "api_key": ep_key})
                self._config["extra_keys"] = extra

        self._save_config_file()
        try:
            import core.model_manager as mm
            mm.reset_cache()
        except Exception:
            pass
        try:
            from core.agent import reset_client
            reset_client()
        except Exception:
            pass

        if hasattr(self, "_discover_status") and self._discover_status and self._discover_status.winfo_exists():
            self._discover_status.configure(text="✅ Keys saved! Click 'Test & Discover Models' to probe.", text_color=ACCENT)

    def _on_discover_models(self):
        """Save all entered API keys, probe accessible models in parallel, pick best & report capabilities."""
        if hasattr(self, "_discover_status") and self._discover_status and self._discover_status.winfo_exists():
            self._discover_status.configure(text="⟳ Saving keys & probing models across all providers…", text_color=ACCENT)

        self._save_ai_keys()

        def _done(models):
            def _ui():
                if not models:
                    msg = "No working models found — check your API keys."
                    color = DANGER
                else:
                    import core.model_manager as mm
                    providers = set(m.get("provider", "?") for m in models)
                    best_id = mm.get_cached_active_model_id() or models[0]["id"]
                    vision_cnt = sum(1 for m in models if "vision" in m.get("capabilities", []))
                    msg = (
                        f"✅ {len(models)} working model(s) across {len(providers)} provider(s) "
                        f"({vision_cnt} vision)  ·  Best: {self._abbreviate_model(best_id)}"
                    )
                    color = ACCENT
                    self._current_model_id = best_id
                    if self._model_btn and self._model_btn.winfo_exists():
                        self._model_btn.configure(text=f"⬡ {self._abbreviate_model(best_id)} ▾")
                    # Post helpful summary of discovered models & what you can do with best model
                    guide = mm.get_model_usage_guide(best_id)
                    chat_summary = (
                        f"🔍 Discovered {len(models)} model(s) across {', '.join(sorted(providers))}.\n"
                        f"Selected best model: {best_id}\n"
                        + "\n".join(guide)
                        + "\n\nClick the model badge in the top-right header anytime to switch models."
                    )
                    self.add_chat(chat_summary, "dodo")

                if hasattr(self, "_discover_status") and self._discover_status and self._discover_status.winfo_exists():
                    self._discover_status.configure(text=msg, text_color=color)
            self.after(0, _ui)

        try:
            import core.model_manager as mm
            mm.discover_all_async(_done)
        except Exception as e:
            if hasattr(self, "_discover_status") and self._discover_status and self._discover_status.winfo_exists():
                self._discover_status.configure(text=f"Error: {e}", text_color=DANGER)

    def _settings_entry(self, parent, label: str, value: str, show=None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 6))
        ctk.CTkLabel(row, text=label, width=130, anchor="w", text_color=MUTED,
                     font=ctk.CTkFont("Segoe UI", 12)).pack(side="left")
        e = ctk.CTkEntry(row, height=34, fg_color="#0d1117", border_color=SURFACE_ALT,
                         text_color=TEXT, corner_radius=8)
        if show:
            e.configure(show=show)
        e.insert(0, str(value))
        e.pack(side="left", fill="x", expand=True)
        return e

    # ══════════════════════════════════════════════════════════════════════════
    # PUBLIC API (called by main.py processing loop)
    # ══════════════════════════════════════════════════════════════════════════

    def set_status(self, state: str):
        label, color = self.STATUS_LABELS.get(state, self.STATUS_LABELS["IDLE"])
        try:
            self._orb.set_state(state)
        except Exception:
            pass
        try:
            self._hero_status.configure(text=label, text_color=color)
        except Exception:
            pass
        try:
            self._header_status.configure(text=f"● {state.capitalize()}", text_color=color)
        except Exception:
            pass
        try:
            self._side_status.configure(text_color=color)
        except Exception:
            pass
        self._update_mic_btn(state)

    def add_chat(self, text: str, sender: str = "dodo"):
        # Persist to buffer
        self._chat_messages.append((text, sender))
        # Keep buffer from growing forever (last 100 messages)
        if len(self._chat_messages) > 100:
            self._chat_messages = self._chat_messages[-100:]
        # If chat view not active, switch to it
        if self._chat_scroll is None:
            self._show_view("chat")
            return  # _build_chat_view already restored the message
        bubble = ChatBubble(self._chat_scroll, text, sender)
        bubble.pack(fill="x", padx=(80, 6) if sender == "user" else (6, 80), pady=4)
        self.after(50, lambda: self._safe_scroll(self._chat_scroll))

    def add_log(self, action_type: str, text: str):
        # Persist to buffer
        self._log_messages.append((action_type, text))
        if len(self._log_messages) > 50:
            self._log_messages = self._log_messages[-50:]
        if self._log_scroll is None:
            return
        entry = LogEntry(self._log_scroll, action_type, text)
        entry.pack(fill="x", padx=4, pady=2)
        self.after(50, lambda: self._safe_scroll(self._log_scroll))

    def ask_confirm(self, question: str) -> bool:
        return messagebox.askyesno("DODO — Confirm", question, parent=self)

    def set_ui_queue(self, q: queue.Queue):
        self._ui_queue = q

    @staticmethod
    def _safe_scroll(scrollable):
        try:
            scrollable._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════════════════
    # HANDLERS
    # ══════════════════════════════════════════════════════════════════════════

    def _inject_command(self, command: str):
        self.command_queue.put(command)

    def _on_text_submit(self, event=None):
        if self._input_box is None:
            return "break"
        text = self._input_box.get("1.0", "end-1c").strip()
        if not text and not self._pending_attachment:
            return "break"

        self._input_box.delete("1.0", "end")

        # Handle attachment (PDF, Word .docx, image, text/code)
        if self._pending_attachment:
            attachment_path = self._pending_attachment
            self._clear_attachment()

            fname = os.path.basename(attachment_path)
            try:
                import skills.file_reader as fr
                icon = fr.get_file_icon(attachment_path)
            except Exception:
                icon = "📎"

            display_text = f"{icon} {fname}" + (f"\n{text}" if text else "")
            self.add_chat(display_text, "user")

            self.command_queue.put({
                "__type__": "file_message",
                "text": text,
                "file_path": attachment_path,
                "already_displayed": True,
            })
        else:
            self.command_queue.put(text)

        return "break"

    def _on_enter_key(self, event=None):
        """Enter alone → send message."""
        self._on_text_submit()
        return "break"  # prevent default newline

    def _on_shift_enter(self, event=None):
        """Shift+Enter → insert newline."""
        if self._input_box:
            self._input_box.insert("end", "\n")
        return "break"

    def _on_mic_btn_click(self):
        if not self.voice_engine:
            return
        if not self.voice_engine.mic_enabled:
            try:
                self._mic_btn.configure(fg_color=DANGER)
                self.after(600, lambda: self._mic_btn.configure(fg_color=SURFACE_ALT))
            except Exception:
                pass
            return
        if self.voice_engine.state != "LISTENING":
            self.voice_engine.listen_once()

    def _update_mic_btn(self, state: str):
        try:
            if state == "LISTENING":
                self._mic_btn.configure(text="⏹", fg_color=DANGER, text_color=TEXT)
            else:
                self._mic_btn.configure(text="🎤", fg_color=SURFACE_ALT, text_color=ACCENT)
        except Exception:
            pass

    def _on_model_change(self, choice: str):
        if "NVIDIA" in choice or "Kimi" in choice:
            self._config["ai_provider"] = "nvidia"
        elif "Gemini" in choice:
            self._config["ai_provider"] = "gemini"
        else:
            self._config["ai_provider"] = "groq"
        self._save_config_file()
        try:
            from core.agent import reset_client
            reset_client()
        except Exception:
            pass

    def _on_mic_toggle(self, enabled: bool):
        if self.voice_engine:
            self.voice_engine.set_mic_enabled(enabled)
        self._config["mic_enabled"] = enabled

    def _on_online_toggle(self, enabled: bool):
        if self.voice_engine:
            self.voice_engine.set_online_mode(enabled)
        self._config["online_mode"] = enabled

    def _save_settings(self):
        self._config["user_name"] = self._s_name.get().strip() or "Boss"
        self._config["wake_word"] = self._s_wake.get().strip() or "dodo"
        self._config["hotkey"]    = self._s_hotkey.get().strip() or "ctrl+alt+d"
        old_provider = self._config.get("ai_provider")
        new_provider = self._provider_var.get()
        self._config["ai_provider"] = new_provider
        if new_provider != old_provider:
            # Clear stale pinned model so model_manager switches cleanly to chosen provider
            self._config.pop("active_model_id", None)
            self._config.pop("active_model", None)
            self._current_model_id = None

        self._config["gemini_api_key"] = self._s_gemini.get().strip()
        self._config["groq_api_key"]   = self._s_groq.get().strip()
        self._config["nvidia_api_key"] = self._s_nvidia.get().strip()

        if hasattr(self, "_s_openai") and self._s_openai:
            self._config["openai_api_key"] = self._s_openai.get().strip()
        if hasattr(self, "_s_anthropic") and self._s_anthropic:
            self._config["anthropic_api_key"] = self._s_anthropic.get().strip()

        if self._custom_ep_visible and self._s_ep_name and self._s_ep_url and self._s_ep_key:
            ep_name = self._s_ep_name.get().strip()
            ep_url  = self._s_ep_url.get().strip()
            ep_key  = self._s_ep_key.get().strip()
            if ep_name and ep_url and ep_key:
                extra = [e for e in self._config.get("extra_keys", []) if e.get("name") != ep_name]
                extra.append({"name": ep_name, "base_url": ep_url, "api_key": ep_key})
                self._config["extra_keys"] = extra

        self._save_config_file()
        self.user_name = self._config["user_name"]
        try:
            import core.model_manager as mm
            mm.reset_cache()
        except Exception:
            pass
        try:
            from core.agent import reset_client
            reset_client()
        except Exception:
            pass
        self._show_view("settings")

    def _save_config_file(self):
        try:
            from core.memory import CONFIG_PATH
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=4)
        except Exception as e:
            print(f"[DODO] Config save error: {e}")

    # ══════════════════════════════════════════════════════════════════════════
    # UI QUEUE POLLING
    # ══════════════════════════════════════════════════════════════════════════

    def _poll_queue(self):
        try:
            while True:
                event = self._ui_queue.get_nowait()
                t = event.get("type")
                if t == "status":
                    self.set_status(event["state"])
                elif t == "chat":
                    self.add_chat(event["text"], event.get("sender", "dodo"))
                elif t == "log":
                    self.add_log(event.get("action_type", "unknown"), event["text"])
                elif t == "refresh_reminders":
                    if self._active_view == "reminders":
                        self._show_view("reminders")
        except queue.Empty:
            pass
        except Exception:
            pass
        self.after(80, self._poll_queue)

    def notify_desktop(self, title: str, message: str):
        """Display a native desktop notification via pystray or Windows balloon tip safely."""
        try:
            if self._tray_icon:
                self._tray_icon.notify(message, title)
                return
        except Exception:
            pass
        try:
            import subprocess
            safe_title = str(title).replace('"', '`"').replace("\n", " ")[:60]
            safe_msg = str(message).replace('"', '`"').replace("\n", " ")[:120]
            cmd = f'[System.Reflection.Assembly]::LoadWithPartialName("System.Windows.Forms") | Out-Null; $n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; $n.Visible = $True; $n.ShowBalloonTip(3000, "{safe_title}", "{safe_msg}", [System.Windows.Forms.ToolTipIcon]::Info); Start-Sleep -Milliseconds 500; $n.Dispose()'
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd], creationflags=0x08000000 if os.name == "nt" else 0)
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════════════════
    # SYSTEM TRAY + HOTKEYS
    # ══════════════════════════════════════════════════════════════════════════

    def _start_tray(self):
        img  = self._make_tray_icon()
        menu = pystray.Menu(
            pystray.MenuItem("Show DODO", self._tray_show, default=True),
            pystray.MenuItem("Exit", self._tray_exit),
        )
        self._tray_icon = pystray.Icon("DODO", img, "DODO", menu)
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _make_tray_icon(self):
        img = Image.new("RGB", (64, 64), BG)
        d   = ImageDraw.Draw(img)
        d.ellipse([8, 8, 56, 56], fill=ACCENT)
        d.ellipse([20, 20, 44, 44], fill=BG)
        d.ellipse([27, 27, 37, 37], fill=GOLD)
        return img

    def _minimize_to_tray(self):
        self.withdraw()

    def _tray_show(self, icon=None, item=None):
        self.after(0, self.deiconify)
        self.after(0, self.lift)

    def _tray_exit(self, icon=None, item=None):
        if self._tray_icon:
            self._tray_icon.stop()
        if self.on_exit:
            self.on_exit()
        self.after(0, self.quit)

    def _hotkey_show(self):
        self.after(0, self._tray_show)

    def _get_icon_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "assets", "dodo_icon.ico")

    # ══════════════════════════════════════════════════════════════════════════
    # SCREENSHOT HUD
    # ══════════════════════════════════════════════════════════════════════════

    def _show_screenshot_hud(self):
        """Open a futuristic floating HUD for multi-mode screen capture."""
        hud = ctk.CTkToplevel(self)
        hud.title("DODO — Screenshot HUD")
        hud.geometry("420x370")
        hud.resizable(False, False)
        hud.configure(fg_color=BG)
        hud.attributes("-topmost", True)
        hud.grab_set()

        try:
            x = self.winfo_x() + (self.winfo_width() // 2) - 210
            y = self.winfo_y() + (self.winfo_height() // 2) - 185
            hud.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:
            pass

        frame = ctk.CTkFrame(hud, fg_color=SURFACE, corner_radius=14)
        frame.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frame, text="📸  SCREENSHOT HUD", font=ctk.CTkFont("Consolas", 14, "bold"),
            text_color=ACCENT
        ).pack(anchor="w", padx=16, pady=(14, 2))

        ctk.CTkLabel(
            frame, text="Instant capture, clipboard sync & AI vision analysis",
            font=ctk.CTkFont("Segoe UI", 11), text_color=MUTED
        ).pack(anchor="w", padx=16, pady=(0, 14))

        def _execute_capture(mode="fullscreen", delay=0, analyze=False):
            hud.destroy()
            def _run():
                if mode == "window" or delay > 0:
                    self.after(0, self.withdraw)
                    time.sleep(0.35 + (delay if delay > 0 else 0))
                try:
                    import skills.screenshot_engine as se
                    res = se.take_screenshot(mode=mode, delay=0, analyze=analyze)
                    if res.get("success"):
                        self.after(0, lambda: self.notify_desktop("📸 Screenshot Captured", f"{res.get('window_title', 'Screen')} — Copied to clipboard!"))
                        self.after(0, lambda: self.add_chat(f"📸 {res.get('message', 'Screenshot saved.')}", sender="dodo"))
                        self.after(0, lambda: self.add_log("system_command", f"Screenshot: {res.get('filename')}"))
                    else:
                        self.after(0, lambda: self.add_chat(f"⚠️ {res.get('message', 'Screenshot failed.')}", sender="dodo"))
                except Exception as e:
                    self.after(0, lambda: self.add_chat(f"⚠️ Screenshot error: {e}", sender="dodo"))
                finally:
                    self.after(0, lambda: (self.deiconify(), self.lift()))

            threading.Thread(target=_run, daemon=True).start()

        options = [
            ("🖥️  Fullscreen (Instant)", lambda: _execute_capture("fullscreen", 0, False)),
            ("🪟  Active Window (Focused App)", lambda: _execute_capture("window", 0, False)),
            ("⏱️  5-Second Timer Countdown", lambda: _execute_capture("fullscreen", 5, False)),
            ("🔍  Capture & AI Vision Analysis", lambda: _execute_capture("fullscreen", 0, True)),
        ]

        for text, cmd in options:
            ctk.CTkButton(
                frame, text=text, height=38, corner_radius=8,
                fg_color=SURFACE_ALT, hover_color="#253040", text_color=TEXT,
                font=ctk.CTkFont("Segoe UI", 12), anchor="w",
                command=cmd
            ).pack(fill="x", padx=16, pady=4)

        bot_row = ctk.CTkFrame(frame, fg_color="transparent")
        bot_row.pack(fill="x", padx=16, pady=(12, 8))

        ctk.CTkButton(
            bot_row, text="📁 Open Folder", width=120, height=32, corner_radius=6,
            fg_color="transparent", hover_color=SURFACE_ALT, text_color=MUTED,
            font=ctk.CTkFont("Segoe UI", 11),
            command=lambda: (__import__("skills.screenshot_engine").screenshot_engine.open_screenshots_folder(), hud.destroy())
        ).pack(side="left")

        ctk.CTkButton(
            bot_row, text="Cancel", width=80, height=32, corner_radius=6,
            fg_color="transparent", hover_color=SURFACE_ALT, text_color=MUTED,
            font=ctk.CTkFont("Segoe UI", 11),
            command=hud.destroy
        ).pack(side="right")
