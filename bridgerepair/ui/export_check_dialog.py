"""匯出 DXF 前的檢查結果：沒有畫進任何圖面的缺失、超出圖框的文字、尚未儲存的基本資料。"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from bridgefill.ui import theme
from ..core.cad.callouts import auto_location_text
from ..core.export_check import NO_TEXT, missing_annotations, missing_drawing_hint
from .annotation_list import drawing_name


def _location(ann, ref_width_of) -> str:
    loc = ann.custom_location or auto_location_text([ann], ref_width_of(ann.view)) or ann.component_code
    return ' '.join(loc.split())


@dataclass
class ExportReport:
    missing: list = field(default_factory=list)     # [(標註, 原因)]
    overflows: list[str] = field(default_factory=list)
    layout: list[str] = field(default_factory=list)     # 圖塊重疊等預估問題：只隨其他問題一起列出
    unsaved: bool = False
    ref_width_of: Callable[[str], float] = lambda _view: 0.0

    @property
    def needs_confirm(self) -> bool:
        return bool(self.missing or self.overflows or self.unsaved)


def build_report(anns, plan, doc, active, *, unsaved: bool = False, ref_width_of=lambda _view: 0.0) -> ExportReport:
    """doc、active：剛以目前內容建立的 DXF；漏畫與超框都依實際畫出的結果判斷。"""
    from ..core import cad_export
    from ..core.sheet_layout import page_code
    over = [f'{page_code(p)}：{o.get("label", "圖元")}{o.get("reason", "超出圖框")}'
            for p in range(active.page_count) for o in cad_export.audit_dxf_page_overflows(doc, active, p)]
    return ExportReport(missing_annotations(anns), over, plan.check_issues(), unsaved, ref_width_of)


class ExportCheckDialog(QDialog):
    def __init__(self, report: ExportReport, parent=None):
        super().__init__(parent)
        self.setWindowTitle('匯出前檢查')
        self.resize(640, 430)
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
        self._section(f'沒有出圖的缺失（{n}）', [
            (f'{a.target_no or "（未編號）"}　{"缺引線說明" if why == NO_TEXT else "未畫出"}', _location(a, report.ref_width_of), missing_drawing_hint(a, why, drawing_name(a)))
            for a, why in report.missing])
        self._section(f'文字或圖面超出圖框（{len(report.overflows)}）', [(t, '', '') for t in report.overflows])
        self._section(f'圖塊重疊或超出範圍（{len(report.layout)}）', [(t, '', '') for t in report.layout])
        self._section('基本資料尚未儲存', [('圖面會採用畫面上的數值，但總表還沒更新', '', '')] if report.unsaved else [])
        btns = QDialogButtonBox()
        self.back_btn = btns.addButton('返回修改', QDialogButtonBox.ButtonRole.RejectRole)
        self.go_btn = btns.addButton('仍要匯出', QDialogButtonBox.ButtonRole.AcceptRole)
        self.back_btn.setDefault(True)
        theme.primary(self.back_btn)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _section(self, title: str, rows: list[tuple[str, str, str]]):
        if not rows:
            return
        top = QTreeWidgetItem(self.tree, [title])
        top.setFirstColumnSpanned(True)
        font = top.font(0)
        font.setBold(True)
        top.setFont(0, font)
        top.setFlags(Qt.ItemFlag.ItemIsEnabled)
        for r in rows:
            it = QTreeWidgetItem(top, list(r))
            it.setToolTip(0, r[0])
            if not any(r[1:]):
                it.setFirstColumnSpanned(True)
        top.setExpanded(True)
