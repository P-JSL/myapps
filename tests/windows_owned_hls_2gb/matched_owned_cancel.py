"""Offline/native paired control for a904219 stock and its exact one-regex cleanup derivative."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import matched_cancel_provenance as pv

WATCHDOG=110
STOCK_TREE="cf6678f2b002d11557020c61f1aba35245834d58f2c8f322a0806934da23c139"
STOCK_MANIFEST="49945014f3a139b088642acc157fabeb9cb6a8e19ab44d34f892a64f11d1a750"


def get_handles(stage):
    a=pv.scan(stage/"packages"/"A","A",need_tree=STOCK_TREE,need_manifest=STOCK_MANIFEST)
    b=pv.scan(stage/"packages"/"B","B",need_tree=pv.CLEAN_TREE,need_manifest=pv.CLEAN_MANIFEST)
    evidence=pv.verify_delta(a,b)
    return {"A":a,"B":b},evidence


def stage_inputs(stage,source):
    pv.verify_harness()
    import bench_owned_hls as r2
    import stage_public_inputs as donor
    stage=pv.dir_checked(stage)
    pv.need(not list(stage.iterdir()),"fresh_native_stage")
    r2.gate_disk(stage,12*r2.GIB)
    inputs=stage/"inputs"; inputs.mkdir()
    packages=stage/"packages"; packages.mkdir()
    desktop=donor.fetch_file(inputs,*donor.INPUTS[0])
    pv.construct(desktop,source,packages)
    seed=donor.fetch_file(inputs,*donor.INPUTS[3])
    donor.extract_seed_tool(seed,stage/"owned-seed-tool")
    return 0


def bundle_for_arm(stage,role):
    a=role=="A"
    return pv.scan(stage/"packages"/role,role,need_tree=STOCK_TREE if a else pv.CLEAN_TREE,
                   need_manifest=STOCK_MANIFEST if a else pv.CLEAN_MANIFEST)[0]


def child_evidence(path,role,variant):
    import matched_cancel_policy as policy
    value=pv.ld(pv.read_small(path,20_000))
    pv.need(isinstance(value,dict) and value.get("schema")==policy.SCHEMA and
            value.get("role")==role and value.get("variant")==variant,"child_evidence_scope")
    return value


def arm(stage,fixture,role,variant,arm_dir):
    # Revalidate the entire package immediately before each executable launch, not just the regex.
    verified_python=bundle_for_arm(stage,role)
    arm_dir.mkdir()
    profile=arm_dir.parent/(arm_dir.name+"-profile")
    profile.mkdir()
    env={k:v for k,v in os.environ.items() if k.lower() not in {
         "no_proxy","http_proxy","https_proxy","all_proxy","qt_qpa_platform","qt_plugin_path",
         "qt_qpa_platform_plugin_path","localappdata"}}
    env.update({"NO_PROXY":"127.0.0.1,localhost","LOCALAPPDATA":str(profile),"QT_QPA_PLATFORM":"windows"})
    argv=[str(verified_python),"-I","-B",str(HERE/"matched_cancel_gui.py"),"--packages",
          str(stage/"packages"),"--fixture-work",str(fixture),"--arm-dir",str(arm_dir),
          "--role",role,"--variant",variant]
    result=arm_dir/"result.json"
    with subprocess.Popen(argv,env=env,cwd=arm_dir,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,shell=False) as child:
        try:
            status=child.wait(timeout=WATCHDOG)
        except subprocess.TimeoutExpired:
            child.kill() # own isolated arm only. A forced exit is always blocked.
            child.wait(timeout=5)
            try:
                last=child_evidence(result,role,variant).get("phase")
            except (OSError,ValueError,TypeError,pv.Gate):
                last=None
            return {"status":"blocked","role":role,"variant":variant,
                    "failure":"forced_native_watchdog","phase":last}
    evidence=child_evidence(result,role,variant)
    if status:
        evidence["status"]="blocked"
        evidence.setdefault("failure","native_child_nonzero")
    return evidence


def assert_original_settings(own_arm):
    db=own_arm/"desktop"/"state"/"desktop.sqlite3"
    pv.safe(db)
    with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=1) as c:
        rows=c.execute("SELECT quality, output, upscale, stage FROM jobs").fetchall()
    pv.need(rows==[("highest","original","off","complete")],"full_save_not_original_quality")


def control(stage,report):
    pv.verify_harness()
    import active_cancel_witness as w
    import bench_owned_hls as r2
    import matched_cancel_policy as policy
    from native_active_cancel_control import checkpoint
    import pilot
    stage=pv.dir_checked(stage)
    pv.dir_checked(report.parent)
    pv.need(not os.path.lexists(report),"fresh_result_path")
    out={"schema":policy.SCHEMA,"status":"blocked","phase":"package_attestation",
         "stockSourceCommit":pv.SOURCE,"scope":"same a904219 source, one owned-cleanup regex only",
         "candidateUsed":False,"performanceQualified":False,"noUserMedia":True,
         "pairOrder":list(policy.ORDER),"sentinelOrder":policy.SENTINEL_ORDER,"fullSaveOrder":policy.SAVE_ORDER,
         "pairs":[],"sentinels":[],"fullSave":[]}
    try:
        checkpoint(report,out)
        official=stage/"packages"/"official-desktop"
        common=pv.scan(official,"shipping",need_tree=pv.SHIPPING_TREE,need_manifest=pv.SHIPPING_MANIFEST)
        pv.need(Path(sys.executable).samefile(common[0]),"wrong_controller_interpreter")
        _package,pair_identity=get_handles(stage)
        out["packages"]=pair_identity
        cpu=out["cpu"]=policy.cpu()
        out["phase"]="exact_owned_fixture"
        checkpoint(report,out)
        r2.gate_disk(stage,12*r2.GIB)
        fixture=stage/"fixture-work"; fixture.mkdir()
        seed=pv.dir_checked(stage/"owned-seed-tool")
        tools=pilot.ffmpeg_identity(official)

        def build_seed(filename,tiny):
            r2.bounded_cmd(["node",r2.HERE/"owned-seed.mjs",seed,"tiny" if tiny else "full",filename],150)

        folder,playlist,manifest=r2.make_fixture(fixture,*tools,pilot.MIN_BYTES,False,seed_builder=build_seed)
        identity=pilot.fixture_identity(manifest,playlist)
        pv.need(tuple(identity[n] for n in ("bodyBytes","bodyCount","playlistSha256","orderedAssetLedgerSha256"))
                ==w.FIXTURE,"native_fixture_rebuild")
        out["fixture"]=identity
        cancel=stage/"cancel-arms"; cancel.mkdir()
        for index,order in enumerate(policy.ORDER,1):
            out["phase"]=f"clean_pair_{index}"
            current=[]
            out["pairs"].append(current)
            for offset,role in enumerate(order,1):
                out["candidateUsed"] |= role=="B"
                checkpoint(report,out)
                result=arm(stage,fixture,role,policy.CLEAN,cancel/f"p{index}-{offset}-{role}")
                current.append(result)
                checkpoint(report,out)
                pv.need(policy.valid_arm(result,role,policy.CLEAN,cpu),"invalid_clean_arm")
        out["phase"]="paired_sentinel_arms"
        for index,role in enumerate(policy.SENTINEL_ORDER,1):
            checkpoint(report,out)
            result=arm(stage,fixture,role,policy.SENTINEL,cancel/f"sentinel-{index}-{role}")
            out["sentinels"].append(result)
            checkpoint(report,out)
            pv.need(policy.valid_arm(result,role,policy.SENTINEL,cpu),"invalid_sentinel_arm")
        pv.need(policy.valid_pair_set(out["pairs"],out["sentinels"],cpu),"paired_cancel_proof")
        out["phase"]="source_full_decode"
        checkpoint(report,out)
        ffmpeg,ffprobe=tools
        source_probe=r2.probe_media(ffprobe,folder/"index.m3u8")
        source_decoded=r2.stream_sig(ffmpeg,folder/"index.m3u8",pilot.VERIFY_TIMEOUT)
        pv.need(source_decoded==policy.FULL_AV and source_probe["video"]==["h264",1280,720]
                and source_probe["audio"]==["aac","48000",1],"decoded_source_not_exact")
        out["fullSourceDecodedSha256"]=source_decoded
        seen={a["nonceEvidence"] for group in out["pairs"] for a in group}
        seen.update(a["nonceEvidence"] for a in out["sentinels"])
        with r2.LocalOrigin(folder,playlist,manifest,delay_ms=0,verify_served_digests=True) as host:
            for index,role in enumerate(policy.SAVE_ORDER,1):
                out["phase"]=f"uncancelled_full_save_{role}"
                checkpoint(report,out)
                interpreter=bundle_for_arm(stage,role)
                location=stage/"packages"/role
                todir=stage/f"quality-{index}-{role}"; todir.mkdir()
                nonce,row=pilot.measure_job(host,todir,"desktop",location,interpreter,None,None,None,
                                             manifest,source_probe,source_decoded,ffmpeg,ffprobe)
                assert_original_settings(todir)
                nonce_hash=pv.data_sha(nonce.encode("ascii"))
                pv.need(nonce_hash not in seen,"media_nonce_reuse")
                seen.add(nonce_hash)
                # A full save timing may exist internally, but is not unconditionally interpreted or surfaced.
                row.pop("elapsedSecDiagnosticOnly",None)
                row.update({"role":role,"nonceEvidence":nonce_hash,"originalScaleConfirmed":True})
                out["fullSave"].append(row)
        pv.need(policy.valid_save(out["fullSave"]) and len(seen)==10,"paired_original_quality_parity")
        _final,final_identity=get_handles(stage)
        pv.need(final_identity==pair_identity and policy.cpu()==cpu,"native_package_or_affinity_drift")
        out["phase"]="done"
        out["status"]="matched_cancel_and_save_pass"
        out["identicalSavedContainerBytes"]=out["fullSave"][0]["outputSha256"]==out["fullSave"][1]["outputSha256"]
        checkpoint(report,out)
        return 0
    except Exception as exc:
        out["failure"]=exc.phase if isinstance(exc,pv.Gate) else type(exc).__name__
        if getattr(exc,"step",None) in {"owned_directory","locked_wasm_seed","seed_media_probe",
                                       "native_hls_stream_copy","playlist_and_segment_identity"}:
            out["fixtureFailureStep"]=exc.step
        checkpoint(report,out)
        return 1


def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("stage","control"))
    p.add_argument("--stage",type=Path,required=True)
    p.add_argument("--source-a904",type=Path)
    p.add_argument("--report",type=Path)
    a=p.parse_args()
    if sys.platform!="win32":
        print("native Windows only; no candidate executables or report opened",file=sys.stderr)
        return 3
    if a.mode=="stage" and a.source_a904 is not None and a.report is None:
        try:
            return stage_inputs(a.stage.absolute(),a.source_a904.absolute())
        except Exception as exc:
            summary=exc.phase if isinstance(exc,pv.Gate) else type(exc).__name__
            print(f"paired package inputs blocked: {summary}",file=sys.stderr)
            return 1
    if a.mode=="control" and a.report is not None and a.source_a904 is None:
        return control(a.stage.absolute(),a.report.absolute())
    p.error("stage takes exact frozen source; control takes an owned report path")


if __name__=="__main__":
    raise SystemExit(main())
