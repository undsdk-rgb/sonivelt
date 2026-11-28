"""Modal Tkinter device rename dialog and validation for Sonivelt.

Provides input validation for RFC 1035 mDNS compliance, thread-safe modal
execution, Segoe UI dialog styling, and headless safety.
"""

from __future__ import annotations

import os
import queue
import threading
from typing import Callable, Optional, Tuple

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None
    ttk = None

MAX_DEVICE_NAME_BYTES = 50  # RFC 1035 §2.3.1 limit: 63 bytes - 13 bytes ("MAC@")


def validate_device_name(
    name: str,
    max_bytes: int = MAX_DEVICE_NAME_BYTES,
    clamp: bool = False,
) -> Tuple[bool, str, str]:
    """Validates device name for non-emptiness, UTF-8 safety, and RFC 1035 mDNS limits.

    Args:
        name: Proposed device name string.
        max_bytes: Maximum allowed UTF-8 bytes (default: 50).
        clamp: If True, automatically truncates to max_bytes safely without error.

    Returns:
        (is_valid, sanitized_name, error_message)
    """
    if not isinstance(name, str):
        return False, "", "O nome deve ser um texto válido."

    cleaned = name.strip()
    if not cleaned:
        return False, "", "O nome do dispositivo não pode ficar vazio."

    if any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        if clamp:
            cleaned = "".join(c for c in cleaned if ord(c) >= 32 and ord(c) != 127).strip()
            if not cleaned:
                return False, "", "O nome do dispositivo não pode ficar vazio após ajuste."
        else:
            return False, "", "O nome não pode conter caracteres de controle (quebras de linha, tabs ou caracteres nulos)."

    try:
        raw_bytes = cleaned.encode("utf-8")
    except UnicodeEncodeError:
        return False, "", "O nome contém caracteres Unicode inválidos."
    if len(raw_bytes) > max_bytes:
        if clamp:
            clamped = raw_bytes[:max_bytes].decode("utf-8", errors="ignore").strip()
            if not clamped:
                return False, "", "O nome do dispositivo não pode ficar vazio após ajuste."
            return True, clamped, ""
        return False, "", f"O nome não pode exceder {max_bytes} bytes UTF-8 (atual: {len(raw_bytes)})."

    return True, cleaned, ""


# Test hook for headless automated testing
_dialog_hook: Optional[Callable[[str], Optional[str]]] = None
_dialog_lock = threading.Lock()
_active_dialog_root: Optional[object] = None


def set_dialog_hook(hook: Optional[Callable[[str], Optional[str]]]) -> None:
    """Sets a hook for testing to bypass modal dialogs and inject responses."""
    global _dialog_hook
    _dialog_hook = hook


def is_headless() -> bool:
    """Detects whether running in a headless or automated test environment."""
    return bool(
        os.environ.get("AIRPLAY_HEADLESS") == "1"
        or os.environ.get("HEADLESS")
        or os.environ.get("CI")
    )


def prompt_device_name(
    current_name: str = "Sonivelt",
    parent=None,
    timeout: Optional[float] = None,
) -> Optional[str]:
    """Prompts the user for a new device name via a centered modal Tkinter dialog.

    Executes in a dedicated daemon thread to isolate Tcl/Tk from pystray's
    Win32 message loop.

    Args:
        current_name: Existing device name to prefill.
        parent: Optional parent window.
        timeout: Maximum time in seconds to wait for user input (None = indefinite).

    Returns:
        Validated new name, or None if cancelled or headless.
    """
    global _active_dialog_root

    # Bypass dialog if test hook is configured
    if _dialog_hook is not None:
        return _dialog_hook(current_name)

    if is_headless() or tk is None:
        return None

    with _dialog_lock:
        if _active_dialog_root is not None:
            try:
                _active_dialog_root.lift()
                _active_dialog_root.focus_force()
            except Exception:
                pass
            return None

    result_queue: queue.Queue[Optional[str]] = queue.Queue()

    def _gui_worker():
        global _active_dialog_root
        root = None
        try:
            root = tk.Tk()
            root.withdraw()
            with _dialog_lock:
                _active_dialog_root = root

            dlg = tk.Toplevel(root)
            dlg.title("Alterar Nome do Dispositivo")
            dlg.geometry("380x170")
            dlg.resizable(False, False)
            dlg.attributes("-topmost", True)

            # Center window on screen
            dlg.update_idletasks()
            sw = dlg.winfo_screenwidth()
            sh = dlg.winfo_screenheight()
            x = max(0, (sw - 380) // 2)
            y = max(0, (sh - 170) // 2)
            dlg.geometry(f"380x170+{x}+{y}")

            content = ttk.Frame(dlg, padding=(20, 16, 20, 16))
            content.pack(fill=tk.BOTH, expand=True)

            lbl = ttk.Label(
                content,
                text="Digite o novo nome para o receptor AirPlay:",
                font=("Segoe UI", 9),
            )
            lbl.pack(anchor=tk.W, pady=(0, 6))

            entry_var = tk.StringVar(value=current_name)
            entry = ttk.Entry(content, textvariable=entry_var, font=("Segoe UI", 10))
            entry.pack(fill=tk.X, pady=(0, 4))
            entry.focus_set()
            entry.select_range(0, tk.END)

            err_lbl = ttk.Label(content, text="", foreground="red", font=("Segoe UI", 8))
            err_lbl.pack(anchor=tk.W, pady=(0, 8))

            btn_frame = ttk.Frame(content)
            btn_frame.pack(fill=tk.X, side=tk.BOTTOM)

            def on_confirm():
                val = entry_var.get()
                is_valid, sanitized, err_msg = validate_device_name(val, clamp=False)
                if not is_valid:
                    err_lbl.config(text=err_msg)
                    entry.focus_set()
                    return
                result_queue.put(sanitized)
                _cleanup()

            def on_cancel():
                result_queue.put(None)
                _cleanup()

            def _cleanup():
                global _active_dialog_root
                try:
                    dlg.destroy()
                    root.destroy()
                except Exception:
                    pass
                finally:
                    with _dialog_lock:
                        _active_dialog_root = None

            dlg.bind("<Return>", lambda _: on_confirm())
            dlg.bind("<Escape>", lambda _: on_cancel())
            dlg.protocol("WM_DELETE_WINDOW", on_cancel)

            btn_cancel = ttk.Button(btn_frame, text="Cancelar", command=on_cancel)
            btn_cancel.pack(side=tk.RIGHT, padx=(8, 0))

            btn_ok = ttk.Button(btn_frame, text="Confirmar", command=on_confirm)
            btn_ok.pack(side=tk.RIGHT)

            root.mainloop()

        except Exception:
            result_queue.put(None)
        finally:
            with _dialog_lock:
                _active_dialog_root = None
            if root is not None:
                try:
                    root.destroy()
                except Exception:
                    pass

    worker_thread = threading.Thread(
        target=_gui_worker,
        daemon=True,
        name="AirPlay-RenameDialog",
    )
    worker_thread.start()
    worker_thread.join(timeout=timeout)

    try:
        return result_queue.get_nowait()
    except queue.Empty:
        return None
