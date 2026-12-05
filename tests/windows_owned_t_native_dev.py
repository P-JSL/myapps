"""Private T-versus-original Windows development harness, never a product qualifier."""
from __future__ import annotations
import argparse
from fractions import Fraction
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time

BASE = "cc711d689f3cf111c3d1363402510909c4cd035f"
MATRIX_SHA = "205844a6455a9dcc9113c2bc6a0fdb605976f802ed1f1a2ccd3d41a639fc2926"
ORIGINAL_HARNESS_SHA = "88cf24347f65e5119b9c24962c968989faaa75dd92062f9b36966bb92f84261d"
T = "atadenoise=0a=0.030:0b=0.060:s=5:p=1"
CAP = 32768
N, FPS = 72, 24
COLOR = ("-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709")
SET_COLOR = "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
TONE = "aevalsrc=(0.45*sin(2*PI*701*t)+0.20*sin(2*PI*1123*t))*gte(n\\,60000)*lt(n\\,67200):s=48000:d=3"
PHASES = ("init","runtime","capability","owned_fixtures","timed_pairs",
          "opt_out_and_geometry","actual_processing_cancellation","untimed_uv","complete")
DETAILS = ("native_environment","runtime_registry","codec_unsupported","capability_failed",
           "input_contract","fixture_uniqueness","codec_contract","framehash_boundary",
           "framehash_parse","framehash_clock","owned_path","not_classified")

class Stop(RuntimeError):
    pass

def demand(ok, detail="not_classified"):
    if not ok:
        raise Stop(detail)

def digest(src):
    with src.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def load_exact(filename, sha):
    path = Path(__file__).with_name(filename)
    demand(digest(path)==sha,"runtime_registry")
    s = importlib.util.spec_from_file_location(filename.removesuffix(".py"),path)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m

def matrix():
    p=Path(__file__).with_name("windows_owned_t_native_dev_matrix.json")
    data=p.read_bytes()
    demand(len(data)<=8192 and hashlib.sha256(data).hexdigest()==MATRIX_SHA,"runtime_registry")
    return json.loads(data)

def tri(n, p):
    r=n%p
    return min(r,p-r)

