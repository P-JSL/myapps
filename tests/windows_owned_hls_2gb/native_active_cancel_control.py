"""One native Windows v1.20.6 owned-HLS active-cancel control, not a comparison."""
from argparse import ArgumentParser
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from time import monotonic, sleep

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # explicit test siblings, Python -I otherwise excludes this folder
import active_cancel_witness as w

EXPECTED_TOOLS = {"ffmpeg": "84487c9a4cce09bf212bee557463dd9b6d03746f282f49c34998c06fe84b1ac1",
                  "ffprobe": "a463dbb10fd58d7278d7972a7d6dc98e5b2409decb9c31fcbd47b10048264c38"}
RUNTIME_ID = (3240, "595887766ce89636204e52eab7b4439f6d152e3b67e5b5db24da7e846ee2687c",
              "5f24ab49e2abe420c0f88a891f81a26110380bf011862826703826134e886965")
THEME_BLOB = "1b6d000b6072b6da3f0afb73bd69d4ee96f61aac"
WATCHDOG = 110
SCHEMA = "native-owned-active-cancel-control-v1"
EXPECTED_PHASES = frozenset(("child_package", "fixture_prefix", "native_gui", "wait_active_body",
       "native_child_lifecycle", "real_cancel", "terminal_observation", "cleanup_residue", "done"))
PHASE_DIAGNOSTICS = frozenset(("unsafe_owned_path", "duplicate_owner_field", "owner_size", "owner_mismatch",
       "fixture_identity", "fixture_shape", "fixture_names", "fixture_record", "fixture_member_size",
       "fixture_prefix_collision", "stale_active_witness", "origin_rejection", "preclick_origin_failure",
       "owner_name", "native_part_identity", "native_part_read", "native_part_replaced",
       "process_snapshot_partial", "process_snapshot_missing_self", "process_wait_unknown",
       "package_runtime", "platform", "packaged_interpreter", "packaged_theme", "packaged_tools",
       "native_window", "fresh_store_lock", "fresh_gui_queue", "single_job", "gui_wrong_url",
       "gui_not_active", "gui_failed_before_cancel", "native_part_sharing_blocked",
       "no_actual_active_witness", "db_identity", "metadata_children", "metadata_process_still_live",
       "gui_click_not_cancelled", "cancel_terminal_not_quiet", "persisted_terminal_identity",
       "origin_restarted", "exit_process_or_lease", "output_or_unrecognized_residue",
       "residue_not_matching", "forced_watchdog", "child_no_evidence", "child_result_shape",
       "typed_status_mismatch"))


def checkpoint(report, data):
    tmp = report.with_name(report.name + ".write")
    with tmp.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, allow_nan=False)
        f.write("\n")
    tmp.replace(report)  # both filenames originate in the fresh owned dir


def code(e):
    if isinstance(e, w.Blocked) and e.code in PHASE_DIAGNOSTICS:
        return e.code
    if isinstance(e, PermissionError):
        return "PermissionError"
    if isinstance(e, (subprocess.TimeoutExpired, TimeoutError)):
        return "TimeoutError"
    if isinstance(e, OSError):
        return "OSError"
    if isinstance(e, (ImportError, AttributeError, KeyError, FileNotFoundError)):
        return type(e).__name__
    return "RuntimeError"


def native_scope(r2, stage):
    bundle, python, spec = r2.validate_desktop(stage / "desktop", "A")
    manifest = json.loads((bundle / "APPMANIFEST.json").read_text(encoding="utf-8"))["files"]
    records = {name.removeprefix("MyVideoApp/"): value for name, value in manifest.items()}
    theme = bundle / "desktop" / "theme.py"
    w.check(r2.git_blob(theme) == THEME_BLOB and r2.sha_file(theme) == records.get("desktop/theme.py"),
            "packaged_theme")
    w.check(tuple(spec[k] for k in ("runtimeCount", "runtimeTreeSha256", "runtimeInputsSha256"))
            == RUNTIME_ID, "package_runtime")
    w.check(Path(sys.executable).samefile(python), "packaged_interpreter")
    return bundle, python


