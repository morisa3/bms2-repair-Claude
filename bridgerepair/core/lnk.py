"""Windows 捷徑（.lnk）解析：取出目標路徑（純 Python，不依賴 Windows API，可在任何平台讀取）。

依 MS-SHLLINK 規格讀取：LinkInfo 的本機路徑（LocalBasePath）、網路路徑（NetName／DeviceName ＋ CommonPathSuffix）、
StringData 的相對路徑與工作目錄。ANSI 字串以 cp950（繁體中文 Windows）解碼，Unicode 欄位優先。
捷徑指向網路磁碟（例：V:\\...）時同時提供 UNC 路徑（\\\\伺服器\\分享\\...），沒有對應磁碟機代號的電腦也能開啟。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

HEADER_SIZE = 0x4C
LINK_CLSID = bytes.fromhex('0114020000000000c000000000000046')

HAS_ID_LIST, HAS_LINK_INFO, HAS_NAME, HAS_RELATIVE_PATH = 0x1, 0x2, 0x4, 0x8
HAS_WORKING_DIR, HAS_ARGUMENTS, HAS_ICON_LOCATION, IS_UNICODE = 0x10, 0x20, 0x40, 0x80

ANSI = 'cp950'


class LnkError(ValueError):
    pass


@dataclass
class Shortcut:
    path: Path                     # 捷徑檔本身
    local_path: str = ''           # 本機（或對應磁碟機）完整路徑，例：V:\\資料\\照片
    network_path: str = ''         # UNC 路徑，例：\\\\NAS\\share\\資料\\照片
    relative_path: str = ''        # 相對於捷徑所在資料夾
    working_dir: str = ''
    name: str = ''                 # 註解
    is_directory: bool = False
    candidates: list = field(default_factory=list)

    @property
    def target(self) -> str:
        """第一個存在的目標；都不存在時回傳最可能的路徑（本機 → 網路 → 相對）。"""
        for c in self.candidates:
            try:
                if Path(c).exists():
                    return c
            except OSError:
                continue
        return self.candidates[0] if self.candidates else ''


def _cstr(data: bytes, offset: int, unicode: bool = False) -> str:
    if offset <= 0 or offset >= len(data):
        return ''
    if unicode:
        end = offset
        while end + 1 < len(data) and data[end:end + 2] != b'\x00\x00':
            end += 2
        return data[offset:end].decode('utf-16-le', errors='replace')
    end = data.find(b'\x00', offset)
    raw = data[offset:end if end >= 0 else len(data)]
    try:
        return raw.decode(ANSI)
    except UnicodeDecodeError:
        return raw.decode('mbcs' if hasattr(raw, 'mbcs') else 'latin-1', errors='replace')


def _join(base: str, suffix: str) -> str:
    if not suffix:
        return base
    if not base:
        return suffix
    return base.rstrip('\\') + '\\' + suffix.lstrip('\\')


def _link_info(block: bytes) -> dict:
    """LinkInfo 結構 → {'local', 'net', 'device', 'suffix'}。"""
    if len(block) < 0x1C:
        return {}
    size, header, flags, _vol, local_off, net_off, suffix_off = struct.unpack_from('<7I', block, 0)
    out = {}
    local_u = suffix_u = 0
    if header >= 0x24 and len(block) >= 0x24:
        local_u, suffix_u = struct.unpack_from('<2I', block, 0x1C)
    if flags & 0x1:
        out['local'] = _cstr(block, local_u, True) if local_u else _cstr(block, local_off)
    out['suffix'] = _cstr(block, suffix_u, True) if suffix_u else _cstr(block, suffix_off)
    if flags & 0x2 and net_off and net_off + 0x14 <= len(block):
        net = block[net_off:]
        _nsize, nflags, name_off, dev_off, _prov = struct.unpack_from('<5I', net, 0)
        name_u = dev_u = 0
        if name_off > 0x14 and len(net) >= 0x1C:
            name_u, dev_u = struct.unpack_from('<2I', net, 0x14)
        out['net'] = _cstr(net, name_u, True) if name_u else _cstr(net, name_off)
        if nflags & 0x1:
            out['device'] = _cstr(net, dev_u, True) if dev_u else _cstr(net, dev_off)
    return out


def parse_lnk(path: str | Path) -> Shortcut:
    path = Path(path)
    data = path.read_bytes()
    if len(data) < HEADER_SIZE or struct.unpack_from('<I', data, 0)[0] != HEADER_SIZE or data[4:20] != LINK_CLSID:
        raise LnkError(f'不是 Windows 捷徑檔：{path.name}')
    flags, attributes = struct.unpack_from('<2I', data, 0x14)
    pos = HEADER_SIZE
    if flags & HAS_ID_LIST:
        (id_size,) = struct.unpack_from('<H', data, pos)
        pos += 2 + id_size
    info = {}
    if flags & HAS_LINK_INFO:
        (info_size,) = struct.unpack_from('<I', data, pos)
        info = _link_info(data[pos:pos + info_size])
        pos += info_size
    unicode = bool(flags & IS_UNICODE)
    strings = {}
    for flag, key in ((HAS_NAME, 'name'), (HAS_RELATIVE_PATH, 'relative'), (HAS_WORKING_DIR, 'working'),
                      (HAS_ARGUMENTS, 'arguments'), (HAS_ICON_LOCATION, 'icon')):
        if not flags & flag:
            continue
        if pos + 2 > len(data):
            break
        (count,) = struct.unpack_from('<H', data, pos)
        pos += 2
        size = count * (2 if unicode else 1)
        raw = data[pos:pos + size]
        strings[key] = raw.decode('utf-16-le', errors='replace') if unicode else raw.decode(ANSI, errors='replace')
        pos += size
    suffix = info.get('suffix', '')
    shortcut = Shortcut(path, name=strings.get('name', ''), working_dir=strings.get('working', ''),
                        relative_path=strings.get('relative', ''), is_directory=bool(attributes & 0x10))
    if info.get('local'):
        shortcut.local_path = _join(info['local'], suffix)
    if info.get('net'):
        shortcut.network_path = _join(info['net'], suffix)
        if not shortcut.local_path and info.get('device'):
            shortcut.local_path = _join(info['device'], suffix)
    candidates = [shortcut.local_path, shortcut.network_path]
    if shortcut.relative_path:
        candidates.append(str(path.parent / PureWindowsPath(shortcut.relative_path).as_posix()))
    shortcut.candidates = [c for c in dict.fromkeys(candidates) if c]
    return shortcut
