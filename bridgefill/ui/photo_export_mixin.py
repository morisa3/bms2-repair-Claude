"""④ 上傳基本照片與 ⑤ 比對資料輸出／下橋路徑 Mixin。"""
import json
import shutil
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
    QSizePolicy, QVBoxLayout,
)

from ..core import access as access_mod, bridge_list
from ..core.bridge_photos import (
    BUILT_IN, CUSTOM, CUSTOM_KINDS, VERSIONS, PhotoPlan, government, match_year_photos_to_slots, parse_photo_list,
    photo_list_url, rename_plan, rename_plan_from_slots, save_custom, title_key, year_photos,
)
from ..core.fill import FillLog, fill_log_path
from ..core.google_sync import GoogleSyncError
from ..core.matching import match_scans_fuzzy
from ..core.manual import apply_manual
from ..core.opinion import height_text, heights
from ..core.report import report_name, write_report
from ..core.review import Review
from ..site.pages import parse_basic_data
from ..site.scan import basic_urls, inventory_id
from ..site.session import LOGIN_URL
from . import theme
from .fetcher import FetchError, SessionExpiredError
from .filler import FillError, SiteFiller
from .progress_ui import BusyProgressDialog, run_with_progress
from .review_card import WheelSafeCombo
from .ui_constants import is_bridge_id, run_bg


class _AutoHideLabel(QLabel):
    """內容空白時自動隱藏，避免卡片底部留下多餘空白。"""

    def __init__(self, text='', parent=None):
        super().__init__(text, parent)
        self.setVisible(bool(str(text or '').strip()))

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(str(text or '').strip()))


