"""Strict independent acceptance for matched native active-cancel proofs and retained data."""
import hashlib
import json

import active_cancel_witness as w
import matched_cancel_provenance as pv

SCHEMA = "native-owned-matched-cancel-v1"
ORDER = ("AB","BA","AB")
SENTINEL_ORDER = "BA"
SAVE_ORDER = "BA"
CLEAN = "clean"
SENTINEL = "sentinel"
FOREIGN_ID = "f"*32
FOREIGN_DIGEST = "e"*64
OWN_EXPECTED = {"notes.keep": b"owned-fixture unrelated sibling; must survive\n",
                "nested/source-77.mp4.part-Frag199.part": b"nested owned-fixture sentinel; must survive\n"}
OTHER_EXPECTED = {"owner.json": json.dumps({"job_id":FOREIGN_ID,"request_digest":FOREIGN_DIGEST}).encode(),
                  "source-7.mp4.part-Frag199.part": b"different owner sentinel; must survive\n"}
FIXTURE_BODY_BYTES=w.FIXTURE[0]
FIXTURE_ASSETS=w.FIXTURE[1]
FULL_AV={"v":"cbe14d9523eaab3a2abc1be04315a1bbbbb55af43fe57b0b03cd926f04d209ae",
         "a":"d4b771a2e29371657de73db149f2d782c5378c030e53b405ebb14bc4af0eef7a"}
FIRST_PREFIX="2015f39cf476ee937b1fee2574ff6e2bac2c00afd5a74cb99640c88bd4787e78"
FIRST_ASSET_BYTES=7895060
MAX_LATCH_BYTES=6*w.CHUNK


def cpu():
    import ctypes as c
    from ctypes import wintypes as wt
    import os
    import sys
    pv.need(sys.platform=="win32","native_cpu")
    k=c.WinDLL("kernel32",use_last_error=True)
    get=k.GetCurrentProcess
    get.argtypes=[]; get.restype=wt.HANDLE
    masks=k.GetProcessAffinityMask
    masks.argtypes=[wt.HANDLE,c.POINTER(c.c_size_t),c.POINTER(c.c_size_t)]; masks.restype=wt.BOOL
    groups=k.GetActiveProcessorGroupCount
    groups.argtypes=[]; groups.restype=wt.WORD
    proc,host=c.c_size_t(),c.c_size_t()
    count=groups()
    pv.need(count==1 and masks(get(),c.byref(proc),c.byref(host)) and proc.value and
            host.value and proc.value & host.value==proc.value, "cpu_affinity_shape")
    return {"groupCount":count,"affinityMask":proc.value,"systemMask":host.value,
            "logicalCpu":os.cpu_count()}


def add_files(parent,files):
    for rel,body in sorted(files.items()):
        path=parent/rel
        path.parent.mkdir(exist_ok=True)
        pv.safe(path.parent,True)
        with path.open("xb") as f:
            f.write(body)


def add_foreign(dest):
    foreign=dest/f".myvideoapp-{FOREIGN_ID}.tmp"
    foreign.mkdir()
    add_files(foreign,OTHER_EXPECTED)
    return foreign


def add_own_noise(stage,job,digest):
    w.checked_owner(stage,job,digest)
    add_files(stage,OWN_EXPECTED)


def sentinel_check(root,wanted):
    actual={}
    for rel,body in wanted.items():
        file=root/rel
        pv.safe(file.parent,True)
        pv.need(pv.safe(file).st_size==len(body) and file.read_bytes()==body,"sentinel_changed")
        actual[rel]=pv.data_sha(body)
    return actual


def cleanup_snapshot(dest,stage,job,digest,witness_part,prefix_sha,variant,role,read_prefix):
    pv.need(variant in (CLEAN,SENTINEL) and role in ("A","B"),"cleanup_variant")
    remaining=set(dest.iterdir())
    expect=set()
    if role=="A" or variant==SENTINEL:
        expect.add(stage)
    foreign=dest/f".myvideoapp-{FOREIGN_ID}.tmp"
    if variant==SENTINEL:
        expect.add(foreign)
    pv.need(remaining==expect,"unexpected_save_or_missing_owned_stage")
    checksum=None
    if stage in expect:
        w.checked_owner(stage,job,digest)
        authorized={"owner.json"}
        if variant==SENTINEL:
            actual_own=sentinel_check(stage,OWN_EXPECTED)
            actual_other=sentinel_check(foreign,OTHER_EXPECTED)
            pv.need({x.name for x in (stage/"nested").iterdir()}=={"source-77.mp4.part-Frag199.part"}
                    and {x.name for x in foreign.iterdir()}==set(OTHER_EXPECTED),"sentinel_extra_member")
            checksum=pv.tree_sha({"own":actual_own,"otherOwner":actual_other})
            authorized.update(("notes.keep","nested"))
        residues=[p for p in stage.iterdir() if p.name not in authorized]
        pv.need(all(w.PART.fullmatch(p.name) and pv.safe(p).st_size>0 for p in residues),"unexpected_owned_member")
    else:
        residues=[]
    if role=="A":
        pv.need(len(residues)>=1 and (stage/witness_part) in residues and
                hashlib.sha256(read_prefix(stage/witness_part,w.CHUNK)).hexdigest()==prefix_sha,
                "a904_stock_residue_not_reproduced")
    else:
        pv.need(not residues,"cleanup_candidate_residue")
    return {"remainingOwnedFragments":len(residues),"stageAbsent":stage not in remaining,
            "sentinelMode":variant==SENTINEL,"sentinelSha256":checksum,
            "outsideUnchanged":variant==SENTINEL}


