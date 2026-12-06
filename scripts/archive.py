"""Deterministic source/install archives; native helpers use explicit file lists."""
import argparse
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import hashlib
import shutil
import os
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--both-extensions', action='store_true', help='Archive both installed extension folders')
arguments = parser.parse_args()

root = Path.cwd()
out = root / 'artifacts'
out.mkdir(exist_ok=True)
# Failed packaging must not leave an old checksum manifest implying success.
(out / 'SHA256SUMS').unlink(missing_ok=True)
antivirus_files = {'README.ko.md', 'antivirus_host.py', 'windows_antivirus.py', 'internal_scan.py', 'install.py'}
variant = os.environ.get('MY_VIDEO_APP_EXTENSION_VARIANT')
if variant not in (None, 'standard', 'missav'):
    raise ValueError('Unknown extension variant')
extension_source = root / 'extensions' / variant if variant else root / 'dist'
extension_prefix = 'my-video-app-' + variant if variant else 'my-video-app'
extension_packages = [('my-video-app-extension.zip', extension_source, extension_prefix, None)]
if arguments.both_extensions:
    extension_packages = [
        (f'my-video-app-extension-{name}.zip', root / 'extensions' / name, f'my-video-app-{name}', None)
        for name in ('standard', 'missav')
    ]
for _, folder, _, _ in extension_packages:
    if not (folder / 'manifest.json').is_file():
        raise ValueError(f'Build the extension before packaging: {folder}')
packages = extension_packages + [
    ('my-video-app-source.zip', root, 'my-video-app-source', None),
    ('my-video-app-antivirus-helper.zip', root / 'native', 'my-video-app-antivirus-helper', antivirus_files),
]
source_exclusions = {'.git', 'node_modules', 'dist', 'dist-compat', 'extensions', 'artifacts', 'test-results', '.cache', '.venv', 'venv'}
private_configs = {'native/config.json', 'native/youtube-config.json'}


def source_files():
    if (root / '.git').exists():
        entries = subprocess.check_output(['git', 'ls-files', '-z', '--cached'], cwd=root)
        return [root / os.fsdecode(entry) for entry in entries.split(b'\0') if entry]
    # Exported source archives can be built without Git. Limit the fallback to
    # the documented project tree and allowlisted top-level source files.
    roots = ('.github', 'assets', 'desktop', 'Downloads', 'licenses', 'native', 'reports', 'scripts', 'src', 'tests')
    files = [root / name for name in ('.gitattributes', '.gitignore', 'README.md', 'THIRD_PARTY_NOTICES.md',
                                     'package.json', 'package-lock.json', 'tsconfig.json')]
    for name in roots:
        files.extend((root / name).rglob('*'))
    return files


for name, source, prefix, allowed in packages:
    included = set()
    with ZipFile(out / name, 'w', compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(source_files() if source == root else source.rglob('*'), key=lambda item: item.relative_to(source).as_posix()):
            relative = path.relative_to(source)
            if source == root and (source_exclusions.intersection(relative.parts) or relative.as_posix() in private_configs
                                   or path.name == '.env' or path.name.startswith('.env.')):
                continue
            if '__pycache__' in relative.parts or path.suffix in {'.log', '.pyc', '.eml', '.pem', '.key', '.p12', '.pfx'}:
                continue
            if allowed is not None and relative.as_posix() not in allowed:
                continue
            if path.is_symlink():
                raise ValueError('Symbolic links are not allowed in packages: ' + str(relative))
            if not path.is_file():
                continue
            info = ZipInfo(prefix + '/' + relative.as_posix(), date_time=(2026, 10, 18, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compresslevel=9)
            included.add(relative.as_posix())
    if allowed is not None and included != allowed:
        raise ValueError('Required native helper files are missing: ' + ', '.join(sorted(allowed - included)))
    print(name, (out / name).stat().st_size, 'bytes')


aliases = {'vdh-typescript-upscale-source.zip': 'my-video-app-source.zip'}
if not arguments.both_extensions:
    aliases['vdh-typescript-upscale-extension.zip'] = 'my-video-app-extension.zip'
for alias, name in aliases.items():
    shutil.copyfile(out / name, out / alias)
lines = []
for name in [item[0] for item in packages] + list(aliases):
    with (out / name).open('rb') as stream:
        lines.append(hashlib.file_digest(stream, 'sha256').hexdigest() + '  ' + name)
(out / 'SHA256SUMS').write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
print('\n'.join(lines))
