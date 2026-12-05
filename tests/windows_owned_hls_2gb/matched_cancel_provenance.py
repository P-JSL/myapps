"""Hash-locked offline construction of the same a904219 package with/without one cleanup regex."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

HERE = Path(__file__).resolve().parent
SOURCE = "a904219a89ec9a47769f01d957173fde9d6e08d8"
SHIPPING_ARCHIVE = "a0b53065ca671651f5889affb53d996f900d19b22c0efc8d3f390b4a5c0154b3"
SHIPPING_BYTES = 249_929_103
SHIPPING_TREE = "c433673bf2672d9f5e8a30ee6c9f7a6d626520e0e4c3447beb232735af8cb631"
SHIPPING_MANIFEST = "e28ebc647d5633c42f97ebf781d007749d164bf8313e701daab6f0269b64aa1d"
STOCK_TREE = "cf6678f2b002d11557020c61f1aba35245834d58f2c8f322a0806934da23c139"
STOCK_MANIFEST = "49945014f3a139b088642acc157fabeb9cb6a8e19ab44d34f892a64f11d1a750"
CLEAN_TREE = "3ba9758c15097b3d3130d63ae5691742207fa7f574ef931901cf7f468b6f8cb6"
CLEAN_MANIFEST = "1b7d133b280cca2f66e3cfe2041f498cf53a4d81106c7fbdaae83c39bb163736"
STOCK_ENGINE = "ac754226a1c46b168a05b88ca738cafaa97be398"
CLEAN_ENGINE = "60c645a96d354700f34e4aaf0893ce803bc3c9ed"
RUNTIME_COUNT = 3240
RUNTIME = "595887766ce89636204e52eab7b4439f6d152e3b67e5b5db24da7e846ee2687c"
INPUTS = "5f24ab49e2abe420c0f88a891f81a26110380bf011862826703826134e886965"
ENG = "desktop/engine.py"
DELTA = {ENG: ("b58be1507fc2d7cecb894c0fefd61846934300bb", STOCK_ENGINE),
         "desktop/main.py": ("bba246032121e43e90622162fcbdb19f10af2854", "c0c793185393ec2a6790efd010bc5cfba9776b84"),
         "desktop/concurrency.py": ("312d6ac9cabab3933548623abf99a90146c6abc9", "398b1c254c12bdc72adb5384e26b1ef706c9adbe"),
         "desktop/storage.py": ("b8e79f100d02a660319c0b7efcb6d9183778ec6b", "3e56a0dcf9f35c5e738385c284e05fffbab6ddb7"),
         "desktop/README.ko.md": ("a7a8ebfc337f859c787b50c6c329a39b80ff71a0", "85f52d2200c834c3da8f619fe5262377ec8c23ee"),
         "README.ko.md": ("a7a8ebfc337f859c787b50c6c329a39b80ff71a0", "85f52d2200c834c3da8f619fe5262377ec8c23ee")}
INERT = {"desktop/activity.py": "0f4686b34886ab538a19ff012ef6c4208fbe91ef",
         "desktop/missav.py": "01cf46bb0176e3c8999c68ba02c2b0e890061b91",
         "desktop/dependencies-lock.json": "7968e98374cc5b23ca7913d9dfc4ecbdb7207f63",
         "desktop/theme.py": "1b6d000b6072b6da3f0afb73bd69d4ee96f61aac"}
BINARIES = {"My Video App.exe": "5e2109ad9deb62e87065bc48c08871fe0bf0ca7a6b8db2b2ad07f51a20f6093c",
            "runtime/ffmpeg/ffmpeg.exe": "84487c9a4cce09bf212bee557463dd9b6d03746f282f49c34998c06fe84b1ac1",
            "runtime/ffmpeg/ffprobe.exe": "a463dbb10fd58d7278d7972a7d6dc98e5b2409decb9c31fcbd47b10048264c38"}
BASE_TOOLS = {"bench_owned_hls.py": "0e4f74a4e7758f07a8fea13e82f05bc6f80150b5",
              "pilot.py": "036ca730ed8f325109a4d89bb79f5d8050684951",
              "stage_public_inputs.py": "0deae4433696143f8ae54f85ea86520adb3c0609",
              "owned-seed.mjs": "ffb70a1f45ea74621ec7c3d7a159c12b2deb4f77"}
CONTROL_TOOLS = {"active_cancel_witness.py": "484f3fc1c01f2bfeb2a906339a4a3837e0af13e73afa694fec1a7d77a26d53bf",
                 "native_active_cancel_control.py": "126c763abd2e8dff1a9a4a2436696b9112b854de47f175746a34a1e409f603cd",
                 "windows_cancel_native.py": "339caa49abefb64ca3e584eeef7a7eee956a623d859077edf4c905b39fc45dec"}
OLD = rb"(?:\.part(?:-Frag\d+)?)?(?:\.ytdl)?"
NEW = rb"(?:\.part(?:-Frag\d+(?:\.part)?)?)?(?:\.ytdl)?"


class Gate(RuntimeError):
    """Messages are fixed IDs, no raw URLs or file paths."""
    def __init__(self, phase):
        super().__init__(phase)
        self.phase = phase


def need(condition, phase):
    if not condition:
        raise Gate(phase)


def safe(path, directory=False):
    st = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    need(expected(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
         "nonregular_file_or_directory")
    return st


def dir_checked(path):
    path = path.absolute()
    for p in (path, *path.parents):
        safe(p, True)
    return path.resolve(strict=True)


def data_sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    safe(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()


def read_small(path, max_bytes):
    need(0 < safe(path).st_size <= max_bytes, "bounded_file_size")
    return path.read_bytes()


def git_file(path):
    return git(read_small(path, 150_000))


def ld(data):
    def unique(rows):
        result = dict(rows)
        need(len(result) == len(rows), "ambiguous_manifest_json")
        return result
    return json.loads(data, object_pairs_hook=unique)


def tree_sha(value):
    return data_sha(json.dumps(value, sort_keys=True).encode())


def canonical(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)+"\n").encode("utf-8")


def verify_harness():
    dir_checked(HERE)
    need(all(git_file(HERE / name) == pin for name, pin in BASE_TOOLS.items()), "inherited_fixture_drift")
    need(all(file_sha(HERE / name) == pin for name, pin in CONTROL_TOOLS.items()), "inherited_native_driver_drift")


def apply_fix(stock):
    need(git(stock) == STOCK_ENGINE and stock.count(OLD) == 1, "stock_regex_not_exact")
    patched = stock.replace(OLD, NEW, 1)
    need(git(patched) == CLEAN_ENGINE and len(patched.splitlines()) == len(stock.splitlines())
         and sum(x != y for x, y in zip(patched.splitlines(), stock.splitlines())) == 1, "candidate_regex_not_exact")
    return patched


def scan(root, role, *, need_tree=None, need_manifest=None):
    need(role in ("shipping", "A", "B"), "package_role")
    root=dir_checked(root)
    manifest_path=root / "APPMANIFEST.json"
    manifest_bytes=read_small(manifest_path, 1_800_000)
    manifest=ld(manifest_bytes)
    need(canonical(manifest)==manifest_bytes and manifest["version"]=="1.20.6"
         and manifest["platform"]=="win32-x64" and manifest["schema"]==1, "manifest_abi")
    declared=manifest["files"]
    need(isinstance(declared,dict) and len(declared)==3319 and isinstance(manifest["sourceFiles"],dict)
         and len({name.casefold() for name in declared})==len(declared), "manifest_shape")
    expected={path: ids[int(role!="shipping")] for path,ids in DELTA.items()}
    expected.update(INERT)
    if role=="B":
        expected[ENG]=CLEAN_ENGINE
    observed,runtime={},{}
    for parent,folders,labels in os.walk(root,followlinks=False):
        for label in folders:
            safe(Path(parent)/label,True)
        for label in labels:
            path=Path(parent)/label
            rel=path.relative_to(root).as_posix()
            safe(path)
            if rel=="APPMANIFEST.json":
                continue
            need(rel in declared and rel not in observed, "package_unlisted_file")
            digest=file_sha(path)
            need(digest==declared[rel], "package_file_hash")
            observed[rel]=digest
            if rel.startswith("runtime/"):
                runtime[rel.casefold()]=digest
            if rel in expected:
                need(git_file(path)==expected.pop(rel), "package_git_blob")
    need(set(observed)==set(declared) and not expected, "package_complete")
    need(all(observed[k]==v for k,v in BINARIES.items()), "pinned_executable")
    need(len(runtime)==RUNTIME_COUNT and tree_sha(runtime)==RUNTIME and tree_sha(manifest["inputs"])==INPUTS,
         "official_runtime")
    need(all(manifest["sourceFiles"].get(k)==observed[k] for k in (*INERT,*(k for k in DELTA if k.startswith("desktop/")))),
         "manifest_source_hash")
    spec={"runtimeCount":len(runtime), "runtimeTreeSha256":RUNTIME, "runtimeInputsSha256":INPUTS,
          "packageTreeSha256":tree_sha(observed), "appManifestSha256":data_sha(manifest_bytes),
          "engineBlob":git_file(root / ENG)}
    if need_tree is not None:
        need(spec["packageTreeSha256"]==need_tree, "frozen_package_tree")
    if need_manifest is not None:
        need(spec["appManifestSha256"]==need_manifest, "frozen_package_manifest")
    python=root/"runtime"/"python"/"python.exe"
    need("runtime/python/python.exe" in runtime, "official_bundled_python")
    return python, observed, manifest, spec


def update_copy(dest, manifest, byte_map):
    # dest was uniquely created by our prior copytree; these paths are the six fixed ordinary files.
    altered=ld(canonical(manifest))
    for rel,value in byte_map.items():
        need(rel in DELTA,"nonallowlisted_source_change")
        path=dest/rel
        safe(path)
        path.write_bytes(value)
        sha=data_sha(value)
        altered["files"][rel]=sha
        if rel.startswith("desktop/"):
            altered["sourceFiles"][rel]=sha
    (dest/"APPMANIFEST.json").write_bytes(canonical(altered))


def verify_delta(a,b):
    _,ma,aa,sa=a
    _,mb,ab,sb=b
    need(set(ma)==set(mb) and {k for k in ma if ma[k]!=mb[k]}=={ENG}, "runtime_pair_file_delta")
    need(set(aa)==set(ab) and {k for k in aa if aa[k]!=ab[k]}=={"files","sourceFiles"},
         "runtime_pair_manifest_delta")
    need(set(aa["sourceFiles"])==set(ab["sourceFiles"]) and
         {k for k in aa["sourceFiles"] if aa["sourceFiles"][k]!=ab["sourceFiles"][k]}=={ENG},
         "runtime_pair_source_manifest_delta")
    need((sa["engineBlob"],sb["engineBlob"])==(STOCK_ENGINE,CLEAN_ENGINE),"runtime_pair_blob_delta")
    return {"onlyChangedMember":ENG,"onlyDerivedManifestMember":"APPMANIFEST.json","both": {"A":sa,"B":sb}}


def construct(official_archive, a904_source, out):
    verify_harness()
    import stage_public_inputs as donor
    official_archive=official_archive.absolute()
    out=dir_checked(out)
    need(not list(out.iterdir()), "fresh_packages_path")
    need(safe(official_archive).st_size==SHIPPING_BYTES and file_sha(official_archive)==SHIPPING_ARCHIVE,
         "official_desktop_zip")
    source=dir_checked(a904_source)
    dir_checked(source/"desktop")
    need(git_file(source/"desktop"/"dependencies-lock.json")==INERT["desktop/dependencies-lock.json"],
         "candidate_runtime_lock_changed")
    changed={}
    for rel,(_,stock) in DELTA.items():
        value=read_small(source/(rel if rel.startswith("desktop/") else "desktop/"+rel),150_000)
        need(git(value)==stock,"candidate_source_not_a904")
        changed[rel]=value
    clean=apply_fix(changed[ENG])
    # Use the exact archive stager reviewed for the shipping smoke; it does not run packager executables.
    true_ship=out/"official-desktop"
    donor.extract_zip(official_archive,true_ship,"MyVideoApp",1_400_000_000,7000)
    donor_result=scan(true_ship,"shipping",need_tree=SHIPPING_TREE,need_manifest=SHIPPING_MANIFEST)
    left=out/"A"; right=out/"B"
    shutil.copytree(true_ship,left)
    update_copy(left,donor_result[2],changed)
    left_result=scan(left,"A",need_tree=STOCK_TREE,need_manifest=STOCK_MANIFEST)
    need(set(donor_result[1])==set(left_result[1]) and
         {key for key in donor_result[1] if donor_result[1][key]!=left_result[1][key]}==set(DELTA),
         "official_to_stock_delta")
    shutil.copytree(left,right)
    update_copy(right,left_result[2],{ENG:clean})
    right_result=scan(right,"B",need_tree=CLEAN_TREE,need_manifest=CLEAN_MANIFEST)
    result=verify_delta(left_result,right_result)
    result.update({"stockSourceCommit":SOURCE, "officialArchiveSha256":SHIPPING_ARCHIVE,
                   "reconstructedOffline":True})
    return result


if __name__=="__main__":
    if len(sys.argv)!=4:
        raise SystemExit("pack receipt: official-desktop.zip, confirmed a904 source dir, new empty packages dir")
    # Data-only materialization is cross-platform. It never invokes any candidate or donor executable.
    try:
        print(json.dumps(construct(*(Path(x) for x in sys.argv[1:])),indent=2))
    except Gate as exc:
        raise SystemExit(f"package preparation blocked: {exc.phase}") from None