def is_count(x):
    return type(x) is int


def valid_arm(row,role,variant,expected_cpu):
    if not isinstance(row,dict):
        return False
    if not (row.get("schema")==SCHEMA and row.get("status")=="native_cancel_witnessed" and
            row.get("role")==role and row.get("variant")==variant and row.get("cpu")==expected_cpu and
            row.get("engineBlob")=={"A":pv.STOCK_ENGINE,"B":pv.CLEAN_ENGINE}[role]):
        return False
    signal,tail,cleanup=(row.get(k,{}) for k in ("witness","terminal","cleanup"))
    if not all(isinstance(k,dict) for k in (signal,tail,cleanup)):
        return False
    sent,part,age=tuple(signal.get(k) for k in ("remoteBodyBytesAtLatch","stagedFileBytesAtRead","clickAgeMs"))
    dwell,elapsed=tuple(tail.get(k) for k in ("postClickOriginDwellMs","endToQuietDwellMs"))
    consts=(signal.get("sameNonce") is True and signal.get("ownedMarkerAndDbMatched") is True and
            signal.get("visibleNativeCancel") is True and signal.get("storedPrefixBytes")==w.CHUNK and
            signal.get("prefixSha256")==FIRST_PREFIX and signal.get("assetBytes")==FIRST_ASSET_BYTES and
            tail.get("uiAndDbCancelled") is True and tail.get("cancelEventOrder") is True and
            tail.get("committedOutput") is False and tail.get("knownNativeChildrenExited")==3 and
            tail.get("resourceGatesQuiet") is True and isinstance(row.get("nonceEvidence"),str) and
            w.HEX.fullmatch(row["nonceEvidence"]) is not None)
    if not consts or not (is_count(sent) and w.BODY_MIN<=sent<=MAX_LATCH_BYTES and
                         is_count(part) and w.CHUNK<=part<FIRST_ASSET_BYTES and type(age) in (int,float) and
                         0<=age<350 and type(dwell) in (int,float) and type(elapsed) in (int,float) and
                         1000<=dwell<=elapsed<10000):
        return False
    n=cleanup.get("remainingOwnedFragments")
    if not is_count(n) or not (n>=1 if role=="A" else n==0):
        return False
    if variant==CLEAN:
        return (cleanup.get("stageAbsent") is (role=="B") and cleanup.get("sentinelMode") is False and
                cleanup.get("outsideUnchanged") is False and cleanup.get("sentinelSha256") is None)
    return (cleanup.get("stageAbsent") is False and cleanup.get("sentinelMode") is True and
            cleanup.get("outsideUnchanged") is True and isinstance(cleanup.get("sentinelSha256"),str) and
            w.HEX.fullmatch(cleanup["sentinelSha256"]) is not None)


def valid_pair_set(rows,sentinels,expected_cpu):
    if len(rows)!=3 or not all(len(pair)==2 for pair in rows) or len(sentinels)!=2:
        return False
    for order,arms in zip(ORDER,rows):
        if not all(valid_arm(arm,role,CLEAN,expected_cpu) for role,arm in zip(order,arms)):
            return False
    if not all(valid_arm(arm,role,SENTINEL,expected_cpu) for role,arm in zip(SENTINEL_ORDER,sentinels)):
        return False
    if sentinels[0]["cleanup"]["sentinelSha256"]!=sentinels[1]["cleanup"]["sentinelSha256"]:
        return False
    nonces=[row["nonceEvidence"] for pair in rows for row in pair]+[row["nonceEvidence"] for row in sentinels]
    return len(set(nonces))==8


def valid_save(rows):
    if not isinstance(rows,list) or len(rows)!=2:
        return False
    for role,row in zip(SAVE_ORDER,rows):
        if not (isinstance(row,dict) and row.get("role")==role and row.get("originalScaleConfirmed") is True and row.get("freshBodyBytes")==FIXTURE_BODY_BYTES and
                row.get("freshBodyCount")==FIXTURE_ASSETS and row.get("fullAssetDigestsMatch") is True and
                row.get("outputDecodedSha256")==FULL_AV and row.get("unexpectedSaveFiles")==0 and
                row.get("video")==["h264",1280,720] and row.get("audio")==["aac","48000",1] and
                type(row.get("outputBytes")) is int and row["outputBytes"]>2_000_000_000 and
                type(row.get("durationSec")) in (int,float) and 1227.0<=row["durationSec"]<=1227.6):
            return False
    return rows[0]["video"]==rows[1]["video"] and rows[0]["audio"]==rows[1]["audio"]
