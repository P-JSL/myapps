"""Windows-only three-arm direct MP4 verification on the unchanged owned pilot."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
from itertools import permutations
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent
ENV = "MYAPPS_OWNED_MP4_REGISTRY_PILOT"
STAGE_PATH = "desktop/engine.py"
EXPECTED_ORIGIN = "70745e22a44755d5b8a4fe53ba632d86d1f5c07283b21418db432621466ab604"
EXPECTED_RUNTIME = "89d7c45ea5d4f7f08cc52c63ddf9284e43592be214e338938af5a9f77202f5d9"
EXPECTED_INPUTS = "0d1368279d18edda8c34e6a6c3ba349ea0e3d1634606cf20ec1942a696430d03"
EXPECTED_MEDIA = "fa310b4a6ad2d2de868549248de7b096f330b8eaf824da43c5ab09006f1a6e5d"
EXPECTED_OUTPUT = "f9ad8c869d71f908719311ed514686d2f74961085d488d719d0193d3166b646c"

spec = importlib.util.spec_from_file_location("speed_pilot", HERE / "windows_no_cache_speed_pilot.py")
speed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(speed)
require = speed.require


@contextmanager
def pilot_env(port=None):
    old = os.environ.pop(ENV, None)
    if port:
        os.environ[ENV] = str(port)
    try:
        yield
    finally:
        os.environ.pop(ENV, None)
        if old is not None:
            os.environ[ENV] = old


def stage(source, target):
    first = source.read_bytes()
    require(speed.sha_bytes(first) == speed.ENGINE_SHA["candidate"], "Input engine is not a904219")
    anchor = b"def _extract_worker() -> int:\n"
    stock = b'            with yt_dlp.YoutubeDL(engine._options(engine.app_root / "runtime" / "deno.exe")) as downloader:\n'
    choice = (
        b'            with _pilot_mp4_metadata_downloader(yt_dlp, engine._options(engine.app_root / "runtime" / "deno.exe"),\n'
        b'                                                  url, youtube, request["quality"], request["output"]) as downloader:\n'
    )
    fragment = (HERE / "registry_pilot_fragment.py").read_bytes()
    require(first.count(anchor) == first.count(stock) == 1 and fragment.endswith(b"\n\n\n"),
            "Candidate rewrite was not exact")
    result = first.replace(anchor, fragment + anchor, 1).replace(stock, choice, 1)
    compile(result, "disposable pilot engine", "exec")
    target.write_bytes(result)
    return speed.sha_bytes(result)


def make_third_bundle(source, target):
    shutil.copytree(source, target)
    digest = stage(source / STAGE_PATH, target / STAGE_PATH)
    stock_manifest = json.loads((source / "APPMANIFEST.json").read_bytes())
    manifest = json.loads((source / "APPMANIFEST.json").read_bytes())
    require(manifest["files"][STAGE_PATH] == manifest["sourceFiles"][STAGE_PATH] == speed.ENGINE_SHA["candidate"],
            "Packaged candidate digest changed")
    manifest["files"][STAGE_PATH] = manifest["sourceFiles"][STAGE_PATH] = digest
    local_manifest = target / "APPMANIFEST.json"
    local_manifest.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
    require(all(speed.sha_file(target / name) == sha for name, sha in manifest["files"].items()),
            "Disposable candidate has a file different from its manifest")
    require(all(sha == stock_manifest["files"][name] for name, sha in manifest["files"].items() if name != STAGE_PATH)
            and all(sha == stock_manifest["sourceFiles"][name] for name, sha in manifest["sourceFiles"].items() if name != STAGE_PATH),
            "Disposable candidate changed more than the extractor worker")
    require({x.relative_to(source) for x in source.rglob("*") if x.is_file()}
            == {x.relative_to(target) for x in target.rglob("*") if x.is_file()},
            "Disposable candidate members differ")
    return digest


class ContractOrigin(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, data):
        super().__init__(("127.0.0.1", 0), ContractHandler)
        self.original = data
        self.events = []
        self.arrived = threading.Event()
        self.release = threading.Event()

    def url(self, kind):
        return f"http://127.0.0.1:{self.server_port}/job-check-{kind}-0/owned.mp4"


class ContractHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        token = self.path.split("/")[1]
        root = self.server
        headers = {}
        mime = "video/mp4"
        status = 200
        body = root.original
        if token == "job-check-auth-0":
            status, body = 401, b""
            headers["WWW-Authenticate"] = 'Basic realm="owned-fixture"'
        elif token == "job-check-redirect-0":
            status, body = 302, b""
            headers["Location"] = "/job-check-after-0/owned.mp4"
        elif token == "job-check-html-0":
            mime = "text/html; charset=utf-8"
            body = b"<html><title>owned nonmedia</title><body>No media</body></html>"
        elif token == "job-check-ambiguous-0":
            mime = "application/octet-stream"
        elif token not in ("job-check-valid-0", "job-check-after-0", "job-check-cancel-0"):
            status, body = 404, b""
        if self.path not in {f"/{n}/owned.mp4" for n in (
                "job-check-auth-0","job-check-redirect-0","job-check-html-0","job-check-ambiguous-0",
                "job-check-valid-0","job-check-after-0","job-check-cancel-0")}:
            status, body = 404, b""
        root.events.append([self.path, status, self.headers.get("Accept-Encoding"),
                            any(self.headers.get(k) is not None for k in ("Authorization", "Cookie", "Range",
                                "Proxy-Authorization", "If-Match", "If-None-Match", "If-Modified-Since", "If-Range"))])
        if token == "job-check-cancel-0":
            root.arrived.set()
            root.release.wait(10)
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


def contract_worker(root, task):
    sys.path.insert(0, str(root))
    import yt_dlp
    from yt_dlp.globals import plugin_dirs
    from desktop import engine
    plugin_dirs.value = []
    require(Path(engine.__file__).resolve() == (root / STAGE_PATH).resolve(), "Wrong contract engine")
    require(Path(yt_dlp.__file__).resolve().is_relative_to(root / "runtime/python"), "Wrong contract wheel")
    app = object.__new__(engine.Engine)
    app.app_root = root
    url = task["url"]
    opts = app._options(root / "runtime" / "deno.exe")
    use_helper = getattr(engine, "_pilot_mp4_metadata_downloader", None)
    started, finished = None, None
    result = None
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        downloader = use_helper(yt_dlp, opts, url, False, "highest", "mp4") if use_helper else yt_dlp.YoutubeDL(opts)
        with downloader:
            started = len(downloader._ies)
            if not task.get("static_only"):
                try:
                    info = app._extract(downloader, url, False, threading.Event())
                    tracks, c = engine.choose_tracks(info, "highest", "mp4")
                    result = downloader.sanitize_info({"id":info.get("id"), "title":info["title"],
                        "duration":info.get("duration"), "http_headers":info.get("http_headers"), "formats":tracks,
                        "container":c}, remove_private_keys=True)
                    # yt-dlp injects wall-clock epoch even though it is not a media selection field.
                    result.pop("epoch", None)
                except engine.EngineError as error:
                    result = {"error":str(error)}
                except Exception:
                    result = {"error":"extractor-rejected"}
            finished = len(downloader._ies)
    return {"initial_extractors":started, "final_extractors":finished, "result":result}


def contract_call(root, url, *, static=False):
    cmd = (speed.bin_path(root, "python/python.exe"), "-I", "-B", Path(__file__).resolve(),
           "--contract-worker", root)
    cp = subprocess.run([str(x) for x in cmd], capture_output=True, timeout=35, check=False,
                        input=json.dumps({"url":url, "static_only":static}).encode("ascii"))
    require(cp.returncode == 0, "Owned MP4 extraction contract child failed")
    return json.loads(cp.stdout)


def native_cancel(root, origin, work):
    sys.path.insert(0, str(root))
    from desktop import engine
    require(Path(engine.__file__).resolve() == (root / STAGE_PATH).resolve(), "Wrong native cancel source")
    app = engine.Engine(root, work / "cancel-state", resources=engine.ResourceBudget())
    output = work / "cancel-output"
    output.mkdir()
    request = engine.DownloadRequest(origin.url("cancel"), output, quality="highest", output="mp4", scan=False)
    cancel = threading.Event()
    before = len(origin.events)
    with pilot_env(origin.server_port):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(app.download, request, lambda _: None, cancel)
            try:
                require(origin.arrived.wait(15), "Enabled MP4 metadata child never contacted the owned origin")
                cancel.set()
                try:
                    future.result(12)
                except engine.DownloadCancelled:
                    pass
                else:
                    raise RuntimeError("Enabled MP4 metadata child did not cancel")
            finally:
                cancel.set()
                origin.release.set()
    require(len(origin.events) == before + 1 and not list(output.iterdir())
            and all(g["used"] == g["waiting"] == 0 for g in app.resources.snapshot().values()),
            "Enabled native cancellation retried, published, left workspace, or leaked a resource")


def cancel_in_own_bundle(root):
    with tempfile.TemporaryDirectory(prefix="mp4-cancel-") as temp, ContractOrigin(b"") as origin:
        thread = threading.Thread(target=origin.serve_forever, daemon=True)
        thread.start()
        try:
            native_cancel(root, origin, Path(temp))
        finally:
            origin.release.set()
            origin.shutdown()
            thread.join(5)


def packaged_cancel(root):
    cmd = (speed.bin_path(root, "python/python.exe"), "-I", "-B", Path(__file__).resolve(),
           "--cancel-worker", root)
    cp = subprocess.run([str(x) for x in cmd], capture_output=True, timeout=40, check=False)
    require(cp.returncode == 0, "Packaged enabled-candidate cancellation failed: "
            + speed.safe_detail(cp.stderr.decode("utf-8", "replace")))


def contract(roots, data, work):
    with ContractOrigin(data) as origin:
        thread = threading.Thread(target=origin.serve_forever, daemon=True)
        thread.start()
        try:
            checks = {}
            for kind in ("valid", "ambiguous", "redirect", "auth", "html"):
                records, rows = {}, {}
                for edition in ("candidate", "registry"):
                    start = len(origin.events)
                    with pilot_env(origin.server_port if edition == "registry" else None):
                        records[edition] = contract_call(roots[edition], origin.url(kind))
                    rows[edition] = origin.events[start:]
                b, c = records["candidate"], records["registry"]
                require(b["initial_extractors"] > 1000 and c["initial_extractors"] == 1,
                        "The actual packaged registry opt-in did not differ")
                require(b["result"] == c["result"] and rows["candidate"] == rows["registry"]
                        and [row[1] for row in rows["registry"]] == (
                            [302, 200, 200] if kind == "redirect" else [401 if kind == "auth" else 200])
                        and not any(r[3] for r in rows["registry"]),
                        "Existing route, network request, credentials or package metadata result changed")
                require(c["final_extractors"] == (1 if kind in ("valid", "auth") else b["initial_extractors"]),
                        "Registry materialized at a different boundary than expected")
                require(bool(c["result"]) and ("error" in c["result"]) == (kind in ("auth", "html")),
                        "Contract did not distinguish admitted media and rejected nonmedia")
                checks[kind] = {"requests": len(rows["registry"]), "registered_first": c["initial_extractors"],
                                "registered_last": c["final_extractors"], "same_result_and_request_shape": True}
            with pilot_env(None):
                off = contract_call(roots["registry"], origin.url("valid"), static=True)
            with pilot_env(origin.server_port):
                query = contract_call(roots["registry"], origin.url("valid") + "?owned=1", static=True)
            require(off["initial_extractors"] > 1000 and query["initial_extractors"] > 1000,
                    "Registry altered the default or overly broad address")
            packaged_cancel(roots["registry"])
            return {"cases":checks, "default_full_registry":True, "query_full_registry":True,
                    "enabled_native_cancel_no_output_or_retries":True}
        finally:
            origin.release.set()
            origin.shutdown()
            thread.join(5)


def check_matched(arms, portable=False):
    a = arms["base"]
    require(a["origin_payload_bytes"] == 250100, "Immutable Windows MP4 length changed")
    for name, arm in arms.items():
        require(arm["integrity"] == a["integrity"] and arm["origin_payload_bytes"] == a["origin_payload_bytes"]
                and arm["requests"] == {"job1":{"get":2,"head":0,"metadata_manifest_get":0,"transfer_get":1,"transfer_206":0}},
                f"{name}: selection, actual body, file, streams or fresh request shape differs")
        i = arm["integrity"][0]
        if not portable:
            require(i["media_sha256"] == EXPECTED_MEDIA and i["output"]["sha256"] == EXPECTED_OUTPUT,
                    "Earlier Windows source or output digest changed")


def summarize(rounds, section):
    report = {}
    for baseline, comparison in (("base","candidate"),("base","registry"),("candidate","registry")):
        ratios = [100 * (row[baseline]["whole_ns"] / row[comparison]["whole_ns"] - 1) for row in rounds]
        shorter = [100 * (1 - row[comparison]["whole_ns"] / row[baseline]["whole_ns"]) for row in rounds]
        saved = [(row[baseline]["whole_ns"] - row[comparison]["whole_ns"])/1e6 for row in rounds]
        remaining = [(row[comparison]["whole_ns"] - row[baseline]["whole_ns"]/1.30)/1e6 for row in rounds]
        report[f"{baseline}_to_{comparison}"] = {
            "median_throughput_percent":statistics.median(ratios),
            "paired_throughput_percent":ratios,
            "median_elapsed_reduction_pct":statistics.median(shorter),
            "paired_saved_ms":saved, "median_paired_saved_ms":statistics.median(saved),
            "median_further_ms_for_30pct_throughput":max(0, statistics.median(remaining)),
            "count_faster": sum(r > 0 for r in ratios),
        }
        if section == "instrumented":
            report[f"{baseline}_to_{comparison}"]["paired_extraction_saved_ms"] = [
                (row[baseline]["phases"]["exclusive_ns"]["extractor"]
                -row[comparison]["phases"]["exclusive_ns"]["extractor"])/1e6 for row in rounds]
    return report


def controller(args):
    require(os.name == "nt", "This qualification requires actual Windows")
    roots = {"base": args.base.resolve(strict=True), "candidate": args.candidate.resolve(strict=True)}
    report = {"schema":1, "complete":False, "scope":"exact original immediate MP4 only",
              "standalone_other_formats_not_qualified":True,
              "base_sha":speed.BASE, "candidate_sha":speed.CANDIDATE,
              "system":{"release":platform.release(),"version":platform.version(),"logical_cpus":os.cpu_count(),
                        "image":os.environ.get("ImageOS"),"image_version":os.environ.get("ImageVersion")},
              "timing":"existing harness actual Engine.download submit→save; paired throughput 100*(base_time/arm_time-1)"}
    try:
        identities = {k:speed.bundle_identity(root, k) for k,root in roots.items()}
        require(all(x["runtime_member_count"] == 3240 and x["runtime_sha256"] == EXPECTED_RUNTIME
                    and x["inputs_sha256"] == EXPECTED_INPUTS for x in identities.values()),
                "Earlier locked Windows runtime/version was not reproduced")
        report["packages"] = identities
        with tempfile.TemporaryDirectory(prefix="mp4reg-") as tmp:
            work = Path(tmp)
            roots["registry"] = work / "registry"
            report["registry_engine_sha256"] = make_third_bundle(roots["candidate"], roots["registry"])
            report["registry_diff"] = [STAGE_PATH]
            assets = work / "assets"
            assets.mkdir()
            data, expected = speed.fixture(roots["base"], args.fixture.resolve(strict=True), assets)
            source_hash = speed.canonical_hash({k:speed.sha_bytes(v) for k,v in data.items()})
            require(source_hash == EXPECTED_ORIGIN, "Earlier Windows fixture bytes not identical")
            report["fixture"] = {"whole_assets_sha256": source_hash, "source_mp4_sha256":speed.sha_bytes(data["owned.mp4"]),
                                 "source_mp4_size":len(data["owned.mp4"]), "injected_response_start_ms":0}
            shutil.rmtree(assets)
            report["preflight"] = contract(roots,data["owned.mp4"],work)
            with speed.Origin(data) as origin:
                thread = threading.Thread(target=origin.serve_forever, daemon=True)
                thread.start()
                try:
                    orders = list(permutations(roots))
                    for section, orders_for_panel in (("score",orders),("instrumented",[orders[i] for i in (0,3,4)])):
                        rows = []
                        for i, order in enumerate(orders_for_panel):
                            arm = {}
                            for name in order:
                                with pilot_env(origin.server_port if name == "registry" else None):
                                    arm[name] = speed.experiment(origin, roots[name], name, f"{section}-{i}", "owned.mp4",
                                        0, 1, expected["owned.mp4"], work, phase_probe=(section == "instrumented"))
                            check_matched(arm)
                            rows.append({"order":list(order),**arm})
                        report[section] = {"rounds":rows, "comparisons":summarize(rows,section)}
                finally:
                    origin.shutdown()
                    thread.join(5)
        report["complete"] = True
        for name, metrics in report["score"]["comparisons"].items():
            print(f'{name}: whole throughput {metrics["median_throughput_percent"]:+.3f}%, '
                  f'{metrics["count_faster"]}/6 positive, further {metrics["median_further_ms_for_30pct_throughput"]:.2f} ms for +30%', flush=True)
    except Exception as error:
        report["error"] = type(error).__name__ + ": " + speed.safe_detail(error)
        raise
    finally:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n", encoding="ascii")


if __name__ == "__main__":
    os.environ.update({"NO_PROXY":"127.0.0.1,localhost","no_proxy":"127.0.0.1,localhost"})
    for key in list(os.environ):
        if key.lower() in ("http_proxy", "https_proxy", "all_proxy", "ytdlp_no_lazy_extractors"):
            os.environ.pop(key, None)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path)
    p.add_argument("--candidate", type=Path)
    p.add_argument("--fixture", type=Path)
    p.add_argument("--report", type=Path)
    p.add_argument("--contract-worker", type=Path, help=argparse.SUPPRESS)
    p.add_argument("--cancel-worker", type=Path, help=argparse.SUPPRESS)
    args = p.parse_args()
    try:
        if args.cancel_worker is not None:
            cancel_in_own_bundle(args.cancel_worker.resolve(strict=True))
        elif args.contract_worker is not None:
            sys.stdout.write(json.dumps(contract_worker(args.contract_worker.resolve(strict=True), json.load(sys.stdin))))
        elif all((args.base,args.candidate,args.fixture,args.report)):
            controller(args)
        else:
            p.error("provide --base, --candidate, --fixture, --report")
    except Exception as error:
        sys.stderr.write(type(error).__name__ + ": " + speed.safe_detail(error) + "\n")
        raise SystemExit(1)