def shift(motion,n):
    if motion=="still":
        return 24,34,False
    if motion=="diagonal":
        return 24+2*(3*n//16),34+2*(5*n//24),False
    if motion=="bounce":
        return 24+2*tri(n,24),34+2*tri(n,32),False
    demand(motion=="hard_cut","input_contract")
    return (42,54,True) if n>=36 else (24,34,False)

def limit(value, hi):
    return min(max(value,16),hi)

def y_sample(motif,x,y,seed):
    v=40+(x//9+2*(y//11)+seed%31)%85
    if motif=="canal":
        m=(x+y*y//79+seed)%155
        v+=38*(9<=m<=17)-16*(87<=m<=92)
    elif motif=="ticks":
        v+=78*((x+seed)%37<3 and (y//21)%3!=0)+32*((y+seed)%53 in (8,9))
    elif motif=="roof":
        v+=62*((abs(x-3*y)+seed)%143<19)-20*((x+y+seed)%83<3)
    else:
        demand(motif=="tesserae","input_contract")
        v+=37*((x//13+y//17+seed)%2==0)-12*(x%13 in (0,1) or y%17 in (0,1))
    return limit(v,235)

def raster(motif,w,h,seed):
    yy=[bytes(y_sample(motif,x,y,seed) for x in range(w+128)) for y in range(h+128)]
    uu=[bytes(limit(128+(3*(u//9)+v//6+seed)%49-24+10*(u%47<12),240)
              for u in range(w//2+64)) for v in range(h//2+64)]
    vv=[bytes(limit(128+(2*(v//7)+u//4+seed//9)%51-25-11*(v%39<14),240)
              for u in range(w//2+64)) for v in range(h//2+64)]
    return yy,uu,vv

def planar_bytes(grid,w,h,x,y,plane,cut,n):
    d=1 if plane==0 else 2
    bright=235 if plane==0 and 30<=n<=33 else 64 if plane==0 else 128
    fixed=bytes([bright])*(96//d)
    anchor_lo,anchor_hi=32//d,128//d
    compliment=251 if plane==0 else 256
    permitted=235 if plane==0 else 240
    table=bytes(compliment-z if 16<=z<=permitted else z for z in range(256)) if cut else None
    chunks=[]
    for row in range(h//d):
        src=grid[y//d+row][x//d:x//d+w//d]
        if cut:
            src=src[::-1].translate(table)
        if anchor_lo<=row<anchor_hi:
            src=src[:anchor_lo]+fixed+src[anchor_hi:]
        chunks.append(src)
    return b"".join(chunks)

def generate_grid_ledger(harness,binary,where,spec,sar):
    tag,regime,motif,motion,w,h,seed,qscale,_=spec
    raw,truth,low=(where/(tag+ext) for ext in (".raw",".mkv",".mp4"))
    grid=raster(motif,w,h,seed)
    try:
        with raw.open("xb") as pipe:
            for n in range(N):
                x,y,cut=shift(motion,n)
                for j,g in enumerate(grid):
                    v=planar_bytes(g,w,h,x,y,j,cut,n)
                    demand(len(v)==(w if j==0 else w//2)*(h if j==0 else h//2),"input_contract")
                    pipe.write(v)
        demand(raw.stat().st_size==N*w*h*3//2,"input_contract")
        harness.ff(binary,["-n","-f","rawvideo","-pixel_format","yuv420p","-video_size",f"{w}x{h}",
                           "-framerate",str(FPS),"-i",raw,"-f","lavfi","-i",TONE,
                           "-map","0:v:0","-map","1:a:0","-t","3","-vf","setsar=1,"+SET_COLOR,"-c:v","ffv1","-level","3",
                           "-pix_fmt","yuv420p","-c:a","aac","-b:a","96k","-threads","2",*COLOR,truth],
                   "owned development reference")
    finally:
        raw.unlink(missing_ok=True)
    graph=f"scale={w//2}:{h//2}:flags=area,setsar={sar}"
    if regime.startswith("noise"):
        slots=(9,4,4)
        seeds=(seed,seed+17,seed+37)
        graph+=",noise="+":".join(f"c{p}s={strength}:c{p}f=t+u:c{p}_seed={source_seed}"
                                    for p,(strength,source_seed) in enumerate(zip(slots,seeds,strict=True)))
    harness.ff(binary,["-n","-i",truth,"-map","0:v:0","-map","0:a:0","-vf",graph+","+SET_COLOR,
                       "-c:v","mpeg4","-q:v",str(qscale),"-threads","2","-pix_fmt","yuv420p","-c:a","copy",
                       *COLOR,"-movflags","+faststart",low],"owned development degradation")
    return truth,low

def contract_probe(harness,probe_bin,path,w,h,sar,codec):
    probe=harness.probe(probe_bin,path)
    v=probe["streams"][0]
    demand((v["width"],v["height"],v["codec_name"],v["pix_fmt"],v["sample_aspect_ratio"],
            v.get("color_range"),v.get("color_space"),v.get("color_primaries"),v.get("color_transfer"))
           ==(w,h,codec,"yuv420p",sar,"tv","bt709","bt709","bt709"),"input_contract")
    return probe

def truth_probe(harness,probe_bin,path,w,h):
    """Verify only the owned FFV1/AAC Matroska reference, not a downloaded MP4."""
    demand(path.suffix==".mkv","input_contract")
    common=["-v","error","-threads","2","-protocol_whitelist","file,pipe"]
    # Packet duration is optional in Matroska. Do not request it or infer one.
    found=harness.run(probe_bin,[*common,"-show_streams","-show_format","-show_packets","-show_entries",
          "stream=index,codec_name,codec_type,width,height,pix_fmt,sample_aspect_ratio,color_range,color_space,color_transfer,color_primaries,time_base,sample_rate,channels:"
          "format=format_name,duration:packet=stream_index,pts,dts,data_hash",
          "-show_data_hash","sha256","-of","json",path],"owned Matroska truth streams/packets")
    raw_frames=harness.run(probe_bin,[*common,"-select_streams","v:0","-show_frames","-show_entries",
            "frame=best_effort_timestamp","-of","json",path],"owned Matroska truth video decode")
    demand(0<len(found)<=131072 and 0<len(raw_frames)<=16384,"input_contract")
    try:
        probe=json.loads(found)
        video,audio=probe["streams"]
        fmt=probe["format"]
        demand(fmt["format_name"]=="matroska,webm"
               and abs(float(fmt["duration"])-3)<=.075,"input_contract")
        demand((video["index"],video["codec_type"],video["width"],video["height"],video["codec_name"],
                video["pix_fmt"],video["sample_aspect_ratio"],video.get("color_range"),video.get("color_space"),
                video.get("color_primaries"),video.get("color_transfer"))
               ==(0,"video",w,h,"ffv1","yuv420p","1:1","tv","bt709","bt709","bt709"),"input_contract")
        demand((audio["index"],audio["codec_type"],audio["codec_name"],audio["sample_rate"],audio["channels"])
               ==(1,"audio","aac","48000",1),"input_contract")
        split=([],[])
        for p in probe["packets"]:
            slot=p["stream_index"]
            demand(type(slot) is int and slot in (0,1)
                   and type(p["pts"]) is int and type(p["dts"]) is int and p["pts"]==p["dts"]
                   and re.fullmatch(r"SHA256:[0-9a-fA-F]{64}",p["data_hash"]) is not None,
                   "input_contract")
            split[slot].append(p)
        demand(len(split[0])==N and N<len(split[1])<=2*N+8,"input_contract")
        all_pts=[]
        for stream,packets,step in zip((video,audio),split,(Fraction(1,FPS),Fraction(1024,48000)),strict=True):
            tb=stream["time_base"]
            demand(type(tb) is str and re.fullmatch(r"[1-9][0-9]{0,9}/[1-9][0-9]{0,9}",tb) is not None,
                   "input_contract")
            tick=Fraction(tb)
            demand(0<tick<=Fraction(1,1000),"input_contract")
            pts=[p["pts"] for p in packets]
            seq=[i*tick for i in pts]
            demand(abs(seq[0])<=Fraction(1,20) and all(a<b for a,b in zip(pts,pts[1:]))
                   and all(abs(q-seq[0]-n*step)<=tick for n,q in enumerate(seq)),
                   "input_contract")
            all_pts.append(pts)
        frames=json.loads(raw_frames)["frames"]
        timestamps=[f["best_effort_timestamp"] for f in frames]
        demand(len(timestamps)==N and all(type(x) is int for x in timestamps)
               and timestamps==all_pts[0],"input_contract")
        return {"audio_sha":harness.digest([p["data_hash"] for p in split[1]])}
    except (KeyError,TypeError,ValueError,OverflowError):
        raise Stop("input_contract") from None


def codec_capability(binary):
    out=limited(binary,["-hide_banner","-encoders"],time.monotonic()+30)
    if re.search(rb"(?m)^\s*V\S*\s+libopenh264\b",out):
        return "libopenh264","h264",("-c:v","libopenh264","-b:v","5M")
    demand(re.search(rb"(?m)^\s*V\S*\s+mpeg4\b",out) is not None,"codec_unsupported")
    return "mpeg4","mpeg4",("-c:v","mpeg4","-q:v","2")

def witness_app(harness,engine,binary,codec_args):
    Original=harness.app_type(engine,binary)
    class Witness(Original):
        def _run(self, arguments, cancel, **kw):
            if "-vf" in arguments:
                tokens=list(map(str,arguments))
                demand(tokens.count("-c:v")==1,"codec_contract")
                i=tokens.index("-c:v")
                demand(tuple(tokens[i:i+4])==codec_args,"codec_contract")
            # No extra FFmpeg process, reads, hashes or frame tap before the original _run clock.
            return super()._run(arguments,cancel,**kw)
    return Witness

def limited(binary,args,deadline):
    till=min(deadline,time.monotonic()+30)
    demand(till>time.monotonic(),"framehash_boundary")
    buf=bytearray()
    error=threading.Event()
    proc=subprocess.Popen([str(binary),*map(str,args)],stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    def drain():
        try:
            with proc.stdout as out:
                while True:
                    b=out.read(4096)
                    if not b:
                        break
                    if len(buf)+len(b)>CAP:
                        error.set()
                        break
                    buf.extend(b)
        except OSError:
            error.set()
    reader=threading.Thread(target=drain,daemon=True)
    reader.start()
    try:
        while proc.poll() is None and not error.is_set() and time.monotonic()<till:
            time.sleep(.02)
        remaining=till-time.monotonic()
        demand(proc.poll()==0 and remaining>0 and not error.is_set(),"framehash_boundary")
        reader.join(min(2,remaining))
        demand(not reader.is_alive() and not error.is_set() and time.monotonic()<=till,"framehash_boundary")
        return bytes(buf)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=3)
        reader.join(2)

HEX=r"[0-9a-f]{64}"
ROW=re.compile(r"([01]),\s*(-?[0-9]+),\s*(-?[0-9]+),\s*([0-9]+),\s*([0-9]+),\s*("+HEX+r")")
HEADER=re.compile(r"#(tb|media_type|codec_id|dimensions|sar) ([01]): ([\sa-z0-9/_x-]{1,42})")
META=re.compile(r"#software: Lavf[0-9.]{1,24}")

def parse_frames(payload,w,h,display):
    try:
        lines=payload.decode("ascii").splitlines()
    except UnicodeError:
        raise Stop("framehash_parse") from None
    demand(0<len(payload)<=CAP and lines[:3]==["#format: frame checksums","#version: 2","#hash: SHA256"],
           "framehash_parse")
    data={0:{},1:{}}
    rows={0:[],1:[]}
    start=False
    software=False
    for line in lines[3:]:
        if not start and META.fullmatch(line):
            demand(not software,"framehash_parse")
            software=True
            continue
        if not start and line=="#stream#, dts,        pts, duration,     size, hash":
            start=True
            continue
        if not start:
            g=HEADER.fullmatch(line)
            demand(g is not None,"framehash_parse")
            k,idx,value=g.groups()
            d=data[int(idx)]
            demand(k not in d,"framehash_parse")
            d[k]=value
            continue
        g=ROW.fullmatch(line)
        demand(g is not None,"framehash_parse")
        idx,dts,pts,duration,n,proof=g.groups()
        row=rows[int(idx)]
        demand(len(row)<N and all(len(i)<=20 for i in (dts,pts,duration,n)),"framehash_parse")
        demand(int(dts)==int(pts) and int(duration)>0 and int(n)==w*h//4,"framehash_clock")
        row.append((int(pts),proof))
    demand(start and software and len(display)==N,"framehash_parse")
    pair=[]
    for idx in (0,1):
        d=data[idx]
        demand(set(d)=={"tb","media_type","codec_id","dimensions","sar"} and len(rows[idx])==N
               and d["media_type"]=="video" and d["codec_id"]=="rawvideo" and d["dimensions"]==f"{w//2}x{h//2}"
               and d["sar"]=="1/1" and re.fullmatch(r"[1-9][0-9]{0,9}/[1-9][0-9]{0,9}",d["tb"]),
               "framehash_parse")
        tb=Fraction(d["tb"])
        seq=[n*tb for n,_ in rows[idx]]
        demand(all(i<j for i,j in zip(seq,seq[1:])) and seq[0]>=0,"framehash_clock")
        epsilon=Fraction(1,1_000_000)
        demand(all(abs(q-seq[0]-Fraction(j,FPS))<=epsilon and abs(q-Fraction(str(r)))<=epsilon
                   for j,(q,r) in enumerate(zip(seq,display,strict=True))),"framehash_clock")
        pair.append(tuple((p,hash_) for p,(_,hash_) in zip(seq,rows[idx],strict=True)))
    demand([a for a,_ in pair[0]]==[b for b,_ in pair[1]],"framehash_clock")
    return tuple(pair)

def local_file(harness,root,path,proof):
    path=Path(path)
    demand(path.is_absolute() and ".mp4"==path.suffix and path.is_relative_to(root)
           and path.resolve(strict=True)==path and harness.plain_stat(path,stat.S_ISREG) is not None,
           "owned_path")
    demand(digest(path)==proof,"owned_path")
    return path

def scale_graph(w,h,enabled):
    return (T+"," if enabled else "")+f"scale={w}:{h}:flags=lanczos,setsar=1"

def frame_tap(binary,path,graph,w,h,display,deadline):
    filter_=("[0:v:0]"+(graph+",format=yuv420p," if graph else "")+"extractplanes=u+v[u][v]")
    ars=["-hide_banner","-nostdin","-v","error","-nostats","-copyts","-filter_threads","2","-filter_complex_threads","2",
         "-threads","2","-protocol_whitelist","file,pipe","-i",path,"-filter_complex",filter_,
         "-map","[u]","-map","[v]","-an","-sn","-dn","-c:v","rawvideo","-pix_fmt","gray","-fps_mode:v","passthrough",
         "-enc_time_base:v","filter","-threads:v","1","-f","framehash","-hash","sha256","pipe:1"]
    return parse_frames(limited(binary,ars,deadline),w,h,display)

def equal_counts(a,b):
    counts=[]
    for x,y in zip(a,b,strict=True):
        demand(len(x)==len(y)==N and [n for n,_ in x]==[n for n,_ in y],"framehash_clock")
        counts.append(sum(da==db for (_,da),(_,db) in zip(x,y,strict=True)))
    return counts

def check_side(h,binary,root,item,deadline):
    row,w,hgt,source,sd,pa,pad,pb,pbd=item
    media=(local_file(h,root,source,row["source_sha"]),local_file(h,root,pa,row["a_output_sha"]),
           local_file(h,root,pb,row["b_output_sha"]))
    pre=[frame_tap(binary,media[0],scale_graph(w,hgt,f),w,hgt,sd,deadline) for f in (False,True)]
    post=[frame_tap(binary,p,None,w,hgt,d,deadline) for p,d in zip(media[1:],(pad,pbd),strict=True)]
    for p,k in zip(media,("source_sha","a_output_sha","b_output_sha"),strict=True):
        local_file(h,root,p,row[k])
    return dict(tag=row["tag"],pre_equal=equal_counts(*pre),post_equal=equal_counts(*post))

def runtime_check(h,root,spec):
    prior=h.importlib.util.spec_from_file_location("prior_bundle",Path(h.__file__).with_name("windows_no_cache_speed_pilot.py"))
    original=h.importlib.util.module_from_spec(prior)
    prior.loader.exec_module(original)
    observed=original.bundle_identity(root,"candidate")
    demand(observed==spec["priorRegistry"]["runtimeIdentity"],"runtime_registry")
    return observed

def native(args,state):
    demand(sys.platform=="win32" and os.name=="nt" and os.cpu_count()==4
           and sys.maxsize>2**32,"native_environment")
    spec=matrix()
    h=load_exact("windows_opt_in_denoise.py",ORIGINAL_HARNESS_SHA)
    root=args.app_root.resolve(strict=True)
    binary=root/"runtime"/"ffmpeg"/"ffmpeg.exe"
    probe_bin=binary.with_name("ffprobe.exe")
    state["phase"]="runtime"
    runtime=runtime_check(h,root,spec)
    # Test-module setting only; application Engine module and method remain exact stock.
    demand(h.FILTER=="atadenoise=0a=0.015:0b=0.030:s=5:p=1" and h.N==N and h.FPS==FPS,"runtime_registry")
    h.FILTER=T
    state["phase"]="capability"
    h.capability(binary,windows=True)
    encoder,output_codec,codec_args=codec_capability(binary)
    sys.path.insert(0,str(root))
    from desktop import engine
    demand(Path(engine.__file__).resolve(strict=True)==root/"desktop"/"engine.py","runtime_registry")
    App=witness_app(h,engine,binary,codec_args)
    state["phase"]="owned_fixtures"
    with tempfile.TemporaryDirectory(prefix="owned-native-t-admission-") as folder,h.origin() as origin:
        own=Path(folder).resolve(strict=True)
        fixtures=[]
        for recipe in spec["fixtures"]:
            truth,src=generate_grid_ledger(h,binary,own,recipe,"1/1")
            tag,regime,_,_,w,height,*_=recipe
            tp=truth_probe(h,probe_bin,truth,w,height)
            low=contract_probe(h,probe_bin,src,w//2,height//2,"1:1","mpeg4")
            demand(tp["audio_sha"]==low["audio_sha"],"input_contract")
            fixtures.append((recipe,truth,src,low,digest(truth),digest(src)))
        demand(len(fixtures)==12 and len({x[4] for x in fixtures})==12 and len({x[5] for x in fixtures})==12,
               "fixture_uniqueness")
        extra=("G01","control-clean","canal","still",1280,720,911329,3,"AB")
        _,unsupported=generate_grid_ledger(h,binary,own,extra,"4/3")
        contract_probe(h,probe_bin,unsupported,640,360,"4:3","mpeg4")
        extra=("G02","control-clean","ticks","diagonal",1280,720,911587,3,"AB")
        _,cancel_source=generate_grid_ledger(h,binary,own,extra,"1/1")
        contract_probe(h,probe_bin,cancel_source,640,360,"1:1","mpeg4")
        state["phase"]="timed_pairs"
        rows=[]; to_side=[]
        for recipe,truth,src,src_probe,tsha,ssha in fixtures:
            tag,regime,_,_,w,height,_,_,order=recipe
            arms={}
            for mode in order:
                arms[mode]=h.arm(App,engine,root,own,origin,src,tag+"-"+mode,mode=="B")
            out=h.verify_ab(arms["A"],arms["B"],binary,probe_bin,(w,height),src_probe,truth)
            a,_,asrc=arms["A"]; b,_,bsrc=arms["B"]
            demand(asrc["source"]==bsrc["source"]==[ssha] and tsha==digest(truth),"input_contract")
            # Independent probe of codec, exact format, and known color; no side frame reads during comparison clocks.
            ap=contract_probe(h,probe_bin,a,w,height,"1:1",output_codec)
            bp=contract_probe(h,probe_bin,b,w,height,"1:1",output_codec)
            d=dict(out,tag=tag,regime=regime,truth_sha=tsha,source_sha=ssha)
            rows.append(d)
            to_side.append((d,w,height,src,src_probe["display"],a,ap["display"],b,bp["display"]))
            state["verified_rows"]=len(rows)
        state["phase"]="opt_out_and_geometry"
        bypass=[]
        for name,src,target in (("opt-out",fixtures[0][2],"off"),("unsupported",unsupported,"720")):
            ra=h.arm(App,engine,root,own,origin,src,name+"-a",False,target=target)
            rb=h.arm(App,engine,root,own,origin,src,name+"-b",True,target=target)
            demand(ra[1] is None and rb[1] is None and ra[2]==rb[2] and digest(ra[0])==digest(rb[0]))
            bypass.append(name)
        state["phase"]="actual_processing_cancellation"
        cancel=h.arm(App,engine,root,own,origin,cancel_source,"G02-processing-cancel",True,cancelling=True)
        state["phase"]="untimed_uv"
        deadline=time.monotonic()+8*60
        side=[check_side(h,binary,own,p,deadline) for p in to_side]
        state.update(phase="complete",status="measured",encoder=encoder,rows=rows,uv=side,
                     runtime=runtime,bypass=bypass,cancellation=cancel,summary=h.summary(rows))

def main(argv=None):
    p=argparse.ArgumentParser()
    p.add_argument("--app-root",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True)
    a=p.parse_args(argv)
    state=dict(schema="myapps-owned-windows-T-dev-raw-v1",status="started",phase="init",verified_rows=0)
    rc=1
    try:
        native(a,state)
        rc=0
    except (RuntimeError,OSError,ValueError,TimeoutError,subprocess.TimeoutExpired,KeyError) as e:
        details=e.args[0] if type(e) is Stop and len(e.args)==1 else "not_classified"
        state.update(status="stopped",detail=details if details in DETAILS else "not_classified")
    finally:
        data=(json.dumps(state,separators=(",",":"),allow_nan=False)+"\n").encode("ascii")
        demand(0<len(data)<=65536)
        with a.report.open("xb") as out:
            out.write(data)
    return rc

if __name__=="__main__":
    raise SystemExit(main())
