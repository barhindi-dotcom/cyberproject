"""Import a downloaded Google Cloud Desktop app OAuth client configuration."""

from pathlib import Path
from shutil import copyfile
from tkinter import Tk, filedialog

from google_oauth import CONFIG_PATH, read_config


def main():
    root = Tk()
    root.withdraw()
    try:
        filename = filedialog.askopenfilename(
            title="Select the Google Desktop OAuth client JSON",
            filetypes=[("Google OAuth client JSON", "*.json")],
        )
    finally:
        root.destroy()
    if not filename:
        print("No file selected.")
        return
    read_config(filename)
    if Path(filename).resolve() != CONFIG_PATH.resolve():
        copyfile(filename, CONFIG_PATH)
    print("Google OAuth client configuration saved.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(f"Setup failed: {error}") from None
