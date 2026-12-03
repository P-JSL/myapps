"""Child wake/cleanup checks through the actual desktop Engine subprocess helper."""
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from .engine import DownloadCancelled, Engine, EngineError


class ExitWakeTests(unittest.TestCase):
    @staticmethod
    def command(script):
        return [sys.executable, "-I", "-c", script]

    def setUp(self):
        self.engine = object.__new__(Engine)
        self.cancel = threading.Event()

    def run_script(self, script, **kwargs):
        started_readers = []
        thread_cls = threading.Thread

        def capture_thread(*args, **params):
            result = thread_cls(*args, **params)
            started_readers.append(result)
            return result

        with patch("desktop.engine.threading.Thread", side_effect=capture_thread):
            try:
                return self.engine._run(self.command(script), self.cancel, **kwargs)
            finally:
                self.assertTrue(started_readers)
                self.assertTrue(all(not thread.is_alive() for thread in started_readers))

    def test_stdout_and_stderr_are_both_drained_on_success(self):
        result = self.run_script(
            "import os; os.write(1, b'a' * 10000); os.write(2, b'b' * 10000)",
            timeout=5,
        )
        self.assertEqual(result, b'a' * 10000 + b'b' * 10000)

    def test_pipe_eof_does_not_make_child_successful(self):
        with self.assertRaises(EngineError):
            self.run_script("import os,time; os.close(1); os.close(2); time.sleep(0.12); raise SystemExit(4)", timeout=5)

    def test_timeout_reaps_child_even_after_early_eof(self):
        with self.assertRaises(EngineError):
            self.run_script("import os,time; os.close(1); os.close(2); time.sleep(20)", timeout=0.12)

    def test_cancel_reaps_child_during_silent_wait(self):
        timer = threading.Timer(0.2, self.cancel.set)
        timer.start()
        try:
            with self.assertRaises(DownloadCancelled):
                self.run_script("import time; time.sleep(20)", timeout=5)
        finally:
            timer.cancel()
            timer.join()

    def test_cap_on_merged_pipes_handles_child_still_alive(self):
        with self.assertRaises(EngineError):
            self.run_script(
                "import os,time; os.write(2, b'x' * 16384); time.sleep(20)", timeout=5, limit=3000
            )

    def test_exited_child_descendant_cannot_hold_reader_forever(self):
        started = time.monotonic()
        with self.assertRaises(EngineError):
            self.run_script(
                "import subprocess,sys; subprocess.Popen([sys.executable, '-I','-c','import time; time.sleep(20)'])",
                timeout=5,
            )
        self.assertLess(time.monotonic() - started, 8)
