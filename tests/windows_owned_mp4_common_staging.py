"""Same-parent Windows package trust and native owned-cancellation diagnostic."""
import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("owned_cancel",HERE/"windows_owned_mp4_cancel_diagnostic.py")
diag = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = diag
spec.loader.exec_module(diag)
pilot = diag.pilot
sha_file = pilot.speed.sha_file
REPARSE = getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400)
SITE = Path("runtime/python/Lib/site-packages")
YTDLP_INIT = Path("yt_dlp/__init__.py")
EJS_INIT = Path("yt_dlp_ejs/__init__.py")
PYTHON = Path("runtime/python/python.exe")


class PlanError(Exception):
    def __init__(self,code):
        self.code = code


def need(value,code):
    if not value:
        raise PlanError(code)


def lookup_status(path):
    try:
        record = path.lstat()
        return {"lstat_ok":True, "symlink":stat.S_ISLNK(record.st_mode),
                "reparse":bool(getattr(record,"st_file_attributes",0)&REPARSE),
                "regular":stat.S_ISREG(record.st_mode),"directory":stat.S_ISDIR(record.st_mode)}
    except OSError as error:
        return {"lstat_ok":False,"errno":error.errno,"winerror":getattr(error,"winerror",None)}


def clean_directory_chain(path):
    return all((p:=lookup_status(part))["lstat_ok"] and p["directory"] and not p["symlink"] and not p["reparse"]
               for part in (path,*path.parents))


def normal_path(path):
    absolute = path.absolute()
    resolved = absolute.resolve(strict=True)
    need(absolute==resolved,"path_spelling_changes_on_resolve")
    return resolved


def samefile(a,b):
    try:
        return a.samefile(b)
    except (OSError,ValueError):
        return False


def stage_pair(b,c):
    a = (b/"APPMANIFEST.json").read_bytes()
    raw_c = (c/"APPMANIFEST.json").read_bytes()
    need(a==raw_c,"pristine_manifest_bytes_differ")
    need(not samefile(b,c),"package_roots_are_not_independent")
    standard = pilot.speed.bundle_identity(b,"candidate")
    copy = pilot.speed.bundle_identity(c,"candidate")
    need(standard==copy and standard["runtime_member_count"]==3240
         and standard["runtime_sha256"]==pilot.EXPECTED_RUNTIME
         and standard["inputs_sha256"]==pilot.EXPECTED_INPUTS,"exact_prior_runtime_not_reproduced")
    manifests = [json.loads(x) for x in (a,raw_c)]
    entries = set(manifests[0]["files"]) | {"APPMANIFEST.json"}
    for index,root in enumerate((b,c)):
        need({x.relative_to(root).as_posix() for x in root.rglob("*") if x.is_file()}==entries,
             "pristine_package_members_differ")
        need(all(sha_file(root/name)==sha for name,sha in manifests[index]["files"].items()),
             "pristine_bundle_hashes_differ")
    for rel in (PYTHON,SITE/YTDLP_INIT,SITE/EJS_INIT,Path(pilot.STAGE_PATH)):
        need(not samefile(b/rel,c/rel),"independent_runtime_file_identity_failed")
    c_digest = pilot.stage(b/pilot.STAGE_PATH,c/pilot.STAGE_PATH)
    need(c_digest==diag.EXPECTED_STAGE_SHA,"approved_c_engine_digest_changed")
    m = manifests[1]
    m["files"][pilot.STAGE_PATH] = m["sourceFiles"][pilot.STAGE_PATH] = c_digest
    (c/"APPMANIFEST.json").write_text(json.dumps(m,sort_keys=True)+"\n",encoding="utf-8")
    need(all(sha_file(c/name)==sha for name,sha in m["files"].items()),"staged_c_bundle_hashes_differ")
    return {"pristine_copy_manifest_sha256_equal":True,
            "independent_file_identity":True, "approved_c_engine_sha256":c_digest,"runtime":standard}


