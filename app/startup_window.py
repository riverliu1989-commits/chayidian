"""Play the studio ident while the desktop page and its runtime initialize."""
from __future__ import annotations

import ctypes
import logging
import threading
import time

from app.runtime_paths import RESOURCE_ROOT
from app.version import APP_NAME


def _play(stop):
    import tkinter as tk
    from PIL import Image, ImageTk
    import win32api

    user32 = ctypes.windll.user32
    user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    root = tk.Tk()
    root.withdraw()
    try:
        root.title(f"{APP_NAME} · 启动")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        monitor = win32api.MonitorFromPoint(win32api.GetCursorPos(), 2)
        x, y, right, bottom = win32api.GetMonitorInfo(monitor)["Monitor"]
        folder = RESOURCE_ROOT / "app" / "ui"
        motion = ctypes.c_int(1)
        user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(motion), 0)
        with Image.open(folder / ("splash-animation.gif" if motion.value else "splash-still.png")) as art:
            width = min(640, right - x, round((bottom - y) * art.width / art.height))
            height = round(width * art.height / art.width)
            root.geometry(f"{width}x{height}+{x + (right-x-width)//2}+{y + (bottom-y-height)//2}")
            label = tk.Label(root, borderwidth=0, highlightthickness=0)
            label.pack(fill="both", expand=True)
            start = time.monotonic()
            next_frame = start
            for index in range(art.n_frames):
                if stop.is_set():
                    break
                art.seek(index)
                frame = ImageTk.PhotoImage(art.convert("RGB").resize((width, height), Image.Resampling.BILINEAR), master=root)
                label.configure(image=frame)
                if index == 0:
                    root.deiconify()
                root.update()
                # Shorten the original long end hold and keep the artwork intact.
                next_frame += min(art.info.get("duration", 40), 80) * .00064
                stop.wait(max(0, next_frame - time.monotonic()))
            while not stop.wait(.025):
                root.update()
    finally:
        root.destroy()


def launch():
    deadline = time.monotonic() + 1.95
    stop = threading.Event()

    def play():
        try:
            _play(stop)
        except Exception:
            logging.getLogger(__name__).exception("Startup artwork unavailable")

    player = threading.Thread(target=play, daemon=True)
    player.start()
    try:
        from app.desktop_ui import main
        main(deadline, stop)
    finally:
        stop.set()
        player.join(1)
