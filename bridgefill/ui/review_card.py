"""逐筆核對卡片（ReviewCard）、滾輪保護下拉選單與網站檢視元件（FitView／SiteWindow）。"""
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy,
    QStackedWidget, QVBoxLayout, QWidget,
)

from ..core.conditions import aliases
from ..core.editing import EDIT_FIELDS, best_rule, ranked_rules, replace_pattern, split_remark
from ..core.fill import (
    DONE, KEPT, READY, REVIEW, TEXT_FIELDS, adopt_prior_method, proposal_for, shape_remark, standardize,
    tidy_locations,
)
from ..core.policy import automatic_plan
from ..core.prior_merge import COUNT_UNITS, merge_with_prior, normalize_size, only_size, quantity, size_part
from ..core.remarks import parse as parse_remark
from ..core.review import KIND_PRIOR_WRONG, PENDING, choices_for, site_value
from ..core.rule_add import NO_RULE
from . import theme
from .browser import SiteView
from .ui_constants import DIFFERENT, EDITED, FIELDS, component_label, field_value, fit_zoom, tidy_format


class AutoHeightStack(QStackedWidget):
    """只依目前顯示頁計算高度的 StackedWidget，避免非修改模式長文字 QLabel 誤算行高把「維修工法」撐成 3 倍高。"""

    def sizeHint(self):
        cur = self.currentWidget()
        return cur.sizeHint() if cur is not None else super().sizeHint()

    def minimumSizeHint(self):
        cur = self.currentWidget()
        return cur.minimumSizeHint() if cur is not None else super().minimumSizeHint()

