"""
DODO — main.py
Entry point: boots voice engine + control panel.
Uses a shared queue for voice→UI communication
and a UI event queue for thread-safe UI updates.
"""

import os
import sys
import queue
import threading
import time
from datetime import datetime

# Prevent UnicodeEncodeError on Windows terminals when printing Unicode paths/emojis
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from core.memory   import load_config, update_session, get_user_name

# ── Queues ─────────────────────────────────────────────────────────────────────
command_queue = queue.Queue()   # voice/UI → brain/executor
ui_queue      = queue.Queue()   # any thread → UI

# Global reference to the panel (set after construction)
panel = None


# ── Thread-safe UI helpers ─────────────────────────────────────────────────────

def ui_status(state: str):
    ui_queue.put({"type": "status", "state": state})

def ui_chat(text: str, sender: str = "dodo"):
    ui_queue.put({"type": "chat", "text": text, "sender": sender})

def ui_log(action_type: str, text: str):
    ui_queue.put({"type": "log", "action_type": action_type, "text": text})


# ── Voice status callback ──────────────────────────────────────────────────────

def on_voice_status(state: str):
    ui_status(state)
    if state == "LISTENING":
        ui_log("system_command", "Wake word detected — listening…")


# ── Agent loop (runs in background thread) ────────────────────────────────────

def processing_loop():
    """Picks commands (text or file attachment payloads) from queue, executes, speaks response."""
    from core.router import route as agent_process
    from core import speech
    while True:
        try:
            cmd = command_queue.get(timeout=1)
        except queue.Empty:
            continue

        # Handle structured payloads (e.g., file/image attachments from UI)
        if isinstance(cmd, dict) and cmd.get("__type__") == "file_message":
            text = cmd.get("text", "")
            file_path = cmd.get("file_path", "")
            fname = os.path.basename(file_path) if file_path else "attachment"
            ui_status("PROCESSING")
            if not cmd.get("already_displayed"):
                ui_chat(f"📎 {fname}" + (f"\n{text}" if text else ""), sender="user")
            ui_log("file_operation", f"Attachment: {fname}")

            try:
                from core.agent import process_with_attachment
                response = process_with_attachment(text, file_path)
            except Exception as e:
                response = f"Something went wrong reading '{fname}': {str(e)[:120]}"

            ui_chat(response, sender="dodo")
            ui_log("agent", f"-> {response[:60]}")
            ui_status("SPEAKING")
            speech.speak(response, on_done=lambda: ui_status("IDLE"))
            continue

        cmd_str = str(cmd)
        ui_status("PROCESSING")
        ui_chat(cmd_str, sender="user")
        ui_log("system_command", f"Command: {cmd_str}")

        # Route to fastest handler (local executor or LLM)
        try:
            response = agent_process(cmd_str)
        except Exception as e:
            response = f"Something went wrong: {str(e)[:100]}"

        # Update UI immediately — don't wait for TTS to finish
        ui_chat(response, sender="dodo")
        ui_log("agent", f"-> {response[:60]}")

        # Speak in background — UI is already updated, so user sees the text
        # while the voice is speaking
        ui_status("SPEAKING")
        speech.speak(response, on_done=lambda: ui_status("IDLE"))


# ── Reminder background checker ───────────────────────────────────────────────

def reminder_loop():
    """Check for due reminders every 5 seconds with audio, voice, and desktop notifications."""
    try:
        import winsound
    except ImportError:
        winsound = None

    from skills.reminders import check_due_reminders, check_missed_reminders
    from core import speech

    # Check for reminders missed while DODO was shut down
    try:
        missed = check_missed_reminders(max_hours=24)
        if missed:
            count = len(missed)
            summary = ", ".join(f"'{m.get('text')}'" for m in missed[:3])
            alert_msg = f"Missed {count} reminder{'s' if count != 1 else ''} while offline: {summary}"
            ui_chat(alert_msg, sender="dodo")
            ui_log("reminder", f"⚠️ {alert_msg}")
    except Exception:
        pass

    while True:
        try:
            due = check_due_reminders(detailed=True)
            for item in due:
                text = item.get("text", "Reminder") if isinstance(item, dict) else str(item)
                priority = item.get("priority", "normal") if isinstance(item, dict) else "normal"

                # Audio chime
                if winsound:
                    try:
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    except Exception:
                        pass

                prefix = "Urgent Reminder" if priority in ("urgent", "high") else "Reminder"
                msg = f"{prefix}: {text}"
                ui_chat(msg, sender="dodo")
                ui_log("reminder", f"⏰ {msg}")

                # Desktop notification
                if panel and hasattr(panel, "notify_desktop"):
                    panel.notify_desktop("DODO Reminder", f"{'🔴 ' if priority in ('urgent', 'high') else ''}{text}")

                # Spoken alert
                speech.speak(f"{prefix}. {text}")

                # Refresh reminders UI if active
                ui_queue.put({"type": "refresh_reminders"})
        except Exception:
            pass
        time.sleep(5)


