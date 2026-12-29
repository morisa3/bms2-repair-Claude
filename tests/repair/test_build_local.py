"""本機打包（打包.bat）：參數與 GitHub 的封裝流程一致，且不會蓋掉使用中的資料夾。"""
import importlib.util
import re
import shutil
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('build_local', ROOT / 'packaging/build_local.py')
bl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bl)


def test_same_options_as_github(tmp_path):
    yml = (ROOT / '.github/workflows/build-windows.yml').read_text(encoding='utf-8')
    cmd = re.search(r'pyinstaller (--noconfirm.*?packaging/entry\.py)', yml, re.S)[1].replace('`', ' ')
    want = re.findall(r'"[^"]*"|\S+', cmd)
    args = bl.pyinstaller_args('X', tmp_path)
    flags = lambda a: sorted(x for x in a if x.startswith('--') and x not in ('--distpath', '--workpath', '--specpath'))  # noqa: E731
    assert flags(args) == flags(want)
    for opt in ('--collect-submodules', '--collect-data', '--collect-binaries'):
        pick = lambda a: sorted(b for x, b in zip(a, a[1:]) if x == opt)  # noqa: B023, E731
        assert pick(args) == pick(want)
    assert [f'{s};{d}' for s, d in bl.ADD_DATA] == [b.strip('"') for x, b in zip(want, want[1:]) if x == '--add-data']
    assert f'"{bl.NAME}-v$v"' in want and bl.version() in (ROOT / 'packaging/version_info.txt').read_text(encoding='utf-8')
    assert all(Path(b).exists() for x, b in zip(args, args[1:]) if x in ('--version-file', '--paths', '--icon'))


def test_files_match_github(tmp_path):
    app = tmp_path / 'app'
    bl.copy_files(app)
    got = {p.relative_to(app).as_posix() for p in app.rglob('*') if p.is_file()}
    yml = (ROOT / '.github/workflows/build-windows.yml').read_text(encoding='utf-8')
    for src in re.findall(r'Copy-Item (?:-Recurse )?"(templates[^"]+)"', yml):
        for p in ROOT.glob(src.replace('\\', '/')):
            files = [p] if p.is_file() else [q for q in p.rglob('*') if q.is_file()]
            assert {q.relative_to(ROOT).as_posix() for q in files} <= got
    assert all((app / d).is_dir() and not any((app / d).iterdir()) for d in bl.USER_DIRS)


def test_private_files_are_left_out(tmp_path):
    root = tmp_path / 'src'
    shutil.copytree(ROOT / 'templates', root / 'templates')
    for f in ('templates/sheets/我的總表.xlsx', 'templates/rules/supervisors.json', 'templates/sheets/金鑰.json'):
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text('x', encoding='utf-8')
    bl.copy_files(tmp_path / 'app', root)
    assert not {'我的總表.xlsx', 'supervisors.json', '金鑰.json'} & {p.name for p in (tmp_path / 'app').rglob('*')}


def test_used_folder_is_kept(tmp_path):
    release = tmp_path / 'release'
    used = release / 'A-v1' / 'user_data'
    used.mkdir(parents=True)
    (used / 'my.json').write_text('mine', encoding='utf-8')
    app = tmp_path / 'dist' / 'A-v1'
    (app / 'user_data').mkdir(parents=True)
    (app / 'A.exe').write_text('new', encoding='utf-8')
    bl.zip_folder(app, tmp_path / 'A.zip')
    assert set(zipfile.ZipFile(tmp_path / 'A.zip').namelist()) == {'A-v1/A.exe', 'A-v1/user_data/'}
    old = bl.place(app, release)
    assert (old / 'user_data' / 'my.json').read_text(encoding='utf-8') == 'mine'
    assert (release / 'A-v1' / 'A.exe').read_text(encoding='utf-8') == 'new' and not any((release / 'A-v1' / 'user_data').iterdir())
    assert bl.place(shutil.copytree(release / 'A-v1', tmp_path / 'b' / 'A-v2'), release) is None


def test_missing_file_stops(tmp_path):
    with pytest.raises(SystemExit):
        bl.copy_files(tmp_path / 'app', tmp_path)


def test_bat_is_windows_format():
    raw = (ROOT / '打包.bat').read_bytes()
    assert not raw.startswith(b'\xef\xbb\xbf') and raw.count(b'\n') == raw.count(b'\r\n') and b'build_local.py' in raw
