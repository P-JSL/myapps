#!/usr/bin/env python3
"""One Windows shipping-build storage/compatibility probe on an owned HLS fixture."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace

# The exact test sibling is excluded from sys.path by Python -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_owned_hls as r2

MIN_BYTES = 2_000_000_001
MAX_SOURCE_BYTES = 2_750_000_000
CHROMIUM = "156.0.8078.4"
CLIENT_TIMEOUT = 420
VERIFY_TIMEOUT = 420
DISK_BEFORE_FIXTURE = 12 * r2.GIB


def phase_budget(source_bytes, product):
    # After fixture generation: reserve an input, muxed output and Browser save
    # (all can coexist for Chrome). Most desktop outputs need only two.
    copies = 3 if product == "extension" else 2
    return max(8 * r2.GIB, math.ceil(copies * source_bytes * 1.12) + r2.GIB)


def ffmpeg_identity(bundle):
    pairs = (("ffmpeg", bundle / "runtime/ffmpeg/ffmpeg.exe"),
             ("ffprobe", bundle / "runtime/ffmpeg/ffprobe.exe"))
    for name, path in pairs:
        r2.check(r2.regular(path), "Required bundled verifier is missing or unsafe.")
        version = r2.bounded_cmd([path, "-version"], 20).splitlines()[0]
        r2.check(version.startswith(f"{name} version ") and "g6882969ce9" in version,
                 "Locked native verifier fingerprint differs.")
    return tuple(path for _, path in pairs)


def fixture_identity(info, playlist):
    segments = info["segments"]
    hashes = [x["sha256"] for x in segments]
    lengths = [x["bytes"] for x in segments]
    r2.check(len(hashes) == len(set(hashes)), "The owned segment byte identities are not distinct.")
    r2.check(MIN_BYTES <= sum(lengths) <= MAX_SOURCE_BYTES and sum(lengths) == info["servedAssetBytes"],
             "Owned fixture is not within its declared byte bounds.")
    return {
        "bodyBytes": sum(lengths),
        "bodyCount": len(segments),
        "allAssetDigestsDistinct": True,
        "playlistSha256": hashlib.sha256(playlist).hexdigest(),
        "orderedAssetLedgerSha256": hashlib.sha256(
            json.dumps(segments, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest(),
    }


def measure_job(host, work, product, bundle, py, extension, ext_id, playwright_root, info,
                source_probe, source_decoded, ffmpeg, ffprobe, *, client_timeout=CLIENT_TIMEOUT):
    budget = phase_budget(info["servedAssetBytes"], product)
    free = r2.gate_disk(work, budget)
    directory = work / product
    directory.mkdir()
    nonce, url = host.register()
    env = {k: v for k, v in os.environ.items()
           if k.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}}
    env.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    if product == "desktop":
        localappdata = directory / "localappdata"
        localappdata.mkdir()
        env["LOCALAPPDATA"] = str(localappdata)
        command = [py, "-I", "-B", Path(r2.__file__).resolve(), "desktop-child",
                   "--app-root", bundle, "--url", url, "--arm-dir", directory,
                   "--timeout", client_timeout]
    else:
        command = ["node", r2.HERE / "extension-driver.mjs", playwright_root,
                   extension, ext_id["version"], ext_id["optionsPage"], url, directory, client_timeout]
    r2.bounded_cmd(command, client_timeout + 80, env=env)
    audit = host.validate(nonce)
    r2.check(audit["bodyCount"] == len(info["segments"])
             and audit["freshBodyBytes"] == info["servedAssetBytes"]
             and audit["servedAssetDigestsVerified"] is True, "Fresh-byte proof is incomplete.")
    record = json.loads((directory / "client.json").read_text(encoding="utf-8"))
    if product == "extension":
        r2.check(record.get("chrome") == CHROMIUM and record.get("platform") == "win32"
                 and record.get("extensionVersion") == "1.20.6", "Installed browser identity differs.")
    else:
        r2.check(record.get("guiVersion") == "1.20.6" and record.get("platform") == "windows",
                 "Loaded native GUI differs from the shipping application.")
    output = r2.verify_output(record, directory, info, source_probe,
                              SimpleNamespace(ffmpeg=ffmpeg, ffprobe=ffprobe, timeout=VERIFY_TIMEOUT))
    r2.check(record["decoded"] == source_decoded and record["probe"]["audio"] == source_probe["audio"],
             "The output lost or changed decoded source media or audio parameters.")
    owned_save = directory / "save"
    saved_entries = list(owned_save.iterdir())
    r2.check(len(saved_entries) == 1 and output.samefile(saved_entries[0]),
             "An unexpected temporary or partial save remains.")
    output.unlink()
    r2.check(not list(owned_save.iterdir()), "Expected the completed test output to be removed.")
    return nonce, {
        "client": product,
        "elapsedSecDiagnosticOnly": record["elapsedSec"],
        "outputBytes": record["savedBytes"],
        "outputSha256": record["savedSha256"],
        "outputDecodedSha256": record["decoded"],
        "video": record["probe"]["video"],
        "audio": record["probe"]["audio"],
        "durationSec": record["probe"]["duration"],
        "freshBodyBytes": audit["freshBodyBytes"],
        "freshBodyCount": audit["bodyCount"],
        "fullAssetDigestsMatch": True,
        "unexpectedSaveFiles": 0,
        "freeBytesBeforeClient": free,
        "minFreeBytesForClient": budget,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "desktop", "extension", "playwright-root", "report"):
        p.add_argument("--" + name, type=Path, required=True)
    a = p.parse_args()
    summary = {"schema": "owned-windows-hls-shipping-pilot-v1", "status": "blocked",
               "scope": "owned generic HLS with shipping v1.20.6, not a real site",
               "phase": "native_windows", "originDelayMs": 0, "candidateUsed": False,
               "performanceQualified": False, "qualityImprovementMeasured": False,
               "noUserMedia": True, "runs": []}
    report = a.report.absolute()
    r2.trusted_dir(report.parent)
    r2.check(not report.exists(), "Report already exists.")
    pending = report.with_name(report.name + ".next")
    r2.check(not pending.exists(), "Report checkpoint already exists.")

    def checkpoint(phase):
        summary["phase"] = phase
        r2.write_json(pending, summary)
        # This is the solely owned, explicitly supplied result path.
        os.replace(pending, report)

    try:
        checkpoint("native_windows")
        r2.check(sys.platform == "win32", "Only native Windows can run the shipping pilot.")
        stage = r2.trusted_dir(a.stage)
        checkpoint("disk_preflight")
        summary["freeBytesBeforeFixture"] = shutil.disk_usage(stage).free
        summary["minFreeBytesBeforeFixture"] = DISK_BEFORE_FIXTURE
        r2.gate_disk(stage, DISK_BEFORE_FIXTURE)
        checkpoint("shipping_inputs")
        bundle, py, desktop_id = r2.validate_desktop(a.desktop, "A")
        r2.check(Path(sys.executable).samefile(py), "Control runner was not the bundled Python.")
        extension, ext_id = r2.validate_extension_release(a.extension, "1.20.6")
        playwright_root = r2.trusted_dir(a.playwright_root)
        ffmpeg, ffprobe = ffmpeg_identity(bundle)
        seed_tool = r2.trusted_dir(stage / "owned-seed-tool")

        def seed_builder(output, smoke):
            r2.bounded_cmd(["node", r2.HERE / "owned-seed.mjs", seed_tool,
                            "tiny" if smoke else "full", output], 150)

        summary["desktopRuntime"] = desktop_id
        summary["extensionTreeSha256"] = ext_id["packageTreeSha256"]
        summary["extensionOfficialArchiveSha256"] = ext_id["officialArchiveSha256"]
        summary["ffmpegSha256"] = r2.sha_file(ffmpeg)
        summary["ffprobeSha256"] = r2.sha_file(ffprobe)
        # Confirm the browser and its registry identity before creating 2+ GB.
        checkpoint("browser_preflight")
        out = r2.bounded_cmd(["node", r2.HERE / "extension-driver.mjs", "--check-runtime", playwright_root,
                              extension], 85)
        r2.check(out.strip() == CHROMIUM, "Browser sanity check did not match the locked Chromium.")
        summary["chromium"] = CHROMIUM
        # Catch UI/transport mistakes before allocating the >2 GB fixture.
        tiny = Path(tempfile.mkdtemp(prefix="owned-ui-preflight-", dir=stage))
        checkpoint("generate_tiny_owned_hls")
        tiny_dir, tiny_manifest, tiny_info = r2.make_fixture(tiny, ffmpeg, ffprobe, r2.PILOT_VIDEO_MIN, True,
                                                               seed_builder=seed_builder)
        checkpoint("probe_tiny_owned_hls")
        tiny_probe = r2.probe_media(ffprobe, tiny_dir / "index.m3u8")
        checkpoint("decode_tiny_owned_hls")
        tiny_decoded = r2.stream_sig(ffmpeg, tiny_dir / "index.m3u8", 100)
        summary["preflightClientsPassed"] = []
        with r2.LocalOrigin(tiny_dir, tiny_manifest, tiny_info, delay_ms=0, verify_served_digests=True) as host:
            for product in ("desktop", "extension"):
                checkpoint("tiny_" + product)
                measure_job(host, tiny, product, bundle, py, extension, ext_id, playwright_root, tiny_info,
                            tiny_probe, tiny_decoded, ffmpeg, ffprobe, client_timeout=100)
                summary["preflightClientsPassed"].append(product)
        work = Path(tempfile.mkdtemp(prefix="owned-fixture-", dir=stage))
        checkpoint("generate_owned_hls")
        folder, playlist, info = r2.make_fixture(work, ffmpeg, ffprobe, MIN_BYTES, False,
                                                seed_builder=seed_builder)
        checkpoint("verify_owned_source_identity")
        summary["source"] = fixture_identity(info, playlist)
        checkpoint("source_media_baseline")
        source_probe = r2.probe_media(ffprobe, folder / "index.m3u8")
        source_decoded = r2.stream_sig(ffmpeg, folder / "index.m3u8", VERIFY_TIMEOUT)
        summary["source"]["decodedSha256"] = source_decoded
        summary["source"]["video"] = source_probe["video"]
        summary["source"]["audio"] = source_probe["audio"]
        summary["source"]["durationSec"] = source_probe["duration"]
        seen = set()
        with r2.LocalOrigin(folder, playlist, info, delay_ms=0, verify_served_digests=True) as host:
            # Do not overlap heavy disk phases on a standard runner.
            for product in ("desktop", "extension"):
                checkpoint("shipping_" + product)
                nonce, result = measure_job(host, work, product, bundle, py, extension, ext_id,
                                            playwright_root, info, source_probe, source_decoded, ffmpeg, ffprobe)
                r2.check(nonce not in seen, "Unexpected own nonce reuse.")
                seen.add(nonce)
                summary["runs"].append(result)
                print(f"{product}: complete fresh {result['freshBodyBytes']} bytes, "
                      f"stored {result['outputBytes']} verified bytes", flush=True)
        summary["distinctClientNonces"] = len(seen) == 2
        summary["status"] = "compatibility_smoke_pass"
        checkpoint("done")
    except Exception as error:
        # Public output contains only fixed phase/substep names and error classes.
        summary["exceptionClass"] = type(error).__name__
        if isinstance(error, r2.FixturePrepError):
            summary["fixtureFailureStep"] = error.step
            summary["fixtureFailureClass"] = type(error.__cause__).__name__
        print(f"Owned Windows shipping pilot blocked in {summary['phase']} ({summary['exceptionClass']}).",
              file=sys.stderr, flush=True)
        checkpoint(summary["phase"])
    return 0 if summary["status"] == "compatibility_smoke_pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