def cli_stage(r2, stage):
    import stage_public_inputs as s
    stage = r2.trusted_dir(stage)
    w.check(not list(stage.iterdir()), "unsafe_owned_path")
    r2.gate_disk(stage, 12 * r2.GIB)
    desktop_pin, seed_pin = s.INPUTS[0], s.INPUTS[3]
    w.check(desktop_pin[0] == "desktop.zip" and seed_pin[0] == "ffmpeg-core.tgz", "package_runtime")
    desktop = s.fetch_file(stage, *desktop_pin)
    s.extract_zip(desktop, stage / "desktop", "MyVideoApp", 1_400_000_000, 7000)
    desktop.unlink()
    seed = s.fetch_file(stage, *seed_pin)
    s.extract_seed_tool(seed, stage / "owned-seed-tool")
    seed.unlink()
    return 0


def accepted_child(data):
    if data.get("schema") != SCHEMA or data.get("phase") != "done" or data.get("status") != "active_cancel_observed":
        return False
    witness, terminal, cleanup = (data.get(k, {}) for k in ("witness", "terminal", "cleanup"))
    if not all(isinstance(x, dict) for x in (witness, terminal, cleanup)):
        return False
    sent, size, stage_size, age = (witness.get(k) for k in
                                ("remoteBodyBytesAtLatch", "assetBytes", "stagedFileBytesAtRead", "clickAgeMs"))
    dwell, duration = (terminal.get(k) for k in ("postClickOriginDwellMs", "endToQuietDwellMs"))
    count = cleanup.get("remainingOwnedFragments")
    residue = cleanup.get("classification")
    return (witness.get("sameActiveAsset") is True and witness.get("ownedMarkerMatched") is True
            and witness.get("visibleNativeCancel") is True and witness.get("storedPrefixBytes") == w.CHUNK
            and isinstance(witness.get("prefixSha256"), str) and w.HEX.fullmatch(witness["prefixSha256"]) is not None
            and all(type(x) is int for x in (sent, size, stage_size)) and w.BODY_MIN <= sent < size
            and w.CHUNK <= stage_size < size and type(age) in (int, float) and 0 <= age < 350
            and terminal.get("uiAndDbCancelled") is True and terminal.get("cancelEventOrder") is True
            and terminal.get("committedOutput") is False and terminal.get("resourceGatesQuiet") is True
            and terminal.get("knownNativeChildrenExited") == 3 and type(dwell) in (int, float)
            and type(duration) in (int, float) and 1000 <= dwell <= duration < 10000
            and type(count) is int and
            ((residue == "shipping_double_part_residue_reproduced" and count > 0) or
             (residue == "shipping_residue_not_reproduced" and count == 0)))


def validated_child_file(r2, dest):
    w.check(r2.regular(dest) and dest.stat().st_size < 12 * 1024, "child_no_evidence")
    observed = json.loads(dest.read_text(encoding="utf-8"))
    w.check(observed.get("schema") == SCHEMA and observed.get("phase") in EXPECTED_PHASES,
            "child_result_shape")
    return observed


