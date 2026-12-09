"""Archive a standalone candidate and verify it after extraction."""

import platform
import ssl
import sys
import tarfile
from hashlib import file_digest
from importlib import metadata
from json import dumps
from pathlib import Path
from shutil import copy2, copytree, make_archive
from subprocess import check_output, run
from sysconfig import get_path
from tempfile import TemporaryDirectory
from tomllib import load
from zipfile import ZipFile

import probe_bundle

ROOT = Path(__file__).resolve().parents[1]


def copy_notices(staging: Path) -> None:
    licenses = staging / 'licenses'
    copytree(ROOT / 'licenses', licenses)
    for package in (
        'annotated-types',
        'docstring-parser',
        'flexcache',
        'flexparser',
        'nuitka',
        'pint',
        'platformdirs',
        'pydantic',
        'pydantic-core',
        'reccy',
        'strenum',
        'tomlkit',
        'typeguard',
        'typing-extensions',
        'typing-inspection',
        'tyro',
        'ufor',
    ):
        distribution = metadata.distribution(package)
        files = [
            f
            for f in distribution.files or ()
            if any(p.endswith('.dist-info') for p in f.parts)
            and f.name.lower().startswith(('license', 'notice', 'copying'))
        ]
        if not files:
            raise RuntimeError(f'Missing license files in the {package} distribution')
        directory = licenses / f'{package}-{distribution.version}'
        directory.mkdir()
        for file in files:
            contents = file.read_binary()
            (directory / file.name).write_bytes(contents)
    for directory in (Path(get_path('stdlib')), Path(sys.base_prefix)):
        if (license_file := directory / 'LICENSE.txt').is_file():
            copy2(license_file, licenses / 'CPython.txt')
            break
    else:
        raise RuntimeError('Missing CPython license in the build interpreter')


def excluded_qt_files(directory: str, names: list[str]) -> set[str]:
    # The player uses desktop input methods and PNG/JPEG. Qt deployment can
    # also collect the optional GPL Virtual Keyboard and the unused PDF plugin.
    return {
        n
        for n in names
        if any(
            s in n.casefold() for s in ('virtualkeyboard', 'qt6pdf', 'qtpdf', 'qpdf')
        )
    }


def main() -> int:
    with (ROOT / 'pyproject.toml').open('rb') as file:
        version = load(file)['project']['version']
    machine = platform.machine().lower()
    arch = {'amd64': 'x86_64', 'aarch64': 'arm64'}.get(machine, machine)
    if sys.platform == 'darwin':
        platform_name, bundle, suffix = 'macos', 'slyde.app', 'zip'
    elif sys.platform == 'win32':
        platform_name, bundle, suffix = 'windows', 'slyde.dist', 'zip'
    else:
        platform_name, bundle, suffix = 'linux', 'slyde.dist', 'tar.gz'
    name = f'slyde-{version}-{platform_name}-{arch}'
    archive = ROOT / 'dist' / 'candidates' / f'{name}.{suffix}'
    archive.parent.mkdir(parents=True, exist_ok=True)
    checksum = archive.with_suffix(archive.suffix + '.sha256')
    with TemporaryDirectory(prefix='slyde-archive-', dir=archive.parent) as tmp:
        workspace = Path(tmp)
        candidate = workspace / archive.name
        staging = workspace / name
        staging.mkdir()
        copies = staging / bundle
        copytree(
            ROOT / 'dist' / bundle, copies, symlinks=True, ignore=excluded_qt_files
        )
        for filename in ('LICENSE', 'README.md', 'THIRD_PARTY.md'):
            copy2(ROOT / filename, staging / filename)
        copy_notices(staging)
        provenance = {
            'version': version,
            'revision': check_output(
                ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True
            ).strip(),
            'platform': platform_name,
            'architecture': arch,
            'build_system': platform.platform(),
            'python': platform.python_version(),
            'python_openssl': ssl.OPENSSL_VERSION,
            'pyside': metadata.version('pyside6-essentials'),
            'nuitka': metadata.version('nuitka'),
        }
        (staging / 'BUILD.json').write_text(
            dumps(provenance, indent=2) + '\n', encoding='utf-8'
        )
        files = sorted(
            p.relative_to(staging).as_posix() for p in copies.rglob('*') if p.is_file()
        )
        (staging / 'BUNDLE-FILES.txt').write_text(
            '\n'.join(files) + '\n', encoding='utf-8'
        )
        unpacked = workspace / 'unpacked'
        unpacked.mkdir()
        if sys.platform == 'darwin':
            run(
                ['ditto', '-c', '-k', '--keepParent', str(staging), str(candidate)],
                check=True,
            )
            run(['ditto', '-x', '-k', str(candidate), str(unpacked)], check=True)
        elif sys.platform == 'win32':
            make_archive(
                str(candidate.with_suffix('')), 'zip', root_dir=workspace, base_dir=name
            )
            with ZipFile(candidate) as package:
                package.extractall(unpacked)
        else:
            with tarfile.open(candidate, 'w:gz') as package:
                package.add(staging, arcname=name)
            with tarfile.open(candidate, 'r:gz') as package:
                package.extractall(unpacked, filter='data')
        result = probe_bundle.main(unpacked / name)
        if result:
            return result
        with candidate.open('rb') as file:
            digest = file_digest(file, 'sha256').hexdigest()
        temporary_sum = workspace / checksum.name
        temporary_sum.write_text(
            f'{digest}  {archive.name}\n', encoding='utf-8', newline='\n'
        )
        candidate.replace(archive)
        temporary_sum.replace(checksum)
    print(f'Verified candidate {archive}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
