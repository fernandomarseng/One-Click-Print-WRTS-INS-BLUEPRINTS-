"""
One-click print: print files from a folder with tray + color settings.

Windows workflow
----------------
- PDFs: SumatraPDF (-print-settings) per file. Filename keywords pick the tray
  (see PDF routing below). Install SumatraPDF if possible.
- Images (png, jpg, ...): GDI + DEVMODE using PRINT_SETTINGS (when enabled).
- Other types: ShellExecute \"print\" — tray may not follow script settings.

PDF keyword routing (first matching rule wins; stem = name without .pdf)
------------------------------------------------------------------------
  Yellow (tray 1):  \"inspection\" anywhere in the stem, or a whole token \"ins\"
                    (split on non-alphanumeric), so \"instructions\" does not match \"ins\".
  Pink (tray 2):    \"writeup\" in stem, or tokens \"wrt\" or \"cam\ multi\ 2nd op\ wickman\ dav\ davenport".
  White (main):     substring \"print\" in stem (e.g. order_print_slip).

Unmatched PDFs are skipped. Tune PDF_SETTINGS_* bin= values for your Toshiba.

Discover bin numbers: Printer Properties → device settings, or try bin=1,2,3…

Choosing a folder
-----------------
- Pass a path on the command line: ``python one_click_print.py "D:\\Jobs\\Today"``
- Or set env ``ONE_CLICK_PRINT_FOLDER`` to a directory path for that session.
- Or use ``--pick`` to open a folder dialog (no path typed).
- If none of the above, ``PRINT_FOLDER`` in this file is used (your usual default).

The batch file forwards arguments, so you can drop a folder onto it or run
``Run One-Click Print.bat "C:\\path\\to\\folder"``.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

# --- User configuration -------------------------------------------------------

# Default folder when you do not pass a path, env, or --pick (not subfolders).
PRINT_FOLDER = Path(r"C:\path\to\your\print-queue-folder")

# None = Windows default printer; otherwise exact name from Settings → Printers.
PRINTER_NAME: str | None = "TOSHIBA e-STUDIO3518a NEW"

# SumatraPDF: https://www.sumatrapdfreader.org/download-free-pdf-viewer
# Common installs:
SUMATRA_CANDIDATES = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "SumatraPDF"
    / "SumatraPDF.exe",
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    / "SumatraPDF"
    / "SumatraPDF.exe",
    Path.home() / "AppData" / "Local" / "SumatraPDF" / "SumatraPDF.exe",
]

# Sumatra -print-settings per Toshiba tray (comma-separated). Adjust bin= until
# each job exits the correct tray (main white, tray 1 yellow, tray 2 pink).
PDF_SETTINGS_TRAY1_YELLOW = "fit,portrait,simplex,bin=1"
PDF_SETTINGS_TRAY2_PINK   = "fit,portrait,simplex,bin=3"
PDF_SETTINGS_MAIN_WHITE   = "fit,portrait,simplex"
# Per-file copy counts by routing rule.
YELLOW_COPY_COUNT = 1
PINK_COPY_COUNT = 1
WHITE_COPY_COUNT = 1
# If True, pink PDFs ignore ``bin=`` and use the printer queue default paper
# source from Windows Printing Preferences (recommended when pink maps to bypass).
PINK_USE_PRINTER_DEFAULT_SOURCE = False
# If True, white/default PDFs ignore ``bin=`` and use the printer queue default
# paper source from Windows Printing Preferences (recommended when white maps to bypass).
WHITE_USE_PRINTER_DEFAULT_SOURCE = True

# Reliable fallback for drivers that ignore bin=:
# route each PDF type to a different Windows printer queue that already has the
# tray preset in Printing Preferences.
# Example queue names:
#   TOSHIBA e-STUDIO3518A (Yellow)
#   TOSHIBA e-STUDIO3518A (Pink)
#   TOSHIBA e-STUDIO3518A (White)
USE_PDF_QUEUE_ROUTING = False
PDF_QUEUE_YELLOW: str | None = None
PDF_QUEUE_PINK: str | None = None
PDF_QUEUE_WHITE: str | None = None

# If True, only .pdf files in the folder are considered (typical for keyword routing).
PRINT_ONLY_PDF = True

# PDF print engine:
# - "sumatra": uses SumatraPDF with ``-print-settings`` (fast, explicit bin control).
# - "shell": uses your default PDF app (e.g., Adobe) for better rendering quality.
PDF_PRINT_ENGINE = "sumatra"

# Used for image printing when PRINT_ONLY_PDF is False.
PRINT_SETTINGS = PDF_SETTINGS_MAIN_WHITE

# Also print these extensions with the image path (GDI + DEVMODE).
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

# When PRINT_ONLY_PDF is False, these extra types are included (ShellExecute).
EXTRA_EXTENSIONS = {".pdf", ".txt", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}

# Seconds to wait after ShellExecute print (association may spawn a slow app).
SHELLEXECUTE_PRINT_DELAY_SEC = 3.0

# ------------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:  #UI elements 
    """Parse CLI arguments for folder selection and help."""
    parser = argparse.ArgumentParser(  # This helps the user understand the script and its options when doing -h
        description="Print PDFs from one folder with tray routing (see script keywords and PDF_SETTINGS_*).",
    )
    parser.add_argument(
        "folder",
        nargs="?", #optional arguments, if user provides path, folder becomes path, else the script will do nothing but wont crash
        default=None, 
        metavar="FOLDER",
        help="Folder to print (optional). Overrides ONE_CLICK_PRINT_FOLDER and PRINT_FOLDER.",
    )
    parser.add_argument(
        "--pick",
        action="store_true",
        help="Open a folder picker dialog instead of using a path (ignored if FOLDER is given).",
    )
    # Explorer can pass --run through some context-menu launch paths.
    # Keep this hidden and harmless so launches do not fail on unknown args.
    parser.add_argument("--run", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--install-context",
        action="store_true",
        help="Install Explorer 'Show more options' entry: ONE-CLICK-PRINT-TEST.",
    )
    parser.add_argument(
        "--uninstall-context",
        action="store_true",
        help="Remove Explorer 'Show more options' entry: ONE-CLICK-PRINT-TEST.",
    )
    return parser.parse_args(argv)
#
# This function is used to pick a folder from a folder dialog
def pick_folder_dialog() -> Path | None:
    """Show a native folder dialog; return the chosen directory or None if cancelled."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    chosen = filedialog.askdirectory(title="Choose folder to print")
    root.destroy()
    if not chosen:
        return None
    return Path(chosen).resolve()

