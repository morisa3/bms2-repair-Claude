"""Excel 共用：樣式、公式與預先算好的值、把舊預算書的巨集放進新檔。

公式另外寫入計算結果：以「受保護的檢視」開啟（例如承包商收到的附件）或預覽時，也看得到數字。
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Font, Side

from bridgefill.core.local_files import USER_DATA_DIR

FONT = '標楷體'
NUM = '_-* #,##0_-;\\-* #,##0_-;_-* "-"_-;_-@_-'
NUM1 = '_-* #,##0.0_-;\\-* #,##0.0_-;_-* "-"_-;_-@_-'
VBA_PART = 'xl/vbaProject.bin'
MACRO_FILE = USER_DATA_DIR / 'budget_macros.bin'        # 自使用者的舊預算書取出，之後匯出沿用
_OLE_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'
_XLSM = 'application/vnd.ms-excel.sheet.macroEnabled.main+xml'
_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'


def border(left='thin', right='thin', top='thin', bottom='thin') -> Border:
    s = lambda v: Side(style=v) if v else Side()  # noqa: E731
    return Border(left=s(left), right=s(right), top=s(top), bottom=s(bottom))


BUDGET_BASE = Font(name='Arial', size=12, family=2)
LIST_BASE = Font(name='新細明體', size=12, charset=136, family=1)
GRID, NONE = border(), border('', '', '', '')


class Book:
    """包一層 openpyxl：put() 寫值與樣式，公式可附計算結果。"""

    def __init__(self, base: Font):
        """base＝活頁簿預設字型。欄寬以它的字寬為單位，須與北港四派相同，相同欄寬印出來才會一樣寬。"""
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.wb._fonts[0] = base
        self.wb._named_styles['Normal'].font = base
        self.cached: dict[str, dict[str, object]] = {}
        self._styles: dict = {}

    def sheet(self, title: str):
        ws = self.wb.create_sheet(title)
        ws.sheet_format.defaultRowHeight = 16.5
        self.cached[ws.title] = {}
        return ws

    def put(self, ws, ref: str, value=None, result=None, *, size=12, bold=False, h=None, v='center', wrap=False, shrink=False, fmt=None, box=NONE):
        c = ws[ref]
        if not isinstance(c, MergedCell):
            c.value = value
        k = ('f', size, bold)
        c.font = self._styles.setdefault(k, Font(name=FONT, size=size, bold=bold))
        k = ('a', h, v, wrap, shrink)
        c.alignment = self._styles.setdefault(k, Alignment(horizontal=h, vertical=v, wrap_text=wrap or None, shrink_to_fit=shrink or None))
        c.border = box
        if fmt:
            c.number_format = fmt
        if isinstance(value, str) and value.startswith('=') and result is not None:
            self.cached[ws.title][ref] = result
        return c

    def save(self, path: Path | str, vba: bytes | None = None, buttons: dict[str, list[tuple[str, str, tuple]]] | None = None) -> Path:
        """buttons＝{工作表: [(文字, 巨集名稱, (左欄, 上列, 右欄, 下列))]}，只在有巨集時加入。"""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.wb.calculation.fullCalcOnLoad = True
        tmp = path.with_name(path.name + '.tmp')
        try:
            self.wb.save(tmp)
            parts = _finish(tmp, self.wb.sheetnames, self.cached, vba, buttons or {})
            with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
                for name, data in parts.items():
                    z.writestr(name, data)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return path


def _finish(src: Path, sheets: list[str], cached: dict, vba: bytes | None, buttons: dict) -> dict[str, bytes]:
    with zipfile.ZipFile(src) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    for i, title in enumerate(sheets, 1):
        name = f'xl/worksheets/sheet{i}.xml'
        xml = parts[name].decode('utf-8')
        if cached.get(title):
            xml = _fill_results(xml, cached[title])
        if vba is not None and buttons.get(title):
            parts[f'xl/drawings/vmlDrawing{i}.vml'] = _vml(i, buttons[title]).encode('utf-8')
            rels = f'xl/worksheets/_rels/sheet{i}.xml.rels'
            rel = (f'<Relationship Id="rIdBtn" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/vmlDrawing" '
                   f'Target="../drawings/vmlDrawing{i}.vml"/>')
            old = parts.get(rels, b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/'
                                  b'package/2006/relationships"></Relationships>').decode('utf-8')
            parts[rels] = old.replace('</Relationships>', rel + '</Relationships>').encode('utf-8')
            xml = xml.replace('</worksheet>', '<legacyDrawing xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rIdBtn"/></worksheet>')
        parts[name] = xml.encode('utf-8')
    if vba is not None:
        parts[VBA_PART] = vba
        ct = parts['[Content_Types].xml'].decode('utf-8').replace(_XLSX, _XLSM)
        extra = '' if 'Extension="bin"' in ct else '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/>'
        extra += '' if 'Extension="vml"' in ct else '<Default Extension="vml" ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing"/>'
        parts['[Content_Types].xml'] = re.sub(r'(<Types[^>]*>)', lambda m: m[1] + extra, ct, count=1).encode('utf-8')
        wr = parts['xl/_rels/workbook.xml.rels'].decode('utf-8')
        parts['xl/_rels/workbook.xml.rels'] = wr.replace('</Relationships>', '<Relationship Id="rIdVba" Type="http://schemas.microsoft.com/office/2006/'
                                                         'relationships/vbaProject" Target="vbaProject.bin"/></Relationships>').encode('utf-8')
    return parts


def _fill_results(xml: str, results: dict[str, object]) -> str:
    def one(m):
        v = results.get(m['ref'])
        if v is None:
            return m[0]
        attrs = re.sub(r'\s+t="\w+"', '', m['attrs'])
        if isinstance(v, str):
            return f'<c r="{m["ref"]}"{attrs} t="str"><f>{m["f"]}</f><v>{escape(v)}</v></c>'
        return f'<c r="{m["ref"]}"{attrs}><f>{m["f"]}</f><v>{v:.15g}</v></c>'
    return re.sub(r'<c r="(?P<ref>[A-Z]+\d+)"(?P<attrs>[^>]*)><f>(?P<f>[^<]*)</f><v\s*(?:/>|></v>)</c>', one, xml)


def _vml(n: int, items: list[tuple[str, str, tuple]]) -> str:
    shapes = ''.join(
        f'<v:shape id="_x0000_s{n * 1024 + i}" type="#_x0000_t201" style="position:absolute;z-index:{i}" o:button="t" fillcolor="buttonFace [67]" '
        f'strokecolor="windowText [64]" o:insetmode="auto"><v:fill color2="buttonFace [67]" o:detectmouseclick="t"/><o:lock v:ext="edit" rotation="t"/>'
        f'<v:textbox style="mso-direction-alt:auto" o:singleclick="f"><div style="text-align:center"><font face="{FONT}" size="240" color="#000000">'
        f'{escape(text)}</font></div></v:textbox><x:ClientData ObjectType="Button"><x:Anchor>{c0}, 8, {r0}, 4, {c1}, 0, {r1}, 0</x:Anchor>'
        f'<x:PrintObject>False</x:PrintObject><x:AutoFill>False</x:AutoFill><x:FmlaMacro>[0]!{escape(macro)}</x:FmlaMacro>'
        f'<x:TextHAlign>Center</x:TextHAlign><x:TextVAlign>Center</x:TextVAlign></x:ClientData></v:shape>'
        for i, (text, macro, (c0, r0, c1, r1)) in enumerate(items, 1))
    return ('<xml xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:x="urn:schemas-microsoft-com:office:excel">'
            f'<o:shapelayout v:ext="edit"><o:idmap v:ext="edit" data="{n}"/></o:shapelayout>'
            '<v:shapetype id="_x0000_t201" coordsize="21600,21600" o:spt="201" path="m,l,21600r21600,l21600,xe"><v:stroke joinstyle="miter"/>'
            '<v:path shadowok="f" o:extrusionok="f" strokeok="f" fillok="f" o:connecttype="rect"/><o:lock v:ext="edit" shapetype="t"/></v:shapetype>'
            f'{shapes}</xml>')


def read_macros(path: Path | str) -> bytes:
    """取出舊預算書 .xlsm 的巨集；沒有「自動分頁」按鈕的檔案丟出 ValueError。"""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if VBA_PART not in names:
                raise ValueError('這個檔案沒有巨集，請選擇含「自動分頁」按鈕的預算書（.xlsm）')
            vba = z.read(VBA_PART)
            macros = ' '.join(z.read(n).decode('utf-8', 'replace') for n in names if n.startswith('xl/drawings/') and n.endswith('.vml'))
    except zipfile.BadZipFile as err:
        raise ValueError('檔案不是 Excel 活頁簿（.xlsm）') from err
    if not vba.startswith(_OLE_MAGIC) or not all(m in macros for m in ('計算表自動分頁', '統計表自動分頁', 'DeleteLine')):
        raise ValueError('找不到「計算表自動分頁」「統計表自動分頁」「DeleteLine」，請選擇北港四派格式的預算書')
    return vba


def chinese_amount(n: int) -> str:
    """27330000 → 貳仟柒佰參拾參萬元整。"""
    digits, out, zero = '零壹貳參肆伍陸柒捌玖', '', False
    text = str(max(0, int(n)))
    for i, ch in enumerate(text):
        place = len(text) - 1 - i
        if ch == '0':
            zero = True
        else:
            out += ('零' if zero and out else '') + digits[int(ch)] + ('', '拾', '佰', '仟')[place % 4]
            zero = False
        if place and place % 4 == 0 and int(text[max(0, i - 3):i + 1]):
            out += ('', '萬', '億', '兆')[place // 4]
    return (out or '零') + '元整'
