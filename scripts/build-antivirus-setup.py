"""Build the Windows per-user antivirus helper installer from the verified desktop Python runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "native"


def stage_python_runtime(app, files, target):
    prefix = "runtime/python/"
    runtime = (app / "runtime/python").resolve()
    for name, expected in files.items():
        if not name.startswith(prefix):
            continue
        relative = PurePosixPath(name[len(prefix):])
        if relative.is_absolute() or not relative.parts or ".." in relative.parts or "\\" in name or ":" in name:
            raise ValueError(f"Invalid runtime path: {name}")
        if relative.parts[:2] == ("Lib", "site-packages") or relative.parts[0] == "Scripts":
            continue
        file = runtime.joinpath(*relative.parts)
        if file.is_symlink() or not file.resolve().is_relative_to(runtime):
            raise ValueError(f"Unexpected link in Python runtime: {relative}")
        destination = target.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, destination)
        with destination.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if expected != digest:
            raise ValueError(f"Runtime file differs from the verified desktop archive: {relative}")


def build(app, output):
    version = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
    manifest = json.loads((app / "APPMANIFEST.json").read_text(encoding="utf-8"))
    if manifest["version"] != version or manifest["platform"] != "win32-x64" or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("The desktop runtime must be the current Windows x64 build.")

    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    inno = Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe"
    if not compiler.is_file() or not inno.is_file():
        raise FileNotFoundError("Windows .NET Framework compiler and Inno Setup 6 are required.")

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="my-video-app-antivirus-") as temporary:
        stage = Path(temporary)
        stage_python_runtime(app, manifest["files"], stage / "runtime")
        if not all((stage / "runtime" / file).is_file() for file in ("python.exe", "LICENSE.txt", "Lib/os.py")):
            raise ValueError("The Python runtime or its license is missing.")
        for file in ("setup_windows.py", "antivirus_host.py", "windows_antivirus.py", "internal_scan.py"):
            shutil.copyfile(NATIVE / file, stage / file)
        subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                        f"/out:{stage / 'MyVideoAppAntivirusHost.exe'}", str(NATIVE / "windows_host_launcher.cs")], check=True)
        script = stage / "antivirus-setup.iss"
        script.write_text((NATIVE / script.name).read_text(encoding="utf-8"), encoding="utf-8-sig")
        subprocess.run([str(inno), f"/DAppVersion={version}", f"/DStageDir={stage}", f"/O{output}", str(script)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-root", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    build(args.app_root.resolve(), args.artifacts.resolve())