# This function is used to resolve the print folder from the command line, environment variable, or folder dialog
def resolve_print_folder(cli_folder: str | None, use_pick: bool) -> Path:
    """Decide which directory to print: CLI, then env, then --pick, then ``PRINT_FOLDER``.

    Raises:
        FileNotFoundError: If the resolved path is not an existing directory.
    """
    if cli_folder:
        raw = cli_folder.strip().strip('"')
        folder = Path(raw).expanduser().resolve()
    elif os.environ.get("ONE_CLICK_PRINT_FOLDER"):
        raw = os.environ["ONE_CLICK_PRINT_FOLDER"].strip().strip('"')
        folder = Path(raw).expanduser().resolve()
    elif use_pick:
        picked = pick_folder_dialog()
        if picked is None:
            raise FileNotFoundError("No folder selected in the dialog.")
        folder = picked
    else:
        folder = Path(PRINT_FOLDER).expanduser().resolve()

    if not folder.is_dir():
        raise FileNotFoundError(f"Not a directory: {folder}")
    return folder


def resolve_printer_name() -> str:
    """Return the target printer name: ``PRINTER_NAME`` if set, else Windows default.

    Uses ``win32print.GetDefaultPrinter()`` when ``PRINTER_NAME`` is ``None`` so jobs
    go to whatever printer is currently default in Settings.
    """
    if PRINTER_NAME:
        return PRINTER_NAME
    import win32print

    return win32print.GetDefaultPrinter()


def find_sumatra() -> Path | None:
    """Locate ``SumatraPDF.exe`` by checking each path in ``SUMATRA_CANDIDATES``.

    Sumatra is used to print PDFs with ``-print-settings`` (tray/bin and color).
    Returns the first path that exists as a file, or ``None`` if not installed.
    """
    for p in SUMATRA_CANDIDATES:
        if p.is_file():
            return p
    return None


def _sumatra_settings_without_bin(settings: str) -> str:
    """Return print settings with any ``bin=...`` token removed."""
    tokens = [t.strip() for t in settings.split(",") if t.strip()]
    filtered = [t for t in tokens if not t.lower().startswith("bin=")]
    return ",".join(filtered)


def _queue_routing_ready() -> bool:
    """Return True only when queue routing is enabled and all queue names are set."""
    if not USE_PDF_QUEUE_ROUTING:
        return False
    return bool(PDF_QUEUE_YELLOW and PDF_QUEUE_PINK and PDF_QUEUE_WHITE)


