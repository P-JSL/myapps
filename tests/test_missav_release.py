"""Focused release guards; never performs a network mutation."""
import importlib.util
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('missav_release', ROOT / 'scripts/release-missav.py')
release = importlib.util.module_from_spec(spec); spec.loader.exec_module(release)


class ReleaseTests(unittest.TestCase):
    def test_publication_requires_the_exact_authorized_ci_commit(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(release.subprocess, 'run') as command:
            with self.assertRaises(ValueError): release.publish(Path('.'), 'a' * 40, [])
            command.assert_not_called()

    def test_published_release_and_existing_tag_are_not_replaced(self):
        environment = {'GITHUB_ACTIONS': 'true', 'GITHUB_REPOSITORY': release.REPO, 'GITHUB_REF': release.RELEASE_REF, 'GITHUB_SHA': 'a' * 40}
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(release, 'gh', return_value=[{'tag_name': release.TAG, 'draft': False}]), mock.patch.object(release.subprocess, 'run') as command:
            with self.assertRaisesRegex(ValueError, 'published release'): release.publish(Path('.'), 'a' * 40, [])
            command.assert_not_called()

    def test_archive_rejects_traversal_and_duplicate_members(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'test.zip'
            with ZipFile(file, 'w') as archive: archive.writestr('my-video-app/../private', b'bad')
            with self.assertRaisesRegex(ValueError, 'Unsafe'): release.zip_inventory(file, 'my-video-app/')

    def test_existing_tag_on_a_different_commit_is_not_moved(self):
        environment = {'GITHUB_ACTIONS': 'true', 'GITHUB_REPOSITORY': release.REPO,
                       'GITHUB_REF': release.RELEASE_REF, 'GITHUB_SHA': 'a' * 40}
        tag = types.SimpleNamespace(returncode=0, stdout='{"object":{"sha":"' + 'b' * 40 + '"}}', stderr='')
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(release, 'gh', return_value=[]), \
                mock.patch.object(release.subprocess, 'run', return_value=tag) as command:
            with self.assertRaisesRegex(ValueError, 'tag cannot be moved'):
                release.publish(Path('.'), 'a' * 40, [])
            self.assertEqual(command.call_count, 1)
            self.assertEqual(command.call_args.args[0][1], 'api')

    def test_antivirus_helper_must_match_the_release_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            with ZipFile(path / release.ANTIVIRUS_HELPER, 'w') as archive:
                archive.writestr('my-video-app-antivirus-helper/antivirus_host.py', b'changed')
            with self.assertRaisesRegex(ValueError, 'Antivirus helper differs'): release.verify(path, 'a' * 40)

    def test_release_tag_and_publication_guards(self):
        self.assertEqual(release.TAG, 'v1.20.13')
        source = (ROOT / 'scripts/release-missav.py').read_text(encoding='utf-8')
        self.assertIn("'--latest=false'", source)
        self.assertIn("'make_latest': 'true'", source)
        self.assertNotIn('--clobber', source)

    def test_mocked_or_other_build_browser_evidence_cannot_pass_the_installed_gate(self):
        evidence = {'buildSha256': 'a' * 64, 'version': release.VERSION, 'extensionInstalled': True,
                    'chromeAPIsMocked': False, 'checks': ['passed'] * 7, 'errors': []}
        release.verify_installed_evidence(evidence, 'a' * 64)
        for changed in [{'chromeAPIsMocked': True}, {'extensionInstalled': False}, {'checks': ['passed'] * 6},
                        {'buildSha256': 'b' * 64}, {'errors': ['runtime failure']}]:
            with self.assertRaisesRegex(ValueError, 'installed-extension'):
                release.verify_installed_evidence({**evidence, **changed}, 'a' * 64)

    def test_swapped_or_mocked_variant_ui_evidence_is_rejected(self):
        evidence = {'platform': 'win32', 'variant': 'standard', 'buildSha256': 'a' * 64,
                    'chromeAPIsMocked': False, 'startsAndRetriesUseUI': True,
                    'checks': ['passed'] * 5, 'errors': [],
                    'downloads': [{'state': 'complete', 'bytes': 100}] * 3}
        release.verify_ui_evidence(evidence, 'a' * 64, 'standard')
        for changed in [{'variant': 'missav'}, {'chromeAPIsMocked': True}, {'startsAndRetriesUseUI': False},
                        {'buildSha256': 'b' * 64}, {'errors': ['failure']}, {'downloads': []}, {'checks': ['passed'] * 4}]:
            with self.assertRaisesRegex(ValueError, 'UI evidence'):
                release.verify_ui_evidence({**evidence, **changed}, 'a' * 64, 'standard')

    def test_large_video_benchmark_requires_identical_files_and_at_least_30_percent_reduction(self):
        evidence = release.read_json(ROOT / release.SPEED_REPORT)
        result = release.verify_speed_evidence(evidence)
        self.assertGreaterEqual(result['minimumObservedReductionPercent'], 30)
        self.assertEqual(result['measuredRelease'], 'v1.20.6')
        self.assertFalse(result['currentReleaseBenchmarked'])
        for changed in [{'fullVideoVerified': False}, {'savedFileSha256': 'b' * 64}, {'downloadElapsedMs': 110_000}]:
            rows = [{**evidence['runs'][0], **changed}, *evidence['runs'][1:]]
            with self.assertRaisesRegex(ValueError, '([Ll]arge video|30 percent)'):
                release.verify_speed_evidence({**evidence, 'runs': rows})

    def test_historical_benchmark_reports_current_source_changes_without_claiming_current_speed(self):
        evidence = release.read_json(ROOT / release.SPEED_REPORT)
        changed = release.SPEED_SOURCES[0]
        original_sha = release.sha
        with mock.patch.object(release, 'sha', side_effect=lambda path: '0' * 64 if Path(path) == ROOT / changed else original_sha(path)):
            result = release.verify_speed_evidence(evidence)
        self.assertIn(changed, result['changedSourceFiles'])
        self.assertFalse(result['currentSourcesMatchHistorical'])
        self.assertFalse(result['currentReleaseBenchmarked'])

    def test_historical_benchmark_rejects_modified_report_and_source_evidence(self):
        evidence = release.read_json(ROOT / release.SPEED_REPORT)
        original_sha = release.sha
        with mock.patch.object(release, 'sha', side_effect=lambda path: '0' * 64 if Path(path) == ROOT / release.SPEED_REPORT else original_sha(path)):
            with self.assertRaisesRegex(ValueError, 'historical benchmark report identity mismatch'):
                release.verify_speed_evidence(evidence)
        modified_sources = {**evidence['sourceSha256'], release.SPEED_SOURCES[0]: '0' * 64}
        with self.assertRaisesRegex(ValueError, 'source differs from historical evidence'):
            release.verify_speed_evidence({**evidence, 'sourceSha256': modified_sources})
        modified_rows = [{**evidence['runs'][0], 'downloadElapsedMs': 70000}, *evidence['runs'][1:]]
        with self.assertRaisesRegex(ValueError, 'immutable historical report'):
            release.verify_speed_evidence({**evidence, 'runs': modified_rows})


if __name__ == '__main__': unittest.main()
