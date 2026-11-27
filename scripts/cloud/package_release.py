"""Snapshot only source files; validate the snapshot before packaging it."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parents[2]
FILES = ('app.py', 'main.py', 'requirements.txt', 'pyproject.toml', 'Dockerfile',
         '.dockerignore', 'compose.yaml', 'README.md', 'SECURITY.md', 'AGENTS.md', 'vercel.json', '.vercelignore')
DIRECTORIES = ('meridian', 'config', 'public', 'intelligence', 'evaluation', 'tests', 'scripts', 'deploy', 'docs')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage():
    destination = ROOT / 'outputs/cloud-releases' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    destination.mkdir(parents=True)
    paths = [ROOT / name for name in FILES]
    paths += [path for name in DIRECTORIES for path in (ROOT / name).rglob('*') if path.is_file()]
    manifest = {}
    for source in sorted(paths):
        relative = source.relative_to(ROOT)
        if '__pycache__' in relative.parts or source.suffix in {'.pyc', '.db', '.log'}:
            continue
        if source.name.startswith('.env') or source.name.endswith('.env.ps1'):
            continue
        if source.is_symlink():
            raise RuntimeError('Source symlinks are not allowed: ' + str(relative))
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if source.suffix in {'.py', '.sh', '.yaml', '.ps1', '.md'}:
            target.write_text(target.read_text(encoding='utf-8-sig'), encoding='utf-8', newline='\n')
        manifest[relative.as_posix()] = digest(target)
    (destination / 'release-manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return {'stage': str(destination), 'files': len(manifest)}


def pack(destination):
    manifest_path = destination / 'release-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    validation = json.loads((destination / 'validation.json').read_text(encoding='utf-8-sig'))
    if validation.get('passed') is not True:
        raise RuntimeError('The staged release has not passed validation')
    for name, expected in manifest.items():
        if digest(destination / name) != expected:
            raise RuntimeError('Source changed after validation: ' + name)
    release_id = 'r' + destination.name[:15] + '-' + digest(manifest_path)[:12]
    archive = destination.parent / (release_id + '.tar.gz')
    with tarfile.open(archive, 'w:gz') as tar:
        for name in [*manifest, 'release-manifest.json', 'validation.json']:
            path = destination / name
            info = tar.gettarinfo(str(path), arcname=name)
            info.mode = 0o755 if path.suffix == '.sh' else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = 'root'
            with path.open('rb') as stream:
                tar.addfile(info, stream)
    return {'release_id': release_id, 'archive': str(archive), 'sha256': digest(archive), 'files': len(manifest)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['stage', 'pack'])
    parser.add_argument('directory', nargs='?', type=Path)
    args = parser.parse_args()
    print(json.dumps(stage() if args.command == 'stage' else pack(args.directory)))