def _stem_tokens(stem: str) -> list[str]:
    """Split a filename stem (no extension) into lowercase alphanumeric tokens.

    Underscores, hyphens, and spaces become separators so ``line_ins_4401`` yields
    ``ins`` as its own token for keyword rules (avoids matching inside long words).
    """
    return [t for t in re.split(r"[^a-zA-Z0-9]+", stem.lower()) if t]  #seperates filename into tokens like line ins 4401 seperately


def pdf_rule_and_settings(stem: str, base_printer: str) -> tuple[str, str, str, int]:
    """Pick Sumatra print settings for a PDF from the filename stem (without ``.pdf``).

    The first matching rule wins: yellow tray (ins/inspection), then pink
    (writeup / wrt / cam / multi/ 2nd op/ wickman/ dav/ davenport), then main white (substring ``print``). If nothing
    matches, the file defaults to main white.

    Args:
        stem: Filename without extension, e.g. ``"order_print_slip"``.

    Returns:
        ``(print_settings, label, printer_name, copies)`` for Sumatra's
        ``-print-settings``, a short label for logs, the target printer queue, and
        the number of copies to print for this routed file.
    """
    s = stem.lower()
    toks = _stem_tokens(stem)
    pink_settings = (
        _sumatra_settings_without_bin(PDF_SETTINGS_TRAY2_PINK)
        if PINK_USE_PRINTER_DEFAULT_SOURCE
        else PDF_SETTINGS_TRAY2_PINK
    )
    white_settings = (
        _sumatra_settings_without_bin(PDF_SETTINGS_MAIN_WHITE)
        if WHITE_USE_PRINTER_DEFAULT_SOURCE
        else PDF_SETTINGS_MAIN_WHITE
    )

    if _queue_routing_ready():
        settings_yellow = _sumatra_settings_without_bin(PDF_SETTINGS_TRAY1_YELLOW)
        settings_white = _sumatra_settings_without_bin(PDF_SETTINGS_MAIN_WHITE)
        queue_yellow = str(PDF_QUEUE_YELLOW)
        queue_pink = str(PDF_QUEUE_PINK)
        queue_white = str(PDF_QUEUE_WHITE)

        if "inspection" in s or "ins" in toks:
            return (
                settings_yellow,
                "yellow queue (ins/inspection)",
                queue_yellow,
                YELLOW_COPY_COUNT,
            )
        if "writeup" in s or "wrt" in toks or "cam" in toks or "multi" in toks or "2nd op" in toks or "wickman" in toks or "dav" in toks or "davenport" in toks:
            return (
                pink_settings,
                "pink queue (wrt/cam/writeup/multi/2nd op/wickman/dav/davenport)",
                queue_pink,
                PINK_COPY_COUNT,
            )
        if "print" in s:
            return (white_settings, "white queue (print)", queue_white, WHITE_COPY_COUNT)
        return (white_settings, "white queue (default)", queue_white, WHITE_COPY_COUNT)

    if "inspection" in s or "ins" in toks:
        return (
            PDF_SETTINGS_TRAY1_YELLOW,
            "yellow tray (ins/inspection)",
            base_printer,
            YELLOW_COPY_COUNT,
        )
    if "writeup" in s or "wrt" in toks or "cam" in toks or "multi" in toks or "2nd op" in toks or "wickman" in toks or "dav" in toks or "davenport" in toks:
        return (pink_settings, "pink tray (wrt/cam/writeup/multi/2nd op/wickman/dav/davenport)", base_printer, PINK_COPY_COUNT)
    if "print" in s:
        return (white_settings, "main tray (print)", base_printer, WHITE_COPY_COUNT)
    return (white_settings, "main tray (default)", base_printer, WHITE_COPY_COUNT)


def print_pdf_sumatra(
    pdf_path: Path, printer: str, sumatra: Path, print_settings: str
) -> None:
    """Print one PDF with SumatraPDF using the given tray/color ``print_settings``.

    Runs Sumatra in silent mode: ``-print-to`` the named printer and
    ``-print-settings`` (e.g. ``color,bin=2``). Raises ``RuntimeError`` if the
    process exits non-zero.

    Args:
        pdf_path: Path to the PDF file.
        printer: Windows printer name exactly as shown in the Printers list.
        sumatra: Path to ``SumatraPDF.exe``.
        print_settings: Sumatra comma-separated settings string for this job.
    """
    args = [
        str(sumatra),
        "-silent",
        "-print-to",
        printer,
        "-print-settings",
        print_settings,
        str(pdf_path.resolve()),
    ]
    r = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip()
        raise RuntimeError(
            f"SumatraPDF failed ({r.returncode}) for {pdf_path.name}: {err or 'no output'}"
        )


