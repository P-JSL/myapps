"""Offline desktop download regression tests using owned synthetic media."""
from __future__ import annotations

import errno
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import engine as app
from .concurrency import NETWORK_BUDGET, ResourceBudget, fragment_parallelism
from .storage import Storage


def track(name, *, width=1280, height=720, video="avc1.640028", audio="mp4a.40.2", **extra):
    return {"format_id": name, "url": f"https://media.example.test/{name}.mp4", "ext": "mp4",
            "width": width, "height": height, "vcodec": video, "acodec": audio, **extra}


class QualityPolicyTests(unittest.TestCase):
    def test_selects_best_playable_pair_not_incompatible_top_candidate(self):
        high = track("high", width=3840, height=2160, audio="none")
        good = track("good", width=1920, height=1080)
        opus = track("opus", video="none", audio="opus", ext="webm")
        info = {"formats": [high, good, opus]}
        selected, container = app.choose_tracks(info, "highest", "mp4")
        self.assertEqual(([item["format_id"] for item in selected], container), (["good"], "mp4"))
        selected, container = app.choose_tracks(info, "highest", "original")
        self.assertEqual(([item["format_id"] for item in selected], container), (["high", "opus"], "mkv"))

    def test_portrait_ceilings_and_video_bitrate_avoid_unnecessary_compromise(self):
        upper = track("too-large", width=2160, height=3840)
        portrait = track("portrait", width=1080, height=1920, tbr=7800, vbr=6000, fps=60)
        inflated_total = track("inflated", width=1920, height=1080, tbr=8000, vbr=5900, fps=60)
        selected, _ = app.choose_tracks({"formats": [upper, inflated_total, portrait]}, "1080", "mp4")
        self.assertEqual(selected[0]["format_id"], "portrait")

    def test_video_only_is_valid_if_source_has_no_audio_formats(self):
        selected, kind = app.choose_tracks({"formats": [track("silent", audio="none")]}, "highest", "mp4")
        self.assertEqual(([item["format_id"] for item in selected], kind), (["silent"], "mp4"))

    def test_long_known_manifest_workers_remain_within_existing_shared_budget(self):
        for jobs in range(1, 17):
            self.assertLessEqual(jobs * fragment_parallelism(jobs, prepared_fragments=True), NETWORK_BUDGET)
        self.assertEqual(fragment_parallelism(1, prepared_fragments=True), 8)
        self.assertEqual(fragment_parallelism(2, prepared_fragments=True), 8)
        self.assertEqual(fragment_parallelism(4, prepared_fragments=True), 4)
        self.assertEqual(fragment_parallelism(1), 4)
        self.assertEqual(fragment_parallelism(1, prepared_fragments=True, manifest_latency_ms=150), 12)
        self.assertEqual(fragment_parallelism(2, prepared_fragments=True, manifest_latency_ms=150), 8)
        with tempfile.TemporaryDirectory() as tmp:
            instance = app.Engine(tmp, Path(tmp) / "db", resources=ResourceBudget({"network": 6}))
            instance.save_settings({"concurrent_downloads": 1})
            dash = {"protocol": "http_dash_segments", "fragments": [{}] * 16, "manifest_latency_ms": 80}
            self.assertEqual(instance._fragment_workers(dash), 6)
            self.assertEqual(instance._fragment_workers({**dash, "fragments": [{}] * 3}), 4)
            self.assertEqual(instance._fragment_workers({**dash, "protocol": "https"}), 1)
            hls = {"protocol": "m3u8_native", "url": "https://media.example.test/playlist.m3u8", "manifest_latency_ms": 80}
            instance.save_settings({"concurrent_downloads": 4})
            self.assertEqual(instance._fragment_workers(hls), 6)
            self.assertEqual(instance._fragment_workers({**hls, "manifest_latency_ms": 4}), 4)
            self.assertEqual(instance._fragment_workers({**hls, "manifest_latency_ms": None}), 4)
            wide = app.Engine(tmp, Path(tmp) / "wide")
            with wide.resources.hold("jobs", threading.Event()):
                self.assertEqual(wide._fragment_workers({**hls, "manifest_latency_ms": 150}), 12)
                with wide.resources.hold("network", threading.Event(), 12), wide.resources.hold("jobs", threading.Event()):
                    self.assertEqual(wide._fragment_workers({**hls, "manifest_latency_ms": 150}), 4)
            with instance.resources.hold("jobs", threading.Event(), 3):
                self.assertEqual(instance._fragment_workers(hls), 4)

    def test_upscale_rejects_noop_hdr_anamorphic_and_long_media(self):
        stream = {"codec_type": "video", "width": 640, "height": 360, "pix_fmt": "yuv420p"}
        info = {"format": {"duration": "30.00"}, "streams": [stream]}
        self.assertEqual(app._upscale_dimensions(info, "720", "mp4"), (1280, 720))
        self.assertIsNone(app._upscale_dimensions(info, "off", "mp4"))
        self.assertIsNone(app._upscale_dimensions(info, "720", "mov"))
        for changes in ({"width": 1920, "height": 1080}, {"color_transfer": "smpte2084"},
                        {"sample_aspect_ratio": "4:3"}, {"pix_fmt": "yuv420p10le"}):
            self.assertIsNone(app._upscale_dimensions({**info, "streams": [{**stream, **changes}]}, "720", "mp4"))
        self.assertIsNone(app._upscale_dimensions({**info, "format": {"duration": "3601"}}, "720", "mp4"))
        rotated = {"streams": [{**stream, "side_data_list": [{"rotation": 90}]}], "format": {"duration": "30"}}
        self.assertEqual(app._upscale_dimensions(rotated, "720", "mp4"), (720, 1280))

    def test_direct_hls_validation_always_uses_fresh_playlist_response(self):
        url = "https://media.example.test/live-name.m3u8"
        good = b"#EXTM3U\n#EXTINF:1,\nfrag.ts\n#EXT-X-ENDLIST\n"
        bad = b'#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="key"\n#EXTINF:1,\nfrag.ts\n#EXT-X-ENDLIST\n'
        subject = object.__new__(app.Engine)
        class Downloader:
            def __init__(self, replies, read_lengths):
                self.replies = replies
                self.read_lengths = read_lengths
                self.calls = 0
            def urlopen(self, source):
                assert source == url
                data, response_url = self.replies[self.calls]
                self.calls += 1
                response = io.BytesIO(data)
                response.status = 200
                response.url = response_url
                return response
            def extract_info(self, *_args, **_kwargs):
                for mode in self.read_lengths:
                    with self.urlopen(url) as response:
                        response.read(mode)
                return {"id": "owned", "title": "Owned fixture", "formats": [
                    {**track("owned"), "url": url, "protocol": "m3u8_native", "manifest_latency_ms": 9999}]}

        valid = Downloader([(good, url), (good, url)], [None])
        result = subject._extract(valid, url, False, threading.Event())
        self.assertEqual(valid.calls, 2)
        self.assertLess(result["formats"][0]["manifest_latency_ms"], 9999)

        partial = Downloader([(good, url), (good, url)], [12])
        subject._extract(partial, url, False, threading.Event())
        self.assertEqual(partial.calls, 2)

        redirected = Downloader([(good, url + "?redirected=1"), (good, url)], [None])
        subject._extract(redirected, url, False, threading.Event())
        self.assertEqual(redirected.calls, 2)

        changed = Downloader([(good, url), (bad, url), (bad, url)], [None, 12])
        with self.assertRaisesRegex(app.EngineError, "암호화"):
            subject._extract(changed, url, False, threading.Event())
        self.assertEqual(changed.calls, 3)

    def test_database_additive_migration_preserves_old_retries_and_new_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(strict=True)
            store = Storage(root)
            url = "https://media.example.test/fixture.mp4"
            legacy_digest = hashlib.sha256(
                json.dumps([url, str(root), "highest", "mp4"], ensure_ascii=True).encode()
            ).hexdigest()
            old = {"job_id": "a" * 32, "url": url, "folder": str(root), "quality": "highest",
                   "output": "mp4", "stage": "error", "request_digest": legacy_digest}
            with store.connect() as database:
                database.execute("ALTER TABLE jobs DROP COLUMN upscale")
            store.insert(old)
            instance = app.Engine(root, root)
            self.assertEqual(instance.retry_request(old["job_id"]).upscale, "off")
            self.assertEqual(instance._validate_request(instance.retry_request(old["job_id"]))[-1], old["request_digest"])
            new = {**old, "job_id": "b" * 32, "upscale": "1080",
                   "request_digest": app._digest(url, root, "highest", "mp4", "1080")}
            instance.store.insert(new)
            self.assertEqual(instance.retry_request(new["job_id"]).upscale, "1080")
            self.assertEqual(instance._validate_request(instance.retry_request(new["job_id"]))[-1], new["request_digest"])
            with self.assertRaises(app.EngineError):
                instance._validate_request(app.DownloadRequest(url, root, output="mp3", upscale="720"))


