"""Test the installer runtime staging step with a disposable desktop tree."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/build-antivirus-setup.py"
spec = importlib.util.spec_from_file_location("build_antivirus_setup", SCRIPT)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class AntivirusSetupRuntimeTests(unittest.TestCase):
    def test_generated_cache_is_excluded_and_manifest_hash_is_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            code = root / "app/runtime/python/Lib/os.py"
            code.parent.mkdir(parents=True)
            code.write_bytes(b"# verified Python runtime fixture")
            cache = code.parent / "__pycache__" / "os.cpython-313.pyc"
            cache.parent.mkdir()
            cache.write_bytes(b"generated local cache")
            name = "runtime/python/Lib/os.py"
            files = {name: hashlib.sha256(code.read_bytes()).hexdigest()}
            stage = root / "stage"
            setup.stage_python_runtime(root / "app", files, stage)
            self.assertEqual((stage / "Lib/os.py").read_bytes(), code.read_bytes())
            self.assertFalse((stage / "Lib/__pycache__").exists())
            code.write_bytes(b"# changed Python runtime fixture")
            with self.assertRaisesRegex(ValueError, "differs from the verified desktop archive"):
                setup.stage_python_runtime(root / "app", files, stage)


if __name__ == "__main__":
    unittest.main()
