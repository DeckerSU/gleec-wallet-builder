"""Exercise the actual embedded workflow scripts without network or GitHub writes.

Run: python3 -m unittest discover -s tests -v (requires PyYAML).
"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/build-desktop.yml'
CONFIG = yaml.safe_load(WORKFLOW.read_text())


def script(job, name):
    step = next(s for s in CONFIG['jobs'][job]['steps'] if s.get('name') == name)
    return re.search(r"<<'PYTHON'\n(.*?)^PYTHON$", step['run'], re.M | re.S).group(1)


IDENTIFIERS = script('build_desktop', 'Compute build identifiers')
PROVENANCE = script('build_desktop', 'Record desktop package provenance')
PUBLISH = script('create_release', 'Validate and publish desktop packages')
REAL_RUN = subprocess.run
SHA = 'c355d9a' + 'a' * 33
SDK_SHA = 'b' * 40
BUILDER_SHA = 'e' * 40


class DesktopReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='desktop-release-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.previous_cwd = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, self.previous_cwd)
        self.env = {
            'RUNNER_TEMP': str(self.root), 'GITHUB_SHA': BUILDER_SHA,
            'GITHUB_OUTPUT': str(self.root / 'output'),
            'GITHUB_STEP_SUMMARY': str(self.root / 'summary'),
            'GITHUB_REPOSITORY': 'owner/builder',
            'GITHUB_API_URL': 'https://api.github.test', 'GH_TOKEN': 'test-token',
            'SOURCE_REF': 'release-0.11.0', 'BUILD_TYPE': 'debug',
        }
        self.is_tag = False
        self.release = None
        self.existing_assets = []
        self.gh_calls = []
        self.api_calls = []
        self.concurrent_create = False
        self.corrupt_download = False

    def execute(self, code, env=None):
        with patch.dict(os.environ, self.env | (env or {})), contextlib.redirect_stdout(io.StringIO()):
            exec(compile(code, '<workflow>', 'exec'), {})

    def metadata(self, ref='release-0.11.0', build_type='debug', is_tag=False):
        self.env.update(SOURCE_REF=ref, BUILD_TYPE=build_type)
        self.is_tag = is_tag

        def git_output(args, **kwargs):
            if args == ['git', 'rev-parse', 'HEAD']:
                return SHA + '\n'
            if args == ['git', 'rev-parse', '--short=7', 'HEAD']:
                return SHA[:7] + '\n'
            if args == ['git', '-C', 'sdk', 'rev-parse', 'HEAD']:
                return SDK_SHA + '\n'
            raise AssertionError(args)

        def git_run(args, **kwargs):
            if args[:2] == ['git', 'show-ref']:
                return subprocess.CompletedProcess(args, 0 if self.is_tag else 1)
            return REAL_RUN(args, **kwargs)

        with patch('subprocess.check_output', side_effect=git_output), patch('subprocess.run', side_effect=git_run):
            self.execute(IDENTIFIERS)
        data = json.loads((self.root / 'desktop-source.json').read_text())
        for platform, extension in [('linux', 'tar.gz'), ('windows', 'zip')]:
            name = f'gleec_wallet_{platform}_{data["safe_id"]}.{extension}'
            Path(name).write_bytes((platform + ' archive contents').encode())
            self.execute(PROVENANCE, {'PLATFORM': platform})
            destination = self.root / 'dist' / platform
            destination.mkdir(parents=True)
            for suffix in ('', '.json', '.sha256'):
                shutil.move(name + suffix, destination / (name + suffix))
        # Simulate the missing cross-job outputs that caused the original bug.
        (self.root / 'output').unlink()
        return data

    def change_manifest(self, platform, **changes):
        path = next((self.root / 'dist' / platform).glob('*.json'))
        data = json.loads(path.read_text())
        data.update(changes)
        path.write_text(json.dumps(data))

    def existing_release(self, sha=SHA):
        return {'id': 42, 'draft': False, 'prerelease': self.env['BUILD_TYPE'] == 'debug',
                'body': f'Android/macOS notes\nhttps://github.com/GLEECBTC/gleec-wallet/commit/{sha}',
                'html_url': 'https://github.test/owner/builder/releases/42'}

    def request(self, request, **kwargs):
        self.api_calls.append(request.full_url)
        if '/releases/tags/' in request.full_url:
            if self.release is None:
                raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
            return io.BytesIO(json.dumps(self.release).encode())
        if request.full_url.endswith('/releases/42/assets?per_page=100'):
            return io.BytesIO(json.dumps(self.existing_assets).encode())
        raise AssertionError(request.full_url)

    def command(self, args, **kwargs):
        if args[0] == 'git':
            return REAL_RUN(args, **kwargs)
        self.assertEqual(args[:2], ['gh', 'release'])
        self.gh_calls.append(args)
        if args[2] == 'create':
            self.release = self.existing_release()
            self.release['body'] = Path(args[args.index('--notes-file') + 1]).read_text()
            return subprocess.CompletedProcess(args, 1 if self.concurrent_create else 0)
        if args[2] == 'download':
            name = args[args.index('--pattern') + 1]
            source, = list((self.root / 'dist').glob('*/' + name))
            target = Path(args[args.index('--dir') + 1]) / name
            shutil.copyfile(source, target)
            if self.corrupt_download:
                target.write_bytes(b'wrong server response')
        else:
            self.assertEqual(args[2], 'upload')
        return subprocess.CompletedProcess(args, 0)

    def publish(self):
        with patch('urllib.request.urlopen', side_effect=self.request), patch('subprocess.run', side_effect=self.command):
            self.execute(PUBLISH)

    def test_branch_debug_uses_sha_without_job_outputs(self):
        data = self.metadata()
        self.assertEqual(data['safe_id'], SHA[:7])
        self.publish()
        create = self.gh_calls[0]
        self.assertEqual(create[3], 'debug_' + SHA[:7])
        self.assertIn('--prerelease', create)
        self.assertIn(SHA, self.release['body'])
        self.assertEqual(len([c for c in self.gh_calls if c[2] == 'upload']), 6)
        self.assertEqual(len([c for c in self.gh_calls if c[2] == 'download']), 2)

    def test_full_sha_release(self):
        self.metadata(ref=SHA, build_type='release')
        self.publish()
        self.assertEqual(self.gh_calls[0][3], 'release_' + SHA[:7])
        self.assertIn('--latest', self.gh_calls[0])
        self.assertNotIn('--prerelease', self.gh_calls[0])

    def test_wallet_git_tag(self):
        self.metadata(ref='0.11.0', build_type='release', is_tag=True)
        self.publish()
        self.assertEqual(self.gh_calls[0][3], 'release_0.11.0')

    def test_tag_with_slash_is_sanitized(self):
        self.metadata(ref='versions/0.11.0', is_tag=True)
        self.publish()
        self.assertEqual(self.gh_calls[0][3], 'debug_versions-0.11.0')

    def test_empty_identifier_rejected_before_github_access(self):
        self.metadata()
        self.change_manifest('linux', safe_id='')
        with self.assertRaisesRegex(SystemExit, 'release identifier'):
            self.publish()
        self.assertEqual(self.api_calls, [])
        self.assertEqual(self.gh_calls, [])

    def test_different_full_commits_with_same_short_sha_rejected(self):
        self.metadata()
        self.change_manifest('windows', source_sha=SHA[:7] + 'c' * 33)
        with self.assertRaisesRegex(SystemExit, 'different sources'):
            self.publish()
        self.assertEqual(self.api_calls, [])

    def test_wrong_workflow_revision_rejected(self):
        self.metadata()
        self.change_manifest('windows', builder_sha='f' * 40)
        with self.assertRaisesRegex(SystemExit, 'different workflow revision'):
            self.publish()
        self.assertEqual(self.api_calls, [])

    def test_wrong_build_type_rejected(self):
        self.metadata()
        self.change_manifest('linux', build_type='release')
        with self.assertRaisesRegex(SystemExit, 'does not match'):
            self.publish()
        self.assertEqual(self.api_calls, [])

    def test_damaged_archive_rejected(self):
        self.metadata()
        next((self.root / 'dist/linux').glob('*.tar.gz')).write_bytes(b'damaged')
        with self.assertRaisesRegex(SystemExit, 'checksum verification failed'):
            self.publish()
        self.assertEqual(self.api_calls, [])

    def test_missing_platform_rejected(self):
        self.metadata()
        shutil.rmtree(self.root / 'dist/windows')
        with self.assertRaisesRegex(SystemExit, 'Expected one windows'):
            self.publish()
        self.assertEqual(self.api_calls, [])

    def test_existing_mobile_release_and_notes_preserved(self):
        self.metadata()
        self.release = self.existing_release()
        before = self.release.copy()
        self.existing_assets = [{'name': 'android.aab'}, {'name': 'macos.dmg'}]
        self.publish()
        self.assertEqual(self.release, before)
        self.assertTrue(all(c[2] in ('upload', 'download') for c in self.gh_calls))
        self.assertTrue(all(Path(c[4]).name.startswith('gleec_wallet_') for c in self.gh_calls if c[2] == 'upload'))

    def test_matching_assets_are_not_reuploaded(self):
        self.metadata()
        self.release = self.existing_release()
        self.existing_assets = [{'name': p.name, 'digest': 'sha256:' + hashlib.sha256(p.read_bytes()).hexdigest()}
                                for p in (self.root / 'dist').glob('*/*')]
        self.publish()
        self.assertFalse(any(c[2] == 'upload' for c in self.gh_calls))
        self.assertEqual(len(self.gh_calls), 2)

    def test_conflicting_existing_release_rejected(self):
        self.metadata()
        self.release = self.existing_release('d' * 40)
        with self.assertRaisesRegex(SystemExit, 'conflicting wallet commit'):
            self.publish()
        self.assertEqual(self.gh_calls, [])

    def test_existing_release_without_provenance_rejected(self):
        self.metadata()
        self.release = self.existing_release()
        self.release['body'] = 'Legacy notes with empty Commit'
        with self.assertRaisesRegex(SystemExit, 'missing or conflicting'):
            self.publish()
        self.assertEqual(self.gh_calls, [])

    def test_concurrent_mobile_release_creation(self):
        self.metadata()
        self.concurrent_create = True
        self.publish()
        self.assertEqual(len([c for c in self.gh_calls if c[2] == 'upload']), 6)

    def test_downloaded_archive_is_verified(self):
        self.metadata()
        self.corrupt_download = True
        with self.assertRaisesRegex(SystemExit, 'Published desktop archive checksum differs'):
            self.publish()


if __name__ == '__main__':
    unittest.main()
