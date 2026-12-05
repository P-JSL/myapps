"""Project one native development proof, with no paths, media or per-frame checksums."""
import argparse
import hashlib
import importlib.util
import json
import stat
from pathlib import Path

MATRIX_SHA="205844a6455a9dcc9113c2bc6a0fdb605976f802ed1f1a2ccd3d41a639fc2926"
OLD_SHA="3a9e974aec582e147fb156b151ae54de045f839315110f0fb99a19c7b33c0d47"
T="atadenoise=0a=0.030:0b=0.060:s=5:p=1"
PHASES=("init","runtime","capability","owned_fixtures","timed_pairs","opt_out_and_geometry",
        "actual_processing_cancellation","untimed_uv","complete")
DETAILS=("native_environment","runtime_registry","codec_unsupported","capability_failed",
         "input_contract","fixture_uniqueness","codec_contract","framehash_boundary",
         "framehash_parse","framehash_clock","owned_path","not_classified")
SCHEMA="myapps-owned-windows-T-native-dev-v1"

def demand(ok):
    if not ok:
        raise ValueError("invalid_development_receipt")

def exact(obj,names):
    demand(type(obj) is dict and set(obj)==set(names))
    return obj

def duplicate(items):
    out={}
    for k,v in items:
        demand(k not in out)
        out[k]=v
    return out

def reject_constant(_):
    raise ValueError("nonfinite_development_receipt")

def short_file(path,maximum):
    st=path.lstat()
    demand(stat.S_ISREG(st.st_mode) and not getattr(st,"st_file_attributes",0)&0x400 and 0<st.st_size<=maximum)
    with path.open("rb") as f:
        data=f.read(maximum+1)
    demand(0<len(data)<=maximum)
    return data

def configuration():
    base=Path(__file__).parent
    mat=short_file(base/"windows_owned_t_native_dev_matrix.json",8192)
    original=short_file(base/"windows_opt_in_denoise_receipt.py",24000)
    demand(hashlib.sha256(mat).hexdigest()==MATRIX_SHA and hashlib.sha256(original).hexdigest()==OLD_SHA)
    spec=json.loads(mat,object_pairs_hook=duplicate,parse_constant=reject_constant)
    im=importlib.util.spec_from_file_location("locked_visual_projection",base/"windows_opt_in_denoise_receipt.py")
    checker=importlib.util.module_from_spec(im)
    im.loader.exec_module(checker)
    checker.CASES=tuple((r[0],r[1]) for r in spec["fixtures"])
    checker.FILTER=T
    return spec,checker

def closed(phase="runner_boundary",detail="missing_or_invalid",rows=0):
    return dict(schema=SCHEMA,status="not_measured",phase=phase,detail=detail,verified_row_count=rows,
                development_only=True,performance_qualified=False,release_qualified=False,independent_visual_gate="not_tested")

def project(d,native_ok,spec,checker):
    base=("schema","status","phase","verified_rows")
    demand(type(d) is dict and d.get("schema")=="myapps-owned-windows-T-dev-raw-v1"
           and d.get("phase") in PHASES and type(d.get("verified_rows")) is int and 0<=d["verified_rows"]<=12)
    if not native_ok:
        exact(d,(*base,"detail"))
        demand(d["status"]=="stopped" and d["phase"]!="complete" and d["detail"] in DETAILS)
        out=closed(d["phase"],d["detail"],d["verified_rows"])
        if d["phase"] in ("init","runtime","capability"):
            out["status"]="not_evaluated"
        return out
    exact(d,(*base,"encoder","rows","uv","runtime","bypass","cancellation","summary"))
    demand(d["phase"]=="complete" and d["status"]=="measured" and d["verified_rows"]==12
           and d["encoder"] in ("libopenh264","mpeg4") and d["runtime"]==spec["priorRegistry"]["runtimeIdentity"])
    projected=checker.project(dict(phase="complete",status="measured",frozen_filter=T,rows=d["rows"],
                                   runtime=d["runtime"],bypass=d["bypass"],cancellation=d["cancellation"],
                                   summary=d["summary"]),True)
    uv=d["uv"]
    demand(type(uv) is list and len(uv)==12)
    for a,row in zip(uv,projected["rows"],strict=True):
        exact(a,("tag","pre_equal","post_equal"))
        demand(a["tag"]==row["tag"])
        for key in ("pre_equal","post_equal"):
            demand(type(a[key]) is list and len(a[key])==2
                   and all(type(i) is int and 0<=i<=72 for i in a[key]))
    same=all(x["pre_equal"]==[72,72] for x in uv)
    next_dev=same and projected["summary"]["numeric_gate"] and projected["summary"]["optional_processing_budget_gate"]
    out=closed("complete",None,12)
    del out["detail"]
    out.update(status="measured",development_disposition="dev_continue_only" if next_dev else "screen_rejected",
               encoder=d["encoder"],runtime=projected["runtime"],bypass_passed=True,cancellation=projected["cancellation"],
               rows=projected["rows"],summary=projected["summary"],uv_frame_count=72,uv_pre_all_equal=same,uv_equals=uv)
    return out

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument("--raw",type=Path,required=True)
    p.add_argument("--export",type=Path,required=True)
    p.add_argument("--native-rc",type=int,required=True)
    a=p.parse_args(argv)
    try:
        spec,checker=configuration()
        observations=json.loads(short_file(a.raw,65536),object_pairs_hook=duplicate,parse_constant=reject_constant)
        out=project(observations,a.native_rc==0,spec,checker)
    except (OSError,ValueError,TypeError,AttributeError,RecursionError,OverflowError):
        out=closed()
    payload=(json.dumps(out,separators=(",",":"),ensure_ascii=True,allow_nan=False)+"\n").encode("ascii")
    demand(0<len(payload)<=32768)
    with a.export.open("xb") as f:
        f.write(payload)
    print("Owned T development proof: "+out["status"])
    return 0 if out["status"]=="measured" else 1

if __name__=="__main__":
    raise SystemExit(main())