def cli_controller(r2, stage, report):
    import pilot
    w.check(not report.exists() and not report.is_symlink(), "unsafe_owned_path")
    r2.trusted_dir(report.parent)
    summary = {"schema": SCHEMA, "status": "blocked", "phase": "controller_package",
               "scope": "exact windows shipping v1.20.6, one owned generic HLS cancel",
               "candidateUsed": False, "performanceQualified": False, "noUserMedia": True}
    phase = "controller_package"
    try:
        checkpoint(report, summary)
        stage = r2.trusted_dir(stage)
        r2.gate_disk(stage, 12 * r2.GIB)
        bundle, python = native_scope(r2, stage)
        ffmpeg, ffprobe = pilot.ffmpeg_identity(bundle)
        w.check(all(r2.sha_file(path) == EXPECTED_TOOLS[k] for k, path in
                    (("ffmpeg", ffmpeg), ("ffprobe", ffprobe))), "packaged_tools")
        phase = "generate_exact_owned_fixture"
        summary["phase"] = phase
        checkpoint(report, summary)
        work = stage / "control-run"
        work.mkdir()
        seed_tool = r2.trusted_dir(stage / "owned-seed-tool")

        def seed_builder(output, smoke):
            r2.bounded_cmd(["node", r2.HERE / "owned-seed.mjs", seed_tool,
                            "tiny" if smoke else "full", output], 150)

        folder, playlist, manifest = r2.make_fixture(work, ffmpeg, ffprobe, pilot.MIN_BYTES,
                                                     False, seed_builder=seed_builder)
        source = pilot.fixture_identity(manifest, playlist)
        w.check(tuple(source[k] for k in ("bodyBytes", "bodyCount", "playlistSha256",
                                          "orderedAssetLedgerSha256")) == w.FIXTURE, "fixture_identity")
        summary["fixture"] = source
        summary["phase"] = phase = "watchdog_native_child"
        checkpoint(report, summary)
        local = work / "localappdata"
        local.mkdir()
        dest = work / "child-report.json"
        env = {k: v for k, v in os.environ.items()
               if k.lower() not in {"no_proxy", "http_proxy", "https_proxy", "all_proxy", "qt_qpa_platform",
                                    "qt_plugin_path", "qt_qpa_platform_plugin_path", "localappdata"}}
        env.update({"NO_PROXY": "127.0.0.1,localhost", "LOCALAPPDATA": str(local),
                    "QT_QPA_PLATFORM": "windows"})
        command = [str(python), "-I", "-B", str(Path(__file__).resolve()), "child",
                   "--stage", str(stage), "--report", str(dest)]
        with subprocess.Popen(command, env=env, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, shell=False) as child:
            try:
                returned = child.wait(timeout=WATCHDOG)
            except subprocess.TimeoutExpired:
                # This is failure-only cleanup of our own interpreter, never test evidence.
                child.kill()
                child.wait(timeout=5)
                try:
                    last = validated_child_file(r2, dest)
                except (OSError, ValueError, TypeError, AttributeError, w.Blocked):
                    last = {}
                if last:
                    summary["lastNativePhaseBeforeForcedExit"] = last["phase"]
                raise w.Blocked("forced_watchdog") from None
        child_result = validated_child_file(r2, dest)
        summary["observation"] = child_result
        passed = returned == 0 and accepted_child(child_result)
        w.check(passed or child_result.get("status") == "blocked", "typed_status_mismatch")
        summary["phase"] = child_result["phase"]
        summary["status"] = "active_cancel_observed" if passed else "blocked"
        checkpoint(report, summary)
        return 0 if passed else 1
    except Exception as err:
        summary["phase"] = phase
        summary["failure"] = code(err)
        if getattr(err, "step", None) in {"owned_directory", "locked_wasm_seed", "seed_media_probe",
                                        "native_hls_stream_copy", "playlist_and_segment_identity"}:
            summary["fixtureStage"] = err.step
        checkpoint(report, summary)
        return 1


