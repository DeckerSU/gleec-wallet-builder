"""Check macOS KDF preflight using fixture artifacts and mocked Apple tools."""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/build-macos.yml'
STEPS = yaml.safe_load(WORKFLOW.read_text())['jobs']['build_macos']['steps']
VERIFY = next(s for s in STEPS if s['name'] == 'Verify macOS KDF and generated assets')
CODE = re.search(r"<<'PY'\n(.*?)^PY$", VERIFY['run'], re.M | re.S).group(1)


class MacOSKdfAssetsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='macos-kdf-test-')
        self.addCleanup(self.temp.cleanup)
        self.wallet = Path(self.temp.name)
        previous = Path.cwd()
        os.chdir(self.wallet)
        self.addCleanup(os.chdir, previous)
        self.root = self.wallet / 'framework'
        self.bin = self.root / 'macos/bin'
        self.bin.mkdir(parents=True)
        (self.bin / 'kdf').write_bytes(b'executable')
        (self.bin / 'libkdflib.dylib').write_bytes(b'native library')
        self.xcf = self.root / 'macos/komodo_defi_framework/KdfMacOS.xcframework'
        self.slice = self.xcf / 'macos-arm64_x86_64'
        self.slice.mkdir(parents=True)
        self.binary = self.slice / 'libkdflib.dylib'
        self.binary.write_bytes(b'native library')
        self.info = {'AvailableLibraries': [{'LibraryIdentifier': self.slice.name,
                    'LibraryPath': 'libkdflib.dylib', 'SupportedPlatform': 'macos',
                    'SupportedArchitectures': ['arm64', 'x86_64']}]}
        self.write_plist()
        (self.root / 'app_build').mkdir()
        (self.root / 'coins').mkdir()
        (self.root / 'coins/config.json').write_text('{"coin": "BTC"}')
        (self.root / 'coins/icon.png').write_bytes(b'icon')
        (self.root / 'app_build/build_config.json').write_text(json.dumps({
            'api': {'api_commit_hash': 'a' * 40, 'platforms': {'macos': {'path': 'macos/bin'}}},
            'coins': {'mapped_files': ['coins/config.json'], 'mapped_folders': ['coins'],
                      'bundled_coins_repo_commit': 'b' * 40}}))
        (self.wallet / '.dart_tool').mkdir()
        (self.wallet / '.dart_tool/package_config.json').write_text(json.dumps({
            'packages': [{'name': 'komodo_defi_framework', 'rootUri': self.root.as_uri()}]}))

    def write_plist(self):
        (self.xcf / 'Info.plist').write_bytes(plistlib.dumps(self.info))

    def verify(self):
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(self.wallet / 'summary')), \
             patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as run, \
             patch('subprocess.check_output', return_value='arm64 x86_64\n'), \
             contextlib.redirect_stdout(io.StringIO()):
            exec(compile(CODE, '<macos-preflight>', 'exec'), {})
            return run

    def test_preparation_order_and_stage_scope(self):
        names = [s['name'] for s in STEPS]
        prep = next(s for s in STEPS if s['name'] == 'Prepare macOS KDF for Swift Package Manager')
        self.assertLess(names.index('Generate assets with the web build'), names.index(prep['name']))
        self.assertLess(names.index(prep['name']), names.index(VERIFY['name']))
        self.assertEqual(prep['if'], VERIFY['if'])
        self.assertEqual(prep['working-directory'], VERIFY['working-directory'])
        self.assertEqual(prep['run'].strip(), 'dart run komodo_defi_framework:prepare_apple_kdf macos')

    def test_complete_artifacts_verify_all_three_binaries(self):
        run = self.verify()
        for binary in (self.bin / 'kdf', self.bin / 'libkdflib.dylib', self.binary):
            run.assert_any_call(['lipo', str(binary), '-verify_arch', 'arm64'], check=True)

    def test_obsolete_library_location_does_not_pass(self):
        old = self.root / 'macos/lib'
        old.mkdir()
        (self.bin / 'libkdflib.dylib').rename(old / 'libkdflib.dylib')
        with self.assertRaisesRegex(SystemExit, 'Missing macOS KDF native library'):
            self.verify()

    def test_missing_xcframework_fails(self):
        (self.xcf / 'Info.plist').unlink()
        with self.assertRaises(FileNotFoundError):
            self.verify()

    def test_metadata_without_binary_fails(self):
        self.binary.unlink()
        with self.assertRaisesRegex(SystemExit, 'Missing or invalid KDF XCFramework binary'):
            self.verify()

    def test_x86_only_slice_fails(self):
        self.info['AvailableLibraries'][0]['SupportedArchitectures'] = ['x86_64']
        self.write_plist()
        with self.assertRaisesRegex(SystemExit, 'no macOS arm64 library'):
            self.verify()

    def test_library_path_cannot_escape_xcframework(self):
        self.info['AvailableLibraries'][0]['LibraryPath'] = str(self.bin / 'libkdflib.dylib')
        self.write_plist()
        with self.assertRaisesRegex(SystemExit, 'Missing or invalid KDF XCFramework binary'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