def safe_lexical_trace(module,expected_site):
    # A failed lexical check does not trigger an lstat walk through alien paths.
    member = module.is_relative_to(expected_site)
    if not member:
        return {"lexically_inside":False,"component_walk_run":False}
    entries = []
    for level,component in enumerate((module,*module.parents)):
        role = "module_leaf" if level==0 else "allowed_site_root" if component==expected_site else "inside_parent"
        kind = lookup_status(component)
        entries.append({"role":role,**kind})
        if component==expected_site or not kind["lstat_ok"] or kind["reparse"] or kind["symlink"]:
            break
    # On the clean path, independent predicate mirrors product's final regular-file check.
    good = all(e["lstat_ok"] and not e["reparse"] and not e["symlink"] for e in entries)
    try:
        is_file = module.is_file() if good else None
    except OSError:
        is_file = False
    return {"lexically_inside":True,"component_walk_run":True,"component_walk":entries,"path_is_file":is_file}


def import_identity(root,other,engine):
    site = root/SITE
    expected = site/YTDLP_INIT
    manifest = json.loads((root/"APPMANIFEST.json").read_bytes())
    answer = {"passed":False,"python_version_expected":sys.version_info[:3]==(3,13,17),
              "python_exe_same_file":samefile(Path(sys.executable),root/PYTHON),
              "prefix_same_directory":samefile(Path(sys.prefix),root/PYTHON.parent),
              "base_prefix_same_directory":samefile(Path(sys.base_prefix),root/PYTHON.parent),
              "isolated_and_no_bytecode":bool(sys.flags.isolated and sys.dont_write_bytecode),
              "site_clean_chain":clean_directory_chain(site),"yt_dlp_was_preloaded":"yt_dlp" in sys.modules}
    try:
        finder = importlib.util.find_spec("yt_dlp")
        import yt_dlp
        raw = Path(yt_dlp.__file__).absolute()
        answer["raw_path_checks"] = safe_lexical_trace(raw,site)
        answer["lexical_exact_file"] = raw==expected
        answer["case_only_spelling_differs"] = raw==expected and str(raw)!=str(expected)
        answer["same_drive"] = raw.drive.lower()==expected.drive.lower()
        try:
            # Call the production guard on the exact observed path, not a rewritten alias.
            engine._trusted_file(raw,site)
        except Exception as err:
            answer["original_trust_accepted"] = False
            answer["original_trust_error"] = diag.typed_error(err)
        else:
            answer["original_trust_accepted"] = True
        try:
            answer["physical_inside_site"] = raw.resolve(strict=True).is_relative_to(site.resolve(strict=True))
        except OSError as err:
            answer["physical_inside_site"] = False
            answer["physical_resolution_error"] = diag.typed_error(err)
        answer["samefile_as_this_arm_expected"] = samefile(raw,expected)
        answer["samefile_as_other_arm_expected"] = samefile(raw,other/SITE/YTDLP_INIT)
        answer["finder_origin_agrees"] = bool(finder and finder.origin and samefile(Path(finder.origin),raw))
        from yt_dlp.version import __version__ as loaded_version
        answer["loaded_yt_dlp_version_matches_pin"] = loaded_version==engine.YT_DLP_VERSION
        dist = importlib.metadata.distribution("yt-dlp")
        ejs = importlib.metadata.distribution("yt-dlp-ejs")
        answer["locked_distribution_versions"] = dist.version==engine.YT_DLP_VERSION and ejs.version==engine.EJS_VERSION
        answer["yt_dlp_distribution_this_arm"] = samefile(Path(dist.locate_file(YTDLP_INIT)),expected)
        answer["ejs_distribution_this_arm"] = samefile(Path(ejs.locate_file(EJS_INIT)),site/EJS_INIT)
        answer["locked_module_bytes_match"] = (answer["original_trust_accepted"]
              and answer["samefile_as_this_arm_expected"]
              and sha_file(expected)==manifest["files"][(SITE/YTDLP_INIT).as_posix()])
        positive = ("python_version_expected","python_exe_same_file","prefix_same_directory",
             "base_prefix_same_directory","isolated_and_no_bytecode","site_clean_chain","lexical_exact_file",
             "physical_inside_site","samefile_as_this_arm_expected","finder_origin_agrees",
             "loaded_yt_dlp_version_matches_pin","locked_distribution_versions",
             "yt_dlp_distribution_this_arm","ejs_distribution_this_arm",
             "original_trust_accepted","locked_module_bytes_match")
        answer["passed"] = all(answer.get(k) is True for k in positive) and not answer["samefile_as_other_arm_expected"]
    except Exception as err:
        answer["probe_exception"] = diag.typed_error(err)
    return answer


def preflight_worker(root,other):
    need(os.name=="nt","windows_package_required")
    sys.path.insert(0,str(root))
    from desktop import engine
    need(samefile(Path(engine.__file__),root/pilot.STAGE_PATH),"unexpected_test_engine_identity")
    return import_identity(root,other,engine)


