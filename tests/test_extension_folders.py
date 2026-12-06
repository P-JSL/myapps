"""Check the actual archive writer keeps the two install folders separate."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

WRITER = Path(__file__).resolve().parent.parent / 'scripts/archive.py'


class FolderArchiveTests(unittest.TestCase):
    def check_variant(self, variant):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ['standard', 'missav']:
                folder = root / 'extensions' / name
                folder.mkdir(parents=True)
                (folder / 'manifest.json').write_text(json.dumps({'version': '1.20.6'}))
                (folder / 'variant.txt').write_text(name)
            native = root / 'native'; native.mkdir()
            for name in ['README.ko.md', 'antivirus_host.py', 'windows_antivirus.py', 'internal_scan.py', 'install.py']:
                (native / name).write_text('Owned harmless packaging fixture')
            result = subprocess.run([sys.executable, '-B', str(WRITER)], cwd=root,
                env={**os.environ, 'MY_VIDEO_APP_EXTENSION_VARIANT': variant}, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            prefix = f'my-video-app-{variant}/'
            with ZipFile(root / 'artifacts/my-video-app-extension.zip') as archive:
                self.assertEqual(set(archive.namelist()), {prefix + 'manifest.json', prefix + 'variant.txt'})
                self.assertEqual(archive.read(prefix + 'variant.txt').decode(), variant)
            with ZipFile(root / 'artifacts/my-video-app-source.zip') as archive:
                self.assertFalse(any('/extensions/' in name for name in archive.namelist()))

    def test_standard_folder_is_the_only_standard_archive_root(self):
        self.check_variant('standard')

    def test_missav_folder_is_the_only_missav_archive_root(self):
        self.check_variant('missav')

    def test_both_extension_archives_exclude_untracked_source_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(['git', 'init', '--quiet'], cwd=root, check=True)
            (root / 'README.md').write_text('Owned packaging fixture')
            for variant in ('standard', 'missav'):
                folder = root / 'extensions' / variant
                folder.mkdir(parents=True)
                (folder / 'manifest.json').write_text('{}')
            native = root / 'native'
            native.mkdir()
            for name in ['README.ko.md', 'antivirus_host.py', 'windows_antivirus.py', 'internal_scan.py', 'install.py']:
                (native / name).write_text('Owned harmless packaging fixture')
            subprocess.run(['git', 'add', '--', 'README.md', 'native', 'extensions'], cwd=root, check=True)
            (root / 'local-settings.json').write_text('{"scope": "local test configuration"}')
            (root / '.env').write_text('MYVIDEOAPP_TEST=local-only')
            result = subprocess.run([sys.executable, '-B', str(WRITER), '--both-extensions'], cwd=root, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
            for variant in ('standard', 'missav'):
                with ZipFile(root / 'artifacts' / f'my-video-app-extension-{variant}.zip') as archive:
                    self.assertEqual(archive.namelist(), [f'my-video-app-{variant}/manifest.json'])
            with ZipFile(root / 'artifacts/my-video-app-source.zip') as archive:
                expected = {'my-video-app-source/README.md'}
                expected.update(f'my-video-app-source/native/{file.name}' for file in native.iterdir())
                self.assertEqual(set(archive.namelist()), expected)


if __name__ == '__main__':
    unittest.main()