# ── Startup greeting ───────────────────────────────────────────────────────────

def greet():
    from core import speech
    cfg  = load_config()
    if not cfg.get("startup_greeting", True):
        return
    hour = datetime.now().hour
    if hour < 12:
        part = "Good morning"
    elif hour < 17:
        part = "Good afternoon"
    else:
        part = "Good evening"

    name = get_user_name()
    msg  = f"{part}, {name}. DODO is online and ready. Say DODO to wake me up."
    ui_chat(msg, sender="dodo")
    ui_log("system_command", "DODO started")
    speech.speak(msg)


# ── Pre-flight checks ─────────────────────────────────────────────────────────

def preflight_check() -> bool:
    """
    Verify the environment is ready before launching the UI.
    Returns True if OK, False if the user should run install.py first.
    """
    issues = []

    # 1. config.json present?
    from core.memory import CONFIG_PATH, MEMORY_DIR
    if not os.path.exists(CONFIG_PATH):
        issues.append("config.json not found.")

    # 2. At least one valid API key set when online_mode is enabled?
    cfg = load_config()
    if cfg.get("online_mode", True):
        try:
            from core.model_manager import has_any_valid_api_key
            has_key = has_any_valid_api_key(cfg)
        except Exception:
            has_key = any(
                (cfg.get(k) or "").strip() and not str(cfg.get(k)).startswith("YOUR_")
                for k in ("groq_api_key", "gemini_api_key", "openai_api_key", "anthropic_api_key", "nvidia_api_key")
            )
        if not has_key:
            issues.append("No valid AI API key configured in config.json (Groq, Gemini, OpenAI, Anthropic, or NVIDIA).")

    # 3. memory/ folder writable?
    try:
        mem_test = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "memory"
        )
        os.makedirs(mem_test, exist_ok=True)
    except OSError:
        issues.append("Cannot write to memory/ folder.")

    if issues:
        print("\n" + "─" * 52)
        print("  ⚠  DODO cannot start — setup incomplete:\n")
        for issue in issues:
            print(f"     • {issue}")
        print("\n  Fix: run  python install.py  first.")
        print("  Free API key: https://console.groq.com")
        print("─" * 52 + "\n")
        return False

    return True


# ── Main ───────────────────────────────────────────────────────────────────────

def main():
    global panel

    # Run checks before anything else
    if not preflight_check():
        sys.exit(1)

    update_session()
    cfg = load_config()

    # Launch PySide6 QML Fluid Interface if requested
    if "--qml" in sys.argv or "--fluid" in sys.argv or cfg.get("ui_mode") == "qml":
        from ui.launch_ui import main as launch_qml_ui
        return launch_qml_ui()

    # Import here to avoid circular issues and slow Whisper/torch load in QML mode
    from core.voice import VoiceEngine
    from ui.control_panel import ControlPanel

    # Create voice engine
    voice = VoiceEngine(
        command_queue   = command_queue,
        status_callback = on_voice_status,
    )

    # Create panel (must run on main thread)
    panel = ControlPanel(
        command_queue = command_queue,
        voice_engine  = voice,
        on_exit       = lambda: voice.stop()
    )
    panel.set_ui_queue(ui_queue)

    # Start background threads
    voice.start()
    threading.Thread(target=processing_loop, daemon=True).start()
    threading.Thread(target=reminder_loop,   daemon=True).start()

    # Greeting (slight delay so UI renders first)
    panel.after(1200, greet)

    # Start the UI main loop (blocks until window is closed)
    panel.mainloop()


if __name__ == "__main__":
    main()
