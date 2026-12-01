"""Точка входа LED Strip для Windows."""
import os
import sys
import traceback


def _log_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "LEDStrip")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "error.log")


def main() -> None:
    from ledstrip import capture
    capture.enable_dpi_awareness()

    import tkinter as tk
    from ledstrip.ambient import Ambient
    from ledstrip.protocol import Cmd
    from ledstrip.settings import Settings
    from ledstrip.strips import StripManager
    from ledstrip.ui import App

    settings = Settings()
    strips = StripManager(settings)
    ambient = Ambient(settings)
    ambient.output = lambda side, split, data: strips.stream(data, side, split)

    def on_start() -> None:
        strips.set_power(True)
        strips.send(Cmd.brightness(100))

    ambient.on_start = on_start
    root = tk.Tk()
    App(root, strips, ambient, settings)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        text = traceback.format_exc()
        try:
            with open(_log_path(), "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception:
            pass
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("LED Strip", "Ошибка запуска:\n\n" + text[-1500:])
        except Exception:
            print(text, file=sys.stderr)
        sys.exit(1)
