"""匯出 DXF 前的檢查結果：混入別座橋的內容、沒有畫進任何圖面的缺失、超出圖框的文字、跨圖面重疊、尚未儲存的基本資料。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from bridgefill.ui import theme
from ..core.cad.callout_text import auto_location_text
from ..core.export_check import NO_TEXT, missing_annotations, missing_drawing_hint
from ..core.sheet_layout import page_code
from .annotation_list import drawing_name


def _location(ann, ref_width_of) -> str:
    loc = ann.custom_location or auto_location_text([ann], ref_width_of(ann.view)) or ann.component_code
    return ' '.join(loc.split())


@dataclass
class ExportReport:
    missing: list = field(default_factory=list)     # [(標註, 原因)]
    overflows: list = field(default_factory=list)   # [(頁, 問題)]，問題見 PageCheck.issues
    overlaps: list = field(default_factory=list)    # 同上
    unsaved: bool = False
    photos: list = field(default_factory=list)      # 無法判斷編號的照片 [(頁, 檔名)]
    conflicts: list = field(default_factory=list)   # 基本資料尺寸互相衝突的說明
    foreign: str = ''                               # 疑似混入的別座橋內容
    ref_width_of: Callable[[str], float] = lambda _view: 0.0

    @property
    def needs_confirm(self) -> bool:
        return bool(self.foreign or self.missing or self.overflows or self.overlaps or self.photos or self.conflicts or self.unsaved)


def build_report(anns, plan, doc, active, *, unsaved: bool = False, ref_width_of=lambda _view: 0.0) -> ExportReport:
    """doc、active：剛以目前內容建立的 DXF；漏畫與超框都依實際畫出的結果判斷。"""
    from ..core import cad_export
    over, lap = [], []
    for p, chk in enumerate(cad_export.check_pages(doc, active)):
        n = len(chk.overflows)
        items = [(p, i) for i in chk.issues()]
        over += items[:n]
        lap += items[n:]
    return ExportReport(missing_annotations(anns), over, lap, unsaved, ref_width_of=ref_width_of)


class ExportCheckDialog(QDialog):
    def __init__(self, report: ExportReport, parent=None):
        super().__init__(parent)
        self.setWindowTitle('匯出前檢查')
        self.resize(720, 460)
        self.jump: tuple | None = None          # 要前往的 (頁, 問題)
        lay = QVBoxLayout(self)
        n = len(report.missing)
        head = QLabel(f'有 {n} 處缺失不會完整出現在圖面上，請確認是否要補勾選圖面。' if n else '匯出前請確認以下項目。')
        head.setWordWrap(True)
        head.setStyleSheet(f'color:{"#b91c1c" if n else "#b45309"}; font-weight:bold; font-size:10.5pt;')
        lay.addWidget(head)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(('項目', '維修位置', '可在此圖面看到'))
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for i, w in enumerate((200, 170, 230)):
            self.tree.setColumnWidth(i, w)
        lay.addWidget(self.tree, 1)
        self._section('排版可能混入別座橋的內容 — 到出圖排版上方的黃色提醒處理', [(report.foreign, '', '')] if report.foreign else [])
        self._section(f'沒有出圖的缺失（{n}）', [
            (f'{a.target_no or "（未編號）"}　{"缺引線說明" if why == NO_TEXT else "未畫出"}', _location(a, report.ref_width_of), missing_drawing_hint(a, why, drawing_name(a)))
            for a, why in report.missing])
        for head_text, rows in (('文字或圖面超出圖框', report.overflows), ('不同圖面互相重疊', report.overlaps)):
            self._section(f'{head_text}（{len(rows)}）', [(f'{page_code(p)}：{i["text"].removeprefix("CAD實測：")}', '', '') for p, i in rows], rows)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        if report.overflows or report.overlaps:
            tip = QLabel('連點兩下超框或重疊的項目，可直接前往該圖頁修改。')
            tip.setStyleSheet('color:#64748b;')
            lay.addWidget(tip)
        self._section(f'照片沒有對應編號（{len(report.photos)}）— 到出圖排版按「🔗 照片編號」指定',
                      [(f'{page_code(p)}：{fn}', '', '') for p, fn in report.photos])
        self._section(f'護欄尺寸衝突（{len(report.conflicts)}）— 到基本資料的「舊式穿透式護欄細部」修正', [(t, '', '') for t in report.conflicts])
        self._section('基本資料尚未儲存', [('圖面會採用畫面上的數值，但總表還沒更新', '', '')] if report.unsaved else [])
        btns = QDialogButtonBox()
        self.back_btn = btns.addButton('返回修改', QDialogButtonBox.ButtonRole.RejectRole)
        self.go_btn = btns.addButton('仍要匯出', QDialogButtonBox.ButtonRole.AcceptRole)
        self.back_btn.setDefault(True)
        theme.primary(self.back_btn)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _on_double_click(self, item: QTreeWidgetItem, _col: int):
        hit = item.data(0, Qt.ItemDataRole.UserRole)
        if hit is not None:
            self.jump = hit
            self.reject()

    def _section(self, title: str, rows: list[tuple[str, str, str]], hits: list | None = None):
        if not rows:
            return
        top = QTreeWidgetItem(self.tree, [title])
        top.setFirstColumnSpanned(True)
        font = top.font(0)
        font.setBold(True)
        top.setFont(0, font)
        top.setFlags(Qt.ItemFlag.ItemIsEnabled)
        for n, r in enumerate(rows):
            it = QTreeWidgetItem(top, list(r))
            if hits:
                it.setData(0, Qt.ItemDataRole.UserRole, hits[n])
            it.setToolTip(0, r[0])
            if not any(r[1:]):
                it.setFirstColumnSpanned(True)
        top.setExpanded(True)
