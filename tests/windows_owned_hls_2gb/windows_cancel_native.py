"""Narrow native read-only handle witnesses; no change to the app's Job Objects."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import os
import stat
import subprocess
from threading import Lock

from active_cancel_witness import check, safe

INVALID = C.c_void_p(-1).value
SYNC_QUERY = 0x00101000


class ByHandle(C.Structure):
    _fields_ = [
        ("attributes", W.DWORD), ("created", W.FILETIME), ("accessed", W.FILETIME),
        ("written", W.FILETIME), ("volume", W.DWORD), ("size_hi", W.DWORD),
        ("size_lo", W.DWORD), ("links", W.DWORD), ("index_hi", W.DWORD),
        ("index_lo", W.DWORD),
    ]


class ProcessEntry(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD),
        ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
        ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD),
        ("name", W.WCHAR * 260),
    ]


class Native:
    def __init__(self):
        self.lib = C.WinDLL("kernel32", use_last_error=True)

        def bind(name, ret, *arguments):
            m = getattr(self.lib, name)
            m.restype = ret
            m.argtypes = arguments
            return m

        self.create_file = bind("CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD, W.DWORD,
                                W.LPVOID, W.DWORD, W.DWORD, W.HANDLE)
        self.get_file = bind("GetFileInformationByHandle", W.BOOL, W.HANDLE, C.POINTER(ByHandle))
        self.file_type = bind("GetFileType", W.DWORD, W.HANDLE)
        self.read = bind("ReadFile", W.BOOL, W.HANDLE, W.LPVOID, W.DWORD, W.LPDWORD, W.LPVOID)
        self.close = bind("CloseHandle", W.BOOL, W.HANDLE)
        self.duplicate = bind("DuplicateHandle", W.BOOL, W.HANDLE, W.HANDLE, W.HANDLE,
                              C.POINTER(W.HANDLE), W.DWORD, W.BOOL, W.DWORD)
        self.me = bind("GetCurrentProcess", W.HANDLE)
        self.pid_of = bind("GetProcessId", W.DWORD, W.HANDLE)
        self.wait = bind("WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
        self.snapshot = bind("CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)
        self.first = bind("Process32FirstW", W.BOOL, W.HANDLE, C.POINTER(ProcessEntry))
        self.next = bind("Process32NextW", W.BOOL, W.HANDLE, C.POINTER(ProcessEntry))

    def open_file(self, path):
        handle = self.create_file(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
        if handle in (None, INVALID):
            code = C.get_last_error()
            if code in (5, 32, 33):
                raise PermissionError(code, "native_shared_read_denied")
            if code in (2, 3, 303):
                raise FileNotFoundError(code, "native_shared_read_disappeared")
            raise C.WinError(code)
        return handle

    def file_identity(self, handle, n):
        info = ByHandle()
        if self.file_type(handle) != 1 or not self.get_file(handle, C.byref(info)):
            raise C.WinError(C.get_last_error())
        check(not info.attributes & 0x410 and ((info.size_hi << 32) | info.size_lo) >= n,
              "native_part_identity")
        return info.volume, info.index_hi, info.index_lo

    def read_prefix(self, path, n):
        safe(path, stat.S_ISREG)
        handle = self.open_file(path)
        try:
            identity = self.file_identity(handle, n)
            buf = C.create_string_buffer(n)
            received = W.DWORD()
            if not self.read(handle, buf, n, C.byref(received), None):
                raise C.WinError(C.get_last_error())
            check(received.value == n and self.file_identity(handle, n) == identity, "native_part_read")
            safe(path, stat.S_ISREG)
            after = self.open_file(path)
            try:
                check(self.file_identity(after, n) == identity, "native_part_replaced")
            finally:
                self.close(after)
            return buf.raw
        finally:
            # Must not keep a media handle while the application cleans up.
            self.close(handle)

    def duplicate_child(self, p):
        handle = W.HANDLE()
        current = self.me()
        if not self.duplicate(current, int(p._handle), current, C.byref(handle), SYNC_QUERY, False, 0):
            raise C.WinError(C.get_last_error())
        if self.pid_of(handle) != p.pid:
            self.close(handle)
            raise RuntimeError("process_handle_identity")
        return handle

    def descendant_ids(self):
        snapshot = self.snapshot(0x00000002, 0)
        if snapshot in (None, INVALID):
            raise C.WinError(C.get_last_error())
        relations = {}
        try:
            entry = ProcessEntry()
            entry.size = C.sizeof(entry)
            if not self.first(snapshot, C.byref(entry)):
                raise C.WinError(C.get_last_error())
            while True:
                relations[entry.pid] = entry.parent
                if not self.next(snapshot, C.byref(entry)):
                    check(C.get_last_error() == 18, "process_snapshot_partial")
                    break
        finally:
            self.close(snapshot)
        root = os.getpid()
        check(root in relations, "process_snapshot_missing_self")
        seen = {root}
        while True:
            direct = {pid for pid, parent in relations.items() if parent in seen} - seen
            if not direct:
                return seen - {root}
            seen.update(direct)


class EngineSubprocessWitness:
    """No process flags, args, wait mode, or Job Object behavior are changed."""
    def __init__(self, native, bundle):
        self.native, self.lock = native, Lock()
        runtime = bundle / "runtime"
        self.python = runtime / "python" / "python.exe"
        self.extractor = bundle / "desktop" / "engine.py"
        self.ffmpeg = runtime / "ffmpeg" / "ffmpeg.exe"
        self.ffprobe = runtime / "ffmpeg" / "ffprobe.exe"
        self.handles, self.errors = [], 0

    def classify(self, arguments):
        if not isinstance(arguments, (tuple, list)) or not arguments:
            return "unexpected"
        exe, rest = Path(arguments[0]).absolute(), list(arguments[1:])
        if exe == self.ffmpeg and rest == ["-version"]:
            return "ffmpeg-version"
        if exe == self.ffprobe and rest == ["-version"]:
            return "ffprobe-version"
        if exe == self.python and rest == ["-I", "-B", str(self.extractor), "--extract-worker"]:
            return "extract"
        return "unexpected"

    def Popen(self, *args, **kwargs):
        p = subprocess.Popen(*args, **kwargs)
        try:
            role = self.classify(args[0] if args else kwargs.get("args"))
            handle = self.native.duplicate_child(p)
            with self.lock:
                self.handles.append((role, handle))
        except (OSError, RuntimeError, TypeError, ValueError):
            with self.lock:
                self.errors += 1
        return p

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def statuses(self):
        with self.lock:
            result = [(role, self.native.wait(handle, 0)) for role, handle in self.handles]
            check(all(status in (0, 258) for _, status in result), "process_wait_unknown")
            return result, self.errors

    def close(self):
        with self.lock:
            for _, handle in self.handles:
                self.native.close(handle)
            self.handles.clear()