def canonical_launch(root):
    normalized = normal_path(root)
    executable = normal_path(normalized/PYTHON)
    need(clean_directory_chain(executable.parent) and executable.parent==normalized/PYTHON.parent,
         "unverified_runner_python_directory_chain")
    return normalized,executable


def launch_preflight(root,other):
    root,exe = canonical_launch(root)
    cmd = [exe,"-I","-B",Path(__file__).resolve(),"--preflight-worker",root,"--other-arm",other]
    try:
        out = subprocess.run([str(x) for x in cmd],capture_output=True,check=False,timeout=22)
    except subprocess.TimeoutExpired:
        return {"passed":False,"outer_status":"bounded_child_deadline"}
    if out.returncode or len(out.stdout)>diag.SIZE_LIMIT:
        return {"passed":False,"outer_status":"bounded_child_failure","exit_code":out.returncode}
    try:
        value = json.loads(out.stdout)
        return value if isinstance(value,dict) else {"passed":False,"outer_status":"unexpected_reply_shape"}
    except (ValueError,TypeError):
        return {"passed":False,"outer_status":"invalid_json"}


def controller(shared,report_path):
    report = {"schema":1,"result":"not_checked","timings_collected":False,"preflight":{},"native_cancel":{}}
    try:
        need(os.name=="nt","windows_package_required")
        root = normal_path(shared)
        runner = normal_path(Path(os.environ["RUNNER_TEMP"]))
        need(root.parent==runner and clean_directory_chain(root),"unverified_common_runner_parent")
        roots = {label:canonical_launch(root/label/"MyVideoApp")[0] for label in ("B","C")}
        need(all(x.parent.parent==root and clean_directory_chain(x/SITE) for x in roots.values()),
             "staged_package_not_under_clean_common_parent")
        report["same_verified_parent"] = True
        report["bundle_proof"] = stage_pair(roots["B"],roots["C"])
        for label,other in (("B","C"),("C","B")):
            report["preflight"][label] = launch_preflight(roots[label],roots[other])
            print(f"{label} original trust accepted: {report['preflight'][label].get('original_trust_accepted',False)}; "
                  f"identity preflight passed: {report['preflight'][label].get('passed',False)}",flush=True)
        if not all(x.get("passed") is True for x in report["preflight"].values()):
            report["result"] = "identity_or_original_trust_failed_before_native"
        else:
            for label in ("B","C"):
                # Same exact previous native in-flight cancellation and Win32
                # exit checks. A fresh interpreter enters, without preloaded modules.
                report["native_cancel"][label] = diag.launch_case(roots[label],label=="C")
                info = report["native_cancel"][label]
                print(f"{label} readiness: {info.get('readiness','not-reached')}; native cancel passed: "
                      f"{bool(info.get('passed'))}",flush=True)
            report["result"] = "both_windows_cancel_pass" if all(
                x.get("passed") is True for x in report["native_cancel"].values()) else "native_cancel_failed"
    except PlanError as err:
        report["result"] = err.code
    except Exception as err:
        report["result"] = "test_setup_error"
        report["setup_error"] = diag.typed_error(err)
    finally:
        report_path.parent.mkdir(parents=True,exist_ok=True)
        report_path.write_text(json.dumps(report,sort_keys=True,separators=(",",":"))+"\n",encoding="ascii")
    return 0 if report["result"]=="both_windows_cancel_pass" else 1


if __name__=="__main__":
    os.environ.update({"NO_PROXY":"127.0.0.1,localhost","no_proxy":"127.0.0.1,localhost"})
    for key in list(os.environ):
        if key.lower() in ("http_proxy","https_proxy","all_proxy","ytdlp_no_lazy_extractors"):
            os.environ.pop(key,None)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--shared",type=Path)
    p.add_argument("--report",type=Path)
    p.add_argument("--preflight-worker",type=Path,help=argparse.SUPPRESS)
    p.add_argument("--other-arm",type=Path,help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.preflight_worker and args.other_arm:
        sys.stdout.write(json.dumps(preflight_worker(normal_path(args.preflight_worker),normal_path(args.other_arm)),
                                    sort_keys=True,separators=(",",":")))
    elif args.shared and args.report:
        raise SystemExit(controller(args.shared,args.report))
    else:
        p.error("provide --shared and --report")
