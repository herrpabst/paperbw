"""Start the graphical launcher and report startup failures without a console."""

import ctypes
import traceback


def main() -> int:
    try:
        from launcher import gui_main

        return gui_main()
    except Exception:
        ctypes.windll.user32.MessageBoxW(
            None,
            "PaperB&W konnte nicht gestartet werden. Bitte die lokale Installation "
            "prüfen oder build.bat ausführen.\n\n" + traceback.format_exc(),
            "PaperB&W",
            0x10,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