def tool(name):
    packaged = os.environ.get("MYVIDEOAPP_TEST_ROOT")
    if packaged:
        path = Path(packaged) / "runtime" / "ffmpeg" / f"{name}.exe"
        if path.is_file():
            return str(path)
    return shutil.which(name)


@unittest.skipUnless(tool("ffmpeg") and tool("ffprobe"), "FFmpeg/FFprobe unavailable")
class DownloadIntegrationTests(unittest.TestCase):
    def test_real_media_remux_and_opted_in_upscale_run_the_complete_engine(self):
        ffmpeg, ffprobe = (Path(tool(name)) for name in ("ffmpeg", "ffprobe"))
        with tempfile.TemporaryDirectory(prefix="myapps-owned-") as tmp:
            root = Path(tmp)
            original = root / "owned.mp4"
            subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
                            "testsrc2=size=320x180:rate=12:duration=0.5", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=0.5", "-c:v", "mpeg4",
                            "-c:a", "aac", "-pix_fmt", "yuv420p", "-shortest", str(original)],
                           check=True, capture_output=True, timeout=20)
            folder = root / "saved"
            folder.mkdir()
            source_size = original.stat().st_size

            class FileDownloader:
                def __init__(self, params): self.params = params
                def __enter__(self): return self
                def __exit__(self, *_): return False
                def dl(self, filepath, _info):
                    for hook in self.params["progress_hooks"]:
                        for index in range(1000):
                            hook({"status": "downloading", "downloaded_bytes": source_size * index // 1000,
                                  "total_bytes": source_size})
                        shutil.copyfile(original, filepath)
                        hook({"status": "finished", "downloaded_bytes": source_size, "total_bytes": source_size})
                    return True

            class LocalEngine(app.Engine):
                def _dependencies(self, _youtube, _cancel):
                    return SimpleNamespace(YoutubeDL=FileDownloader), Path("deno"), ffmpeg, ffprobe
                def _extract_isolated(self, *_):
                    return {"id": "owned", "title": "Owned fixture",
                            "formats": [track("owned", width=320, height=180, filesize=source_size)]}

            instance = LocalEngine(root, root / "data")
            with patch.object(app.missav, "ordinary_transport"):
                for value, dimensions in (("off", (320, 180)), ("720", (1280, 720)), ("1080", (1920, 1080))):
                    with self.subTest(upscale=value):
                        events = []
                        request = app.DownloadRequest("https://media.example.test/owned.mp4", folder,
                                                      output="mp4", upscale=value)
                        result = instance.download(request, events.append, threading.Event())
                        self.assertEqual(instance.store.get(result.job_id)["upscale"], value)
                        self.assertLess(len(events), 30, "block progress was not coalesced")
                        self.assertEqual(events[-1].percent, 100)
                        self.assertEqual(events[-1].downloaded, source_size)
                        proof = instance._probe(Path(result.filepath), ffprobe, threading.Event())
                        vid = next(stream for stream in proof["streams"] if stream["codec_type"] == "video")
                        self.assertEqual((vid["width"], vid["height"]), dimensions)
                        self.assertTrue(any(stream["codec_type"] == "audio" for stream in proof["streams"]))
                        self.assertEqual("보간" in result.message, value != "off")
                        self.assertFalse(list(folder.glob(".myvideoapp-*")))

                # Same public processing path with a portrait file and no audio.
                original.unlink()
                subprocess.run([str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
                                "testsrc2=size=180x320:rate=12:duration=0.5", "-c:v", "mpeg4",
                                "-pix_fmt", "yuv420p", "-an", str(original)],
                               check=True, capture_output=True, timeout=20)
                source_size = original.stat().st_size
                result = instance.download(app.DownloadRequest("https://media.example.test/owned.mp4", folder,
                                                               output="mp4", upscale="720"),
                                           lambda _: None, threading.Event())
                portrait = instance._probe(Path(result.filepath), ffprobe, threading.Event())["streams"]
                self.assertEqual([(s["width"], s["height"]) for s in portrait], [(720, 1280)])

                for cause, exception in (("cancel", app.DownloadCancelled), ("disk", app.EngineError)):
                    with self.subTest(cause=cause):
                        before = set(folder.glob("*.mp4"))
                        required = app.DownloadRequest("https://media.example.test/owned.mp4", folder,
                                                       output="mp4", upscale="720")
                        cancel = threading.Event()
                        def stop(*_, **__):
                            if cause == "cancel":
                                cancel.set()
                                app._check_cancel(cancel)
                            raise OSError(errno.ENOSPC, "test disk full")
                        with patch.object(instance, "_process", side_effect=stop):
                            with self.assertRaises(exception):
                                instance.download(required, lambda _: None, cancel)
                        self.assertEqual(set(folder.glob("*.mp4")), before)


if __name__ == "__main__":
    unittest.main()