def print_image_devmode(image_path: Path, printer_name: str) -> None:
    """Print a raster image via a printer device context and the driver's DEVMODE.

    Opens the printer, copies its ``DEVMODE``, sets color vs monochrome and paper
    source (``bin=``) parsed from ``PRINT_SETTINGS``, then draws the image scaled
    to fit the printable area and centered on the page. Used when
    ``PRINT_ONLY_PDF`` is False for png/jpg/… files.

    Args:
        image_path: Path to an image file Pillow can open.
        printer_name: Windows printer name.
    """
    import win32con
    import win32gui
    import win32print
    import win32ui
    from PIL import Image, ImageWin

    # Parse PRINT_SETTINGS for color + bin= (Sumatra-style hints).
    settings = {p.strip().lower() for p in PRINT_SETTINGS.split(",") if p.strip()}
    use_color = "monochrome" not in settings and "gray" not in settings
    tray_bin: int | None = None
    for token in settings:
        if token.startswith("bin="):
            try:
                tray_bin = int(token.split("=", 1)[1])
            except ValueError:
                pass

    hprinter = win32print.OpenPrinter(printer_name)
    try:
        info = win32print.GetPrinter(hprinter, 2)
        devmode = info["pDevMode"]
        if devmode is None:
            raise RuntimeError(
                "Printer returned no DEVMODE; try another driver or use PDF + Sumatra."
            )
        devmode.Fields = devmode.Fields | win32con.DM_COLOR
        devmode.Color = (
            win32con.DMCOLOR_COLOR if use_color else win32con.DMCOLOR_MONOCHROME
        )
        if tray_bin is not None:
            devmode.Fields = devmode.Fields | win32con.DM_DEFAULTSOURCE
            devmode.DefaultSource = tray_bin

        hdc = win32gui.CreateDC(None, printer_name, devmode)
        try:
            dc = win32ui.CreateDCFromHandle(hdc)
            try:
                printable_area = dc.GetDeviceCaps(win32con.HORZRES), dc.GetDeviceCaps(
                    win32con.VERTRES
                )
                printer_size = dc.GetDeviceCaps(win32con.PHYSICALWIDTH), dc.GetDeviceCaps(
                    win32con.PHYSICALHEIGHT
                )
                offset_x = dc.GetDeviceCaps(win32con.PHYSICALOFFSETX)
                offset_y = dc.GetDeviceCaps(win32con.PHYSICALOFFSETY)

                img = Image.open(image_path)
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")

                ratios = [
                    printable_area[0] / img.size[0],
                    printable_area[1] / img.size[1],
                ]
                scale = min(ratios)
                new_w = int(img.size[0] * scale)
                new_h = int(img.size[1] * scale)
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

                x = offset_x + (printer_size[0] - new_w) // 2
                y = offset_y + (printer_size[1] - new_h) // 2

                dc.StartDoc(image_path.name)
                try:
                    dc.StartPage()
                    dib = ImageWin.Dib(img)
                    dib.draw(dc.GetHandleOutput(), (x, y, x + new_w, y + new_h))
                    dc.EndPage()
                finally:
                    dc.EndDoc()
            finally:
                dc.DeleteDC()
        finally:
            win32gui.DeleteDC(hdc)
    finally:
        win32print.ClosePrinter(hprinter)


def print_via_shell_execute(path: Path) -> None:
    """Ask Windows to print a file using its default associated application.

    Uses ``ShellExecute`` with the ``print`` verb (window hidden). Tray and color
    follow the app/driver defaults, not the script's PDF keyword rules—used as
    fallback when Sumatra is missing or for non-PDF types like Word.
    """
    import win32api
    import win32con

    win32api.ShellExecute(
        0,
        "print",
        str(path.resolve()),
        None,
        ".",
        win32con.SW_HIDE,
    )


def print_via_shell_execute_on_printer(path: Path, printer_name: str) -> None:
    """Print via default app on a specific queue by temporarily changing default printer."""
    import win32print

    original = win32print.GetDefaultPrinter()
    try:
        if original != printer_name:
            win32print.SetDefaultPrinter(printer_name)
        print_via_shell_execute(path)
    finally:
        if original != printer_name:
            try:
                win32print.SetDefaultPrinter(original)
            except Exception:
                # Best effort restore; avoid masking the original print error.
                pass


