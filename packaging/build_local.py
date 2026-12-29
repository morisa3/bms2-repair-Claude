"""在自己的 Windows 電腦打包執行檔（由「打包.bat」呼叫），內容與 GitHub 的 build-windows.yml 相同，不使用 GitHub 額度。

成品：release\\公路橋梁維修助手-v版本號\\ 與同名 .zip。過程檔在 build\\pack，全部通過後才放進 release；
release 已有同版本資料夾時（可能正在使用、內有 user_data）改名保留，不刪除。
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = '公路橋梁維修助手'
VERSION_FILE = 'bridgerepair/version.py'
ICON = ''
ADD_DATA = ()
COLLECT = ('--collect-submodules', 'bridgefill', '--collect-submodules', 'bridgerepair', '--collect-data', 'docx', '--collect-binaries', 'freetype')
FILES = ('templates/docs/*.md', 'templates/drawings/*')
USER_DIRS = ('user_data',)


def version(root: Path = ROOT) -> str:
    return re.search(r"^VERSION = '([^']+)'", (root / VERSION_FILE).read_text(encoding='utf-8'), re.M)[1]


def pyinstaller_args(name: str, work: Path, root: Path = ROOT) -> list[str]:
    """路徑一律用完整路徑：--specpath 不在專案資料夾時，相對路徑會從 spec 的位置算起。"""
    args = ['--noconfirm', '--clean', '--onedir', '--noupx', '--windowed', '--name', name, '--version-file', str(root / 'packaging/version_info.txt'),
            '--paths', str(root), '--distpath', str(work / 'dist'), '--workpath', str(work / 'work'), '--specpath', str(work)]
    if ICON:
        args += ['--icon', str(root / ICON)]
    for src, dst in ADD_DATA:
        args += ['--add-data', f'{root / src}{os.pathsep}{dst}']
    return [*args, *COLLECT, str(root / 'packaging/entry.py')]


def copy_files(app: Path, root: Path = ROOT):
    """附上使用者文件與空的 user_data；只複製列出的檔案，不會帶到自己的總表、金鑰或帳號設定。"""
    for folder in USER_DIRS:
        (app / folder).mkdir(parents=True, exist_ok=True)
    for pattern in FILES:
        found = [p for p in sorted(root.glob(pattern)) if p.is_file()]
        if not found:
            raise SystemExit(f'找不到要附上的檔案：{pattern}')
        for p in found:
            to = app / p.relative_to(root)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, to)


def zip_folder(app: Path, path: Path):
    """最外層是程式資料夾；空資料夾也保留。寫完才換成正式檔名。"""
    part = path.with_name(path.name + '.part')
    with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED) as z:
        for p in sorted(app.rglob('*')):
            if p.is_file() or not any(p.iterdir()):
                z.write(p, p.relative_to(app.parent))
    part.replace(path)


def place(app: Path, release: Path) -> Path | None:
    """把成品移到 release；同名資料夾先改名保留，回傳改名後的位置。"""
    release.mkdir(exist_ok=True)
    target, old = release / app.name, None
    if target.exists():
        old = release / f'{app.name}-舊-{datetime.now():%Y%m%d-%H%M%S}'
        try:
            target.rename(old)
        except OSError:
            raise SystemExit(f'無法更新「{target}」：請先關閉從這個資料夾開啟的程式或檔案總管視窗，再打包一次。') from None
    shutil.move(app, target)
    return old


def self_test(app: Path):
    exe = app / (app.name + ('.exe' if os.name == 'nt' else ''))
    try:
        code = subprocess.run([str(exe), '--self-test'], timeout=300).returncode
    except subprocess.TimeoutExpired:
        code = '逾時'
    if code != 0:
        log = app / 'user_data' / 'log' / '錯誤紀錄.txt'
        print(log.read_text(encoding='utf-8') if log.is_file() else '（沒有錯誤紀錄）')
        raise SystemExit(f'打包好的程式無法啟動（{code}），沒有產生成品。')
    shutil.rmtree(app / 'user_data', ignore_errors=True)        # 自我測試留下的瀏覽器設定檔與紀錄


def main():
    name = f'{NAME}-v{version()}'
    work = ROOT / 'build' / 'pack'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    print(f'[1/4] 打包 {name}（約 3 到 10 分鐘）', flush=True)
    info = ROOT / 'packaging/version_info.txt'
    before = info.read_bytes() if info.is_file() else b''
    subprocess.run([sys.executable, str(ROOT / 'packaging/make_version_info.py')], check=True, env={**os.environ, 'PYTHONUTF8': '1'})
    if before.split() == info.read_bytes().split():             # 只有換行格式不同：還原，Git 不會顯示有變更
        info.write_bytes(before)
    with open(work / '打包紀錄.txt', 'w', encoding='utf-8') as log:
        code = subprocess.run([sys.executable, '-m', 'PyInstaller', *pyinstaller_args(name, work)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                              env={**os.environ, 'PYTHONUTF8': '1'}).returncode
    if code:
        print('\n'.join((work / '打包紀錄.txt').read_text(encoding='utf-8', errors='replace').splitlines()[-25:]))
        raise SystemExit(f'打包失敗，完整紀錄：{work / "打包紀錄.txt"}')
    app = work / 'dist' / name
    print('[2/4] 測試打包好的程式能否啟動', flush=True)
    self_test(app)
    print('[3/4] 附上說明文件與範本', flush=True)
    copy_files(app)
    print('[4/4] 壓縮成 zip', flush=True)
    release = ROOT / 'release'
    release.mkdir(exist_ok=True)
    zip_folder(app, release / f'{name}.zip')
    old = place(app, release)
    shutil.rmtree(work, ignore_errors=True)
    print(f'\n完成：\n  資料夾　{release / name}\n  壓縮檔　{release / (name + ".zip")}')
    if old is not None:
        print(f'  原本同版本的資料夾已改名保留：{old.name}（內含你的 user_data，確認不需要後可自行刪除）')
    return 0


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace')
    sys.exit(main())
