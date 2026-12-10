"""依 bridgerepair/version.py 產生 PyInstaller Windows 版本資訊檔（packaging/version_info.txt）。"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridgerepair.version import VERSION


def build_version_info(version: str = VERSION) -> str:
    nums = [int(p) for p in version.split('.')[:4]]
    while len(nums) < 4:
        nums.append(0)
    ver_tuple = tuple(nums[:4])
    ver_str = '.'.join(str(n) for n in ver_tuple)
    exe_name = f'公路橋梁維修助手-v{version}.exe'
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040404B0',
          [
            StringStruct('CompanyName', '公路橋梁檢測填報專案'),
            StringStruct('FileDescription', '公路橋梁維修設計助手（BMS2 維修資料搜尋建立）'),
            StringStruct('FileVersion', '{ver_str}'),
            StringStruct('InternalName', 'BridgeRepair'),
            StringStruct('LegalCopyright', 'Copyright (C) 2026 BridgeFill'),
            StringStruct('OriginalFilename', '{exe_name}'),
            StringStruct('ProductName', '公路橋梁維修設計助手'),
            StringStruct('ProductVersion', '{ver_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1028, 1200])])
  ]
)
"""


def main() -> Path:
    out = Path(__file__).resolve().parent / 'version_info.txt'
    out.write_text(build_version_info(), encoding='utf-8')
    print(f'Wrote {out} ({VERSION})')
    return out


if __name__ == '__main__':
    main()