def collect_files(folder: Path) -> list[Path]:
    """List files in ``folder`` (not subfolders) whose extension should be printed.

    If ``PRINT_ONLY_PDF`` is True, only ``.pdf`` files are returned. Otherwise
    includes ``IMAGE_EXTENSIONS`` and ``EXTRA_EXTENSIONS``, sorted by name.

    Args:
        folder: Directory to scan (typically ``PRINT_FOLDER``).

    Returns:
        Sorted list of file paths to process.
    """
    if PRINT_ONLY_PDF:
        exts = {".pdf"}
    else:
        exts = set(IMAGE_EXTENSIONS)
        exts.update(EXTRA_EXTENSIONS)
    files: list[Path] = []
    for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file():
            continue
        if p.suffix.lower() in exts:
            files.append(p)
    return files

def create_scaled_pdf(input_path: Path, scale: float) -> Path:
    import fitz  # PyMuPDF
    import tempfile

    doc = fitz.open(input_path)
    new_doc = fitz.open()

    for page in doc:
        rect = page.rect

        # scale dimensions manually
        new_width = rect.width * scale
        new_height = rect.height * scale

        new_page = new_doc.new_page(width=rect.width, height=rect.height)

        # center the scaled content
        x_offset = (rect.width - new_width) / 2
        y_offset = (rect.height - new_height) / 2

        new_rect = fitz.Rect(
            x_offset,
            y_offset,
            x_offset + new_width,
            y_offset + new_height,
        )

        new_page.show_pdf_page(
            new_rect,   # where to place it
            doc,
            page.number
        )

    out_path = Path(tempfile.gettempdir()) / (input_path.stem + "_scaled_temp.pdf")

    new_doc.save(out_path)
    new_doc.close()
    doc.close()

    return out_path


def install_context_menu() -> int:
    """Install Explorer context-menu entry for folder background."""
    menu_key = r"HKCU\Software\Classes\Directory\Background\shell\ONE-CLICK-PRINT-TEST"
    launcher = (Path(__file__).resolve().parent / "Run One-Click Print.bat").resolve()
    if not launcher.is_file():
        print(f"Launcher not found: {launcher}", file=sys.stderr)
        return 1

    command_value = f'cmd.exe /c ""{launcher}" "%V""'
    commands = [
        ["reg", "add", menu_key, "/ve", "/d", "ONE-CLICK-PRINT-TEST", "/f"],
        ["reg", "add", menu_key, "/v", "Icon", "/d", "imageres.dll,-5324", "/f"],
        ["reg", "add", f"{menu_key}\\command", "/ve", "/d", command_value, "/f"],
    ]

    for cmd in commands:
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print("Failed to install context-menu entry.", file=sys.stderr)
            if result.stderr.strip():
                print(result.stderr.strip(), file=sys.stderr)
            return 1

    print("Installed Explorer entry: ONE-CLICK-PRINT-TEST")
    return 0


