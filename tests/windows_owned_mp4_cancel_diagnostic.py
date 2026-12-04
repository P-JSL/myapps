"""Diagnostic-only native Windows owned metadata cancellation, control B vs enabled C."""
import argparse
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
from dataclasses import dataclass
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("registry_pilot", HERE / "windows_owned_mp4_registry_pilot.py")
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)
require = pilot.require
SIZE_LIMIT = 32 * 1024
WAIT_READY_S = 15
WAIT_CANCEL_S = 12
EXPECTED_STAGE_SHA = "fb408db658de1f6f13da6e63a4df63223db72b35fa6fc409e1dbd04506644579"

ERROR_TAGS = (
    ("내장 실행 파일이 없거나 안전하지 않습니다", "bundled_file_trust_rejected"),
    ("내장 다운로더 버전이 일치하지 않습니다", "bundled_downloader_version_mismatch"),
    ("내장 다운로더가 없습니다", "bundled_downloader_not_available"),
    ("내장 미디어 실행기 버전이 일치하지 않습니다", "bundled_media_version_mismatch"),
    ("내장 미디어 작업이 정상적으로 끝나지 않았습니다", "native_media_timeout_or_output_cap"),
    ("내장 미디어 실행기가 이 파일을 처리하지 못했습니다", "native_media_child_exit_or_pipe_failure"),
    ("내장 미디어 실행기를 시작하지 못했습니다", "native_media_process_start_failed"),
    ("데스크톱 작업기가 올바르지 않은 미디어 정보를 반환했습니다", "metadata_worker_invalid_reply"),
    ("공개 미디어 정보를 읽지 못했습니다", "metadata_worker_generic_failure"),
    ("다운로드 기록을 준비하지 못했습니다", "owned_state_init_failed"),
    ("임시 다운로드 폴더를 사용할 수 없거나", "owned_staging_init_failed"),
    ("실제로 존재하는 저장 폴더의 전체 경로를 선택하세요", "output_folder_validation_failed"),
)
KNOWN_STAGE = {"validation","storage","preparing","extracting","downloading","waiting","queued",
               "cancelled","processing","probing","publishing","finished"}
KNOWN_ERRORS = {"EngineError","DownloadCancelled","ResourceCancelled","FileNotFoundError",
                "ImportError","ModuleNotFoundError","PackageNotFoundError","OSError","PermissionError",
                "TimeoutError","TypeError","ValueError","RuntimeError","AttributeError","BrokenPipeError"}


def typed_error(error):
    if error is None:
        return None
    kind = type(error).__name__
    code = next((tag for text, tag in ERROR_TAGS if text in str(error)), None)
    result = {"type":kind if kind in KNOWN_ERRORS else "other_exception", "code":code or "unclassified"}
    for key in ("errno","winerror"):
        value = getattr(error,key,None)
        if type(value) is int:
            result[key] = value
    return result


class Audit:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = []
        self.overflow = False

    def append(self, call, role, outcome, exc=None):
        row = {"call":call, "role":role, "outcome":outcome}
        if exc is not None:
            row["failure"] = typed_error(exc)
        with self.lock:
            if len(self.events) >= 96:
                self.overflow = True
            else:
                self.events.append(row)

    def emit(self, event, **fields):
        if event in ("download.started","download.cancelled","download.finished","download.retry","track.reused"):
            stage = fields.get("stage")
            self.append("engine", event, stage if stage in KNOWN_STAGE else "other")

    def exception(self,event,error,**fields):
        if event in ("download.failed","phase.preparation","phase.extraction"):
            stage = fields.get("stage")
            self.append("engine", event, stage if stage in KNOWN_STAGE else "other", error)


@dataclass
class Child:
    popen: object
    handle: int | None
    handle_errno: int | None
    config_matches: bool


