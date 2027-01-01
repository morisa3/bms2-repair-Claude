"""預算書編制（一個工作表）：① 契約與派工、② 各橋工項、③ 職業安全衛生器材、④ 派工金額；匯出預算書、假設工程 Excel 與讀回承包商核對的假設工程。

計算見 core/budget/model.py，Excel 見 core/budget/workbooks.py，圖說頁見 core/budget/drawing.py。
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme
from ..core import folders, std_numbers
from ..core.annotations import load_annotations
from ..core.budget import assumed, barrier, drawing, duration, model, workbooks, xlsx_tools
from ..core.budget.contract import read_contract
from ..core.budget.contract import key as name_key
from ..core.budget.template import read_template
from .barrier_dialog import BarrierDialog
from .budget_tables import ASSUMED_COLS, DIRECT_COLS, ItemSearch, RowTable
from .duration_dialog import DurationDialog
from .wheel_guard import WheelSafeCombo


@dataclass
class BudgetBridge:
    key: str
    name: str
    folder: Path
    place: str = ''
    clearance: str = ''             # 基本資料的本期梁下淨高


def _btn(text, fn, tip='') -> QPushButton:
    b = QPushButton(text)
    b.setAutoDefault(False)
    b.setToolTip(tip)
    b.clicked.connect(lambda _c=False: fn())
    return b


def _spin(value: float, digits=3, top=100.0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(digits)
    s.setRange(0, top)
    s.setValue(value)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    return s


class BudgetPanel(QWidget):
    exported = Signal(str)          # 匯出完成的紀錄文字
    reload_requested = Signal()     # 放棄修改，重新讀檔
    bridge_changed = Signal()       # 改選另一座橋
    edited = Signal()               # 工項、工期或契約內容有變動

    def __init__(self, project: model.Project, bridges: list[BudgetBridge], sheet_dir: Path, out_dir: Path, *, current: str = '', parent=None):
        super().__init__(parent)
        self.project, self.sheet_dir, self.out_dir = project, Path(sheet_dir), Path(out_dir)
        self.bridges, self.budgets, failed = [], {}, []
        for b in bridges:
            try:
                self.budgets[b.key] = model.load_bridge(b.folder)
                self.bridges.append(b)
            except (OSError, ValueError, TypeError) as err:
                failed.append(f'{b.name}：{err}')
        for b in self.bridges:
            v = self.budgets[b.key]
            v.place = v.place or b.place
        before = self._snapshot()
        duration.split_boats(project, list(self.budgets.values()))
        for b in self.bridges:
            v = self.budgets[b.key]
            if b.clearance and v.clearance in ('', v.clearance_from):
                v.clearance = v.clearance_from = b.clearance
        self._saved = self._snapshot()
        # 已填工項的橋帶入新的淨高要存檔（圖說由檔案讀取）；空白的橋不必
        self._saved.update({b.key: before[b.key] for b in self.bridges if not self.budgets[b.key].empty})
        self._filling, self._row, self._stale = False, -1, set()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_contract_tab(), '① 契約與派工')
        self.tabs.addTab(self._build_items_tab(), '② 各橋工項')
        self.tabs.addTab(self._build_safety_tab(), f'③ {model.SAFETY}')
        self.total_tab = self._build_total_tab()
        self.tabs.addTab(self.total_tab, '④ 派工金額')
        self.tabs.currentChanged.connect(lambda _i: self._refresh_totals())
        root.addWidget(self.tabs, 1)
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309;')
        root.addWidget(self.warn_lbl)
        self.brought_lbl = QLabel()
        self.brought_lbl.setWordWrap(True)
        self.brought_lbl.setStyleSheet('color:#0369a1;')
        root.addWidget(self.brought_lbl)
        bar = QHBoxLayout()
        self.export_list_btn = _btn('匯出假設工程 Excel', self.export_lists, '每座橋一張維修一覽表，可交承包商核對')
        self.import_list_btn = _btn('讀回假設工程 Excel…', self.import_lists, '承包商核對修改後，把數量讀回來')
        self.export_budget_btn = _btn('匯出預算書 Excel', self.export_budget)
        self.save_btn = _btn('💾 儲存', self._save_clicked, '離開這一頁或切換工作表時也會自動儲存')
        theme.primary(self.export_budget_btn)
        self.sum_lbl = QLabel()
        bar.addWidget(self.sum_lbl)
        self.revert_btn = _btn('↺ 放棄修改', self._revert, '回到上次儲存的內容')
        # （按鈕, 重要程度）：在預算書編制頁由上方的功能按鈕列取用
        self.actions = ((self.export_list_btn, 5), (self.import_list_btn, 3), (self.revert_btn, 4), (self.save_btn, 9), (self.export_budget_btn, 8))
        bar.addStretch(1)
        for b, _keep in self.actions:
            bar.addWidget(b)
        root.addLayout(bar)
        self._bring_all()
        self._fill_contract()
        self._filter_items()
        self._load_safety()
        self._fill_bridges()
        at = next((i for i, b in enumerate(self.bridges) if b.key == current), 0)
        if self.bridges:
            self.bridge_table.setCurrentCell(at, 1)
        self.tabs.setCurrentIndex(1 if self.project.contract.items else 0)
        self._refresh_totals()
        if failed:
            QMessageBox.warning(self, '部分橋梁無法讀取', '以下橋梁的工項檔案損壞，這次不列入，也不會被蓋掉：\n' + '\n'.join(failed))

    # ------------------------------------------------------------ ① 契約與派工
    def _build_contract_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        left, right = QVBoxLayout(), QVBoxLayout()
        row = QHBoxLayout()
        self.template_btn = _btn('一次匯入 115 年預算書板型…', self.pick_template, '選擇「115年-預算書.xlsm」：契約工項、單價、比率、契約金額上限、派工次別與巨集一起帶入')
        theme.primary(self.template_btn)
        row.addWidget(self.template_btn)
        row.addWidget(QLabel('或在下方分別匯入契約 XML 與巨集'))
        row.addStretch(1)
        left.addLayout(row)
        row = QHBoxLayout()
        self.contract_lbl = QLabel()
        self.contract_lbl.setWordWrap(True)
        row.addWidget(self.contract_lbl, 1)
        row.addWidget(_btn('匯入契約 XML…', self.pick_contract, 'PCCES 契約檔（.xml）；工項、單價與比率都由此帶入'))
        left.addLayout(row)
        row = QHBoxLayout()
        self.macro_lbl = QLabel()
        self.macro_lbl.setWordWrap(True)
        row.addWidget(self.macro_lbl, 1)
        row.addWidget(_btn('從舊預算書取用巨集…', self.pick_macros, '選擇北港四派的預算書 .xlsm，之後匯出的預算書會有「自動分頁」「刪除格線」按鈕'))
        left.addLayout(row)
        form = QFormLayout()
        self.edits = {}
        for key, label in (('agency', '機關'), ('title', '工程名稱'), ('place', '施工地點'), ('dispatch', '派工次別')):
            self.edits[key] = QLineEdit()
            self.edits[key].editingFinished.connect(self._collect_contract)
            form.addRow(f'{label}：', self.edits[key])
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(0, 2_000_000_000)
        self.limit_spin.setGroupSeparatorShown(True)
        self.limit_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.limit_spin.setToolTip('契約書的契約金額上限，不是廠商得標金額')
        self.limit_spin.setSpecialValueText('請填寫')
        self.limit_spin.editingFinished.connect(self._collect_contract)
        self.times_spin = QSpinBox()
        self.times_spin.setRange(1, 9)
        self.times_spin.setToolTip('契約還沒擴充為 1；辦理後續擴充後改為 2')
        self.times_spin.valueChanged.connect(lambda _v: self._collect_contract())
        self.cap_lbl = QLabel()
        row = QHBoxLayout()
        for w_, stretch in ((self.limit_spin, 1), (QLabel('× 後續擴充倍數'), 0), (self.times_spin, 0), (self.cap_lbl, 1)):
            row.addWidget(w_, stretch)
        form.addRow('契約金額上限：', row)
        left.addLayout(form)
        left.addWidget(QLabel('歷次派工（不含本次）：'))
        self.prev_table = QTableWidget(0, 3)
        self.prev_table.setHorizontalHeaderLabels(('派工次別', '金額', '備註（橋梁）'))
        self.prev_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.prev_table.setColumnWidth(0, 130)
        self.prev_table.setColumnWidth(1, 120)
        self.prev_table.itemChanged.connect(lambda _i: self._collect_contract())
        left.addWidget(self.prev_table, 1)
        row = QHBoxLayout()
        row.addWidget(_btn('＋ 新增一次', self._add_previous))
        row.addWidget(_btn('－ 刪除所選', self._remove_previous))
        row.addStretch(1)
        left.addLayout(row)

        right.addWidget(QLabel('契約比率費用（%）：'))
        self.rate_box = QWidget()
        self.rate_grid = QGridLayout(self.rate_box)
        self.rate_grid.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.rate_box)
        row = QHBoxLayout()
        row.addWidget(QLabel('數量統計小數位數：'))
        self.digits_spin = QSpinBox()
        self.digits_spin.setRange(0, 3)
        self.digits_spin.setToolTip('北港四派為 1 位；各橋數量計算固定 2 位')
        self.digits_spin.valueChanged.connect(lambda _v: self._collect_contract())
        row.addWidget(self.digits_spin)
        row.addStretch(1)
        right.addLayout(row)
        right.addWidget(QLabel('維修一覽表下方的說明文字（{工期} 會換成該橋天數）：'))
        self.note_edit = QPlainTextEdit()
        self.note_edit.textChanged.connect(self._collect_contract)
        right.addWidget(self.note_edit, 1)
        lay.addLayout(left, 3)
        lay.addLayout(right, 2)
        return w

    def _fill_contract(self):
        self._filling = True
        p, c = self.project, self.project.contract
        self.contract_lbl.setText(f'<b>契約：</b>{c.title}（{c.number or c.source}）<br>{f"得標金額 {c.total:,} 元，" if c.total else ""}{len(c.items)} 個計價工項' if c.items
                                  else '<b>契約：</b>尚未匯入。請選擇 PCCES 的契約 XML。')
        self.macro_lbl.setText('<b>巨集：</b>' + ('已取用，預算書匯出為 .xlsm（含自動分頁、刪除格線）' if xlsx_tools.MACRO_FILE.is_file()
                                                 else '未取用，預算書匯出為 .xlsx（公式可用，沒有自動分頁按鈕）'))
        for k, e in self.edits.items():
            e.setText(getattr(p, k))
        self.limit_spin.setValue(p.limit)
        self.times_spin.setValue(p.limit_times)
        self.digits_spin.setValue(p.stat_digits)
        self.note_edit.setPlainText(p.note)
        while self.rate_grid.count():
            self.rate_grid.takeAt(0).widget().deleteLater()
        self.rate_spins = {}
        self.insurance_spin = None
        for i, x in enumerate(c.percents):
            if x.insurance:
                s = self.insurance_spin = _spin(p.insurance_of(x), 0, 99_999_999)
                s.setGroupSeparatorShown(True)
                s.setSuffix(' 元')
                s.setSpecialValueText('請填寫')
                s.setToolTip('契約詳細價目表的保險費。第一次派工編列全額，之後的派工為 0')
            else:
                s = self.rate_spins[x.no] = _spin(p.rate(x.no))
            s.editingFinished.connect(self._collect_contract)
            lbl = QLabel(f'{x.no}、保險費，契約金額（只編在第一次派工）' if x.insurance else f'{x.no}、{x.name}')
            lbl.setWordWrap(True)
            self.rate_grid.addWidget(lbl, i, 0)
            self.rate_grid.addWidget(s, i, 1)
        self.prev_table.setRowCount(len(p.previous))
        for r, x in enumerate(p.previous):
            for col, v in enumerate((x['name'], f'{x["amount"]:,}', x['note'])):
                self.prev_table.setItem(r, col, QTableWidgetItem(v))
        self._filling = False

    def _collect_contract(self):
        if self._filling:
            return
        p = self.project
        for k, e in self.edits.items():
            setattr(p, k, e.text().strip())
        p.limit, p.limit_times, p.stat_digits, p.note = self.limit_spin.value(), self.times_spin.value(), self.digits_spin.value(), self.note_edit.toPlainText().strip()
        if self.insurance_spin is not None:
            v = int(self.insurance_spin.value())
            p.insurance = 0 if v == next(x.fixed for x in p.contract.percents if x.insurance) else v
        base = {x.no: x.rate for x in p.contract.percents}
        p.rates = {no: s.value() for no, s in self.rate_spins.items() if abs(s.value() - base[no]) > 1e-9}
        cell = lambda r, c: self.prev_table.item(r, c).text().strip() if self.prev_table.item(r, c) else ''  # noqa: E731
        p.previous = [{'name': cell(r, 0), 'amount': model._int(re.sub(r'[^\d.\-]', '', cell(r, 1))), 'note': cell(r, 2)} for r in range(self.prev_table.rowCount())]
        self._refresh_totals()

    def _add_previous(self):
        n = self.prev_table.rowCount()
        self.project.previous.append({'name': f'第{workbooks.cn_no(n + 1)}次派工', 'amount': 0, 'note': ''})
        self._fill_contract()
        self.prev_table.setCurrentCell(n, 1)
        self._refresh_totals()

    def _remove_previous(self):
        for r in sorted({i.row() for i in self.prev_table.selectedIndexes()}, reverse=True):
            del self.project.previous[r]
        self._fill_contract()
        self._refresh_totals()

    def pick_contract(self):
        path, _f = QFileDialog.getOpenFileName(self, '選擇契約 XML', '', 'PCCES 契約 (*.xml)')
        if path:
            self.load_contract(path)

    def load_contract(self, path) -> bool:
        try:
            c = read_contract(path)
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '無法匯入契約', str(err))
            return False
        return self._use_contract(c, lambda p: p.use_contract(c))

    def _use_contract(self, c, apply) -> bool:
        used = {r.item for b in (*self.budgets.values(), self.project.safety) for r in b.rows()}
        lost = sorted(n for n in used if self.project.contract.find(n) is not None and c.find(n) is None)
        if lost and QMessageBox.question(self, '更換契約', f'有 {len(lost)} 個已使用的工項不在新契約內，更換後需重新選擇：\n' + '\n'.join(lost[:8]) + '\n\n仍要更換？') != QMessageBox.StandardButton.Yes:
            return False
        apply(self.project)
        self._bring_all()
        self._fill_contract()
        self._fill_bridges()
        self._show_bridge(self._row)
        self._filter_items()
        self._load_safety()
        self._refresh_totals()
        return True

    def pick_template(self):
        path, _f = QFileDialog.getOpenFileName(self, '選擇 115 年預算書', '', '預算書 (*.xlsm *.xlsx)')
        if path:
            self.load_template(path)

    def load_template(self, path) -> bool:
        try:
            t = read_template(path)
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '無法匯入板型', str(err))
            return False
        try:
            vba = xlsx_tools.read_macros(path)
        except (OSError, ValueError):
            vba = None
        c, here = t.contract, self.sheet_dir.name
        lines = [c.title, f'{len(c.items)} 個工項、{len(c.percents)} 項比率費用', f'派工次別：{t.dispatch}', f'契約金額上限：{t.limit * t.limit_times:,}' if t.limit else '契約金額上限：檔案沒填，保留目前設定',
                 '巨集：一起取用' if vba else '巨集：檔案沒有，保留目前設定']
        if (mine := next((v for v in duration.VENDORS if v in here), '')) and any(v in c.title for v in duration.VENDORS if v != mine):
            lines.append(f'⚠ 目前工作表是「{here}」，和檔案的工程不同')
        if QMessageBox.question(self, '匯入 115 年預算書板型', '將帶入這個工作表：\n\n' + '\n'.join(lines) + '\n\n各橋已填的工項不會變動。要匯入嗎？') != QMessageBox.StandardButton.Yes:
            return False
        if not self._use_contract(c, t.apply):
            return False
        if vba:
            self._keep_macros(vba)
        return True

    def _keep_macros(self, data: bytes):
        try:
            xlsx_tools.MACRO_FILE.parent.mkdir(parents=True, exist_ok=True)
            xlsx_tools.MACRO_FILE.write_bytes(data)
        except OSError as err:
            QMessageBox.warning(self, '無法儲存巨集', str(err))
        self._fill_contract()

    def pick_macros(self):
        path, _f = QFileDialog.getOpenFileName(self, '選擇含巨集的舊預算書', '', 'Excel 巨集活頁簿 (*.xlsm)')
        if not path:
            return
        try:
            data = xlsx_tools.read_macros(path)
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '無法取用巨集', str(err))
            return
        self._keep_macros(data)

    # ------------------------------------------------------------ ② 各橋工項
    def _build_items_tab(self) -> QWidget:
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel('勾選列入本次派工的橋：'))
        self.bridge_table = QTableWidget(0, 5)
        self.bridge_table.setHorizontalHeaderLabels(('', '橋名', '維修工項', '假設工程', '合計'))
        self.bridge_table.verticalHeader().hide()
        self.bridge_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.bridge_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.bridge_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for c, w in enumerate((28, 124, 74, 74, 80)):
            self.bridge_table.setColumnWidth(c, w)
        self.bridge_table.currentCellChanged.connect(lambda r, _c, was, _p: self._on_bridge_row(r) if r != was else None)
        self.bridge_table.itemChanged.connect(self._on_checked)
        ll.addWidget(self.bridge_table, 1)
        split.addWidget(left)

        self.editor = QWidget()
        rl = QVBoxLayout(self.editor)
        rl.setContentsMargins(6, 0, 0, 0)
        head = QHBoxLayout()
        self.name_lbl = QLabel()
        self.name_lbl.setStyleSheet('font-size:12pt; font-weight:bold;')
        head.addWidget(self.name_lbl)
        self.place_edit, self.clear_edit, self.days_spin = QLineEdit(), QLineEdit(), _spin(0, 1, 9999)
        self.days_spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.UpDownArrows)
        self.days_spin.setToolTip('算式可直接寫「工期」，例如 8*工期')
        for label, wdg, width in (('地點', self.place_edit, 90), ('橋下淨高(m)', self.clear_edit, 90), ('工期(天)', self.days_spin, 70)):
            wdg.setFixedWidth(width)
            head.addWidget(QLabel(label))
            head.addWidget(wdg)
        self.estimate_btn = _btn('估算工期…', self.estimate_days, '依修補面積、施工方式與工法推估工作天，再帶入工期')
        head.addWidget(self.estimate_btn)
        self.draw_chk = QCheckBox('出圖時附上維修一覽表')
        self.draw_chk.setToolTip('匯出 DXF 時接在示意圖最後一頁之後（例如 S-1a），下方寫入說明文字')
        head.addWidget(self.draw_chk)
        head.addWidget(_btn('預覽圖頁', self.preview_drawing))
        head.addStretch(1)
        rl.addLayout(head)
        self.place_edit.editingFinished.connect(self._collect_bridge)
        self.clear_edit.setToolTip('由基本資料的本期梁下淨高帶入；改過後以這裡的值為準，清空可恢復自動帶入')
        self.clear_edit.editingFinished.connect(self._on_clearance)
        self.days_spin.valueChanged.connect(lambda _v: self._collect_bridge(days=True))
        self.draw_chk.toggled.connect(lambda _v: self._collect_bridge())

        tables = QSplitter(Qt.Orientation.Vertical)
        self.direct_table, self.assumed_table = RowTable(DIRECT_COLS), RowTable(ASSUMED_COLS)
        self.direct_table.horizontalHeaderItem([c[0] for c in DIRECT_COLS].index('drawing')).setToolTip('填標準圖的原圖號；圖面與匯出的一覽表自動換成圖目錄（A-1）重編後的圖號')
        self._active = self.direct_table
        for title, table, extra in (
                ('一、維修工項', self.direct_table, (_btn('工法拆項…', self.add_barrier, '紐澤西護欄重作（標準圖 ST-1）等工法，填長度後依範本展開成契約工項'), _btn('拆項範本…', self.edit_breakdowns, '編輯各工法要列哪些契約工項、每單位數量多少；所有工作表通用'), _btn('帶入圖面標註', self.bring_annotations, '把本橋圖面上的缺失與數量加到表格最後，契約工項可再修改'),)),
                ('二、假設工程', self.assumed_table, (_btn('補上常用工項', self.apply_common, '依過去編法與施工方式，加入表格還沒有的假設工程'), _btn('存為常用組合', self.save_common, '之後各橋套用時使用目前這張表')))):
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            row = QHBoxLayout()
            lbl = QLabel(title)
            lbl.setStyleSheet('font-weight:bold;')
            row.addWidget(lbl)
            table.sum_lbl = QLabel()
            row.addWidget(table.sum_lbl)
            row.addStretch(1)
            if table is self.assumed_table:
                self.access_box = WheelSafeCombo()
                self.access_box.addItems(duration.ACCESS)
                self.access_box.setToolTip('更換後，沒改過的假設工程會跟著換成對應的機具；CTR膠筏船用於淨高不足的窄空間；人工直接施作（淨高不足、水流不大時）與僅上構維修不編工作船、橋檢車與施工架')
                self.access_box.currentTextChanged.connect(self._on_access)
                row.addWidget(QLabel('施工方式'))
                row.addWidget(self.access_box)
            for b in (*extra, _btn('＋ 空白列', table.add_blank), _btn('－ 刪除列', table.remove_selected), _btn('↑', lambda t=table: t.move(-1)), _btn('↓', lambda t=table: t.move(1))):
                row.addWidget(b)
            lay.addLayout(row)
            table.note_lbl = QLabel()               # 提醒另起一行並可換行，不擠壓左側橋梁清單
            table.note_lbl.setWordWrap(True)
            table.note_lbl.setStyleSheet('color:#b45309;')
            table.note_lbl.hide()
            lay.addWidget(table.note_lbl)
            lay.addWidget(table, 1)
            table.changed.connect(self._on_rows_changed)
            table.activated_here.connect(lambda t=table: self._set_active(t))
            tables.addWidget(w)
        rl.addWidget(tables, 1)
        self.search = ItemSearch()
        self.search.picked.connect(lambda name: self._active.add_item(name))
        self.search_edit, self.item_table, self.target_lbl = self.search.edit, self.search.table, self.search.hint
        rl.addWidget(self.search)
        split.addWidget(self.editor)
        split.setStretchFactor(1, 1)
        split.setSizes([410, 950])
        self._set_active(self.direct_table)
        return split

    def _set_active(self, table: RowTable):
        self._active = table
        self.target_lbl.setText(f'連點兩下加入「{"一、維修工項" if table is self.direct_table else "二、假設工程"}」')

    def _filter_items(self):
        self.search.set_contract(self.project.contract)
        self.safety_search.set_contract(self.project.contract)

    def _is_checked(self, b: BudgetBridge) -> bool:
        ck = self.project.checked
        return b.key in ck if ck is not None else not self.budgets[b.key].empty

    def _fill_bridges(self):
        self._filling = True
        self.bridge_table.setRowCount(len(self.bridges))
        for r, b in enumerate(self.bridges):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if self._is_checked(b) else Qt.CheckState.Unchecked)
            self.bridge_table.setItem(r, 0, chk)
            self.bridge_table.setItem(r, 1, QTableWidgetItem(b.name))
            for c in (2, 3, 4):
                it = QTableWidgetItem()
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.bridge_table.setItem(r, c, it)
        self._filling = False
        self._paint_amounts()

    def _paint_amounts(self):
        was, self._filling = self._filling, True
        for r, b in enumerate(self.bridges):
            v = self.budgets[b.key]
            a = model.bridge_totals(v, self.project.contract)
            bad = model.bridge_issues(v, self.project.contract)
            for c, n in ((2, a[0]), (3, a[1]), (4, sum(a))):
                self.bridge_table.item(r, c).setText(f'{n:,}' if n else '')
            it = self.bridge_table.item(r, 1)
            it.setText(('⚠ ' if bad else '') + b.name)
            it.setToolTip('\n'.join(bad))
            it.setData(Qt.ItemDataRole.ForegroundRole, QColor('#b45309') if bad else None)
        self._filling = was

    def _on_checked(self, it: QTableWidgetItem):
        if self._filling or it.column() != 0:
            return
        self.project.checked = [b.key for r, b in enumerate(self.bridges) if self.bridge_table.item(r, 0).checkState() == Qt.CheckState.Checked]
        self._refresh_totals()

    def _set_checked(self, b: BudgetBridge):
        """填了工項的橋自動列入（使用者之後仍可取消）。"""
        r = self.bridges.index(b)
        if self.bridge_table.item(r, 0).checkState() != Qt.CheckState.Checked:
            self.bridge_table.item(r, 0).setCheckState(Qt.CheckState.Checked)

    @property
    def bridge(self) -> BudgetBridge | None:
        return self.bridges[self._row] if 0 <= self._row < len(self.bridges) else None

    @property
    def budget(self) -> model.BridgeBudget | None:
        return self.budgets[self.bridge.key] if self.bridge is not None else None

    def _on_bridge_row(self, r: int):
        self._show_bridge(r)
        self.bridge_changed.emit()

    def _show_bridge(self, r: int):
        self._row = r
        b = self.budget
        self.editor.setEnabled(b is not None)
        if b is None:
            return
        self._filling = True
        self.name_lbl.setText(self.bridge.name)
        self.place_edit.setText(b.place)
        self.clear_edit.setText(b.clearance)
        self.days_spin.setValue(b.days)
        self.draw_chk.setChecked(b.in_drawing)
        self._filling = False
        self._show_access()
        for t, rows in ((self.direct_table, b.direct), (self.assumed_table, b.assumed)):
            t.load(rows, b.days, self.project.contract)
        self._refresh_sums()

    def _collect_bridge(self, days=False):
        b = self.budget
        if self._filling or b is None:
            return
        b.place, b.clearance, b.in_drawing, b.days = self.place_edit.text().strip(), self.clear_edit.text().strip(), self.draw_chk.isChecked(), self.days_spin.value()
        if not b.clearance and self.bridge.clearance:
            b.clearance = b.clearance_from = self.bridge.clearance
            self.clear_edit.setText(b.clearance)
        if days:
            self.direct_table.set_days(b.days)
            self.assumed_table.set_days(b.days)
        self._refresh_sums()

    def _on_clearance(self):
        """淨高會影響能不能搭施工架：沒改過的假設工程跟著更新。"""
        was = self.budget.clearance if self.budget is not None else ''
        self._collect_bridge()
        if self.budget is not None and self.budget.clearance != was:
            self._refill_assumed()

    def _on_rows_changed(self):
        was_empty = self.bridge is not None and self.bridge_table.item(self._row, 4).text() == ''
        if was_empty and not self.budget.empty:
            self._set_checked(self.bridge)
        self._refresh_sums()

    @staticmethod
    def _note(table: RowTable, text: str):
        table.note_lbl.setText(f'⚠ {text}' if text else '')
        table.note_lbl.setVisible(bool(text))

    def attached_table(self, key: str, name: str):
        """該橋要附在圖說的維修一覽表（含尚未存檔的修改）；沒有時為 None。"""
        b = self.budgets.get(key)
        folder = next((x.folder.name for x in self.bridges if x.key == key), '')
        return drawing.attached_table(name, b, self.project, folder, std_numbers.of_sheet(self.sheet_dir)) if b is not None else None

    def _refresh_sums(self):
        self.edited.emit()
        if self.budget is not None:
            for t, v in zip((self.direct_table, self.assumed_table), model.bridge_totals(self.budget, self.project.contract)):
                t.sum_lbl.setText(f'小計 {v:,} 元')
            b = self.budget
            if self.bridge.key not in self._stale and b.drawn and [r for r in b.direct if not r.empty] == b.drawn:
                self.direct_table.sum_lbl.setText(self.direct_table.sum_lbl.text() + '　<span style="color:#64748b">由圖面標註帶入，會隨圖面更新</span>')
            if b.guessed and [r for r in b.assumed if not r.empty] == b.guessed:
                self.assumed_table.sum_lbl.setText(self.assumed_table.sum_lbl.text() + '　<span style="color:#64748b">依過去編法帶入</span>')
            self._note(self.assumed_table, duration.access_note(b, self.access_box.currentText()))
            self._note(self.direct_table, '圖面標註已變動，這裡改過所以沒有自動更新' if self.bridge.key in self._stale else '')
        self._paint_amounts()
        self._refresh_totals()

    def estimate_days(self):
        dlg = DurationDialog(self.bridge.name, self.budget, self.project, self)
        if dlg.exec():
            self.days_spin.setValue(dlg.estimate.total)
            self._refill_assumed()

    def _env(self) -> str:
        """護欄環境的預設值：北港案沿海，用海洋鹽害。"""
        return barrier.MARINE if duration.vendor_of(self.project) == '北港' else barrier.GENERAL

    def add_barrier(self):
        if not self.project.contract.items:
            QMessageBox.information(self, '工法拆項', '請先匯入契約。')
            return
        dlg = BarrierDialog(self.project.contract, self._env(), self)
        if dlg.exec():
            self.direct_table.add_rows(dlg.rows)
            self._refill_assumed()

    def edit_breakdowns(self):
        from .repair_type_dialog import edit_breakdowns
        edit_breakdowns(self.project.contract, parent=self)

    def refresh_breakdowns(self):
        """工法拆項範本變動：由圖面帶入且沒改過的橋依新範本更新。"""
        before, stale = self._snapshot(), set(self._stale)
        self._bring_all()
        if self._snapshot() != before or self._stale != stale:
            self._fill_bridges()
            self._load_safety()
            self._show_bridge(self._row)

    def _drawn_rows(self, b: BudgetBridge) -> list[model.Row]:
        return model.rows_from_annotations(load_annotations(b.folder), self.project.contract, self._env())

    def refresh_bridge(self, key: str, clearance: str):
        """預算書在獨立視窗、主視窗改了標註或基本資料時，更新這座橋沒改過的內容。"""
        b = next((x for x in self.bridges if x.key == key), None)
        if b is None:
            return
        before, v, b.clearance = self._snapshot(), self.budgets[key], clearance
        stale = set(self._stale)
        if clearance and v.clearance in ('', v.clearance_from):
            v.clearance = v.clearance_from = clearance
        self._bring_all(b)
        if self._snapshot() != before or self._stale != stale:
            self._fill_bridges()
            self._load_safety()
            self._show_bridge(self._row)

    def _bring_all(self, only: BudgetBridge | None = None):
        """圖面已有標註的橋直接帶入維修工項：還沒填的，以及上次帶入後沒改過的。自己填或改過的不動。"""
        names, self._stale = [], self._stale - {only.key} if only is not None else set()
        for b in ([only] if only is not None else self.bridges) if self.project.contract.items else ():
            v = self.budgets[b.key]
            new = v.empty
            state = model.sync_drawn(v, self._drawn_rows(b))
            if state == 'filled':
                names.append(b.name)
                if new and self.project.checked is not None and b.key not in self.project.checked:
                    self.project.checked.append(b.key)
            elif state:
                self._stale.add(b.key)
        lines = [f'已由圖面標註帶入或更新 {len(names)} 座橋的維修工項：{"、".join(names)}。本次不派工的橋請在 ② 取消勾選。'] if names else []
        if more := self._fill_assumed():
            lines.append(f'已依過去編法帶入或更新 {len(more)} 座橋的假設工程：{"、".join(more)}。請確認施工方式並填寫工期。')
        self.brought_lbl.setText('\n'.join(lines))
        self.brought_lbl.setVisible(bool(lines))

    def bring_annotations(self):
        rows, b = self._drawn_rows(self.bridge), self.budget
        if not rows:
            QMessageBox.information(self, '帶入圖面標註', '本橋圖面上還沒有缺失標註。')
            return
        add = False
        if any(not r.empty for r in b.direct):
            box = QMessageBox(self)
            box.setWindowTitle('帶入圖面標註')
            box.setText(f'圖面標註有 {len(rows)} 列工項，表格已有內容。\n\n取代：清掉目前的維修工項，改用圖面內容。\n加到最後：保留目前內容，已帶入過的缺失會重複。')
            swap = box.addButton('取代', QMessageBox.ButtonRole.AcceptRole)
            tail = box.addButton('加到最後', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() not in (swap, tail):
                return
            add = box.clickedButton() is tail
        b.drawn = rows
        self._stale.discard(self.bridge.key)
        if not add:
            self.direct_table.clear_rows()
        self.direct_table.add_rows([model.replace(r) for r in rows])
        self._refill_assumed()

    def _fill_assumed(self) -> list[str]:
        """依過去編法帶入假設工程與職業安全衛生器材：還沒填的，以及上次帶入後沒改過的。"""
        done = assumed.fill(self.project, [self.budgets[b.key] for b in self.bridges])
        return [b.name for b in self.bridges if any(self.budgets[b.key] is x for x in done)]

    def _refill_assumed(self):
        """維修工項、施工方式或工期條件變動後更新目前這座橋的假設工程（改過的不動）。"""
        self._fill_assumed()
        self._load_safety()
        self.assumed_table.load(self.budget.assumed, self.budget.days, self.project.contract)
        self._show_access()
        self._refresh_sums()

    def _show_access(self):
        was, self._filling = self._filling, True
        self.access_box.setCurrentText(assumed.access_of(self.budget, duration.vendor_of(self.project)))
        self._filling = was

    def _on_access(self, way: str):
        b = self.budget
        if self._filling or b is None:
            return
        b.work = {**b.work, 'access': way, 'picked': True, 'raft': True}
        if [r for r in b.assumed if not r.empty] == b.guessed:
            self._refill_assumed()
        else:
            self._refresh_sums()
            theme.show_toast(self, '假設工程已改過，沒有自動更換；可按「補上常用工項」加入，再刪除不用的', kind='info')

    def apply_common(self):
        b = self.budget
        rows = assumed.suggest(self.project, b)
        if not rows:
            QMessageBox.information(self, '補上常用工項', '請先匯入契約；只會帶入契約內有的工項。')
            return
        have = {name_key(r.item) for r in b.assumed}
        self.assumed_table.add_rows([r for r in rows if name_key(r.item) not in have])

    def save_common(self):
        rows = [model.Row(r.item, r.expr) for r in self.budget.assumed if r.item.strip() and not model.is_safety(r.item)]
        if rows:
            self.project.assumed = rows
            theme.show_toast(self, f'✓ 已存為常用組合（{len(rows)} 項）')

    def preview_drawing(self):
        if self.budget is None or self.budget.empty or not self.project.contract.items:
            QMessageBox.information(self, '預覽圖頁', '請先匯入契約並填寫本橋工項。')
            return
        from ..core import title_frame
        from ..core.cad.primitives import default_sheet_no
        from ..core.sheet_layout import load_sheet_layout
        from .cad_preview_render import render_dxf_page_image
        plan = load_sheet_layout(self.bridge.folder)
        doc, sheets, pages = drawing.preview_doc(drawing.list_table(self.bridge.name, self.budget, self.project, self.bridge.folder.name, std_numbers.of_sheet(self.bridge.folder.parent)),
                                                 max(1, plan.page_count) if plan is not None else 1, default_sheet_no(self.bridge.folder),
                                                 title_frame.active(self.bridge.folder.parent))
        dlg = QDialog(self)
        dlg.setWindowTitle(f'{self.bridge.name} 維修一覽表圖頁（{len(pages)} 頁）')
        dlg.resize(1180, 860)
        lay, body = QVBoxLayout(dlg), QWidget()
        col, area, ratio = QVBoxLayout(body), QScrollArea(), self.devicePixelRatioF()
        w = 1120
        for p in pages:
            img = render_dxf_page_image(doc, sheets, p, int(w * ratio), int(w * sheets.sheet_height_m / sheets.sheet_width_m * ratio), dark=theme.is_dark())
            lbl = QLabel('無法產生預覽，仍可匯出 DXF。')
            if img is not None:
                img.setDevicePixelRatio(ratio)
                lbl.setPixmap(QPixmap.fromImage(img))
            col.addWidget(lbl)
        area.setWidget(body)
        lay.addWidget(area)
        dlg.exec()

    # ------------------------------------------------------------ ③ 職業安全衛生器材
    def _build_safety_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        hint = QLabel('每次派工編列一次、不分橋的項目（安全帽、告示牌等）。匯出預算書時，在數量計算表各橋之後另列一個區塊；圖說則附在其中一座橋的維修一覽表下方。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#64748b;')
        lay.addWidget(hint)
        t = self.safety_table = RowTable((('item', '契約工項', 0), *ASSUMED_COLS[1:]))
        row = QHBoxLayout()
        self.safety_lbl = QLabel()
        self.safety_lbl.setStyleSheet('font-weight:bold;')
        row.addWidget(self.safety_lbl)
        t.sum_lbl = QLabel()
        row.addWidget(t.sum_lbl)
        row.addStretch(1)
        self.dedupe_btn = _btn('移除各橋重複的項目', self.remove_repeated, '各橋假設工程內的安全帽、反光背心、急救箱與告示牌改由這裡編列')
        for b in (self.dedupe_btn, _btn('補上預設項目', self.add_safety, '加入表格還沒有的安全帽、反光背心、急救箱與告示牌'), _btn('＋ 空白列', t.add_blank), _btn('－ 刪除列', t.remove_selected),
                  _btn('↑', lambda: t.move(-1)), _btn('↓', lambda: t.move(1))):
            row.addWidget(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel('圖說附在哪座橋的維修一覽表下方：'))
        self.safety_box = WheelSafeCombo()
        self.safety_box.setMinimumWidth(260)
        self.safety_box.setToolTip('自動＝第一座列入本次派工、有工項且「出圖時附上維修一覽表」的橋；選定後不會因新增橋梁而更換')
        self.safety_box.activated.connect(lambda _i: self._on_safety_box())
        row.addWidget(self.safety_box)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(t, 1)
        self.safety_search = ItemSearch()
        self.safety_search.picked.connect(t.add_item)
        lay.addWidget(self.safety_search)
        t.changed.connect(self._on_safety_rows)
        return w

    def _on_safety_rows(self):
        self.edited.emit()
        self._refresh_totals()

    def _on_safety_box(self):
        self.project.safety_to = self.safety_box.currentData()
        self._refresh_totals()

    def _can_attach(self, b: BudgetBridge) -> bool:
        v = self.budgets[b.key]
        return self._is_checked(b) and v.in_drawing and not v.empty

    def _place_safety(self):
        """決定器材表附在哪座橋；自動時原本那座還能附就不換，避免已匯出的圖要重出。"""
        p, was = self.project, self.project.safety_at
        if p.safety_to != 'auto':
            p.safety_at = p.safety_to
        elif p.contract.items and p.safety.rows():
            ok = [b.folder.name for b in self.bridges if self._can_attach(b)]
            p.safety_at = was if was in ok else ok[0] if ok else ''
        name = next((b.name for b in self.bridges if b.folder.name == p.safety_at), '') if p.safety_to == 'auto' else ''
        items = [(f'自動（{name or "目前沒有可附的橋"}）', 'auto'), ('不附在圖說', ''), *((b.name, b.folder.name) for b in self.bridges)]
        box = self.safety_box
        if [(box.itemText(i), box.itemData(i)) for i in range(box.count())] != items:
            box.clear()
            for text, data in items:
                box.addItem(text, data)
        box.setCurrentIndex(next((i for i, x in enumerate(items) if x[1] == p.safety_to), -1))
        if p.safety_at != was:
            self.edited.emit()

    def _load_safety(self):
        self.safety_table.load(self.project.safety.assumed, 0, self.project.contract)

    def add_safety(self):
        have = {name_key(r.item) for r in self.project.safety.assumed}
        self.safety_table.add_rows([r for r in assumed.safety_rows(self.project) if name_key(r.item) not in have])

    def _repeated(self) -> list[BudgetBridge]:
        """假設工程仍編有告示牌等項目的橋（9.30～10.00 或承包商檔案的編法），會和 ③ 重複計價。"""
        here = {name_key(r.item) for r in self.project.safety.rows()}
        return [b for b in self.bridges if any(model.is_safety(r.item) and name_key(r.item) in here for r in self.budgets[b.key].assumed)]

    def remove_repeated(self):
        here = {name_key(r.item) for r in self.project.safety.rows()}
        for b in self._repeated():
            v = self.budgets[b.key]
            v.assumed = [r for r in v.assumed if not (model.is_safety(r.item) and name_key(r.item) in here)]
        self._show_bridge(self._row)

    # ------------------------------------------------------------ ④ 派工金額
    def _build_total_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        self.total_table, self.used_table = QTableWidget(0, 3), QTableWidget(0, 6)
        self.total_table.setHorizontalHeaderLabels(('項次', '項目', '金額'))
        self.used_table.setHorizontalHeaderLabels(('契約項次', '工項', '單位', '數量', '單價', '複價'))
        for t, wide in ((self.total_table, 1), (self.used_table, 1)):
            t.verticalHeader().hide()
            t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            t.horizontalHeader().setSectionResizeMode(wide, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.total_table, 2)
        lay.addWidget(self.used_table, 3)
        return w

    def chosen(self) -> list[tuple[str, model.BridgeBudget]]:
        return [(b.name, self.budgets[b.key]) for b in self.bridges if self._is_checked(b)]

    def _refresh_totals(self):
        self._place_safety()
        p, c, rows = self.project, self.project.contract, self.chosen()
        t = model.compute(p, [b for _n, b in rows])
        left = p.cap - sum(x['amount'] for x in p.previous) - t.contract_work
        self.sum_lbl.setText(f'列入 {len(rows)} 座　發包工作費 <b>{t.contract_work:,}</b> 元　結餘 {f"{left:,} 元" if p.cap else "—（未填契約金額上限）"}')
        self.cap_lbl.setText(f'派工上限 {p.cap:,} 元' if p.cap else '')
        warns = []
        if c.items and not p.cap:
            warns.append('尚未填寫契約金額上限（在 ① 契約與派工）')
        if any(x.insurance and p.first_dispatch and not p.insurance_of(x) for x in c.percents):
            warns.append('還不知道契約保險費，暫依比率計算；請重新匯入契約 XML，或在 ① 填寫保險費')
        if c.items and p.cap and left < 0:
            warns.append(f'累計派工超過派工上限 {-left:,} 元')
        s = p.safety
        self.safety_lbl.setText(p.safety_title)
        self.safety_table.sum_lbl.setText(f'小計 {model.bridge_totals(s, c)[1]:,} 元')
        again = self._repeated()
        self.dedupe_btn.setVisible(bool(again))
        if again := [b.name for b in again if self._is_checked(b)]:
            warns.append(f'告示牌等項目已列在 ③，{"、".join(again)}的假設工程又編一次，會重複計價（可在 ③ 移除）')
        if s.rows() and p.safety_to not in ('auto', '') and not any(b.folder.name == p.safety_to and self._can_attach(b) for b in self.bridges):
            warns.append('③ 指定的橋沒有附維修一覽表（未列入本次派工、沒有工項或取消附圖），職業安全衛生器材不會出現在圖說，請改選')
        if c.items and (wrong := model.bridge_issues(s, c)):
            warns.append('③ ' + '；'.join(x.removeprefix('假設工程') for x in wrong))
        bad = [n for n, b in rows if model.bridge_issues(b, c)]
        if c.items and bad:
            warns.append(f'工項或數量待補：{"、".join(bad)}（游標移到橋名可看明細）')
        blank = [n for n, b in rows if b.empty]
        if blank:
            warns.append(f'還沒有工項：{"、".join(blank)}')
        self.warn_lbl.setText('　'.join(f'⚠ {w}' for w in warns))
        ready = bool(c.items)
        for b in (self.export_budget_btn, self.export_list_btn):
            b.setEnabled(ready and bool(rows))
        self.import_list_btn.setEnabled(ready)
        if self.tabs.currentWidget() is not self.total_tab:
            return
        lines = [(f'壹.{no}', name, t.groups[no]) for no, name in c.groups]
        how = lambda x: f'{p.rate(x.no):g}%' if (v := p.fixed_amount(x)) is None else '契約金額' if v else '只編在第一次派工'  # noqa: E731
        lines += [(f'壹.{x.no}', f'{re.sub(r"[(（].*", "", x.name)}（{how(x)}）', t.percents[x.no]) for x in c.percents]
        lines += [('', '發包工作費合計', t.contract_work)] + [('', '契約結餘', left if p.cap else '未填上限')]
        self._put(self.total_table, lines, bold={'發包工作費合計', '契約結餘'})
        self._put(self.used_table, [(i.no, i.name, i.unit, f'{t.qty[i.no]:,g}', i.price, int(model.round_half(t.qty[i.no] * i.price))) for i in c.items if i.no in t.qty])

    @staticmethod
    def _put(table: QTableWidget, lines: list[tuple], bold=frozenset()):
        table.setRowCount(len(lines))
        for r, ln in enumerate(lines):
            for c, v in enumerate(ln):
                it = QTableWidgetItem(f'{v:,}' if isinstance(v, int) else v)
                if isinstance(v, int) or c == 3:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if ln[1] in bold:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                table.setItem(r, c, it)

    # ------------------------------------------------------------ 存檔與匯出
    def _snapshot(self) -> dict:
        return copy.deepcopy({'': self.project.to_dict(), **{k: b.to_dict() for k, b in self.budgets.items()}})

    def select(self, key: str):
        at = next((i for i, b in enumerate(self.bridges) if b.key == key), -1)
        if at >= 0 and at != self._row:
            self.bridge_table.setCurrentCell(at, 1)

    def _save_clicked(self):
        if self.save():
            theme.show_toast(self, '✓ 已儲存')

    def _revert(self):
        if not self.dirty():
            theme.show_toast(self, '沒有未儲存的修改', kind='info')
        elif QMessageBox.question(self, '放棄修改', '要放棄上次儲存之後的修改嗎？') == QMessageBox.StandardButton.Yes:
            self.reload_requested.emit()

    def save(self) -> bool:
        w = QApplication.focusWidget()
        if w is not None and w is not self and self.isAncestorOf(w):
            w.clearFocus()              # 還在輸入中的欄位先寫入
        now = self._snapshot()
        try:
            if now[''] != self._saved['']:
                model.save_project(self.sheet_dir, self.project)
                self._saved[''] = now['']
            for b in self.bridges:
                if now[b.key] != self._saved[b.key]:
                    model.save_bridge(b.folder, self.budgets[b.key])
                    self._saved[b.key] = now[b.key]
        except OSError as err:
            QMessageBox.warning(self, '無法儲存', str(err))
            return False
        return True

    def dirty(self) -> bool:
        return self._snapshot() != self._saved

    def _ask_path(self, title: str, kind: str, suffix: str) -> str:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        name = folders.safe(f'{self.project.title}-{self.project.dispatch}{kind}') + suffix
        return QFileDialog.getSaveFileName(self, title, str(self.out_dir / name), f'Excel (*{suffix})')[0]

    def _write(self, what: str, make) -> Path | None:
        try:
            path = make()
        except PermissionError as err:
            QMessageBox.warning(self, '無法寫入', f'檔案可能正在 Excel 開啟中，請關閉後再匯出。\n{err.filename or ""}')
            return None
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '匯出失敗', str(err))
            return None
        self.exported.emit(f'已匯出{what}（{len(self.chosen())} 座橋）→ {path}')
        theme.show_toast(self, f'✓ 已匯出{what}')
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        return path

    def export_budget(self):
        if not self.save():
            return
        try:
            vba = xlsx_tools.MACRO_FILE.read_bytes() if xlsx_tools.MACRO_FILE.is_file() else None
        except OSError as err:
            QMessageBox.warning(self, '無法讀取巨集', str(err))
            return
        path = self._ask_path('匯出預算書', '預算書', '.xlsm' if vba else '.xlsx')
        if path:
            self._write('預算書', lambda: workbooks.export_budget(path, self.project, self.chosen(), vba))

    def export_lists(self):
        path = self._ask_path('匯出假設工程', '假設工程', '.xlsx') if self.save() else ''
        if path:
            self._write('假設工程', lambda: workbooks.export_lists(path, self.project, self.chosen(), numbers=std_numbers.of_sheet(self.sheet_dir)))

    def import_lists(self):
        path, _f = QFileDialog.getOpenFileName(self, '選擇假設工程 Excel', str(self.out_dir) if self.out_dir.is_dir() else '', 'Excel (*.xlsx *.xlsm)')
        if path:
            self.read_lists(path)

    def read_lists(self, path) -> bool:
        try:
            found = workbooks.read_lists(path)
        except (OSError, ValueError, KeyError) as err:
            QMessageBox.warning(self, '無法讀取', str(err))
            return False
        by_name = {name_key(b.name): b for b in self.bridges}
        hits = {n: by_name[name_key(n)] for n in found if name_key(n) in by_name}
        safety = next((b for n, b in found.items() if n.endswith(model.SAFETY)), None)
        missing = [n for n in found if n not in hits and not n.endswith(model.SAFETY)]
        if not hits and safety is None:
            QMessageBox.information(self, '讀回假設工程', f'檔案內的橋名都不在目前工作表：{"、".join(missing)}')
            return False
        box = QMessageBox(self)
        box.setWindowTitle('讀回假設工程')
        box.setText(f'將以檔案內容取代 {len(hits)} 座橋：{"、".join(b.name for b in hits.values())}' + (f'\n並取代 ③ {model.SAFETY}' if safety is not None else '') + (f'\n找不到對應的橋（略過）：{"、".join(missing)}' if missing else ''))
        only = box.addButton('只更新假設工程與工期', QMessageBox.ButtonRole.AcceptRole)
        both = box.addButton('連同維修工項', QMessageBox.ButtonRole.AcceptRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() not in (only, both):
            return False
        self._apply_lists({b.key: found[n] for n, b in hits.items()}, with_direct=box.clickedButton() is both)
        if safety is not None:
            self.project.safety.assumed = safety.assumed
            self._load_safety()
            self._refresh_totals()
        return True

    def _apply_lists(self, found: dict[str, model.BridgeBudget], with_direct: bool):
        for k, new in found.items():
            b = self.budgets[k]
            b.assumed, b.days = new.assumed, new.days or b.days
            if with_direct:
                b.direct = new.direct
        self._show_bridge(self._row)
        self._refresh_sums()