class PhotoExportMixin:
    def build_access_box(self):
        """⑤ 區塊一：下橋路徑與輔助設備（可獨立選橋並單獨寫入總表，或整合目前掃描橋梁隨比對輸出）。"""
        box = QGroupBox('一、下橋路徑與輔助設備（可單獨操作並寫入總表，或隨下方比對資料一併輸出）')
        outer = QVBoxLayout(box)
        outer.setContentsMargins(10, 9, 10, 6)
        outer.setSpacing(6)

        # ── 第 1 列：目標橋梁（獨立選橋／切回掃描橋）＋總表讀寫按鈕 ──
        self.access_pick_btn = QPushButton('從總表選橋…')
        self.access_pick_btn.setToolTip('不需掃描：直接從本機 Excel 或 Google 橋梁總表選擇橋梁填寫下橋路徑')
        self.access_pick_btn.clicked.connect(self.access_choose_from_list)
        self.access_bridge_label = QLabel('尚未選擇橋梁（掃描後自動帶入，或按「從總表選橋…」獨立編輯）')
        self.access_bridge_label.setStyleSheet('font-weight:bold; color:#1f2937;')
        self.access_bridge_label.setWordWrap(True)
        self.access_back_btn = QPushButton('切回掃描橋')
        self.access_back_btn.setToolTip('切回目前掃描中的橋梁')
        self.access_back_btn.clicked.connect(self.access_reset_to_scanned)
        self.access_back_btn.hide()
        self.access_read_btn = QPushButton('從總表讀取')
        self.access_read_btn.setToolTip('從本機 Excel 或 Google 橋梁總表讀取這座橋已填的下橋路徑與輔助設備')
        self.access_read_btn.clicked.connect(lambda: self.load_access_from_list(ask=True))
        self.access_write_btn = QPushButton('單獨寫入總表')
        self.access_write_btn.setToolTip('只將這座橋的「下橋路徑(ABCD)」與「輔助設備(A/B)」直接寫入本機 Excel 或 Google 橋梁總表，不影響其他欄位')
        self.access_write_btn.clicked.connect(self.write_access_to_list)
        theme.send(self.access_write_btn)
        for btn in (self.access_pick_btn, self.access_back_btn, self.access_read_btn, self.access_write_btn):
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        head_row = QHBoxLayout()
        head_row.setSpacing(6)
        head_row.addWidget(QLabel('目標橋梁'))
        head_row.addWidget(self.access_pick_btn)
        head_row.addWidget(self.access_bridge_label, 1)
        head_row.addWidget(self.access_back_btn)
        head_row.addWidget(self.access_read_btn)
        head_row.addWidget(self.access_write_btn)
        outer.addLayout(head_row)

        # ── 第 2 區：ABCD 等級選擇 ＋ 內嵌 ABCD 判定標準說明卡 ──
        self.access_level = QButtonGroup(box)
        levels = QHBoxLayout()
        levels.setSpacing(12)
        levels.addWidget(QLabel('<b>下橋等級</b>'))
        for index, level in enumerate(('',) + access_mod.LEVELS):
            label_txt = level if level == access_mod.UNKNOWN_LEVEL else (f'{level} 級' if level else '未設定')
            button = QRadioButton(label_txt)
            button.setToolTip(access_mod.LEVEL_NAMES.get(level, '尚未設定下橋路徑'))
            self.access_level.addButton(button, index)
            levels.addWidget(button)
        levels.addStretch()
        self.access_level.button(0).setChecked(True)
        outer.addLayout(levels)

        guide = QFrame()
        guide.setObjectName('BasicBar')
        g_lay = QGridLayout(guide)
        g_lay.setContentsMargins(10, 6, 10, 6)
        g_lay.setHorizontalSpacing(14)
        g_lay.setVerticalSpacing(3)
        self.access_guide_labels = {}
        short_desc = (
            ('A', 'A 級（間接檢測）', '須配合無人飛行器（空拍機）、水下攝影機等'),
            ('B', 'B 級（直接檢測）', '須搭載橋檢車、高空作業車或工作船'),
            ('C', 'C 級（直接檢測）', '須搭設移動梯（一～三截梯）到達橋下'),
            ('D', 'D 級（直接檢測）', '檢測人員可徒步或經既有檢修梯到達橋下'),
        )
        for idx, (lv, head, desc) in enumerate(short_desc):
            lbl = QLabel(f'<b>{head}</b>：{desc}')
            lbl.setWordWrap(True)
            lbl.setStyleSheet('color:#475569; font-size:8.5pt;')
            g_lay.addWidget(lbl, idx // 2, idx % 2)
            self.access_guide_labels[lv] = (lbl, head, desc)
        unk_lbl = QLabel(f'<b>未知（委外代檢核）</b>：自動填入「{access_mod.UNKNOWN_TEXT}」')
        unk_lbl.setWordWrap(True)
        unk_lbl.setStyleSheet('color:#475569; font-size:8.5pt;')
        g_lay.addWidget(unk_lbl, 2, 0, 1, 2)
        self.access_guide_labels[access_mod.UNKNOWN_LEVEL] = (
            unk_lbl, '未知（委外代檢核）', f'自動填入「{access_mod.UNKNOWN_TEXT}」',
        )
        outer.addWidget(guide)

        # ── 第 3 區：依等級動態顯示的細項選項 ──
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.access_positions = {p: QCheckBox(p) for p in access_mod.POSITIONS}
        where = QHBoxLayout()
        where.setSpacing(10)
        for widget in self.access_positions.values():
            where.addWidget(widget)
        where.addStretch()
        self.access_method = WheelSafeCombo()
        self.access_method.setMinimumWidth(160)
        self.access_water = {w: QCheckBox(w) for w in access_mod.WATER}
        water = QHBoxLayout()
        water.setSpacing(10)
        water.addWidget(QLabel('水深需要'))
        for widget in self.access_water.values():
            water.addWidget(widget)
        water.addStretch()
        self.access_equipment = {e: QCheckBox(e) for names in access_mod.EQUIPMENT.values() for e in names}
        equipment = QHBoxLayout()
        equipment.setSpacing(10)
        for widget in self.access_equipment.values():
            equipment.addWidget(widget)
        equipment.addStretch()
        self.access_note = QLineEdit()
        self.access_note.setPlaceholderText('補充備註（有填寫時將同步寫入「其他檢測特殊情形」，例：水深無法檢測、上下游有爬梯）')
        self.access_rows = {}
        rows = (('下橋位置', where), ('下橋方式', self.access_method), ('水深裝備', water),
                ('需用設備', equipment), ('補充備註', self.access_note))
        for row, (label, item) in enumerate(rows):
            title = QLabel(label)
            title.setMinimumWidth(62)
            grid.addWidget(title, row, 0)
            if isinstance(item, QHBoxLayout):
                grid.addLayout(item, row, 1)
            else:
                grid.addWidget(item, row, 1)
            self.access_rows[label] = (title, item)
        grid.setColumnStretch(1, 1)
        outer.addLayout(grid)

        # ── 第 4 區：總表兩格結果預覽（可手改；依字數比例 7 : 3 配置寬度） ──
        preview = QHBoxLayout()
        preview.setSpacing(10)
        left_p = QVBoxLayout()
        left_p.setSpacing(3)
        left_p.addWidget(QLabel('<b>下橋路徑(ABCD)</b> <span style="color:#64748b; font-size:8.5pt;">（依上方選項自動組合，可直接微調）</span>'))
        self.access_path_edit = QPlainTextEdit()
        self.access_path_edit.setFixedHeight(72)
        self.access_path_edit.setPlaceholderText('選擇等級與細項後自動產生，亦可直接輸入…')
        left_p.addWidget(self.access_path_edit)

        right_p = QVBoxLayout()
        right_p.setSpacing(3)
        right_p.addWidget(QLabel('<b>輔助設備(A/B)</b> <span style="color:#64748b; font-size:8.5pt;">（僅 A／B 級）</span>'))
        self.access_aux_edit = QPlainTextEdit()
        self.access_aux_edit.setFixedHeight(72)
        self.access_aux_edit.setPlaceholderText('C／D 級留空')
        right_p.addWidget(self.access_aux_edit)

        preview.addLayout(left_p, 7)
        preview.addLayout(right_p, 3)
        outer.addLayout(preview)

        self.access_status = _AutoHideLabel('')
        self.access_status.setWordWrap(True)
        outer.addWidget(self.access_status)

        self.access_loading = False
        self.access_level.idClicked.connect(lambda _id: self.access_level_changed())
        for widget in [*self.access_positions.values(), *self.access_water.values(), *self.access_equipment.values()]:
            widget.toggled.connect(lambda _on: self.access_changed())
        self.access_method.currentTextChanged.connect(lambda _t: self.access_changed())
        self.access_note.textChanged.connect(lambda _t: (self.access_changed(), self.refresh_export_custom_option() if hasattr(self, 'refresh_export_custom_option') else None))
        for edit in (self.access_path_edit, self.access_aux_edit):
            edit.textChanged.connect(self.access_text_edited)
        self.access_level_changed(save=False)
        self._refresh_access_bridge_label()
        return box

    def _effective_access_bridge(self):
        """目前下橋路徑區塊正在編輯的目標橋梁（獨立選橋優先，否則為目前掃描橋）。"""
        if getattr(self, 'access_bridge', None):
            return self.access_bridge
        if self.review.bridge:
            return {
                'name': self.review.bridge,
                'inventory': self.inventory or '',
                'code': (self.current_header or {}).get('橋梁編號', ''),
                'sheet': '',
                'date': self.review.current_date or '',
                'standalone': False,
            }
        return None

    def _refresh_access_bridge_label(self):
        if not hasattr(self, 'access_bridge_label'):
            return
        info = self._effective_access_bridge()
        if not info:
            self.access_bridge_label.setText('尚未選擇橋梁（掃描後自動帶入，或按「從總表選橋…」獨立編輯）')
            self.access_bridge_label.setStyleSheet('font-weight:bold; color:#64748b;')
            self.access_back_btn.setVisible(False)
            self.access_write_btn.setEnabled(False)
            self.access_read_btn.setEnabled(False)
            return
        inv = info.get('inventory') or '—'
        tag = '獨立編輯' if info.get('standalone') else '目前掃描橋'
        sheet_part = f"（{info['sheet']}）" if info.get('sheet') else ''
        self.access_bridge_label.setText(f"{info.get('name', '')}{sheet_part}｜ID {inv}（{tag}）")
        self.access_bridge_label.setStyleSheet(
            'font-weight:bold; color:#00549e;' if info.get('standalone') else 'font-weight:bold; color:#1f2937;'
        )
        self.access_back_btn.setVisible(bool(info.get('standalone') and self.review.bridge))
        self.access_write_btn.setEnabled(True)
        self.access_read_btn.setEnabled(True)

    def access_choose_from_list(self):
        """⑤ 下橋路徑獨立模式：從本機 Excel 或 Google 試算表挑選橋梁並載入下橋路徑。"""
        if self.busy:
            return
        picked = self.pick_from_bridge_list(self, single=True, title='從橋梁總表選擇橋梁（⑤ 下橋路徑）')
        if not picked:
            return
        entry = picked[0]
        if len(picked) > 1:
            self.log(f"下橋路徑從總表選橋：共勾選 {len(picked)} 座，先開啟第一座「{entry['name']}」")
        name = entry.get('name') or ''
        inv = str(entry.get('inventory_id') or '').strip()
        same_scanned = bool(self.review.bridge and (
            (inv and inv == str(self.inventory or '').strip()) or (name and name == self.review.bridge)
        ))
        self.access_bridge = {
            'name': name,
            'inventory': inv,
            'code': str(entry.get('code') or '').strip(),
            'sheet': str(entry.get('sheet') or '').strip(),
            'date': self.review.current_date if same_scanned else '',
            'standalone': not same_scanned,
        }
        self._refresh_access_bridge_label()
        self.access_status.setText('')
        # 依序嘗試：本機暫存 → 總表現有值 → 空白
        saved = access_mod.load(self.review_dir, name, self.access_bridge['date'])
        if saved is None and self.access_bridge['date']:
            saved = access_mod.load(self.review_dir, name, '')
        if saved is not None:
            dt = self.access_bridge['date'] if access_mod.load(self.review_dir, name, self.access_bridge['date']) else ''
            p_txt, a_txt = access_mod.saved_texts(self.review_dir, name, dt)
            self.show_access(saved, p_txt, a_txt)
            self.access_status.setText(f'已載入本機暫存紀錄：{name}')
            self.access_status.setStyleSheet('color:#00549e;')
        elif not self.load_access_from_list(ask=False):
            self.show_access(access_mod.Access())
            self.access_status.setText(f'已選擇「{name}」（總表目前尚未填寫下橋路徑）')
            self.access_status.setStyleSheet('color:#64748b;')
        if hasattr(self, 'load_custom_for_access'):
            self.load_custom_for_access()
        theme.show_toast(self, f'✓ 下橋路徑目標已切換：{name}', kind='info')

    def access_reset_to_scanned(self):
        """切回目前掃描中的橋梁。"""
        self.access_bridge = None
        self.access_status.setText('')
        self.load_access()

    def access_value(self):
        level = ('',) + access_mod.LEVELS
        return access_mod.Access(level[max(self.access_level.checkedId(), 0)],
                                 [p for p, w in self.access_positions.items() if w.isChecked()],
                                 self.access_method.currentText() if self.access_method.isEnabled() else '',
                                 [w for w, b in self.access_water.items() if b.isChecked()],
                                 [e for e, b in self.access_equipment.items()
                                  if b.isChecked() and e in access_mod.EQUIPMENT.get(level[max(self.access_level.checkedId(), 0)], ())],
                                 self.access_note.text())

    def access_level_changed(self, save=True):
        """依等級顯示對應選項並反藍標示目前選中的 ABCD 說明。"""
        level = (('',) + access_mod.LEVELS)[max(self.access_level.checkedId(), 0)]
        self.access_loading = True
        current = self.access_method.currentText()
        self.access_method.clear()
        self.access_method.addItems(access_mod.METHODS.get(level, ()))
        if current in access_mod.METHODS.get(level, ()):
            self.access_method.setCurrentText(current)
        self.access_loading = False
        ground = level in ('C', 'D')
        for label in ('下橋位置', '下橋方式', '水深裝備'):
            for widget in self.access_rows[label]:
                self.set_access_row_visible(widget, ground)
        for widget in self.access_rows['需用設備']:
            self.set_access_row_visible(widget, level in access_mod.EQUIPMENT)
        for name, box in self.access_equipment.items():
            box.setVisible(name in access_mod.EQUIPMENT.get(level, ()))
            if name not in access_mod.EQUIPMENT.get(level, ()):
                box.setChecked(False)
        self.access_method.setEnabled(ground)
        for lv, (lbl, head, desc) in getattr(self, 'access_guide_labels', {}).items():
            if lv == level:
                lbl.setStyleSheet('color:#00549e; background:#e3f0ff; border-radius:4px; padding:1px 4px; font-size:8.5pt;')
            else:
                lbl.setStyleSheet('color:#475569; padding:1px 4px; font-size:8.5pt;')
        if save:
            self.access_changed()

    @staticmethod
    def set_access_row_visible(item, visible):
        if isinstance(item, QHBoxLayout):
            for i in range(item.count()):
                widget = item.itemAt(i).widget()
                if widget is not None:
                    widget.setVisible(visible)
        else:
            item.setVisible(visible)

    def access_changed(self):
        """選項改變：重新組合兩格文字並存檔，同時保留使用者先前直接寫在文字框內的自定義說明。"""
        if self.access_loading:
            return
        value = self.access_value()
        new_auto_path = access_mod.path_text(value)
        new_auto_aux = access_mod.aux_text(value)
        prev_path = self.access_path_edit.toPlainText()
        prev_aux = self.access_aux_edit.toPlainText()
        prev_auto_path = getattr(self, '_last_auto_access_path', '')
        prev_auto_aux = getattr(self, '_last_auto_access_aux', '')
        merged_path = access_mod.merge_manual_edits(prev_path, prev_auto_path, new_auto_path)
        merged_aux = access_mod.merge_manual_edits(prev_aux, prev_auto_aux, new_auto_aux) if new_auto_aux else ''
        self._last_auto_access_path = new_auto_path
        self._last_auto_access_aux = new_auto_aux
        self.access_loading = True
        self.access_path_edit.setPlainText(merged_path)
        self.access_aux_edit.setPlainText(merged_aux)
        self.access_loading = False
        self.save_access()

    def access_text_edited(self):
        if not self.access_loading:
            self.save_access()                             # 文字框手動修改：以手動文字為準

    def save_access(self):
        info = self._effective_access_bridge()
        if not info or not info.get('name'):
            return
        access_mod.save(self.review_dir, info['name'], info.get('date', ''), self.access_value(),
                        self.access_path_edit.toPlainText().strip(), self.access_aux_edit.toPlainText().strip())

    def show_access(self, value, path='', aux=''):
        """把選項帶入畫面（不存檔）；path、aux 為實際輸出的文字（手動改過的以存檔文字為準）。"""
        self.access_loading = True
        levels = ('',) + access_mod.LEVELS
        self.access_level.button(levels.index(value.level) if value.level in levels else 0).setChecked(True)
        self.access_loading = False
        self.access_level_changed(save=False)
        self.access_loading = True
        for name, box in self.access_positions.items():
            box.setChecked(name in value.positions)
        if value.method:
            self.access_method.setCurrentText(value.method)
        for name, box in self.access_water.items():
            box.setChecked(name in value.water)
        for name, box in self.access_equipment.items():
            box.setChecked(name in value.equipment)
        self.access_note.setText(value.note)
        self._last_auto_access_path = access_mod.path_text(value)
        self._last_auto_access_aux = access_mod.aux_text(value)
        self.access_path_edit.setPlainText(path or self._last_auto_access_path)
        self.access_aux_edit.setPlainText(aux if path else self._last_auto_access_aux)
        self.access_loading = False

    def load_access(self):
        """開啟橋梁時：自動對齊目前掃描橋，依序讀取本機存檔（含未掃描前獨立存檔）→ 橋梁總表 → 未設定。"""
        self.access_bridge = None
        self._refresh_access_bridge_label()
        bridge, date = self.review.bridge, self.review.current_date
        if not bridge:
            self.show_access(access_mod.Access())
            return
        saved = access_mod.load(self.review_dir, bridge, date)
        if saved is not None:
            path, aux = access_mod.saved_texts(self.review_dir, bridge, date)
            self.show_access(saved, path, aux)
            return
        standalone_saved = access_mod.load(self.review_dir, bridge, '')
        if standalone_saved is not None:
            path, aux = access_mod.saved_texts(self.review_dir, bridge, '')
            self.show_access(standalone_saved, path, aux)
            return
        if not self.load_access_from_list(ask=False):
            self.show_access(access_mod.Access())
        if hasattr(self, 'load_custom_for_access'):
            self.load_custom_for_access()

    def load_access_from_list(self, ask=False):
        """從橋梁總表（本機 Excel 或 Google 試算表）讀取目標橋梁的下橋路徑與輔助設備帶入選項。"""
        info = self._effective_access_bridge()
        if not info:
            if ask:
                QMessageBox.information(self, '從總表讀取', '請先掃描橋梁，或按「從總表選橋…」選擇目標橋梁。')
            return False
        inv, code, name, sheet_name = info.get('inventory', ''), info.get('code', ''), info.get('name', ''), info.get('sheet', '')
        found = None
        if self.list_is_google():
            client = self.google_client()
            if client is not None:
                try:
                    if ask:
                        data = run_with_progress(
                            self, '從總表讀取下橋路徑', f'正在從 Google 試算表讀取「{name or inv}」的下橋路徑…',
                            client.list_bridges, sheet=sheet_name,
                            detail='請稍候，完成後將自動帶入選項',
                        )
                    else:
                        data = run_bg(client.list_bridges, sheet=sheet_name)
                    for item in data.get('bridges') or []:
                        if (inv and bridge_list.same_value(item.get('id', ''), inv)) \
                                or (code and bridge_list.same_value(item.get('code', ''), code)) \
                                or (name and bridge_list.same_value(item.get('name', ''), name)):
                            found = (str(item.get('access_path') or '').strip(), str(item.get('access_aux') or '').strip())
                            break
                except GoogleSyncError as error:
                    if ask:
                        QMessageBox.warning(self, '從 Google 試算表讀取', str(error))
                    return False
        else:
            path = self.list_path()
            if path and path.is_file():
                try:
                    book = bridge_list.open_book(path)
                    sheet, row, heads = bridge_list.find_row(book, inv, code, name, only=sheet_name or None)
                    if sheet is not None:
                        cols = [heads.get(bridge_list.key(bridge_list.COLUMNS[k])) for k in ('path', 'aux')]
                        found = tuple(str(sheet.cell(row, c).value or '').strip() if c else '' for c in cols)
                except bridge_list.ListError:
                    found = None
        if not found or not any(found):
            if ask:
                QMessageBox.information(self, '從橋梁總表讀取', f'總表中「{name or inv}」尚未填寫下橋路徑或輔助設備（或尚未設定總表）。')
            return False
        self.show_access(access_mod.parse(*found), *found)
        self.save_access()
        first_line = found[0].splitlines()[0] if found[0] else ''
        self.log(f'下橋路徑：從橋梁總表讀取「{name or inv}」{first_line}')
        if hasattr(self, 'access_status'):
            self.access_status.setText(f'✓ 已從總表讀取「{name or inv}」的下橋路徑與輔助設備')
            self.access_status.setStyleSheet('color:#00549e;')
        return True

    def write_access_to_list(self):
        """將目前目標橋梁的「下橋路徑(ABCD)」與「輔助設備(A/B)」單獨寫入本機 Excel 或 Google 橋梁總表。"""
        if self.busy:
            return False
        info = self._effective_access_bridge()
        if not info or not (info.get('name') or info.get('inventory')):
            QMessageBox.information(self, '單獨寫入總表', '請先掃描橋梁，或按「從總表選橋…」選擇要寫入的橋梁。')
            return False
        path_txt, aux_txt = self.access_texts()
        extra_fields = dict(self.export_custom_values_map()) if hasattr(self, 'export_custom_values_map') else {}
        note_txt = self.access_note.text().strip() if hasattr(self, 'access_note') else ''
        if note_txt:
            extra_fields[bridge_list.COLUMNS['special_note']] = note_txt
        if not path_txt and not aux_txt and not extra_fields:
            ans = QMessageBox.question(
                self, '單獨寫入總表',
                f"「{info.get('name') or info.get('inventory')}」目前下橋路徑與自訂項目皆為空白，確定要清空總表下橋路徑這兩格嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False
        self.save_access()
        if hasattr(self, 'save_custom_for_access'):
            self.save_custom_for_access()
        inv, code, name, sheet_name = info.get('inventory', ''), info.get('code', ''), info.get('name', ''), info.get('sheet', '')
        if self.list_is_google():
            client = self.google_client()
            if client is None:
                QMessageBox.information(self, '單獨寫入總表', '目前設定為 Google 試算表模式，請先至「⑥ 橋梁總表」設定雲端連線。')
                return False
            self.set_busy(True)
            try:
                report = run_with_progress(
                    self, '單獨寫入 Google 試算表', f'正在將「{name or inv}」的下橋路徑與自訂項目寫入雲端…',
                    client.sync_access_only, inv, name, path_txt, aux_txt,
                    code=code, sheet=sheet_name, extra_fields=extra_fields,
                    detail='透過 Apps Script 單列更新，請稍候',
                )
            except GoogleSyncError as error:
                self.log(f'下橋路徑寫入 Google 試算表失敗：{error}')
                QMessageBox.warning(self, '單獨寫入總表', str(error))
                return False
            finally:
                self.set_busy(False)
            summary = '；'.join(report)
            self.log(f'下橋路徑／自訂項目單獨寫入 Google 試算表：{summary}')
            self.access_status.setText(f'✓ 已寫入 Google 試算表：{summary}')
            self.access_status.setStyleSheet('color:#1b5e20; font-weight:bold;')
            theme.show_toast(self, f'✓ 已寫入下橋路徑與自訂項目至 Google 試算表（{name or inv}）')
            return True

        list_file = self.list_path()
        if list_file is None or not list_file.is_file():
            QMessageBox.information(self, '單獨寫入總表', '尚未選擇本機 Excel 橋梁總表檔，請先至「⑥ 橋梁總表」選擇總表。')
            return False
        self.set_busy(True)
        try:
            summary = run_with_progress(
                self, '單獨寫入本機總表', f'正在將「{name or inv}」的下橋路徑寫入 {list_file.name}…',
                bridge_list.write_access_only,
                list_file, inv, code, name, path_txt, aux_txt,
                only=sheet_name or None, backup_dir=self.review_dir.parent / 'backup',
                extra_fields=extra_fields,
                detail='寫入前會自動備份，請稍候',
            )
        except bridge_list.ListError as error:
            self.log(f'下橋路徑寫入 Excel 總表失敗：{error}')
            QMessageBox.warning(self, '單獨寫入總表', str(error))
            return False
        finally:
            self.set_busy(False)
        self.log(f'下橋路徑單獨寫入 Excel 總表：{summary}')
        self.access_status.setText(f'✓ 已寫入本機總表：{summary}')
        self.access_status.setStyleSheet('color:#1b5e20; font-weight:bold;')
        theme.show_toast(self, f'✓ 已單獨寫入下橋路徑至總表（{name or inv}）')
        return True

    def access_texts(self):
        """目前畫面上「下橋路徑與輔助設備」的 (下橋路徑, 輔助設備) 文字。"""
        return self.access_path_edit.toPlainText().strip(), self.access_aux_edit.toPlainText().strip()

    def export_access_texts(self):
        """匯出比對 Excel 時使用的 (下橋路徑, 輔助設備)：若上方正在獨立編輯他橋，則取目前掃描橋的存檔文字。"""
        if getattr(self, 'access_bridge', None) and self.access_bridge.get('standalone'):
            p_txt, a_txt = access_mod.saved_texts(self.review_dir, self.review.bridge, self.review.current_date)
            if not p_txt and not a_txt:
                p_txt, a_txt = access_mod.saved_texts(self.review_dir, self.review.bridge, '')
            return p_txt, a_txt
        return self.access_texts()

    def export_report(self):
        """⑤ 區塊二：把前後期配對與審查結果輸出成 Excel，存到判讀結果資料夾。回傳路徑。
        若已開啟「認可已完成（跳過①②）」：
        - 改採「最大化模糊比對」以網站現值自動配對輸出（仍產出前後期總表、U值變化、新增／漏建劣化供自行核對）；
        - 不自動執行「比對資料輸出後自動同步總表」，避免未核對結果直接覆寫總表。"""
        if not self.pairs:
            QMessageBox.information(self, '比對資料輸出', '請先輸入橋名按「開始」完成掃描與配對。')
            return None
        target = self.output_dir / report_name(self.review.bridge, self.review.current_date)
        extra_sheets = {k for k in ('U值增減', '新增劣化', '未建（漏建）劣化')
                        if k in self.export_options and self.export_options[k].isChecked()}
        want_heights = ('淨高' not in self.export_options) or self.export_options['淨高'].isChecked()
        want_access = ('下橋路徑' not in self.export_options) or self.export_options['下橋路徑'].isChecked()
        custom_cb = self.export_options.get('其他自訂項目')
        want_custom = bool(custom_cb is not None and not custom_cb.isHidden() and custom_cb.isChecked())
        custom_rows = self.export_custom_sheet_rows() if (want_custom and hasattr(self, 'export_custom_sheet_rows')) else None
        is_skip_fix = 'fix' in (getattr(self.review, 'skipped', {}) or {})

        export_pairs = self.pairs
        export_review = self.review
        export_planned = self.planned_values
        export_title = ''
        if is_skip_fix:
            prior_scan = getattr(self, 'prior_scan', None)
            current_scan = getattr(self, 'current_scan', None)
            if prior_scan is not None and current_scan is not None:
                fuzzy = match_scans_fuzzy(prior_scan, current_scan)
                merged = apply_manual(fuzzy.pairs, self.review.links, self.review.splits)
                export_pairs = sorted(merged, key=lambda p: (self.order.get(p.row, 9999), p.prior is None, p.current is None))
                export_review = Review(self.review.bridge, self.review.current_date, self.review.prior_date)
                export_review.sync(export_pairs)
                export_planned = None     # 未經程式送出修改：以網站實際填寫資料輸出供自行核對
                export_title = f'{self.review.bridge}　前期 {self.review.prior_date} → 本期 {self.review.current_date}（認可模式・最大化模糊比對，請自行核對）'
                self.log('認可模式輸出（最大化模糊比對）：' + '、'.join(f'{k} {v}' for k, v in fuzzy.summary.items()))

        try:
            write_report(export_pairs, target, export_review,
                         title=export_title,
                         sheets=extra_sheets,
                         heights=self.height_rows() if want_heights else None,
                         access=self.export_access_texts() if want_access else None,
                         planned=export_planned,
                         custom_items=custom_rows)
        except PermissionError:
            QMessageBox.warning(self, '比對資料輸出', f'無法寫入 {target.name}，檔案可能正在 Excel 中開啟，請關閉後再試。')
            return None

        # 同步將核對完成資料（比對結果＋淨高＋下橋路徑＋自訂項目）寫入單一完成檔：temp\{縣市}\{鄉鎮}\now-output\{日期}-{橋名}-完成.json
        try:
            done_file = self.save_completed_output(
                export_pairs, export_review,
                heights_rows=self.height_rows() if want_heights else None,
                access_texts=self.export_access_texts() if want_access else None,
                custom_rows=custom_rows,
                excel_target=target,
                is_skip_fix=is_skip_fix,
            )
            if done_file is not None:
                self.log(f'核對完成整合檔：{done_file}')
        except OSError as error:
            self.log(f'核對完成整合檔寫入失敗：{error}')

        # 柔和品質快檢（僅提醒，不阻擋匯出）：U≧3 缺工法／單價為 0、檢測年度不符、淨高墩號重複或數值異常
        from ..core.list_fields import audit_before_sync
        qa_warnings = audit_before_sync(
            export_pairs, export_review, self.current_header,
            current_year=self.this_year() if hasattr(self, 'this_year') else None,
            planned=export_planned,
        )
        for w in qa_warnings:
            self.log(f'⚠ 品質快檢提醒：{w}')

        if is_skip_fix:
            self.export_status.setText(f'✓ 已以「認可模式（最大化模糊比對）」輸出：{target}（未自動同步總表，請核對後視需要至 ⑥ 手動同步）'
                                       + (f'｜⚠ 快檢提醒 {len(qa_warnings)} 項（見紀錄）' if qa_warnings else ''))
            self.export_status.setStyleSheet('color:#8a4500; font-weight:bold;')
            self.log(f'比對資料輸出（認可模式・最大化模糊比對，已略過自動同步總表）：{target}')
        else:
            self.export_status.setText(f'✓ 已輸出：{target}'
                                       + (f'｜⚠ 快檢提醒 {len(qa_warnings)} 項（見紀錄）' if qa_warnings else ''))
            self.export_status.setStyleSheet('color:#8a4500; font-weight:bold;' if qa_warnings else 'color:#1b5e20; font-weight:bold;')
            self.log(f'比對資料輸出：{target}')
            list_ready = (self.list_is_google() and self.google_client() is not None) or \
                (not self.list_is_google() and self.list_path() is not None and self.list_path().is_file())
            if list_ready and self.layout_ratios().get('list_auto', True):
                self.sync_bridge_list(ask=False)            # 比對資料輸出後自動同步橋梁總表（原為意見寫入後）

        auto_open = getattr(self, 'export_auto_open', None)
        if auto_open is not None and auto_open.isChecked() and self.isVisible():
            self.open_results()
            theme.show_toast(
                self,
                '✓ 已以模糊比對輸出 Excel（未自動同步總表）並開啟資料夾' if is_skip_fix else '✓ 已輸出比對 Excel 並開啟判讀結果資料夾',
                kind='info' if is_skip_fix else 'success',
            )
        else:
            theme.show_toast(
                self,
                '✓ 已以模糊比對輸出 Excel（未自動同步總表）' if is_skip_fix else '✓ 已輸出比對 Excel',
                kind='info' if is_skip_fix else 'success',
            )
        return target

    def height_rows(self):
        """比對輸出的淨高資料：檢測員意見（本期、前期）、程式產生的意見草稿、基本資料。"""
        girder = any(p.current is not None and p.current.component == '主梁' for p in self.pairs)
        drafted = self.height_line or heights(self.current_header, self.prior_header, girder)
        basic = self.basic_values_saved()
        return [('檢測員意見中的淨高', height_text(self.current_header.get('檢測員意見', '')),
                 height_text(self.prior_header.get('檢測員意見', '')), '網站上本期／前期意見的淨高'),
                ('程式產生的淨高（意見草稿）', drafted, '', '本期有新值保留，沒有則沿用前期；【m】為待填'),
                ('基本資料：橋下淨高', basic.get('height_below', ''), '', '橋梁基本資料（掃描時讀取）'),
                ('基本資料：橋上淨空', basic.get('height_above', ''), '', '橋梁基本資料（掃描時讀取）')]

    @staticmethod
    def safe_name(name):
        return ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in name)

    def photo_plan_path(self, bridge=None):
        """照片安排檔：掃描過的橋「檢測日期-橋名-照片.json」；只選橋未掃描「橋名-照片.json」。"""
        bridge = bridge or self.photo_bridge or {}
        name = f"{bridge.get('date')}-{bridge.get('name', '')}-照片.json" if bridge.get('date') else \
            f"{bridge.get('name', '')}-照片.json"
        return self.review_dir / self.safe_name(name)

    def read_photo_plan(self, *bridges):
        for bridge in bridges:
            try:
                return PhotoPlan.from_dict(json.loads(self.photo_plan_path(bridge).read_text(encoding='utf-8')))
            except (OSError, ValueError, TypeError):
                continue
        return None

    def load_photo_plan(self, head):
        """掃描或開啟掃描檔後：依基本資料掃描檔的「是否為跨水橋」與上次存的安排建立六格
        （掃描前已用「選擇橋梁」安排過的照片會接續）。"""
        river = self.session_basic(head).get('values', {}).get('river_cross', '')
        agency = head.get('管理機關') or getattr(self, 'agency', '')
        bridge = {'name': head.get('橋梁名稱', ''), 'date': head.get('檢測日期', ''), 'inventory': self.inventory,
                  'agency': agency, 'river_cross': river}
        plan = self.read_photo_plan(bridge, {'name': bridge['name']})
        self.set_photo_bridge(bridge, plan)

    def set_photo_bridge(self, bridge, plan=None):
        prev_inv = (getattr(self, 'photo_bridge', None) or {}).get('inventory')
        if prev_inv and prev_inv != (bridge or {}).get('inventory'):
            self.cleanup_photo_previews(clear_slots=False)
        self.photo_bridge = bridge
        self.photo_panel.set_context(bridge.get('river_cross', ''), bridge.get('date', ''), plan, bridge.get('agency', ''))
        scanned = '' if bridge.get('date') else '（未掃描，只讀基本資料）'
        self.photo_panel.set_bridge(f"{bridge.get('name', '')}｜橋梁系統ID {bridge.get('inventory') or '—'}{scanned}")
        self.update_step_badges()

    def photo_preview_root(self):
        base = getattr(self, 'temp_dir', None) or (self.review_dir.parent / 'temp')
        return Path(base) / 'photo-preview'

    def cleanup_photo_previews(self, clear_slots=True, all_bridges=False):
        """清除網站回讀照片的暫存檔案（修正標題後、換橋或關閉程式時自動呼叫）。"""
        removed = False
        if all_bridges:
            target = self.photo_preview_root()
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
                removed = True
            self._photo_preview_dir = None
        else:
            cur_dir = getattr(self, '_photo_preview_dir', None)
            if cur_dir is not None and Path(cur_dir).exists():
                shutil.rmtree(cur_dir, ignore_errors=True)
                removed = True
            self._photo_preview_dir = None
            root = self.photo_preview_root()
            if root.is_dir():
                try:
                    if not any(root.iterdir()):
                        root.rmdir()
                except OSError:
                    pass
        if clear_slots and hasattr(self, 'photo_panel'):
            self.photo_panel.clear_remote_previews()
        return removed

    def pull_current_photos(self, ask=True):
        """回讀網站照片簿本年度照片至暫存區預覽：
        - 依標題與版本對應放入六格（若網站標題與格子名稱不同，上方標題旁以括號顯示網站原標題）
        - 支援拖曳交換格子位置，再按「修正照片標題…」自動帶入新標題
        - 修正照片標題完成後立即清除暫存檔案。"""
        if self.busy:
            return 0
        bridge = self.photo_bridge or {}
        inventory = bridge.get('inventory') or ''
        if not inventory:
            if ask:
                QMessageBox.information(self, '回讀本期照片', '請先選擇橋梁或完成掃描。')
            return 0
        panel = self.photo_panel
        if not panel.book_photos:
            self.check_photo_book(force=True)
        year = panel.book_year or (bridge.get('date') or '')[:4] or self.this_year()
        matches = match_year_photos_to_slots(panel.plan, panel.book_photos, year)
        if not matches:
            if ask:
                QMessageBox.information(self, '回讀本期照片', f'網站照片簿中沒有 {year} 年的照片可回讀。')
            return 0
        # 過濾掉已有「未上傳本機照片」的格子，保護使用者已拖入的本機檔案
        targets = [
            (idx, photo) for idx, photo in matches
            if photo.get('image_url') and (
                not panel.plan.slots[idx].path
                or panel.plan.slots[idx].is_remote_preview
                or panel.plan.slots[idx].status.startswith(('已上傳', '網站已有'))
            )
        ]
        if not targets:
            if ask:
                QMessageBox.information(self, '回讀本期照片', '本年度照片尚未包含可下載的圖片網址（或六格皆已有尚未上傳的本機照片）。')
            return 0

        self.cleanup_photo_previews(clear_slots=False)
        bname = self.safe_name(bridge.get('name') or f'bridge-{inventory}')
        preview_dir = self.photo_preview_root() / f'{bname}-{inventory}'
        preview_dir.mkdir(parents=True, exist_ok=True)
        self._photo_preview_dir = preview_dir

        loaded = 0
        mismatched = []
        failed = []
        self.set_busy(True)
        try:
            for number, (idx, photo) in enumerate(targets, 1):
                img_url = photo['image_url']
                ext = Path(urlparse(img_url).path).suffix.lower()
                if ext not in ('.jpg', '.jpeg', '.png', '.bmp', '.gif', '.webp'):
                    ext = '.jpg'
                pid = photo.get('id') or f'slot{idx}'
                dest = preview_dir / f'{idx + 1}_{pid}{ext}'
                self.statusBar().showMessage(f"回讀本期照片 {number}／{len(targets)}：{photo.get('title', '')}")
                try:
                    saved = self.fetcher.download_file(img_url, dest)
                except SessionExpiredError as error:
                    self.log(f'回讀本期照片：{error}')
                    if hasattr(self, 'show_site'):
                        self.show_site(True)
                    if hasattr(self, 'view'):
                        self.view.open(LOGIN_URL)
                    if ask:
                        QMessageBox.warning(self, '網站登入已逾時', str(error))
                    break
                except (FetchError, PermissionError, OSError) as error:
                    failed.append(f"{photo.get('title', '')}（{error}）")
                    self.log(f"回讀本期照片「{photo.get('title', '')}」失敗：{error}")
                    continue
                slot = panel.plan.slots[idx]
                slot.path = str(saved)
                slot.date = photo.get('date', '') or slot.date
                slot.note = photo.get('note', '')
                slot.remote_title = photo.get('title', '')
                slot.remote_id = photo.get('id', '')
                slot.is_remote_preview = True
                if not slot.status.startswith(('已上傳', '網站已有')):
                    slot.status = f"網站已有（照片簿 {photo.get('date', '')}）"
                loaded += 1
                if title_key(slot.remote_title) != title_key(slot.title):
                    mismatched.append(f"{slot.title}（{slot.remote_title}）")
        finally:
            self.set_busy(False)

        if loaded == 0:
            self.cleanup_photo_previews(clear_slots=False)
            if ask and failed:
                QMessageBox.warning(self, '回讀本期照片', '無法回讀照片：\n' + '\n'.join(f'・{x}' for x in failed[:6]))
            return 0

        panel.refresh()
        msg = f'✓ 已回讀 {loaded} 張本期照片（暫存預覽）'
        if mismatched:
            msg += f'，其中 {len(mismatched)} 張標題與目標不同（已於上方括號標示）'
        self.log(f'回讀本期照片：{msg}' + (f"：{'、'.join(mismatched)}" if mismatched else ''))
        self.statusBar().showMessage(msg, 10000)
        theme.show_toast(self, msg, kind='info', ms=4000)
        return loaded

    def _apply_photo_bridge_lookup(self, name, inventory_id='', township=''):
        """依橋名／二代系統ID 查詢並讀取基本資料，切換 ④ 基本照片目標橋梁並核對照片簿。"""
        self.set_busy(True)
        try:
            bridge = self.find_bridge(name, inventory_id=inventory_id, township=township)
            if bridge is None:
                return False
            basic = parse_basic_data(self.fetcher.get(basic_urls(bridge.inventory_id)['basic']))
        except (FetchError, PermissionError, ValueError) as error:
            self.log(f'選擇橋梁（照片）：{error}')
            QMessageBox.warning(self, '選擇橋梁', str(error))
            return False
        finally:
            self.set_busy(False)
        same_scan = bool(self.current_header) and self.current_header.get('橋梁名稱') == bridge.name
        info = {'name': bridge.name, 'date': self.current_header.get('檢測日期', '') if same_scan else '',
                'inventory': bridge.inventory_id, 'agency': bridge.agency or '',
                'river_cross': basic.values.get('river_cross', '')}
        self.set_photo_bridge(info, self.read_photo_plan(info, {'name': bridge.name}))
        self.check_photo_book(force=True)
        self.log(f"照片：選擇 {bridge.name}（橋梁系統ID {bridge.inventory_id}，是否為跨水橋＝{info['river_cross'] or '讀不到'}）")
        theme.show_toast(self, f'✓ 已切換照片橋梁：{bridge.name}（ID {bridge.inventory_id}）', kind='info')
        return True

    def photo_choose_bridge(self):
        """④ 選擇橋梁：不必掃描，輸入橋名或二代系統ID（純數字直查）並讀基本資料，就能上傳六張照片。"""
        if self.busy:
            return
        name, ok = QInputDialog.getText(
            self, '選擇橋梁', '輸入橋名或二代系統ID（不需掃描；輸入純數字 ID 直接精準對應）：',
            text=(self.photo_bridge or {}).get('name') or self.bridge_name.text(),
        )
        name = name.strip()
        if not ok or not name:
            return
        inv = name if is_bridge_id(name) else ''
        self._apply_photo_bridge_lookup(name, inventory_id=inv)

    def photo_choose_from_list(self):
        """④ 從橋梁總表選擇橋梁（本機 Excel 或 Google 試算表）：自動帶入二代系統ID與鄉鎮防同名誤判。"""
        if self.busy:
            return
        picked = self.pick_from_bridge_list(self, single=True, title='從橋梁總表選擇橋梁（④ 基本照片）')
        if not picked:
            return
        entry = picked[0]
        if len(picked) > 1:
            self.log(f"照片從總表選橋：共勾選 {len(picked)} 座，先開啟第一座「{entry['name']}」")
        self._apply_photo_bridge_lookup(
            entry.get('name') or entry.get('inventory_id', ''),
            inventory_id=entry.get('inventory_id', ''),
            township=entry.get('sheet', ''),
        )

    def check_photo_book(self, force=False):
        """讀網站照片簿（唯讀）：顯示最新照片日期，本年度已有同標題照片的格子標「網站已有」。
        同一座橋只在選擇橋梁或第一次切到本頁時讀一次（force 重讀）。"""
        bridge = self.photo_bridge or {}
        inventory = bridge.get('inventory') or ''
        if not inventory or self.busy or (not force and bridge.get('book_checked')):
            return
        year = (bridge.get('date') or '')[:4] or self.this_year()
        try:
            photos = parse_photo_list(self.fetcher.get(photo_list_url(inventory)))
        except (FetchError, PermissionError, ValueError) as error:
            self.photo_panel.set_book([], year, str(error))
            return
        bridge['book_checked'] = True
        marked = self.photo_panel.set_book(photos, year)
        if marked:
            self.save_photo_plan()
            self.log(f"照片簿已有 {year} 年的照片，不再上傳：{'、'.join(marked)}")
        self.update_step_badges()
        slots = getattr(self.photo_panel.plan, 'slots', None) or []
        if slots and all(s.status.startswith(('已上傳', '網站已有')) for s in slots) and hasattr(self, 'sync_photo_flag_to_list'):
            self.sync_photo_flag_to_list(bridge)

    def save_photo_plan(self):
        if not self.photo_bridge:
            return
        try:
            from ..core.storage import atomic_write_json
            atomic_write_json(self.photo_plan_path(), self.photo_panel.plan.to_dict(), indent=2, ensure_ascii=False)
        except OSError as error:
            self.log(f'照片安排存檔失敗：{error}')

    def upload_photos(self, ask=True):
        """把放好的照片逐張上傳到網站照片簿；遇到失敗或結果不明立即停止（不重傳）。"""
        if self.busy:
            return False
        bridge = self.photo_bridge or {}
        inventory = bridge.get('inventory') or self.inventory
        if not inventory:
            QMessageBox.information(self, '上傳照片', '還沒有選擇橋梁。請按「選擇橋梁…」輸入橋名（不需掃描），或先掃描本期。')
            return False
        todo = self.photo_panel.selected_slots()[:6]          # 勾選的照片（多選上傳），一次最多六張
        if not todo:
            if ask:
                QMessageBox.information(self, '上傳照片', '請先勾選要上傳的照片（每格左上角「選取」，或按「全選」）。')
            return False
        lines = '\n'.join(f'・{s.title}：{Path(s.path).name}（{s.date}）' for s in todo)
        if ask and QMessageBox.question(self, '上傳照片', f"將上傳 {len(todo)} 張照片到「{bridge.get('name', '')}」的網站照片簿："
                                        f'\n{lines}\n\n照片簿已有同標題的照片會略過；程式不刪除照片。確定上傳？') \
                != QMessageBox.StandardButton.Yes:
            return False
        if self.filler is None:
            self.filler = SiteFiller(self.profile, self, delay_ms=self.fetcher.delay_ms, rewrite=self.fetcher.rewrite)
            self.watch_loading(self.filler.page, '填寫')
        log = FillLog(fill_log_path(self.review_dir, bridge.get('name', ''), bridge.get('date') or '照片'))
        self.set_busy(True)
        url = photo_list_url(inventory)
        self.filler.start_photo_batch()
        prog = BusyProgressDialog(
            self, '上傳基本照片', f'準備上傳 {len(todo)} 張照片至網站照片簿…',
            total=len(todo), detail='逐張上傳並核對標題，請勿關閉視窗',
        ).start()
        try:
            for number, slot in enumerate(todo, 1):
                self.statusBar().showMessage(f'上傳照片 {number}／{len(todo)}：{slot.title}')
                prog.set_step(
                    f'正在上傳第 {number}／{len(todo)} 張：{slot.title}',
                    number - 1, len(todo),
                    detail=f'檔案：{Path(slot.path).name}（{slot.date}）',
                )
                try:
                    message = self.filler.upload_photo(url, slot, log)
                except FillError as error:
                    prog.finish()
                    self.log(f'上傳照片「{slot.title}」失敗：{error}')
                    QMessageBox.warning(self, '上傳照片', f'「{slot.title}」：{error}\n\n已停止，其餘照片未上傳。')
                    return False
                finally:
                    self.photo_panel.refresh()
                    self.save_photo_plan()
                    self.update_step_badges()
                prog.set_step(f'已完成第 {number}／{len(todo)} 張：{slot.title}', number, len(todo))
                self.log(f'上傳照片「{slot.title}」：{message}')
        finally:
            prog.finish()
            self.set_busy(False)
        if self.view.isVisibleTo(self):
            self.view.open(url)
        slots = getattr(self.photo_panel.plan, 'slots', None) or []
        if slots and all(s.status.startswith(('已上傳', '網站已有')) for s in slots) and hasattr(self, 'sync_photo_flag_to_list'):
            self.sync_photo_flag_to_list(bridge)
        theme.show_toast(self, f'✓ 基本照片上傳完成（{len(todo)} 張）')
        return True

    def rename_photo_titles(self, chosen=None):
        """修正照片標題：照片簿本年度照片的標題是其他版本 → 使用者確認對照後逐張修改標題。
        chosen：測試用，直接給 [{id, edit_url, date, old, new}]。回傳 {舊標題: 結果}。"""
        bridge = self.photo_bridge or {}
        inventory = bridge.get('inventory') or ''
        panel = self.photo_panel
        if self.busy or not inventory:
            return {}
        kind = panel.plan.kind or panel.kind.currentText()
        if chosen is not None:
            items = chosen
        else:
            auto_plan = rename_plan_from_slots(panel.plan, panel.book_photos, panel.book_year, kind)
            if not auto_plan:
                # 若自動偵測無異版標題，仍列出本年度全部照片供使用者直接手動修改任一張標題
                auto_plan = [
                    {'id': p.get('id', ''), 'edit_url': p.get('edit_url', ''), 'date': p.get('date', ''),
                     'old': p.get('title', ''), 'new': ''}
                    for p in year_photos(panel.book_photos, panel.book_year)
                    if p.get('edit_url')
                ]
                if not auto_plan:
                    QMessageBox.information(self, '修正照片標題', f'照片簿中尚無 {panel.book_year or self.this_year()} 年的照片可修改標題。')
                    return {}
            items = self.confirm_renames(auto_plan, kind, panel.book_photos, panel.book_year)
        if not items:
            return {}
        if self.filler is None:
            self.filler = SiteFiller(self.profile, self, delay_ms=self.fetcher.delay_ms, rewrite=self.fetcher.rewrite)
            self.watch_loading(self.filler.page, '填寫')
        log = FillLog(fill_log_path(self.review_dir, bridge.get('name', ''), bridge.get('date') or '照片'))
        url = photo_list_url(inventory)
        results = {}
        self.set_busy(True)
        try:
            for number, item in enumerate(items, 1):
                self.statusBar().showMessage(f"修正照片標題 {number}／{len(items)}：{item['old']} → {item['new']}")
                try:
                    results[item['old']] = self.filler.rename_photo(url, item, log)
                except FillError as error:
                    results[item['old']] = f'失敗：{error}'
                    self.log(f"修正照片標題「{item['old']}」→「{item['new']}」失敗：{error}")
                    QMessageBox.warning(self, '修正照片標題', f"「{item['old']}」：{error}\n\n已停止，其餘照片未修改。")
                    break
                self.log(f"修正照片標題「{item['old']}」→「{item['new']}」：{results[item['old']]}")
        finally:
            self.set_busy(False)
        cleaned = self.cleanup_photo_previews(clear_slots=True)
        if cleaned:
            self.log('修正照片標題完成，已自動清除回讀照片暫存資料')
        self.check_photo_book(force=True)
        if results and all(not str(v).startswith('失敗') for v in results.values()):
            theme.show_toast(
                self,
                f'✓ 已完成修正 {len(results)} 張照片標題' + ('並清除暫存照片' if cleaned else ''),
                kind='success',
            )
        return results

    def photo_titles_dialog(self):
        """各縣市政府自訂六張基本照片標題（v4.7 升級版）：
        - 左側列出已自訂縣市（一眼看出已設哪些縣市，點選即切換）；
        - 預設僅列已自訂縣市與雲林縣政府（其餘縣市預設使用通用「跨水橋／陸橋」兩種），需要新增其他縣市可按「＋ 新增縣市…」或直接輸入；
        - 支援「只改其中幾格」（同欄只要填寫任一格，其餘空白格自動沿用灰字預設值，不必重打六格）；
        - 提供「帶入預設」與「刪除此縣市規則（還原預設）」按鈕，中文化儲存／取消按鈕。"""
        custom = {gov: {k: list(v) for k, v in sets.items()} for gov, sets in CUSTOM.items()}
        dialog = QDialog(self)
        dialog.setWindowTitle('各縣市政府基本照片標題設定')

        gov = WheelSafeCombo()
        gov.setEditable(True)
        known = list(dict.fromkeys(['雲林縣政府', *sorted(custom)]))
        gov.addItems(known)
        if self.photo_bridge and self.photo_bridge.get('agency'):
            g = government(self.photo_bridge['agency'])
            if g in known:
                gov.setCurrentText(g)

        saved_list = QListWidget()
        saved_list.setMinimumWidth(185)
        saved_list.setMaximumWidth(220)

        state_lbl = QLabel('')
        state_lbl.setWordWrap(True)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        edits = {}
        fill_btns = {}
        for col, kind in enumerate(CUSTOM_KINDS, 1):
            col_head = QHBoxLayout()
            col_head.setContentsMargins(0, 0, 0, 0)
            col_head.addWidget(QLabel(f'<b>{kind}</b>'))
            col_head.addStretch()
            fb = QPushButton('帶入預設')
            fb.setToolTip(f'把灰字預設標題帶入「{kind}」六格，方便直接修改其中幾格')
            col_head.addWidget(fb)
            fill_btns[kind] = fb
            grid.addLayout(col_head, 0, col)
            for row in range(6):
                edit = QLineEdit()
                edit.setFixedHeight(28)
                grid.addWidget(edit, row + 1, col)
                edits[(kind, row)] = edit
        for row, name in enumerate(('第 1 張（橋頭）', '第 2 張（橋尾）', '第 3 張', '第 4 張', '第 5 張', '第 6 張'), 1):
            lbl = QLabel(name)
            lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            grid.addWidget(lbl, row, 0)

        def defaults(name, kind):
            if kind == '跨水橋':
                return BUILT_IN['雲林縣'] if '雲林' in name else BUILT_IN['跨水橋']
            return BUILT_IN['雲林縣陸橋'] if '雲林' in name else BUILT_IN['陸橋']

        def refresh_saved_list(active_name=''):
            saved_list.blockSignals(True)
            saved_list.clear()
            active_norm = government(active_name)
            # 雲林縣政府為內建專屬版本，固定列在清單第一項；其餘只列使用者實際自訂的縣市
            ordered = ['雲林縣政府'] + [g for g in sorted(custom) if g != '雲林縣政府']
            for gname in ordered:
                if gname in custom:
                    kinds_txt = '、'.join(custom[gname].keys())
                    label = f'★ {gname}\n    已自訂：{kinds_txt}'
                else:
                    label = f'★ {gname}\n    內建專屬：跨水橋、陸橋'
                it = QListWidgetItem(label)
                it.setData(Qt.ItemDataRole.UserRole, gname)
                saved_list.addItem(it)
                if gname == active_norm:
                    saved_list.setCurrentItem(it)
            saved_list.blockSignals(False)

        def update_state(name):
            gname = government(name)
            sets = custom.get(gname) or {}
            if sets:
                state_lbl.setText(f'● 「{gname}」目前有專屬設定（{"、".join(sets)}）')
                state_lbl.setStyleSheet('color:#1b5e20; font-weight:bold;')
                reset_btn.setEnabled(True)
            else:
                base_note = '（內建雲林縣版本）' if '雲林' in gname else '（系統通用預設）'
                state_lbl.setText(f'○ 「{gname or "未指定"}」目前使用預設標題{base_note}；修改任一格即建立專屬規則。')
                state_lbl.setStyleSheet('color:#00549e;')
                reset_btn.setEnabled(False)

        def show(name):
            gname = government(name)
            for kind in CUSTOM_KINDS:
                values = custom.get(gname, {}).get(kind) or ()
                defs = defaults(gname, kind)
                for row in range(6):
                    edits[(kind, row)].setText(values[row] if row < len(values) else '')
                    edits[(kind, row)].setPlaceholderText(defs[row])
            update_state(gname)
            refresh_saved_list(gname)

        def keep(name):
            gname = government(name)
            if not gname:
                return
            sets = {}
            for kind in CUSTOM_KINDS:
                raw = [edits[(kind, r)].text().strip() for r in range(6)]
                if any(raw):
                    defs = defaults(gname, kind)
                    # 只改其中幾格時，其餘空白格自動沿用該欄灰字預設值（不必重打全部六格）
                    sets[kind] = [val or defs[r] for r, val in enumerate(raw)]
            if sets:
                custom[gname] = sets
            else:
                custom.pop(gname, None)

        current = {'name': gov.currentText()}

        def switch(name):
            keep(current['name'])
            current['name'] = name
            show(name)

        def fill_defaults_for(kind):
            gname = government(gov.currentText())
            defs = defaults(gname, kind)
            for row in range(6):
                if not edits[(kind, row)].text().strip():
                    edits[(kind, row)].setText(defs[row])
            keep(gname)
            update_state(gname)
            refresh_saved_list(gname)

        def reset_current():
            gname = government(gov.currentText())
            custom.pop(gname, None)
            show(gname)

        def pick_from_list(item):
            if item is None:
                return
            gname = item.data(Qt.ItemDataRole.UserRole)
            if gname and gname != gov.currentText():
                gov.setCurrentText(gname)

        for kind, fb in fill_btns.items():
            fb.clicked.connect(lambda _=False, k=kind: fill_defaults_for(k))

        def add_new_county():
            name, ok = QInputDialog.getText(dialog, '新增縣市規則', '輸入要自訂標題的縣市政府名稱（例：南投縣政府、嘉義縣政府）：')
            name = government(name.strip()) if ok else ''
            if not name:
                return
            if gov.findText(name) < 0:
                gov.addItem(name)
            gov.setCurrentText(name)

        add_btn = QPushButton('＋ 新增縣市…')
        add_btn.setToolTip('新增其他縣市政府的專屬照片標題規則（未設定的縣市一律沿用預設「跨水橋／陸橋」兩種）')
        add_btn.clicked.connect(add_new_county)

        reset_btn = QPushButton('還原預設')
        reset_btn.setToolTip('刪除此縣市的自訂規則，恢復使用系統預設標題')
        theme.danger(reset_btn)
        reset_btn.clicked.connect(reset_current)

        gov.currentTextChanged.connect(switch)
        saved_list.itemClicked.connect(pick_from_list)
        show(gov.currentText())

        note = QLabel('未自訂的縣市一律維持預設「跨水橋／陸橋」兩種（雲林縣政府已內建專屬版本）。'
                      '需要新增其他縣市可按「＋ 新增縣市…」或直接輸入；同一欄只改其中幾格，其餘空白格自動沿用灰字預設值。')
        note.setWordWrap(True)
        note.setStyleSheet('color:#555;')

        ok_btn = QPushButton('✓ 儲存設定')
        theme.primary(ok_btn)
        cancel_btn = QPushButton('取消')
        ok_btn.clicked.connect(dialog.accept)
        cancel_btn.clicked.connect(dialog.reject)

        left_box = QVBoxLayout()
        left_lbl = QLabel('<b>已自訂縣市清單</b>')
        left_box.addWidget(left_lbl)
        left_box.addWidget(saved_list, 1)

        right_box = QVBoxLayout()
        top = QHBoxLayout()
        top.addWidget(QLabel('<b>縣市政府</b>'))
        top.addWidget(gov, 1)
        top.addWidget(add_btn)
        top.addWidget(reset_btn)
        right_box.addLayout(top)
        right_box.addWidget(state_lbl)
        right_box.addLayout(grid)
        right_box.addWidget(note)
        right_box.addStretch()

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addLayout(left_box)
        body.addLayout(right_box, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(cancel_btn)
        footer.addWidget(ok_btn)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(10)
        layout.addLayout(body, 1)
        layout.addLayout(footer)
        dialog.resize(740, 400)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        keep(gov.currentText())
        saved = save_custom(self.photo_titles_path, custom)
        self.photo_panel.refresh_kinds()
        self.log('照片標題（各縣市政府）：' + ('、'.join(f"{g}（{'、'.join(s)}）" for g, s in saved.items()) or '全部使用預設'))
        theme.show_toast(self, '✓ 已儲存各縣市政府照片標題設定')
        return saved

    def confirm_renames(self, plan, kind, photos, year):
        """確認視窗：每張一列（拍照日期｜目前標題｜改成 ▼，可改選或選「不修改」），新標題不能重複、不能和照片簿已有的同標題。
        回傳要修改的 [{id, edit_url, date, old, new}]；取消回傳 []。"""
        if not plan:
            return []
        names = list(VERSIONS.get(kind, ()))
        keep = {p['title'] for p in year_photos(photos, year)} - {i['old'] for i in plan}
        dialog = QDialog(self)
        dialog.setWindowTitle('修正照片標題')
        grid = QGridLayout()
        for col, text in enumerate(('拍照日期', '目前標題', f'改成（{kind}版本）')):
            grid.addWidget(QLabel(f'<b>{text}</b>'), 0, col)
        combos = []
        for row, item in enumerate(plan, 1):
            combo = WheelSafeCombo()
            combo.addItem('（不修改）', '')
            for name in names:
                combo.addItem(name, name)
            combo.setCurrentIndex(combo.findData(item['new']))
            grid.addWidget(QLabel(item['date']), row, 0)
            grid.addWidget(QLabel(item['old']), row, 1)
            grid.addWidget(combo, row, 2)
            combos.append(combo)
        note = QLabel('程式只修改照片的「標題」，拍照日期、說明與照片都不動，也不會刪除照片。上下游與左右側的對應請依現場方向確認。'
                      + (f'\n照片簿本年度已有：{"、".join(sorted(keep))}' if keep else ''))
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('確定修改')
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addLayout(grid)
        layout.addWidget(note)
        layout.addWidget(buttons)
        while True:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return []
            chosen = [dict(item, new=combo.currentData()) for item, combo in zip(plan, combos) if combo.currentData()]
            news = [c['new'] for c in chosen]
            clash = sorted({n for n in news if news.count(n) > 1} | (set(news) & keep))
            if not clash:
                return chosen
            QMessageBox.warning(dialog, '修正照片標題', '新標題重複（或照片簿本年度已有同標題）：' + '、'.join(clash) + '，請改選。')
