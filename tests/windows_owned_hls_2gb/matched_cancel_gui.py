"""Native matched cancel arm; run only through the matched controller."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import matched_cancel_provenance as pv


def child(args):
    pv.verify_harness()
    import active_cancel_witness as w
    import matched_cancel_policy as policy
    from native_active_cancel_control import checkpoint
    from windows_cancel_native import EngineSubprocessWitness, Native

    role,variant=args.role,args.variant
    bundle=pv.dir_checked(args.packages)/role
    arm=pv.dir_checked(args.arm_dir)
    fixture=pv.dir_checked(args.fixture_work)
    receipt_path=arm/"result.json"
    payload={"schema":policy.SCHEMA,"status":"blocked","phase":"package_child","role":role,"variant":variant}
    original=process_watch=engine_module=activity=lock=origin=None
    try:
        pv.need(not list(arm.iterdir()),"unfresh_arm_path")
        checkpoint(receipt_path,payload)
        pinned=pv.CLEAN_ENGINE if role=="B" else pv.STOCK_ENGINE
        pv.need(Path(sys.executable).samefile(bundle/"runtime/python/python.exe"),"bundled_child_python")
        pv.need(pv.git_file(bundle/pv.ENG)==pinned and
                pv.git_file(bundle/"desktop/main.py")==pv.DELTA["desktop/main.py"][1],
                "child_package_identity")
        payload["engineBlob"]=pinned
        payload["cpu"]=policy.cpu()
        payload["phase"]="fixture_child"
        checkpoint(receipt_path,payload)
        native=Native()
        folder=pv.dir_checked(fixture/"fixture")
        playlist=pv.read_small(folder/"index.m3u8",128*1024)
        manifest=pv.ld(pv.read_small(fixture/"fixture-manifest.json",128*1024))
        assets=w.fixture_inputs(folder,playlist,manifest,native.read_prefix)
        pv.need(assets["s000000.ts"][1]==policy.FIRST_ASSET_BYTES and
                assets["s000000.ts"][3]==policy.FIRST_PREFIX,"fixed_active_asset")
        class FixedFirstAssetOrigin(w.PacedOrigin):
            def reserve(self,prefix):
                if prefix!=policy.FIRST_PREFIX:
                    return None
                observed=super().reserve(prefix)
                pv.need(observed is None or observed[2]<=policy.MAX_LATCH_BYTES,"first_asset_latch_too_late")
                return observed
        payload["phase"]="native_gui"
        checkpoint(receipt_path,payload)
        sys.path.insert(0,str(bundle/"desktop"))
        import main as gui  # preserves production preload before Qt imports
        import engine as engine_module
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        app=QApplication([])
        app.setQuitOnLastWindowClosed(False)
        pv.need(app.platformName()=="windows" and gui.VERSION=="1.20.6","native_qt_or_version")
        dest=arm/"save"; dest.mkdir()
        fixed_path=dest.resolve(strict=True)
        state=arm/"state"
        lock=gui.acquire_app_lock(state)
        pv.need(lock is not None,"native_store_lock")
        activity=gui.ActivityLog(state,version=gui.VERSION)
        engine=gui.Engine(bundle,state,activity=activity)
        engine.save_settings({"download_folder":str(fixed_path),"folder_confirmed":True,
                              "output":"original","quality":"highest","scan_after_download":False,
                              "concurrent_downloads":1,"host_concurrent_downloads":1})
        window=gui.MainWindow(engine)
        window.show()
        app.processEvents()
        pv.need(window.isVisible() and int(window.winId()) and window.download_button.isEnabled()
                and not window.items and not window.workers and not engine.store.history()
                and window.upscale_combo.currentData()=="off","fresh_gui_original_quality")
        if variant==policy.SENTINEL:
            policy.add_foreign(dest)
        original=engine_module.subprocess
        process_watch=EngineSubprocessWitness(native,bundle)
        engine_module.subprocess=process_watch
        payload["phase"]="wait_live_first_asset"
        checkpoint(receipt_path,payload)
        with FixedFirstAssetOrigin(playlist,assets) as origin:
            payload["nonceEvidence"]=pv.data_sha(origin.nonce.encode("ascii"))
            window.url_input.setText(origin.url)
            QTest.mouseClick(window.download_button,Qt.MouseButton.LeftButton)
            found=None; own_noise=False
            deadline=monotonic()+76.0
            while monotonic()<deadline:
                app.processEvents()
                if window.items:
                    pv.need(len(window.items)==1,"one_native_job")
                    job,item=next(iter(window.items.items()))
                    req=item.request
                    pv.need((req.url,Path(req.folder).resolve(),req.quality,req.output,req.upscale)
                            ==(origin.url,fixed_path,"highest","original","off") and job!=policy.FOREIGN_ID,
                            "actual_gui_request")
                    pv.need(item.stage not in ("error","complete","cancelled"),"premature_native_terminal")
                    stage=dest/f".myvideoapp-{job}.tmp"
                    digest=w.request_digest(origin.url,fixed_path)
                    row=engine.store.get(job)
                    if row and stage.is_dir():
                        pv.need(row["job_id"]==job and row["request_digest"]==digest and row["upscale"]=="off",
                                "native_storage_identity")
                        if item.stage=="downloading" and job in window.workers:
                            if variant==policy.SENTINEL and not own_noise:
                                # Insert only unrelated, new, scoped data after the genuine app selected media.
                                selection=stage/"selection.json"
                                if not selection.is_file():
                                    sleep(.018)
                                    continue
                                policy.add_own_noise(stage,job,digest)
                                own_noise=True
                            found=w.witness(origin,stage,job,digest,native.read_prefix)
                            if found:
                                break
                sleep(.018)
            pv.need(found is not None, "native_part_share_denied" if origin.outcomes["sharing_denied"]
                    else "no_first_asset_payload_witness")
            token,part_name,part_bytes,asset_prefix=found
            payload["phase"]="native_child_lifecycle"
            handles,errors=process_watch.statuses()
            pv.need(not errors and Counter(role_name for role_name,_ in handles)==
                    Counter(("ffmpeg-version","ffprobe-version","extract")) and
                    all(status==0 for _,status in handles) and not native.descendant_ids(),
                    "native_metadata_process_gate")
            button=window.cards[job].action
            pv.need(button.isVisible() and button.isEnabled() and item.stage=="downloading"
                    and not item.cancel.is_set(),"exact_visible_cancel")
            payload["phase"]="real_cancel_click"
            with origin.for_click(token) as clicked:
                QTest.mouseClick(button,Qt.MouseButton.LeftButton)
            pv.need(item.cancel.is_set(),"card_did_not_request_cancel")
            origin.note_cancel_acknowledged()
            payload["witness"]={"sameNonce":True,"ownedMarkerAndDbMatched":True,"visibleNativeCancel":True,
                                "storedPrefixBytes":w.CHUNK,"prefixSha256":asset_prefix,
                                "stagedFileBytesAtRead":part_bytes,"remoteBodyBytesAtLatch":token[2],
                                "assetBytes":token[3],"clickAgeMs":(clicked-token[1])*1000.0}
            payload["phase"]="terminal_dwell"
            checkpoint(receipt_path,payload)
            since=None; last=None
            cutoff=clicked+10.0
            while monotonic()<cutoff:
                app.processEvents()
                active,*counts=origin.poll()
                gates=engine.resources.snapshot()
                idle=not any(r["used"] or r["waiting"] for r in gates.values())
                if item.stage=="cancelled" and idle and not window.workers and not window.pending and not active and not engine._active:
                    now=monotonic()
                    if since is None:
                        since=now; last=counts
                    pv.need(counts==last,"origin_not_quiet")
                    if now-since>=1.0:
                        dwell,elapsed=now-since,now-clicked
                        break
                else:
                    pv.need(since is None,"origin_reopened_after_quiet")
                sleep(.018)
            else:
                raise pv.Gate("unjoined_native_after_cancel")
            row=engine.store.get(job)
            events=[entry["event"] for entry in activity.recent(limit=200) if entry["job_id"]==job]
            pv.need(row and row["stage"]=="cancelled" and not row["filepath"] and not item.filepath and
                    row["request_digest"]==digest and row["upscale"]=="off" and
                    events.count("download.cancel_requested")==events.count("download.cancelled")==1 and
                    events.index("download.cancel_requested")<events.index("download.cancelled") and
                    not set(events)&{"publish.begin","publish.end","download.completed","download.failed"},
                    "persisted_cancel_not_exact")
            current,errors=process_watch.statuses()
            pv.need(current==handles and not errors and not native.descendant_ids() and
                    not any(r["used"] or r["waiting"] for r in engine.resources.snapshot().values()),
                    "native_resources_not_quiet")
            payload["terminal"]={"uiAndDbCancelled":True,"cancelEventOrder":True,
                                 "committedOutput":False,"resourceGatesQuiet":True,
                                 "knownNativeChildrenExited":len(handles),"postClickOriginDwellMs":dwell*1000,
                                 "endToQuietDwellMs":elapsed*1000}
            payload["phase"]="ownership_and_residue"
            payload["cleanup"]=policy.cleanup_snapshot(dest,stage,job,digest,part_name,asset_prefix,
                                                        variant,role,native.read_prefix)
        payload.update(status="native_cancel_witnessed",phase="done")
        checkpoint(receipt_path,payload)
        window.close()
        app.processEvents()
        return 0
    except Exception as exc:
        from active_cancel_witness import Blocked
        payload["status"]="blocked"
        payload["failure"]=exc.phase if isinstance(exc,pv.Gate) else exc.code if isinstance(exc,Blocked) else type(exc).__name__
        if origin is not None and (rejection := origin.rejection_diagnostics()) is not None:
            payload["originRejectionDiagnostics"] = rejection
        checkpoint(receipt_path,payload)
        return 1
    finally:
        if original is not None:
            engine_module.subprocess=original
        if process_watch is not None:
            process_watch.close()
        if activity is not None:
            activity.close()
        if lock is not None:
            lock.unlock()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--packages",type=Path,required=True)
    p.add_argument("--fixture-work",type=Path,required=True)
    p.add_argument("--arm-dir",type=Path,required=True)
    p.add_argument("--role",choices=("A","B"),required=True)
    p.add_argument("--variant",choices=("clean","sentinel"),required=True)
    a=p.parse_args()
    if sys.platform!="win32":
        print("native Windows only; no native app or evidence opened",file=sys.stderr)
        return 3
    return child(a)


if __name__=="__main__":
    raise SystemExit(main())
