"""Inclusive and exclusive phase accounting for the owned Windows pilot only."""
from contextlib import contextmanager
from pathlib import Path
import threading
import time


EXCLUSIVE_PRIORITY = (
    "ffmpeg_version", "ffprobe_version", "native_download", "probe",
    "remux", "publish", "tail_after_publish", "extractor", "queue_acquire",
    "preparation_other",
)
ROLE = {
    "run.ffmpeg_version": "ffmpeg_version",
    "run.ffprobe_version": "ffprobe_version",
    "native_dl": "native_download",
    "phase.probe": "probe",
    "phase.processing": "remux",
    "phase.publish": "publish",
    "tail.after_publish": "tail_after_publish",
    "phase.extraction": "extractor",
    "phase.preparation": "preparation_other",
}
FORMAT = {
    "clock": "time.perf_counter_ns relative to Engine submit",
    "queue_acquire": "includes gate acquisition and scheduling, not just blocked time",
    "extractor": "actual existing isolated extraction as a whole; not startup vs HTTP split",
    "probe": "input track and final publish-preparation engine media signature/FFprobe, not external harness checks",
    "remux": "Engine processing phase for this no-upscale MP4 request",
    "tail_after_publish": "publication return through Engine completion and caller delivery",
    "artifact_checks": "separate FFprobe/streamhash/full-file hash after wall; not included",
    "priority": EXCLUSIVE_PRIORITY,
}


def exclusive_role(event):
    return "queue_acquire" if event.startswith("gate.") else ROLE.get(event)


def account(spans, whole_ns):
    """Only actual covered time, with earlier priority winning each overlap."""
    if not (whole_ns > 0 and all(0 <= a <= b <= whole_ns for _, a, b in spans)):
        raise RuntimeError("Bad monotonic stage boundary")
    bounds = sorted({0, whole_ns, *(x for _, a, b in spans for x in (a, b))})
    inclusive = {name: 0 for name, _, _ in spans}
    exclusive = {name: 0 for name in EXCLUSIVE_PRIORITY}
    overlap_model_ns = union_ns = residual_ns = 0
    for a, b in zip(bounds, bounds[1:]):
        length = b - a
        live = {name for name, start, end in spans if start <= a and b <= end}
        for name in live:
            inclusive[name] += length
        roles = {role for name in live if (role := exclusive_role(name)) is not None}
        if not roles:
            residual_ns += length
            continue
        union_ns += length
        if len(roles) > 1:
            overlap_model_ns += length
        chosen = next(name for name in EXCLUSIVE_PRIORITY if name in roles)
        exclusive[chosen] += length
    if sum(exclusive.values()) != union_ns or union_ns + residual_ns != whole_ns:
        raise RuntimeError("Stage union accounting did not reconcile")
    return {"inclusive_union_ns": inclusive, "exclusive_ns": exclusive, "covered_union_ns": union_ns,
            "model_overlap_ns": overlap_model_ns, "residual_ns": residual_ns}


class Recorder:
    def __init__(self, engine_class):
        self.engine_class = engine_class
        self.lock = threading.Lock()
        self.events = []

    def append(self, role, begin, end):
        with self.lock:
            self.events.append((role, begin, end))

    @contextmanager
    def observing(self):
        cls = self.engine_class
        original_phase, original_resource, original_run = cls._activity_phase, cls._resource, cls._run
        now = time.perf_counter_ns
        append = self.append

        @contextmanager
        def phase(obj, event, *args, **kwargs):
            begin = now()
            try:
                with original_phase(obj, event, *args, **kwargs) as value:
                    yield value
            finally:
                append("phase." + event, begin, now())

        @contextmanager
        def resource(obj, name, *args, **kwargs):
            begin = now()
            with original_resource(obj, name, *args, **kwargs) as value:
                append("gate." + name, begin, now())
                yield value

        def run(obj, arguments, *args, **kwargs):
            binary = Path(arguments[0]).name.lower() if arguments else ""
            role = {"ffmpeg.exe": "run.ffmpeg_version", "ffprobe.exe": "run.ffprobe_version"}.get(binary)
            if not role or tuple(arguments[1:]) != ("-version",):
                return original_run(obj, arguments, *args, **kwargs)
            begin = now()
            try:
                return original_run(obj, arguments, *args, **kwargs)
            finally:
                append(role, begin, now())

        try:
            cls._activity_phase, cls._resource, cls._run = phase, resource, run
            yield
        finally:
            cls._activity_phase, cls._resource, cls._run = original_phase, original_resource, original_run

    def summary(self, start, stop, native, artifact_verify_ns):
        stages = [(name, begin - start, end - start) for name, begin, end in self.events]
        stages += [("native_dl", a - start, b - start) for calls in native.values() for a, b, _ in calls]
        stages.sort(key=lambda v: (v[1], v[2], v[0]))
        for label in ("run.ffmpeg_version", "run.ffprobe_version", "phase.extraction",
                      "phase.preparation", "phase.processing", "phase.publish"):
            if sum(name == label and b > a for name, a, b in stages) != 1:
                raise RuntimeError("Expected exactly one positive span for " + label)
        preparation = next((a, b) for n, a, b in stages if n == "phase.preparation")
        for name, a, b in stages:
            if name.startswith("run.") and not (preparation[0] <= a < b <= preparation[1]):
                raise RuntimeError("Version command not inside preparation")
        end_publish = next(b for n, _, b in stages if n == "phase.publish")
        stages.append(("tail.after_publish", end_publish, stop - start))
        uses = account(stages, stop - start)
        uses["spans_ns"] = sorted(stages, key=lambda v: (v[1], v[2], v[0]))
        uses["artifact_verify_outside_wall_ns"] = artifact_verify_ns
        return uses
