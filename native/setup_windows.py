"""Register the installed Windows helper with Chrome for the current user."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import winreg

NAME = "com.myvideoapp.antivirus"
KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{NAME}"
ROOT = Path(__file__).absolute().parent
MANIFEST = ROOT / f"{NAME}.json"
HOST = ROOT / "MyVideoAppAntivirusHost.exe"


def install(ids):
    if not ids or any(not re.fullmatch(r"[a-p]{32}", extension_id) for extension_id in ids):
        raise ValueError("Supply at least one valid Chrome extension ID.")
    if not HOST.is_file() or MANIFEST.is_symlink():
        raise ValueError("The installed helper or manifest path is invalid.")
    manifest = {
        "name": NAME,
        "description": "My Video App system antivirus bridge",
        "path": str(HOST),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{id}/" for id in sorted(set(ids))],
    }
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=ROOT, delete=False) as output:
        temporary = Path(output.name)
        json.dump(manifest, output, indent=2)
    try:
        temporary.replace(MANIFEST)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, access=winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, "", 0, winreg.REG_SZ, str(MANIFEST))
    finally:
        temporary.unlink(missing_ok=True)


def uninstall():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as handle:
            path, kind = winreg.QueryValueEx(handle, "")
        if kind == winreg.REG_SZ and os.path.normcase(path) == os.path.normcase(str(MANIFEST)):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
    except FileNotFoundError:
        pass
    MANIFEST.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--extension-ids")
    mode.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    if args.uninstall:
        uninstall()
    else:
        install(args.extension_ids.split())
