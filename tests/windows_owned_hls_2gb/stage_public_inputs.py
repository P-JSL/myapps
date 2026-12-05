#!/usr/bin/env python3
"""Acquire only public, digest-pinned release/tool inputs for the Windows pilot."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import tarfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

# The exact test sibling is excluded from sys.path by Python -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_owned_hls as r2

RELEASE = "https://github.com/P-JSL/myapps/releases/download/v1.20.6"
DOWNLOAD_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
                  "registry.npmjs.org"}
INPUTS = (
    ("desktop.zip", RELEASE + "/my-video-app-desktop-windows-x64.zip",
     "a0b53065ca671651f5889affb53d996f900d19b22c0efc8d3f390b4a5c0154b3", 450_000_000),
    ("missav.zip", RELEASE + "/my-video-app-extension-missav.zip",
     "d8dacea311e46907ed223eac50b3a08fa778c9f17b3a9193613af33f40a7b324", 8_000_000),
    ("playwright.tgz", "https://registry.npmjs.org/playwright-core/-/playwright-core-1.64.1.tgz",
     "3af03703c967c95037454f2283f709d53ce804a4776d4219d319f5bbcc2a0185", 20_000_000),
)


def permitted_origin(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname in DOWNLOAD_HOSTS and p.port in (None, 443) \
        and p.username is None and p.password is None


class FixedPublicRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        r2.check(permitted_origin(newurl), "Public build input redirect is not the fixed HTTPS origin.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_file(stage, internal, url, sha, maximum):
    r2.check(permitted_origin(url), "Unknown public input origin.")
    path = stage / internal
    digest = hashlib.sha256()
    read = 0
    opener = build_opener(FixedPublicRedirects())
    with opener.open(Request(url, headers={"User-Agent": "myapps-owned-windows-pilot",
                                          "Accept-Encoding": "identity"}), timeout=50) as response:
        r2.check(response.status == 200 and permitted_origin(response.geturl()), "Unexpected build input response.")
        with path.open("xb") as out:
            while chunk := response.read(1 << 20):
                read += len(chunk)
                r2.check(read <= maximum, "A pinned release input exceeded its size bound.")
                digest.update(chunk)
                out.write(chunk)
    r2.check(read > 0 and digest.hexdigest() == sha, "Published input SHA-256 mismatch.")
    return path


def relative_name(name, prefix):
    if "\\" in name or "\x00" in name or name.startswith("/") or ":" in name:
        raise RuntimeError("Unsafe archive name.")
    parts = name.rstrip("/").split("/")
    r2.check(parts[0] == prefix and all(p not in {"", ".", ".."} and p.rstrip(" .") == p for p in parts),
             "Unsafe archive path or unexpected root.")
    return PurePosixPath(*parts[1:])


def copy_member(source, dest, size):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as out:
        actual = 0
        while chunk := source.read(1 << 20):
            actual += len(chunk)
            r2.check(actual <= size, "Archive member exceeded its declared size.")
            out.write(chunk)
    r2.check(actual == size, "Incomplete archive member.")


def extract_zip(archive, dest, prefix, ceiling, max_members):
    dest.mkdir()
    seen = set()
    total = 0
    with ZipFile(archive) as zipped:
        for m in zipped.infolist():
            rel = relative_name(m.filename, prefix)
            kind = stat.S_IFMT(m.external_attr >> 16)
            r2.check(kind in (0, stat.S_IFDIR if m.is_dir() else stat.S_IFREG),
                     "Archive contains a link or special member.")
            if m.is_dir():
                continue
            key = rel.as_posix().casefold()
            total += m.file_size
            r2.check(key != "." and key not in seen and len(seen) < max_members and total <= ceiling,
                     "Archive exceeds its checked tree limits.")
            seen.add(key)
            with zipped.open(m) as source:
                copy_member(source, dest.joinpath(*rel.parts), m.file_size)
    r2.check(seen, "Archive has no payload.")


def extract_tool(archive, dest):
    dest.mkdir(parents=True)
    total = 0
    seen = set()
    with tarfile.open(archive, "r:gz") as package:
        for m in package:
            rel = relative_name(m.name, "package")
            if m.isdir():
                continue
            total += m.size
            key = rel.as_posix().casefold()
            r2.check(m.isfile() and key != "." and key not in seen and len(seen) < 5000 and total < 100_000_000,
                     "Unexpected npm package archive shape.")
            seen.add(key)
            with package.extractfile(m) as source:
                copy_member(source, dest.joinpath(*rel.parts), m.size)
    manifest = json.loads((dest / "package.json").read_text(encoding="utf-8"))
    r2.check(manifest["name"] == "playwright-core" and manifest["version"] == "1.64.1",
             "Unexpected verified npm package identity.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stage", type=Path, required=True)
    args = ap.parse_args()
    phase = "trusted_staging"
    try:
        r2.check(sys.platform == "win32", "The runner staging command is Windows only.")
        stage = r2.trusted_dir(args.stage)
        r2.check(not list(stage.iterdir()), "Expected a new empty owned staging directory.")
        r2.gate_disk(stage, 12 * r2.GIB)
        for item, phase, unpack in (
            (INPUTS[0], "desktop_release", lambda archive: extract_zip(archive, stage / "desktop", "MyVideoApp",
                                                                       1_400_000_000, 7000)),
            (INPUTS[1], "extension_release", lambda archive: extract_zip(archive, stage / "extension",
                "my-video-app-missav", 8_500_000, 80)),
            (INPUTS[2], "playwright_package", lambda archive: extract_tool(
                archive, stage / "playwright" / "node_modules" / "playwright-core")),
        ):
            archive = fetch_file(stage, *item)
            unpack(archive)
            archive.unlink()
        # A private resolver root, not an npm install into the product tree.
        (stage / "playwright" / "package.json").write_text('{"private":true}\n', encoding="ascii")
        print("Exact public release/tool input SHA-256 checks and staging passed.", flush=True)
        return 0
    except Exception as error:
        print(f"Owned Windows input staging blocked in {phase} ({type(error).__name__}).",
              file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
