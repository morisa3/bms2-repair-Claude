"""新建待維修橋梁總表對話框（以目前 31 欄待維修橋梁總表為基底生成 .xlsx）。"""
from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import load_workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme

from ..core import repair_list


class NewListDialog(QDialog):
    """建立新的待維修橋梁總表（可設定多張工作表、貼上或匯入橋梁名稱清單）。"""

    def __init__(self, default_dir: str | Path = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('新建待維修橋梁總表')
        self.resize(760, 520)
        self._default_dir = str(default_dir or '')
        self._sheet_bridges: dict[str, str] = {'待維修橋梁總表': ''}
        self._sheet_order: list[str] = ['待維修橋梁總表']
        self._current_sheet: str = '待維修橋梁總表'
        self.created_path: Path | None = None

        intro = QLabel(
            '以「待維修橋梁總表」標準版型建立新 Excel 檔（含序號、二代系統ID、鄉鎮、基本資料、斷面尺寸、'
            '大梁寬度／間距／懸臂板寬／梁間板寬／T梁斜板高／預力I梁尺寸資料、前期／本期劣化與維修紀錄）。'
            '可新增多張工作表並直接貼上各表待維修橋名。'
        )
        intro.setWordWrap(True)
        intro.setStyleSheet('color:#334155;')

        # ── 左：工作表清單 ──
        self.sheet_list = QListWidget()
        self.sheet_list.currentRowChanged.connect(self._sheet_selected)
        add_btn = QPushButton('+ 新增工作表')
        ren_btn = QPushButton('重新命名')
        del_btn = QPushButton('刪除')
        add_btn.clicked.connect(self._add_sheet)
        ren_btn.clicked.connect(self._rename_sheet)
        del_btn.clicked.connect(self._delete_sheet)

        left_btns = QHBoxLayout()
        left_btns.addWidget(add_btn)
        left_btns.addWidget(ren_btn)
        left_btns.addWidget(del_btn)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel('工作表清單（可依分區建立多張，例：斗六待維修橋梁總表）'))
        ll.addWidget(self.sheet_list, 1)
        ll.addLayout(left_btns)

        # ── 右：該工作表橋梁名稱清單 ──
        self.editor_title = QLabel('待維修橋梁名稱（每行一座橋，可先留空稍後填寫）')
        self.bridges_edit = QPlainTextEdit()
        self.bridges_edit.setPlaceholderText('範例（每行一座橋名，系統會自動編號序號 1, 2, 3…）：\n鹿窟三號橋\n馬西橋\n北馬光橋')
        self.bridges_edit.textChanged.connect(self._save_current_text)

        import_btn = QPushButton('📥 從 CSV／Excel 匯入橋名…')
        import_btn.setToolTip('從既有 CSV 或 Excel 檔案匯入「橋梁名稱」欄（或第一欄）到目前工作表')
        import_btn.clicked.connect(self._import_names)
        right_top = QHBoxLayout()
        right_top.addWidget(self.editor_title, 1)
        right_top.addWidget(import_btn)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(right_top)
        rl.addWidget(self.bridges_edit, 1)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([250, 480])

        # ── 存檔路徑 ──
        self.path_edit = QLineEdit()
        default_file = Path(self._default_dir) / '待維修橋梁總表.xlsx' if self._default_dir else Path('待維修橋梁總表.xlsx')
        self.path_edit.setText(str(default_file))
        browse_btn = QPushButton('瀏覽…')
        browse_btn.clicked.connect(self._pick_output)
        path_row = QHBoxLayout()
        path_row.addWidget(QLabel('存檔位置：'))
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText('✨ 建立總表')
        theme.primary(ok_btn)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self._create)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(splitter, 1)
        layout.addLayout(path_row)
        layout.addWidget(buttons)

        self._refresh_sheet_list(select=0)

    def _refresh_sheet_list(self, select: int = 0):
        self.sheet_list.blockSignals(True)
        self.sheet_list.clear()
        for name in self._sheet_order:
            self.sheet_list.addItem(name)
        self.sheet_list.blockSignals(False)
        if self._sheet_order:
            idx = max(0, min(select, len(self._sheet_order) - 1))
            self.sheet_list.setCurrentRow(idx)
            self._sheet_selected(idx)

    def _sheet_selected(self, row: int):
        if not (0 <= row < len(self._sheet_order)):
            return
        self._current_sheet = self._sheet_order[row]
        self.editor_title.setText(f'「{self._current_sheet}」橋梁名稱（每行一座橋）')
        self.bridges_edit.blockSignals(True)
        self.bridges_edit.setPlainText(self._sheet_bridges.get(self._current_sheet, ''))
        self.bridges_edit.blockSignals(False)

    def _save_current_text(self):
        if self._current_sheet:
            self._sheet_bridges[self._current_sheet] = self.bridges_edit.toPlainText()

    def _add_sheet(self):
        name, ok = QInputDialog.getText(self, '新增工作表', '工作表名稱（例：斗六待維修橋梁總表）：')
        name = name.strip()[:31]
        if not ok or not name:
            return
        if name in self._sheet_bridges:
            QMessageBox.information(self, '新增工作表', f'工作表「{name}」已存在。')
            return
        self._sheet_order.append(name)
        self._sheet_bridges[name] = ''
        self._refresh_sheet_list(select=len(self._sheet_order) - 1)

    def _rename_sheet(self):
        row = self.sheet_list.currentRow()
        if not (0 <= row < len(self._sheet_order)):
            return
        old = self._sheet_order[row]
        new_name, ok = QInputDialog.getText(self, '重新命名工作表', '新的工作表名稱：', text=old)
        new_name = new_name.strip()[:31]
        if not ok or not new_name or new_name == old:
            return
        if new_name in self._sheet_bridges:
            QMessageBox.information(self, '重新命名', f'工作表「{new_name}」已存在。')
            return
        self._sheet_order[row] = new_name
        self._sheet_bridges[new_name] = self._sheet_bridges.pop(old, '')
        self._current_sheet = new_name
        self._refresh_sheet_list(select=row)

    def _delete_sheet(self):
        if len(self._sheet_order) <= 1:
            QMessageBox.information(self, '刪除工作表', '至少須保留一張工作表。')
            return
        row = self.sheet_list.currentRow()
        if not (0 <= row < len(self._sheet_order)):
            return
        old = self._sheet_order.pop(row)
        self._sheet_bridges.pop(old, None)
        self._refresh_sheet_list(select=max(0, row - 1))

    def _import_names(self):
        path, _ = QFileDialog.getOpenFileName(
            self, '匯入橋梁名稱清單', self._default_dir, '表格檔 (*.xlsx *.xlsm *.csv *.txt);;所有檔案 (*.*)',
        )
        if not path:
            return
        p = Path(path)
        names: list[str] = []
        try:
            if p.suffix.lower() in ('.xlsx', '.xlsm'):
                wb = load_workbook(p, data_only=True, read_only=True)
                try:
                    ws = wb.active
                    rows = list(ws.iter_rows(values_only=True))
                finally:
                    wb.close()
                if rows:
                    cols = repair_list.column_map(rows[0])
                    name_col = cols.get('name', 1) - 1
                    start = 1 if 'name' in cols else 0
                    for r in rows[start:]:
                        if name_col < len(r) and r[name_col] not in (None, ''):
                            names.append(str(r[name_col]).strip())
            elif p.suffix.lower() == '.csv':
                text = p.read_text(encoding='utf-8-sig', errors='replace')
                rows = list(csv.reader(text.splitlines()))
                if rows:
                    cols = repair_list.column_map(rows[0])
                    name_col = cols.get('name', 1) - 1
                    start = 1 if 'name' in cols else 0
                    for r in rows[start:]:
                        if name_col < len(r) and str(r[name_col]).strip():
                            names.append(str(r[name_col]).strip())
            else:
                names = [line.strip() for line in p.read_text(encoding='utf-8-sig', errors='replace').splitlines() if line.strip()]
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, '匯入失敗', str(exc))
            return
        if not names:
            QMessageBox.information(self, '匯入橋名', '檔案中找不到可匯入的橋梁名稱。')
            return
        existing = self.bridges_edit.toPlainText().strip()
        combined = (existing + '\n' if existing else '') + '\n'.join(names)
        self.bridges_edit.setPlainText(combined)

    def _pick_output(self):
        target, _ = QFileDialog.getSaveFileName(
            self, '選擇新建總表存檔位置', self.path_edit.text().strip() or self._default_dir, 'Excel (*.xlsx)',
        )
        if target:
            if not target.lower().endswith('.xlsx'):
                target += '.xlsx'
            self.path_edit.setText(target)

    def _create(self):
        out = self.path_edit.text().strip()
        if not out:
            QMessageBox.information(self, '新建總表', '請指定存檔位置。')
            return
        dest = Path(out)
        if dest.suffix.lower() != '.xlsx':
            dest = dest.with_suffix('.xlsx')
        if dest.exists() and QMessageBox.question(
            self, '覆蓋確認', f'檔案已存在：\n{dest}\n\n確定要覆蓋重建嗎？',
        ) != QMessageBox.StandardButton.Yes:
            return
        specs = []
        for sname in self._sheet_order:
            raw = self._sheet_bridges.get(sname, '')
            bridges = [line.strip() for line in raw.splitlines() if line.strip()]
            specs.append((sname, bridges))
        try:
            self.created_path = repair_list.create_workbook(dest, specs)
        except (OSError, repair_list.RepairListError) as exc:
            QMessageBox.warning(self, '建立總表失敗', str(exc))
            return
        self.accept()
