import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('package_release', Path(__file__).resolve().parents[1] / 'scripts/cloud/package_release.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class CloudReleaseTests(unittest.TestCase):
    def test_source_snapshot_excludes_runtime_data_and_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in package.FILES:
                (root / name).write_text('test\n', encoding='utf-8')
            (root / 'meridian').mkdir()
            (root / 'meridian/domain.py').write_text('ROOT = None\n')
            (root / 'scripts').mkdir()
            (root / 'scripts/credential.env.ps1').write_text('secret')
            (root / 'scripts/state.db').write_bytes(b'database')
            (root / 'scripts/code.py').write_text('print(1)\n')
            (root / 'radar.db').write_bytes(b'production must not be replaced')
            with patch.object(package, 'ROOT', root):
                staged = Path(package.stage()['stage'])
            self.assertFalse((staged / 'radar.db').exists())
            self.assertFalse((staged / 'scripts/credential.env.ps1').exists())
            self.assertFalse((staged / 'scripts/state.db').exists())
            self.assertTrue((staged / 'meridian/domain.py').exists())
            self.assertTrue((staged / 'scripts/code.py').exists())

    def test_failed_validation_cannot_be_packaged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'release-manifest.json').write_text('{}')
            (root / 'validation.json').write_text('{"passed":false}')
            with self.assertRaisesRegex(RuntimeError, 'not passed'):
                package.pack(root)

    def test_source_mutation_after_validation_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code = root / 'app.py'
            code.write_bytes(b'original')
            (root / 'release-manifest.json').write_text(json.dumps({'app.py':hashlib.sha256(code.read_bytes()).hexdigest()}))
            (root / 'validation.json').write_text('{"passed":true}')
            code.write_bytes(b'modified after checks')
            with self.assertRaisesRegex(RuntimeError, 'changed after validation'):
                package.pack(root)