def gui_child(r2, stage, report):
    from windows_cancel_native import EngineSubprocessWitness, Native
    summary = {"schema": SCHEMA, "phase": "child_package", "status": "blocked"}
    proc = original = engine_module = lock = activity = None
    try:
        stage = r2.trusted_dir(stage)
        work = r2.trusted_dir(stage / "control-run")
        w.check(not report.exists() and r2.trusted_dir(report.parent) == work, "unsafe_owned_path")
        # The parent independently scanned all package/runtime bytes immediately before spawn.
        bundle = r2.trusted_dir(stage / "desktop")
        w.check(Path(sys.executable).samefile(bundle / "runtime" / "python" / "python.exe"), "packaged_interpreter")
        w.check(r2.git_blob(bundle / "desktop" / "main.py") == "bba246032121e43e90622162fcbdb19f10af2854",
                "package_runtime")
        native = Native()
        summary["phase"] = "fixture_prefix"
        checkpoint(report, summary)  # typed result survives native process errors/timeouts
        folder = r2.trusted_dir(work / "fixture")
        input_info = work / "fixture-manifest.json"
        w.check(w.safe(input_info, stat.S_ISREG).st_size < 128 * 1024, "fixture_shape")
        playlist_path = folder / "index.m3u8"
        w.check(w.safe(playlist_path, stat.S_ISREG).st_size < 128 * 1024, "fixture_shape")
        playlist = playlist_path.read_bytes()
        manifest = json.loads(input_info.read_text(encoding="utf-8"))
        assets = w.fixture_inputs(folder, playlist, manifest, native.read_prefix)
        summary["phase"] = "native_gui"
        checkpoint(report, summary)
        sys.path.insert(0, str(bundle / "desktop"))
        # Match the shipping preload path before Qt feature inspection.
        import main as gui
        import engine as engine_module
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        w.check(gui.VERSION == "1.20.6", "package_runtime")
        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        w.check(app.platformName() == "windows", "native_window")
        state = work / "state"
        dest = work / "save"
        dest.mkdir()
        lock = gui.acquire_app_lock(state)
        w.check(lock is not None, "fresh_store_lock")
        activity = gui.ActivityLog(state, version=gui.VERSION)
        engine = gui.Engine(bundle, state, activity=activity)
        engine.save_settings({"download_folder": str(dest), "folder_confirmed": True, "output": "original",
                              "quality": "highest", "scan_after_download": False,
                              "concurrent_downloads": 1, "host_concurrent_downloads": 1})
        window = gui.MainWindow(engine)
        window.show()
        app.processEvents()
        w.check(window.isVisible() and int(window.winId()) and window.download_button.isEnabled(), "native_window")
        w.check(not window.items and not window.workers and not engine.store.history(), "fresh_gui_queue")
        bound_dest = dest.resolve()
        original = engine_module.subprocess
        proc = EngineSubprocessWitness(native, bundle)
        engine_module.subprocess = proc
        summary["phase"] = "wait_active_body"
        checkpoint(report, summary)
        with w.PacedOrigin(playlist, assets) as origin:
            window.url_input.setText(origin.url)
            QTest.mouseClick(window.download_button, Qt.MouseButton.LeftButton)
            deadline = monotonic() + 76.0  # leave setup and 10 s post-click room under outer watchdog
            found = None
            while monotonic() < deadline:
                app.processEvents()
                if window.items:
                    w.check(len(window.items) == 1, "single_job")
                    job_id, item = next(iter(window.items.items()))
                    req = item.request
                    w.check((req.url, Path(req.folder).resolve(), req.quality, req.output)
                            == (origin.url, bound_dest, "highest", "original"), "gui_wrong_url")
                    w.check(item.stage not in ("complete", "error", "cancelled"), "gui_failed_before_cancel")
                    directory = dest / f".myvideoapp-{job_id}.tmp"
                    digest = w.request_digest(origin.url, bound_dest)
                    db = engine.store.get(job_id)
                    if db is not None and directory.exists():
                        w.check(db["job_id"] == job_id and db["request_digest"] == digest, "db_identity")
                        if item.stage == "downloading" and job_id in window.workers:
                            found = w.witness(origin, directory, job_id, digest, native.read_prefix)
                            if found:
                                break
                sleep(.018)
            w.check(found is not None, "native_part_sharing_blocked" if origin.outcomes["sharing_denied"]
                    else "no_actual_active_witness")
            token, part_name, part_size, prefix_digest = found
            summary["phase"] = "native_child_lifecycle"
            statuses, errors = proc.statuses()
            w.check(not errors and Counter(role for role, _ in statuses)
                    == Counter(("ffmpeg-version", "ffprobe-version", "extract")), "metadata_children")
            w.check(all(status == 0 for _, status in statuses) and not native.descendant_ids(),
                    "metadata_process_still_live")
            button = window.cards[job_id].action
            w.check(button.isVisible() and button.isEnabled() and
                    item.stage == "downloading" and not item.cancel.is_set(), "gui_not_active")
            summary["phase"] = "real_cancel"
            with origin.for_click(token) as clicked:
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            w.check(item.cancel.is_set(), "gui_click_not_cancelled")
            summary["witness"] = {"sameActiveAsset": True, "ownedMarkerMatched": True, "storedPrefixBytes": w.CHUNK,
                                  "stagedFileBytesAtRead": part_size, "prefixSha256": prefix_digest,
                                  "remoteBodyBytesAtLatch": token[2], "assetBytes": token[3],
                                  "clickAgeMs": (clicked - token[1]) * 1000.0, "visibleNativeCancel": True}
            summary["phase"] = "terminal_observation"
            checkpoint(report, summary)
            since, last = None, None
            end = clicked + 10
            while monotonic() < end:
                app.processEvents()
                active, *counts = origin.poll()
                resources = engine.resources.snapshot()
                def quiet():
                    return not any(v["used"] or v["waiting"] for v in resources.values())
                if (item.stage == "cancelled" and not window.workers and not window.pending and not active
                        and quiet() and not engine._active):
                    now = monotonic()
                    if since is None:
                        since, last = now, counts
                    w.check(counts == last, "origin_restarted")
                    if now - since >= 1.0:
                        final_dwell = now - since
                        final_elapsed = now - clicked
                        break
                else:
                    if since is not None:
                        raise w.Blocked("origin_restarted")
                sleep(.018)
            else:
                raise w.Blocked("cancel_terminal_not_quiet")
            state_row = engine.store.get(job_id)
            events = [row["event"] for row in activity.recent(limit=200)
                      if row["job_id"] == job_id]
            w.check(state_row and state_row["stage"] == "cancelled" and not state_row["filepath"]
                    and state_row["request_digest"] == digest and not item.filepath
                    and events.count("download.cancel_requested") == 1 and events.count("download.cancelled") == 1
                    and events.index("download.cancel_requested") < events.index("download.cancelled")
                    and not set(events) & {"publish.begin", "publish.end", "download.completed", "download.failed"},
                    "persisted_terminal_identity")
            final_statuses, errors = proc.statuses()
            w.check(not errors and final_statuses == statuses and not native.descendant_ids()
                    and quiet(), "exit_process_or_lease")
            summary["terminal"] = {"uiAndDbCancelled": True, "cancelEventOrder": True, "committedOutput": False,
                                   "resourceGatesQuiet": True, "knownNativeChildrenExited": len(statuses),
                                   "postClickOriginDwellMs": final_dwell * 1000.0,
                                   "endToQuietDwellMs": final_elapsed * 1000.0}
            summary["phase"] = "cleanup_residue"
            remaining = list(dest.iterdir())
            if remaining:
                w.check(remaining == [directory], "output_or_unrecognized_residue")
                w.checked_owner(directory, job_id, digest)
                leftover = directory / part_name
                w.check(leftover.is_file() and hashlib.sha256(native.read_prefix(leftover, w.CHUNK)).hexdigest()
                        == prefix_digest, "residue_not_matching")
                fragments = [p for p in directory.iterdir() if p.name != "owner.json"]
                w.check(all(w.PART.fullmatch(p.name) and w.safe(p, stat.S_ISREG).st_size > 0 for p in fragments),
                        "output_or_unrecognized_residue")
                summary["cleanup"] = {"classification": "shipping_double_part_residue_reproduced",
                                      "remainingOwnedFragments": len(fragments)}
            else:
                summary["cleanup"] = {"classification": "shipping_residue_not_reproduced",
                                      "remainingOwnedFragments": 0}
        # Test result is fixed before any orderly app closing. Never use close/cancel-for-shutdown as the test action.
        summary.update(status="active_cancel_observed", phase="done")
        checkpoint(report, summary)
        window.close()
        app.processEvents()
        return 0
    except Exception as err:
        summary["failure"] = code(err)
        if report.parent.is_dir():
            checkpoint(report, summary)
        return 1
    finally:
        if original is not None:
            engine_module.subprocess = original
        if proc is not None:
            proc.close()
        if activity is not None:
            activity.close()
        if lock is not None:
            lock.unlock()


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("stage", "control", "child"))
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--report", type=Path)
    a = p.parse_args()
    if sys.platform != "win32":
        print("native Windows only; no app or report created", file=sys.stderr)
        return 3
    import bench_owned_hls as r2
    if a.mode == "stage":
        try:
            return cli_stage(r2, a.stage.absolute())
        except Exception as err:
            print(f"owned desktop/fixture staging blocked ({code(err)})", file=sys.stderr)
            return 1
    if a.report is None:
        p.error("control/child requires --report")
    if a.mode == "control":
        return cli_controller(r2, a.stage.absolute(), a.report.absolute())
    return gui_child(r2, a.stage.absolute(), a.report.absolute())


if __name__ == "__main__":
    raise SystemExit(main())