class ProcessWitness:
    def __init__(self, port, opt_in):
        self.port = port
        self.opt_in = opt_in
        self.children = []
        self.win = None
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            self.last_error = ctypes.get_last_error
            self.win = ctypes.WinDLL("kernel32",use_last_error=True)
            self.win.OpenProcess.argtypes = [wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
            self.win.OpenProcess.restype = wintypes.HANDLE
            self.win.WaitForSingleObject.argtypes = [wintypes.HANDLE,wintypes.DWORD]
            self.win.WaitForSingleObject.restype = wintypes.DWORD
            self.win.CloseHandle.argtypes = [wintypes.HANDLE]
            self.win.CloseHandle.restype = wintypes.BOOL

    def capture(self,child,kwargs):
        env = os.environ if kwargs.get("env") is None else kwargs["env"]
        match = env.get(pilot.ENV) == (str(self.port) if self.opt_in else None)
        handle = self.win.OpenProcess(0x00100000,False,child.pid) if self.win else None
        err = self.last_error() if self.win and not handle else None
        self.children.append(Child(child,handle,err,match))

    def snapshot(self):
        records = []
        for child in self.children:
            code = child.popen.poll()
            native_exit = self.win.WaitForSingleObject(child.handle,0) if self.win and child.handle else None
            records.append({"exit_observed":code is not None, "exit_code":code,
                            "win32_wait_signaled":native_exit==0 if self.win else None,
                            "win32_handle_errno":child.handle_errno,"exact_opt_in_env":child.config_matches})
        return records

    def close(self):
        if self.win:
            for child in self.children:
                if child.handle:
                    self.win.CloseHandle(child.handle)


def command_role(args):
    if isinstance(args,(tuple,list)) and args:
        name = Path(args[0]).name.lower()
        if tuple(args[1:]) == ("-version",) and name in ("ffmpeg.exe","ffprobe.exe","ffmpeg","ffprobe"):
            return name.split(".")[0] + "_version"
        if "--extract-worker" in args:
            return "metadata_child"
    return None


@contextmanager
def observe(engine,audit,witness):
    run = engine.Engine._run
    trusted = engine._trusted_file
    sub = engine.subprocess

    def tracked_run(obj,args,*a,**kw):
        role = command_role(args)
        if role:
            audit.append("native_run",role,"begin")
        try:
            value = run(obj,args,*a,**kw)
        except BaseException as error:
            if role:
                audit.append("native_run",role,"exception",error)
            raise
        if role:
            audit.append("native_run",role,"returned")
        return value

    def tracked_trusted(path,boundary,**kw):
        name = Path(path).name.lower()
        role = {"python.exe":"embedded_python","engine.py":"engine_worker",
                "ffmpeg.exe":"bundled_ffmpeg","ffprobe.exe":"bundled_ffprobe"}.get(name)
        if name == "__init__.py" and Path(path).parent.name == "yt_dlp":
            role = "bundled_ytdlp"
        if role:
            audit.append("trusted_file",role,"begin")
        try:
            value = trusted(path,boundary,**kw)
        except BaseException as error:
            if role:
                audit.append("trusted_file",role,"exception",error)
            raise
        if role:
            audit.append("trusted_file",role,"accepted")
        return value

    class PopenObserver:
        def __getattr__(self,name):
            return getattr(sub,name)

        def Popen(self,*args,**kwargs):
            # Observer returns exactly the actual child's object without modifying subprocess flags.
            argv = args[0] if args else kwargs.get("args")
            role = command_role(argv)
            if role:
                audit.append("native_spawn",role,"begin")
            try:
                child = sub.Popen(*args,**kwargs)
            except BaseException as error:
                if role:
                    audit.append("native_spawn",role,"exception",error)
                raise
            if role:
                audit.append("native_spawn",role,"created")
            if role == "metadata_child":
                witness.capture(child,kwargs)
            return child

    engine.Engine._run = tracked_run
    engine._trusted_file = tracked_trusted
    engine.subprocess = PopenObserver()
    try:
        yield
    finally:
        engine.Engine._run = run
        engine._trusted_file = trusted
        engine.subprocess = sub


def run_case(engine,root,work,opt_in):
    result = {"opt_in":opt_in,"ready_gate_seconds":WAIT_READY_S,"passed":False}
    with pilot.ContractOrigin(b"") as origin:
        thread = threading.Thread(target=origin.serve_forever,daemon=True)
        thread.start()
        witness = ProcessWitness(origin.server_port,opt_in)
        audit = Audit()
        cancel = threading.Event()
        try:
            app = engine.Engine(root,work/"cancel-state",activity=audit,resources=engine.ResourceBudget())
            output = work/"cancel-output"
            output.mkdir()
            request = engine.DownloadRequest(origin.url("cancel"),output,quality="highest",output="mp4",scan=False)
            with pilot.pilot_env(origin.server_port if opt_in else None), observe(engine,audit,witness):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(app.download,request,lambda _: None,cancel)
                    try:
                        deadline = time.monotonic() + WAIT_READY_S
                        while True:
                            if origin.arrived.is_set():
                                result["readiness"] = "owned_request_seen"
                                break
                            if future.done():
                                error = future.exception()
                                result["early_future_error"] = typed_error(error)
                                result["readiness"] = "future_failed_before_request" if error else "future_returned_before_request"
                                break
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                result["readiness"] = "deadline_without_request_or_completed_future"
                                break
                            origin.arrived.wait(min(0.02,remaining))
                        result["future_pending_at_cancel"] = not future.done()
                        cancel.set()
                        try:
                            future.result(timeout=WAIT_CANCEL_S)
                            result["final_future"] = "returned"
                        except engine.DownloadCancelled:
                            result["final_future"] = "native_engine_cancelled"
                        except TimeoutError:
                            result["final_future"] = "cancel_completion_deadline"
                        except BaseException as error:
                            result["final_future"] = "error"
                            result["final_future_error"] = typed_error(error)
                    finally:
                        cancel.set()
                        origin.release.set()
            result["child_handles"] = witness.snapshot()
            with audit.lock:
                result["trace"] = list(audit.events)
                result["trace_truncated"] = audit.overflow
            result["forbidden_retained_cache_or_retry"] = any(
                e["role"] in ("download.retry","track.reused") for e in result["trace"])
            result["owned_requests"] = len(origin.events)
            result["owned_request_shape_matches"] = origin.events == [["/job-check-cancel-0/owned.mp4",200,"identity",False]]
            after = list(output.iterdir())
            result["owned_output_empty"] = not after
            result["published_regular_file_count"] = sum(x.is_file() and not x.is_symlink() for x in after)
            result["owned_staging_directory_count"] = sum(x.is_dir() and not x.is_symlink()
                and x.name.startswith(".myvideoapp-") and x.name.endswith(".tmp") for x in after)
            result["all_resource_leases_returned"] = all(
                g["used"]==g["waiting"]==0 for g in app.resources.snapshot().values())
            child = result["child_handles"]
            result["passed"] = (result["readiness"]=="owned_request_seen" and result["future_pending_at_cancel"]
                       and result["final_future"]=="native_engine_cancelled"
                       and result["owned_request_shape_matches"] and result["owned_output_empty"]
                       and result["all_resource_leases_returned"] and not audit.overflow
                       and not result["forbidden_retained_cache_or_retry"]
                       and len(child)==1 and child[0]["exit_observed"] and child[0]["exact_opt_in_env"]
                       and (child[0]["win32_wait_signaled"] is True if os.name=="nt" else True))
        except BaseException as error:
            result["setup_or_witness_error"] = typed_error(error)
            result["trace"] = audit.events
        finally:
            witness.close()
            cancel.set()
            origin.release.set()
            origin.shutdown()
            thread.join(5)
    return result


def case_worker(root,opt_in):
    require(os.name == "nt", "Windows native child check")
    sys.path.insert(0,str(root))
    from desktop import engine
    require(Path(engine.__file__).resolve() == (root/pilot.STAGE_PATH).resolve(), "Packaged engine not loaded")
    is_c = pilot.speed.sha_file(root/pilot.STAGE_PATH) == EXPECTED_STAGE_SHA
    require(is_c == opt_in, "Prespecified arm and source hash do not agree")
    with tempfile.TemporaryDirectory(prefix="mp4dx-") as temp:
        return run_case(engine,root,Path(temp),opt_in)


def launch_case(root,opt_in):
    cmd = [pilot.speed.bin_path(root,"python/python.exe"),"-I","-B",Path(__file__).resolve(),"--case-worker",root]
    if opt_in:
        cmd.append("--enabled")
    try:
        child = subprocess.run([str(p) for p in cmd],capture_output=True,timeout=44,check=False)
    except subprocess.TimeoutExpired:
        return {"passed":False,"outer_worker_failed":"bounded_process_deadline"}
    if child.returncode or len(child.stdout)>SIZE_LIMIT:
        return {"passed":False,"outer_worker_failed":"bounded_child_failure","exit_code":child.returncode}
    try:
        return json.loads(child.stdout)
    except (ValueError,TypeError):
        return {"passed":False,"outer_worker_failed":"non_diagnostic_reply"}


def controller(root,report_path):
    require(os.name == "nt","The diagnostic requires Windows")
    report = {"schema":1,"authoritative_windows_cancel_pass":False,"timings_collected":False,"cases":{}}
    try:
        identity = pilot.speed.bundle_identity(root,"candidate")
        require(identity["runtime_member_count"]==3240 and identity["runtime_sha256"]==pilot.EXPECTED_RUNTIME
                and identity["inputs_sha256"]==pilot.EXPECTED_INPUTS, "Earlier locked runtime identity changed")
        report["runtime"] = identity
        with tempfile.TemporaryDirectory(prefix="mp4dn-") as dest:
            c = Path(dest)/"registry"
            report["c_engine_sha256"] = pilot.make_third_bundle(root,c)
            require(report["c_engine_sha256"]==EXPECTED_STAGE_SHA, "Candidate engine source changed")
            for label, app_root, opt_in in (("B",root,False),("C",c,True)):
                report["cases"][label] = launch_case(app_root,opt_in)
                value = report["cases"][label]
                print(f'{label}: readiness={value.get("readiness","none")}; future={value.get("final_future","none")}; '
                      f'windows_cancel_pass={bool(value.get("passed"))}',flush=True)
            report["authoritative_windows_cancel_pass"] = all(v.get("passed") is True for v in report["cases"].values())
    except BaseException as error:
        report["setup_failed"] = typed_error(error)
    finally:
        report_path.parent.mkdir(parents=True,exist_ok=True)
        report_path.write_text(json.dumps(report,sort_keys=True,separators=(",",":"))+"\n",encoding="ascii")
    return 0 if report["authoritative_windows_cancel_pass"] else 1


if __name__ == "__main__":
    os.environ.update({"NO_PROXY":"127.0.0.1,localhost","no_proxy":"127.0.0.1,localhost"})
    for key in list(os.environ):
        if key.lower() in ("http_proxy","https_proxy","all_proxy","ytdlp_no_lazy_extractors"):
            os.environ.pop(key,None)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--candidate",type=Path)
    p.add_argument("--report",type=Path)
    p.add_argument("--case-worker",type=Path,help=argparse.SUPPRESS)
    p.add_argument("--enabled",action="store_true",help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.case_worker is not None:
        sys.stdout.write(json.dumps(case_worker(a.case_worker.resolve(strict=True),a.enabled)))
    elif a.candidate and a.report:
        raise SystemExit(controller(a.candidate.resolve(strict=True),a.report))
    else:
        p.error("provide --candidate and --report")