def uninstall_context_menu() -> int:
    """Remove Explorer context-menu entry for folder background."""
    menu_key = r"HKCU\Software\Classes\Directory\Background\shell\ONE-CLICK-PRINT-TEST"
    result = subprocess.run(
        ["reg", "delete", menu_key, "/f"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        if stderr:
            print(stderr, file=sys.stderr)
        else:
            print("Context-menu entry not found or could not be removed.", file=sys.stderr)
        return 1

    print("Removed Explorer entry: ONE-CLICK-PRINT-TEST")
    return 0

def main() -> int:
    """Script entry: validate environment, gather files, print each with the right path.

    Parses arguments to get the print folder (see ``resolve_print_folder``), then
    resolves the printer, finds Sumatra (warns if missing), collects candidates,
    and for each file routes PDFs through keyword rules + Sumatra, prints images
    with DEVMODE, or uses ShellExecute. Prints status lines to stdout/stderr and
    returns 0 on success, 1 on fatal setup errors or any per-file failure.
    """
    if sys.platform != "win32":
        print("This script is intended for Windows.", file=sys.stderr)
        return 1

    args = parse_args()

    if args.install_context:
        return install_context_menu()
    if args.uninstall_context:
        return uninstall_context_menu()
    try:
        print_folder = resolve_print_folder(args.folder, args.pick)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        print(
            "Usage: python one_click_print.py [FOLDER]   or   set ONE_CLICK_PRINT_FOLDER   or   --pick",
            file=sys.stderr,
        )
        return 1

    try:
        printer = resolve_printer_name()
    except Exception as e:
        print(f"Could not resolve printer: {e}", file=sys.stderr)
        return 1

    files = collect_files(print_folder)
    if not files:
        print(f"No matching files in {print_folder}")
        return 0

    if PDF_PRINT_ENGINE == "shell" and not _queue_routing_ready():
        print(
            "PDF_PRINT_ENGINE='shell' requires queue routing for reliable tray selection.\n"
            "Set USE_PDF_QUEUE_ROUTING=True and configure PDF_QUEUE_YELLOW/PINK/WHITE "
            "to exact Windows printer queue names.",
            file=sys.stderr,
        )
        return 1

    sumatra = find_sumatra()
    if PDF_PRINT_ENGINE == "sumatra" and not sumatra:
        print(
            "Warning: SumatraPDF not found. PDFs will use ShellExecute (tray/color may not apply).\n"
            "Install SumatraPDF or add its path to SUMATRA_CANDIDATES.",
            file=sys.stderr,
        )

    print(f"Printer: {printer}")
    print(f"Folder:  {print_folder.resolve()}")
    print(f"Files:   {len(files)}")
    print(f"PDF engine: {PDF_PRINT_ENGINE!r}")
    print(f"PDF trays: white={PDF_SETTINGS_MAIN_WHITE!r}, yellow={PDF_SETTINGS_TRAY1_YELLOW!r}, pink={PDF_SETTINGS_TRAY2_PINK!r}")
    if _queue_routing_ready():
        print(
            "PDF queue routing: "
            f"white={PDF_QUEUE_WHITE!r}, "
            f"yellow={PDF_QUEUE_YELLOW!r}, "
            f"pink={PDF_QUEUE_PINK!r}"
        )
    elif USE_PDF_QUEUE_ROUTING:
        print(
            "PDF queue routing requested, but one or more queue names are empty; "
            "falling back to bin= tray routing on PRINTER_NAME.",
            file=sys.stderr,
        )
    if not PRINT_ONLY_PDF:
        print(f"Image default settings: {PRINT_SETTINGS!r}")
    print()

    errors: list[str] = []
    for path in files:
        ext = path.suffix.lower()
        try:
            if ext == ".pdf":
                rule = pdf_rule_and_settings(path.stem, printer)
                settings, label, target_printer, copies = rule
                if PDF_PRINT_ENGINE == "sumatra" and sumatra:
                    # ✅ Normal prints (unchanged)
                    for _ in range(copies):
                        print_pdf_sumatra(path, target_printer, sumatra, settings)

                    # ✅ Extra scaled-down print ONLY for white prints
                    # ✅ Extra scaled-down print ONLY for WHITE prints (reliable)
                    # ✅ Extra scaled-down print ONLY for WHITE prints
                    # White = anything that matched "print" OR defaulted to white
                    print(f"DEBUG: label = '{label}'")
                    is_white = "print" in path.stem.lower()

                    if is_white:
                        scaled_pdf = create_scaled_pdf(path, 0.6)

                        try:
                            print_pdf_sumatra(scaled_pdf, target_printer, sumatra, settings)
                            print(f"  OK (scaled 60%) {scaled_pdf.name}")
                        finally:
                            try:
                                scaled_pdf.unlink()
                            except Exception:
                                pass

                    print(
                        f"  OK (Sumatra) {path.name} → {label} x{copies} on {target_printer} [{settings}]"
                    )
                else:
                    for _ in range(copies):
                        print_via_shell_execute_on_printer(path, target_printer)
                    print(
                        f"  OK (shell)   {path.name} → {label} x{copies} on {target_printer}",
                    )
                    time.sleep(SHELLEXECUTE_PRINT_DELAY_SEC)
            elif ext in IMAGE_EXTENSIONS:
                print_image_devmode(path, printer)
                print(f"  OK (image)   {path.name}")
            else:
                print_via_shell_execute(path)
                print(f"  OK (shell)   {path.name}")
                time.sleep(SHELLEXECUTE_PRINT_DELAY_SEC)
        except Exception as e:
            msg = f"{path.name}: {e}"
            errors.append(msg)
            print(f"  FAIL         {msg}", file=sys.stderr)

    if errors:
        print(f"\nFinished with {len(errors)} error(s).", file=sys.stderr)
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())