class WheelSafeCombo(QComboBox):
    """下拉選單：沒點過（沒有焦點）時滾輪交給外層捲動，不會滾到就改值。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)      # 預設 WheelFocus：滾輪會搶焦點並改值

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

class OneLineLabel(QLabel):
    """一行顯示（太長看滑鼠提示），不撐寬視窗。"""

    def __init__(self, text=''):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

class ReviewCard(QWidget):
    """逐筆審查（版型 B）：前期與本期並排，不同的欄位標色；可確認或改判、修改本期欄位、查看兩期照片。"""
    decided = Signal(str, str)      # 判定、說明
    moved = Signal(int)             # -1 上一筆、+1 下一筆
    relink = Signal()               # 改配對
    photos = Signal(str)            # current／prior／compare
    auto_photos = Signal(bool)      # 「自動開啟」勾選
    photo_sides_changed = Signal(tuple)   # 照片期別勾選（本期／前期）
    edited = Signal(dict)           # 修改後的本期欄位
    kept = Signal()                 # 確認維持網站現值（填寫清單的需確認）

    @property
    def auto_current(self):
        return self.photo_checks['auto'].isChecked()

    def set_auto_current(self, on):
        """「自動開啟」勾選（相容舊名稱）。"""
        self.photo_checks['auto'].blockSignals(True)
        self.photo_checks['auto'].setChecked(bool(on))
        self.photo_checks['auto'].blockSignals(False)

    def photo_sides(self):
        return tuple(k for k in ('prior', 'current') if self.photo_checks[k].isChecked())

    def set_photo_sides(self, sides):
        for key in ('current', 'prior'):
            self.photo_checks[key].blockSignals(True)
            self.photo_checks[key].setChecked(key in sides)
            self.photo_checks[key].blockSignals(False)

    def photo_choice(self, pair=None):
        """依這一筆有的期別與勾選決定開什麼：
        - 僅有前期或僅有本期（單期資料）：自動開啟該期並僅顯示單一網站視窗（不需手動勾選）；
        - 前期與本期皆有資料（成功配對）：依勾選決定（本期＋前期＝並排比對、只勾本期＝本期編輯頁、只勾前期＝前期檢視頁）。
        回傳 'compare'／'current'／'prior'／''。"""
        pair = pair or self.pair
        if pair is None:
            return ''
        has = {'current': bool(pair.current and pair.current.damage_url(True)), 'prior': bool(pair.prior and pair.prior.damage_url())}
        if has['current'] and not has['prior']:
            return 'current'
        if has['prior'] and not has['current']:
            return 'prior'
        if not (has['current'] and has['prior']):
            return ''
        sides = self.photo_sides()
        if not sides:
            return ''
        return 'compare' if len(sides) == 2 else sides[0]

    def open_clicked(self):
        self.photos.emit(self.photo_choice() or 'none')

    def __init__(self, parent=None, fill_mode=False):
        super().__init__(parent)
        self.fill_mode = fill_mode          # 填寫分頁用：只修改欄位，不顯示判定與上下筆
        self.rules, self.component_rules, self.pair, self.site_values = [], [], None, {}
        self.title = QLabel('尚未選擇')
        self.title.setStyleSheet('font-size:14px; font-weight:bold;')
        self.title.setWordWrap(True)
        self.reasons = QLabel('')
        self.reasons.setWordWrap(True)

        # 照片：[開啟缺失照片] ☑本期 ☐前期 ☐自動開啟 [回到缺失主頁面]（放在主視窗 ① 工具列）
        self.photo_buttons = {'open': QPushButton('開啟缺失照片'), 'main': QPushButton('回到缺失主頁面')}
        self.photo_buttons['open'].clicked.connect(self.open_clicked)
        self.photo_buttons['main'].clicked.connect(lambda: self.photos.emit('main'))
        for button in self.photo_buttons.values():
            button.setMinimumWidth(40)
        self.photo_checks = {
            'current': QCheckBox('本期'),
            'prior': QCheckBox('前期'),
            'auto': QCheckBox('自動開啟'),
            'photos_only': QCheckBox('只看照片'),
            'popup': QCheckBox('彈窗顯示'),
        }
        self.photo_checks['current'].setChecked(True)
        self.photo_checks['current'].setToolTip('開啟本期第二級編輯頁，捲到損壞照片（可直接刪照片）')
        self.photo_checks['prior'].setToolTip('開啟前期第二級檢視頁，捲到損壞照片；本期、前期都勾＝兩期網站並排比對')
        self.photo_checks['auto'].setToolTip('每換一筆自動依勾選的期別開啟照片（這筆沒有的期別略過）')
        self.photo_checks['photos_only'].setChecked(False)
        self.photo_checks['photos_only'].setToolTip('勾選後隱藏第二級頁面的文字欄位、只顯示損壞照片（預設不勾＝保留完整文字說明）')
        self.photo_checks['popup'].setChecked(False)
        self.photo_checks['popup'].setToolTip('勾選後改以獨立浮動小窗開啟缺失照片，不切換主視窗左側網站')
        for key in ('current', 'prior'):
            self.photo_checks[key].toggled.connect(lambda _on: self.photo_sides_changed.emit(self.photo_sides()))
        self.photo_checks['auto'].toggled.connect(lambda on: self.auto_photos.emit(bool(on)))
        self.edit_toggle = QPushButton('修改本期')
        self.edit_toggle.setCheckable(True)
        self.edit_toggle.setToolTip('修改本期的 DERU、劣化類型、樣態、維修工法、數量、單價等（快捷鍵 Alt+→、F2 或 Ctrl+E；修改中按 Ctrl+Enter 直接存檔並下一筆）')
        self.edit_toggle.toggled.connect(self.set_editing)
        heading = QHBoxLayout()
        heading.addWidget(self.title, 1)
        heading.addWidget(self.edit_toggle)

        grid = QGridLayout()
        grid.addWidget(QLabel(''), 0, 0)
        self.edit_widgets = []
        self.heads = {}
        for col, text in ((1, '前期'), (2, '本期（網站）')):
            head = QLabel(text)
            head.setStyleSheet('font-weight:bold;')
            grid.addWidget(head, 0, col)
            self.heads[col] = head
        self.cells = {}
        self.stacks = []                     # 本期欄：網站值 ⇄ 修改欄位（按「修改本期」直接在原位置換成修改介面）
        row_height = 26                      # 統一列高（26px）：標籤、前期欄、本期欄與修改輸入框完全對齊
        self._row_height = row_height
        for row, (label, key) in enumerate(FIELDS, 1):
            row_lbl = QLabel(label)
            row_lbl.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            row_lbl.setFixedHeight(row_height)
            grid.addWidget(row_lbl, row, 0)
            for col in (1, 2):
                cell = OneLineLabel('')
                cell.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                cell.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                cell.setFixedHeight(row_height)
                if col == 1:
                    grid.addWidget(cell, row, col)
                self.cells[(label, col)] = cell

        # 修改後：DERU 四格、類型與單位下拉、其餘文字框
        self.deru = []
        deru_box = QWidget()
        deru_row = QHBoxLayout(deru_box)
        deru_row.setContentsMargins(0, 0, 0, 0)
        deru_row.setSpacing(4)
        for letter in 'DERU':
            combo = WheelSafeCombo()
            combo.addItems(['_', '0', '1', '2', '3', '4'])
            combo.setToolTip(letter)
            combo.setFixedHeight(row_height)
            deru_row.addWidget(QLabel(letter))
            deru_row.addWidget(combo)
            self.deru.append(combo)
        deru_row.addStretch()
        self.editors = {'deterioration': WheelSafeCombo(editable=True), 'd_location': QLineEdit(),
                        'method': QLineEdit(), 'amount': QLineEdit(), 'unit': WheelSafeCombo(editable=True),
                        'price': QLineEdit(), 'remark': QLineEdit()}
        for widget in [*self.editors.values(), *self.deru]:
            widget.setFixedHeight(row_height)
        deru_box.setFixedHeight(row_height)
        for row, (label, key) in enumerate(FIELDS, 1):
            stack = AutoHeightStack()
            stack.setFixedHeight(row_height)
            stack.addWidget(self.cells[(label, 2)])
            stack.addWidget(deru_box if key is None else self.editors[key])
            grid.addWidget(stack, row, 2)
            self.stacks.append(stack)
        extra = len(FIELDS) + 1
        # 相容保留隱藏的 self.rule 下拉（供舊呼叫／測試），畫面整併成單一「★ 套用樣態／Excel 規則 ▾」按鈕
        self.rule = WheelSafeCombo()
        self.rule.setVisible(False)
        self.rule.activated.connect(self.pick_rule)
        self.tag_button = QPushButton('★ 套用樣態／Excel 規則')
        theme.rule(self.tag_button)
        self.tag_button.setMinimumWidth(145)
        self.tag_button.setToolTip('上半段選「樣態」會依備註尺寸自動挑選單位與單價；下方子選單可指定特定工法／單位／單價')
        self.tag_menu = QMenu(self.tag_button)
        self.tag_button.setMenu(self.tag_menu)
        restore = QPushButton('還原網站值')
        restore.setToolTip('本期欄改回網站現值；再按「確認並下一筆」即維持網站現值、不修改')
        suggest = QPushButton('原樣沿用前期')
        suggest.setToolTip('本期的劣化類型、位置、工法、數量、單位、單價與備註原樣沿用前期（DERU 維持本期）；'
                           '只修正括號、乘號與空格的寫法，不套用 Excel 規則')
        suggest.clicked.connect(self.keep_prior)
        self.keep_prior_button = suggest
        restore.clicked.connect(self.restore)
        self.edit_status = OneLineLabel('')            # 修改中取代「理由」那一行（不增加高度）
        self.import_button = QPushButton('套用前期＋規則')
        self.import_button.setToolTip('帶入前期資料並依 Excel 規則自動修正工法、單位與單價；再點樣態按鈕只會換掉備註中間的敘述')
        self.import_button.clicked.connect(self.import_prior)
        button_box = QWidget()
        button_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        buttons = theme.FlowLayout(button_box, hspacing=6, vspacing=4)
        buttons.setContentsMargins(0, 2, 0, 0)
        for widget in (self.tag_button, self.import_button, suggest, restore):
            buttons.addWidget(widget)         # 儲存改由「確認並下一筆」（換筆時也會自動儲存）
        grid.addWidget(button_box, extra, 0, 1, 3)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        self.edit_widgets += [button_box, self.edit_status]
        for col in (1, 2):
            grid.setColumnStretch(col, 1)
        self.editors['deterioration'].currentTextChanged.connect(self.refresh_choices)
        self.editors['remark'].textEdited.connect(self.remark_typed)
        self.editors['d_location'].textEdited.connect(self.location_typed)
        self.editors['amount'].textEdited.connect(self.amount_typed)
        self.editors['unit'].activated.connect(self.amount_typed)
        for combo in self.deru:
            combo.currentTextChanged.connect(self.mark)
        for editor in self.editors.values():
            (editor.currentTextChanged if isinstance(editor, QComboBox) else editor.textChanged).connect(self.mark)

        self.kind = QComboBox()
        self.note = ''                       # 判定說明（舊審查檔的說明照舊保留；介面不再提供輸入）
        self.status = QLabel('')
        accept = QPushButton('確認並下一筆')
        accept.setToolTip('確認本筆判定與修改內容並跳至下一筆（快捷鍵 Alt+↓）')
        self.accept_button = accept
        accept.clicked.connect(lambda: self.decided.emit(self.kind.currentText(), self.note))
        relink = QPushButton('改配對…')
        relink.setToolTip('配錯對象、或同一筆缺失前後期記在不同構件（例：河道掛淤改記在橋墩）時，手動指定對應的缺失')
        relink.clicked.connect(self.relink.emit)
        back, forward = QPushButton('上一筆'), QPushButton('下一筆')
        back.setToolTip('切換至上一筆（快捷鍵 Alt+↑）')
        back.clicked.connect(lambda: self.moved.emit(-1))
        forward.clicked.connect(lambda: self.moved.emit(1))
        self.pending_only = QCheckBox('只在待處理之間移動')
        self.pending_only.setToolTip('只在還要處理的項目之間移動：篩選「可送出」時為未確認的可送出，篩選「待處理」時為待處理')
        self.pending_only.setChecked(True)
        # 判定與移動改用 FlowLayout 自動換行，避免「工作區放右側」較窄時將「確認並下一筆／上一筆／改配對」截字
        decision_box = QWidget()
        decision_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        actions = theme.FlowLayout(decision_box, hspacing=6, vspacing=4)
        actions.setContentsMargins(0, 0, 0, 0)
        kind_group = QWidget()
        kg_lay = QHBoxLayout(kind_group)
        kg_lay.setContentsMargins(0, 0, 0, 0)
        kg_lay.setSpacing(4)
        kg_lay.addWidget(QLabel('判定'))
        kg_lay.addWidget(self.kind)
        for widget in (kind_group, relink, back, forward, self.pending_only, self.status, accept):
            actions.addWidget(widget)
        # 填寫狀態（與填寫清單同步）：需確認時在核對當下就能處理
        self.fill_banner = QFrame()
        banner = QHBoxLayout(self.fill_banner)
        banner.setContentsMargins(6, 3, 6, 3)
        self.fill_text = QLabel('')
        self.fill_text.setWordWrap(True)
        banner.addWidget(self.fill_text, 1)          # 只說明情況；要填的值直接顯示在本期欄
        self.fill_banner.hide()
        grid.setVerticalSpacing(2)
        grid.setContentsMargins(0, 0, 0, 0)
        self.reasons.setWordWrap(False)       # 理由一行（完整內容看滑鼠提示），節省高度
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)
        layout.addLayout(heading)
        layout.addWidget(self.reasons)
        layout.addWidget(self.edit_status)
        layout.addWidget(self.fill_banner)
        layout.addWidget(decision_box)     # 判定與「確認並下一筆」放最上方：1080p 修改時也不會被捲出畫面
        layout.addLayout(grid)
        layout.addStretch()
        if fill_mode:
            decision_box.hide()
            self.edit_toggle.hide()
        self.set_editing(fill_mode)

    # ------------------------------------------------------------ 顯示
    def set_rules(self, rules):
        self.rules = rules or []

    def set_editing(self, on):
        on = bool((on or self.fill_mode) and self.pair is not None and self.pair.current is not None)
        if self.edit_toggle.isChecked() != on:
            self.edit_toggle.setChecked(on)
        for widget in self.edit_widgets:
            widget.setVisible(on)
        self.reasons.setVisible(not on)         # 修改中「理由」改顯示修改狀態（同一行，不增加高度）
        for stack in self.stacks:              # 本期欄直接換成修改欄位（不另開一欄）
            stack.setCurrentIndex(1 if on else 0)
            for index in range(stack.count()):  # 列高只看顯示中的那一頁（隱藏的網站值折行不撐高修改列）
                policy = QSizePolicy.Policy.Preferred if index == stack.currentIndex() else QSizePolicy.Policy.Ignored
                stack.widget(index).setSizePolicy(QSizePolicy.Policy.Preferred, policy)
            stack.updateGeometry()
        self.heads[2].setText('本期（修改中：藍底＝與網站不同）' if on else '本期（將填寫；藍底＝會修改網站）')

    def show_done(self, message):
        """核對完成：前期、本期兩欄清空，標題顯示完成訊息（避免停在最後一筆，誤以為還沒處理完）。"""
        self.pair, self.site_values = None, {}
        self.set_editing(False)
        self.title.setText(f'✔ {message}')
        self.reasons.setText('')
        self.reasons.setToolTip('')
        self.fill_banner.hide()
        for cell in self.cells.values():
            cell.setText('')
            cell.setStyleSheet('')
            cell.setToolTip('')
        self.heads[2].setText('本期')
        self.kind.clear()
        self.status.setText('')
        self.edit_toggle.setEnabled(False)
        self.accept_button.setEnabled(False)
        for button in self.photo_buttons.values():
            button.setEnabled(False)

    def show_pair(self, pair, decision, position, edits=None, planned=None):
        """planned：這一筆將填寫的值（程式依規則修正的結果＋人工修改）；本期欄直接顯示，不另外用文字說明。"""
        self.pair = pair
        any_side = pair.current or pair.prior
        component = component_label(pair)
        self.title.setText(f'{component}｜{pair.code or "—"}｜程式判定：{pair.kind}（{pair.confidence}）'
                           f'　{position}')
        self.reasons.setText('理由：' + ('；'.join(pair.reasons) if pair.reasons else '—'))
        self.reasons.setToolTip(self.reasons.text())
        planned = planned or {}
        self.accept_button.setEnabled(True)
        for label, key in FIELDS:
            before, site = field_value(pair.prior, key), field_value(pair.current, key)
            if key is None:
                after = ' '.join(planned.get(k, '') or '_' for k in 'deru') if planned else site
            else:
                after = planned.get(key, site) if planned else site
            changed = pair.prior is not None and pair.current is not None and before != after
            prior_cell, current_cell = self.cells[(label, 1)], self.cells[(label, 2)]
            prior_cell._skip_retheme = True
            current_cell._skip_retheme = True
            t = theme.tokens()
            prior_cell.setText(before or ('（無）' if pair.prior is None else ''))
            p_bg = theme.adapt_bg(DIFFERENT) if changed else t['surface']
            prior_cell.setProperty('_cell_kind', 'diff' if changed else 'plain')
            prior_cell.setStyleSheet(
                f"QLabel{{background:{p_bg}; color:{t['text']}; border:1px solid {t['border']}; border-radius:4px; padding:0 6px;}}"
            )
            current_cell.setText(after or ('（無）' if pair.current is None else ''))
            filled = pair.current is not None and after.replace(' ', '') != site.replace(' ', '')
            c_bg = theme.adapt_bg(EDITED) if filled else (theme.adapt_bg(DIFFERENT) if changed else t['surface'])
            c_bd = t['accent'] if filled else t['border']
            current_cell.setProperty('_cell_kind', 'edited' if filled else ('diff' if changed else 'plain'))
            current_cell.setStyleSheet(
                f"QLabel{{background:{c_bg}; color:{t['text']}; border:1px solid {c_bd}; border-radius:4px; padding:0 6px;}}"
            )
            if filled:
                current_cell.setToolTip(f'{after}\n網站現值：{site or "（空白）"}')
        self.heads[2].setText('本期（將填寫；藍底＝會修改網站）' if pair.current is not None else '本期')
        self.kind.clear()
        self.kind.addItems(choices_for(pair))
        self.kind.setCurrentText(decision.kind)
        self.note = decision.note
        self.status.setText(f'審查：{decision.status}' if decision.at or decision.status == PENDING else '審查：待確認')
        # 防呆：這一筆有哪幾期的照片（本期新增沒有前期、漏建／已維修沒有本期）
        has = [name for name, ok in (('本期', pair.current and pair.current.damage_url(True)),
                                     ('前期', pair.prior and pair.prior.damage_url())) if ok]
        self.photo_buttons['open'].setEnabled(bool(has))
        self.photo_buttons['open'].setToolTip(
            ('這筆前期與本期皆有照片；依勾選開啟（兩期都勾＝並排比對）'
             if len(has) == 2 else f'這筆僅有{has[0]}照片；將自動開啟並只顯示{has[0]}網站')
            if has else '這筆沒有第二級缺失頁的照片'
        )
        self.photo_buttons['main'].setEnabled(True)
        self.photo_buttons['main'].setToolTip('看完照片後，把顯示中的網站開回本期／前期的檢測缺失主頁面')
        self.edit_toggle.setEnabled(pair.current is not None)
        if pair.current is None:
            self.set_editing(False)
            return
        current = pair.current
        self.site_values = {k: site_value(current, k) for k in EDIT_FIELDS}
        self.component_rules = ranked_rules(self.rules, current.component, current.fields)
        self.import_button.setEnabled(pair.prior is not None)
        self.keep_prior_button.setEnabled(pair.prior is not None)
        for key in ('deterioration', 'unit'):
            combo = self.editors[key]
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(current.options.get(key, []))
            combo.blockSignals(False)
        self.load({**self.site_values, **(planned or {}), **(edits or {})})
        self.saved_values = self.values()
        self.planned = self.values()
        self.refresh_choices()
        self.set_editing(self.edit_toggle.isChecked())

    def type_rules(self):
        """與「修改後」劣化類型相同的規則（依樣態相似度排序）；這個類型沒有規則時用全部。"""
        kind = self.editors['deterioration'].currentText().strip()
        same = [r for r in self.component_rules if r.get('deterioration') == kind]
        return same or self.component_rules

    def refresh_choices(self, *_):
        """單一「★ 套用樣態／Excel 規則」選單：
        - 上半段：每個樣態一條（自動依備註尺寸選單位與單價，最常用）；
        - 下半段子選單：指定詳細規則（強制改工法／單位／單價）。"""
        if self.pair is None or self.pair.current is None:
            return
        rules = self.type_rules()
        self.rule.blockSignals(True)
        self.rule.clear()
        kind = self.editors['deterioration'].currentText().strip()
        self.rule.addItem('對應規則清單', None)
        for rule in rules:
            self.rule.addItem(f"{rule['pattern']}｜{rule['method']}｜{rule['unit']}｜{rule['price']}", rule)
        self.rule.blockSignals(False)

        self.tag_menu.clear()
        patterns = list(dict.fromkeys(r['pattern'] for r in rules))
        if patterns:
            head_act = self.tag_menu.addAction(f'── 依備註尺寸自動選單位（{kind or "全部"}） ──')
            head_act.setEnabled(False)
            for pattern in patterns:
                matching_units = list(dict.fromkeys(r['unit'] for r in rules if r['pattern'] == pattern))
                hint = f"（{'／'.join(matching_units[:3])}）" if matching_units else ''
                self.tag_menu.addAction(f'{pattern}　{hint}', lambda p=pattern: self.pick_pattern(p))
            self.tag_menu.addSeparator()
            detail_menu = self.tag_menu.addMenu('⚙ 指定詳細規則（強制改單位／工法／單價）')
            for rule in rules:
                label = f"{rule['pattern']}｜{rule['method']}｜{rule['unit']}｜{rule['price']}"
                detail_menu.addAction(label, lambda r=rule: self.apply_rule(r))
        self.tag_button.setEnabled(bool(patterns or rules))

    def dirty(self):
        """修改後欄位有尚未儲存的變更。"""
        return self.pair is not None and self.pair.current is not None and self.values() != getattr(self, 'saved_values', {})

    def import_prior(self):
        """導入前期並按照規則修正：
        - 本期只填範圍（例：0.5mm*2m*2）或只有數量：位置與敘述沿用前期，範圍與數量用本期（不洗掉本期填的範圍）；
        - 其他情況：帶入前期的類型、位置、工法、數量、單位、單價與備註；
        之後套用 Excel 規則（樣態、工法、單價）與位置寫法（S2G5 → 2G5、1D-2-1 → 1D2-1）。DERU 維持本期。"""
        if self.pair is None or self.pair.prior is None or self.pair.current is None:
            return
        current = self.values()
        prior = {k: str(self.pair.prior.fields.get(k, '') or '').strip() for k in TEXT_FIELDS}
        merged, why = merge_with_prior({k: current.get(k, '') for k in TEXT_FIELDS}, prior)
        values = {**current, **merged} if merged else {**current, **{k: v for k, v in prior.items() if v}}
        component, context = self.pair.current.component, dict(self.pair.current.context)
        values.update(standardize({k: values.get(k, '') for k in TEXT_FIELDS}, component, current.get('u', '')))
        values.update(shape_remark({k: values.get(k, '') for k in TEXT_FIELDS}, component, context, self.rules or ()))
        note = why or '已導入前期資料'
        if self.rules:
            try:
                decision = automatic_plan({k: values.get(k, '') for k in TEXT_FIELDS}, component, [], self.rules, context)
            except Exception:      # 規則判斷失敗：保留導入的值
                decision = None
            if decision is not None and not decision.review:
                values.update({k: str(v or '').strip() for k, v in decision.fields.items() if k in TEXT_FIELDS})
                note += '，並依 Excel 規則修正'
            elif decision is not None and NO_RULE in decision.reason:
                adopted = adopt_prior_method({k: values.get(k, '') for k in TEXT_FIELDS}, prior)
                if adopted:
                    values.update(adopted)
                    note += '（Excel 沒有此樣態，沿用前期工法）'
        values.update(tidy_locations({k: values.get(k, '') for k in ('d_location', 'remark')}, component, context))
        self.load(values)
        self.edit_status.setText(note)

    def compose(self, pattern):
        """樣態按鈕：只換備註中間的敘述。備註空白或只有範圍時，補上位置（本期損壞位置或前期位置）與範圍
        （本期填的範圍 → 前期範圍 → 依數量），例：空白＋前期 A1-L,R 裂縫。(2m)*2 → A1-L,R 混凝土裂縫。(2m)*2。"""
        text = self.editors['remark'].text().strip()
        unit = self.editors['unit'].currentText().strip()
        prior = self.pair.prior.fields if self.pair is not None and self.pair.prior is not None else {}
        old_location, _, _ = split_remark(prior.get('remark'))
        old_size = size_part(prior.get('remark'))
        location = self.editors['d_location'].text().strip() or old_location
        found = only_size(text) if text else ('', '')
        if found is not None:
            here, size_text = found
            size = (normalize_size(size_text, unit if unit != '式' else '') or size_text) if size_text else ''
            if not size:
                amount = self.editors['amount'].text().strip()
                same_amount = old_size and (not amount or str(prior.get('amount', '')).strip() == amount)
                if same_amount:
                    size = old_size                # 空白沿用：前期範圍
                elif amount and unit in COUNT_UNITS and unit != '式':
                    size = f'({amount}{unit})'
                elif amount and unit == '公尺':
                    size = f'({amount}m)'
                else:
                    size = old_size
            return ' '.join(x for x in (here or location, f'{pattern}。{size}') if x)
        here, _, _ = split_remark(text)
        if not here and location:
            text = f'{location} {text}'
        return replace_pattern(text, pattern)

    # 備註與損壞位置、數量、單位雙向同步（只在使用者輸入時觸發）
    def remark_typed(self, text):
        location, description, _ = split_remark(text)
        if location:
            self.editors['d_location'].setText(location)
        size = size_part(text)
        unit = self.editors['unit'].currentText().strip()
        if size and unit and description:
            amount = quantity(description, size, unit)
            if amount is not None:
                self.editors['amount'].setText(f'{amount.normalize():f}')

    def location_typed(self, text):
        remark = self.editors['remark'].text().strip()
        location, description, tail = split_remark(remark)
        if description or tail:
            self.editors['remark'].setText(f'{text.strip()} {description}{tail}'.strip())

    def amount_typed(self, *_):
        """數量或單位改了：計數單位（處、個…）或公尺的單一範圍，備註範圍跟著改；面積、體積由備註換算數量。"""
        remark = self.editors['remark'].text().strip()
        amount, unit = self.editors['amount'].text().strip(), self.editors['unit'].currentText().strip()
        size = size_part(remark)
        if not remark or not amount:
            return
        if unit in COUNT_UNITS and (not size or re.fullmatch(r'[\(（]\s*[\d.]+\s*\D*[\)）]', size)):
            new = f'({amount}{unit})'
        elif unit == '公尺' and (not size or re.fullmatch(r'[\(（]\s*[\d.]+\s*m?\s*[\)）]', size)):
            new = f'({amount}m)'
        else:
            return
        body = remark[:len(remark) - len(size)].rstrip() if size else remark.rstrip()
        self.editors['remark'].setText((body if body.endswith('。') else body.rstrip('。') + '。') + new)

    def set_fill_status(self, item):
        """說明這一筆的填寫情況（不放按鈕）：需確認（黃）、會修改網站（綠）、已送出（藍）。要填的值在本期欄。"""
        self._last_fill_item = item
        if item is None or item.status not in (REVIEW, KEPT, READY, DONE):
            self.fill_banner.hide()
            return
        raw_color = {REVIEW: '#fff2cc', KEPT: '#e4dfec', READY: '#e2efda', DONE: '#ddebf7'}[item.status]
        color = theme.adapt_bg(raw_color)
        t = theme.tokens()
        text = {REVIEW: f'需確認：{item.reason}。本期欄已帶入程式能判斷的部分，請檢查後按「確認並下一筆」',
                KEPT: f'已確認維持網站現值',
                READY: f'將修改網站：{item.reason}',
                DONE: f'已送出：{item.message}'}[item.status]
        self.fill_banner._skip_retheme = True
        self.fill_banner.setStyleSheet(f"QFrame{{background:{color}; border-radius:4px;}}")
        self.fill_text._skip_retheme = True
        self.fill_text.setStyleSheet(f"color:{t['text']}; border:none;")
        self.fill_text.setText(text)
        self.fill_banner.show()

    def refresh_theme(self):
        """切換日間／夜間模式時即時重繪卡片各儲存格、狀態橫幅與修改欄底色。"""
        t = theme.tokens()
        for cell in self.cells.values():
            kind = cell.property('_cell_kind')
            if not kind:
                continue
            cell._skip_retheme = True
            if kind == 'edited':
                bg, bd = theme.adapt_bg(EDITED), t['accent']
            elif kind == 'diff':
                bg, bd = theme.adapt_bg(DIFFERENT), t['border']
            else:
                bg, bd = t['surface'], t['border']
            cell.setStyleSheet(
                f"QLabel{{background:{bg}; color:{t['text']}; border:1px solid {bd}; border-radius:4px; padding:0 6px;}}"
            )
        if getattr(self, '_last_fill_item', None) is not None and not self.fill_banner.isHidden():
            self.set_fill_status(self._last_fill_item)
        if getattr(self, 'site_values', None):
            self.mark()

    # ------------------------------------------------------------ 修改
    def load(self, values):
        for combo, letter in zip(self.deru, 'deru'):
            combo.setCurrentText(values.get(letter) or '_')
        for key, editor in self.editors.items():
            (editor.setCurrentText if isinstance(editor, QComboBox) else editor.setText)(values.get(key, ''))
        self.mark()

    def values(self):
        result = {letter: combo.currentText() for combo, letter in zip(self.deru, 'deru')}
        for key, editor in self.editors.items():
            result[key] = (editor.currentText() if isinstance(editor, QComboBox) else editor.text()).strip()
        return result

    def mark(self, *_):
        """與網站現值不同的欄位標藍。"""
        values, changed = self.values(), 0
        edited_bg = theme.adapt_bg(EDITED)
        fg = theme.tokens()['text']
        for combo, letter in zip(self.deru, 'deru'):
            combo._skip_retheme = True
            diff = values[letter] != self.site_values.get(letter, '_')
            combo.setStyleSheet(f'background:{edited_bg}; color:{fg};' if diff else '')
            changed += diff
        for key, editor in self.editors.items():
            editor._skip_retheme = True
            diff = values[key] != self.site_values.get(key, '')
            editor.setStyleSheet(f'background:{edited_bg}; color:{fg};' if diff else '')
            changed += diff
        self.edit_status.setText(f'與網站不同 {changed} 欄' if changed else '與網站相同')

    def apply_rule(self, rule):
        if rule['deterioration']:
            self.editors['deterioration'].setCurrentText(rule['deterioration'])
        self.editors['method'].setText(rule['method'])
        self.editors['unit'].setCurrentText(rule['unit'])
        self.editors['price'].setText(str(rule['price']))
        remark = self.editors['remark'].text().strip()
        if not remark or rule['pattern'] not in remark:
            remark = self.compose(rule['pattern'])
        self.editors['remark'].setText(remark)
        # 依規則單位由備註尺寸重算數量與位置（例：前期 1 式、(10m*2m) → 平方公尺 20）
        try:
            info = parse_remark(remark, rule['pattern'], rule['unit'], aliases(rule.get('note', '')))
        except ValueError:
            return
        if info.unit == rule['unit'].replace('／', '/'):
            self.editors['amount'].setText(info.amount)
            self.editors['d_location'].setText(info.location)
            self.editors['remark'].setText(info.text)

    def pick_rule(self, index):
        rule = self.rule.itemData(index)
        if rule:
            self.apply_rule(rule)

    def pick_pattern(self, pattern):
        """樣態按鈕：先組好備註（位置＋樣態＋範圍），再從同樣態的規則中挑「備註範圍換算得出規則單位」的那條，
        避免單位欄空白（空白沿用）或填「式」時選到單位不對的規則。"""
        remark = self.compose(pattern)
        rule = self.rule_for(pattern, remark)
        if rule:
            self.editors['remark'].setText(remark)
            self.apply_rule(rule)
            self.rule.setCurrentIndex(self.rule.findData(rule))
        else:
            self.editors['remark'].setText(remark)

    def rule_for(self, pattern, remark):
        same = [r for r in self.type_rules() if r['pattern'] == pattern] or \
            [r for r in self.component_rules if r['pattern'] == pattern]
        if not same:
            return None
        unit = self.editors['unit'].currentText().strip()
        fitting = []
        for rule in same:
            try:
                info = parse_remark(remark, rule['pattern'], rule['unit'], aliases(rule.get('note', '')))
            except ValueError:
                continue
            if info.unit == rule['unit'].replace('／', '/'):
                fitting.append(rule)
        if fitting:                               # 範圍換算得出的單位；有多條時以本期單位相同者優先
            return next((r for r in fitting if r['unit'] == unit), fitting[0])
        return best_rule(same, pattern, unit if unit != '式' else '')

    def keep_prior(self):
        """沿用前期資料：前期的類型、位置、工法、數量、單位、單價、備註完全沿用，
        只修正 、* 與空格的寫法；DERU 維持本期；程式不套用規則、不改內容。"""
        if self.pair is None or self.pair.prior is None or self.pair.current is None:
            return
        prior = {k: str(self.pair.prior.fields.get(k, '') or '').strip() for k in TEXT_FIELDS}
        values = {**self.values(), **{k: tidy_format(v) for k, v in prior.items()}}
        self.load(values)
        self.edit_status.setText('已沿用前期資料（只修正括號、乘號與空格；DERU 維持本期）')

    def load_proposal(self):
        if self.pair is None or self.pair.current is None:
            return
        try:
            decision = proposal_for(self.pair, self.rules, self.kind.currentText() == KIND_PRIOR_WRONG) if self.rules else None
        except Exception as error:
            decision, reason = None, f'程式建議失敗：{error}'
        else:
            reason = decision.reason if decision else '沒有讀到 Excel 規則表'
        if decision:
            self.load({**self.values(), **{k: str(v or '').strip() for k, v in decision.fields.items() if k in self.editors}})
        self.edit_status.setText(('程式建議（需確認）：' if decision is None or decision.review else '程式建議：') + reason)

    def restore(self):
        self.load(self.site_values)
        self.edit_status.setText('已改回網站現值；按「確認並下一筆」即維持網站現值')

class SiteWindow(QWidget):
    """雙螢幕時放網站的獨立視窗；使用者關掉它時把網站放回主視窗。"""

    def __init__(self, closing):
        super().__init__(None, Qt.WindowType.Window)
        self.closing = closing

    def closeEvent(self, event):
        if self.closing is not None:
            callback, self.closing = self.closing, None
            callback()
        super().closeEvent(event)

class FitView(SiteView):
    """面板寬度改變（視窗縮放、拖動分隔線、切換單／雙網站、不同解析度）時自動調整網頁縮放。"""
    zoomed = Signal(float)

    def __init__(self, profile, parent=None):
        super().__init__(profile, parent)
        self.loadFinished.connect(lambda _ok: self.fit())

    def fit(self):
        if self.width() > 50:
            zoom = fit_zoom(self.width())
            self.setZoomFactor(zoom)
            self.zoomed.emit(zoom)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()
