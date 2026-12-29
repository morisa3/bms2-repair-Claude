"""獨立視窗：主視窗任一滑軌（基本資料、繪圖工作、比對資料、照片挑選、預算書編制）都可移到這裡，可放在副螢幕。

「照片挑選」在這裡另外附上檢測比對說明（U≧3 優先維修／U=2 可併同修繕／過去維修與淨高），一次對照劣化與現場照片。
"""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QSplitter, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)

from ..core.span_defects import group_by_span, render_html
from ..core.wording import roc_year, uninspected_lines


class SecondaryWindow(QWidget):
    """所有滑軌共用的獨立視窗：移出兩項以上時以分頁切換，只有一項時不顯示分頁列。"""

    closed = Signal()
    reattach_requested = Signal(str)            # 收回目前分頁
    ORDER = ('basic', 'draw', 'compare', 'photos', 'budget')

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self._closing_for_exit = False
        self._pages: dict[str, QWidget] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        bar = QHBoxLayout()
        self.title_lbl = QLabel()
        self.title_lbl.setStyleSheet('font-weight:bold;')
        self.back_btn = QPushButton('↩ 收回主視窗')
        self.back_btn.setToolTip('把目前這一頁收回主視窗')
        self.back_btn.clicked.connect(lambda: self.reattach_requested.emit(self.current_key()))
        self.back_all_btn = QPushButton('全部收回')
        self.back_all_btn.setToolTip('全部收回主視窗並關閉這個視窗（與按 × 相同）')
        self.back_all_btn.clicked.connect(self.close)
        self.back_all_btn.hide()
        bar.addWidget(self.title_lbl, 1)
        bar.addWidget(self.back_all_btn)
        bar.addWidget(self.back_btn)
        lay.addLayout(bar)
        self.tabs = QTabWidget()
        self.tabs.setTabBarAutoHide(True)
        self.tabs.setDocumentMode(True)
        lay.addWidget(self.tabs)

    def add_page(self, key: str, page: QWidget, title: str):
        index = sum(k in self._pages for k in self.ORDER[:self.ORDER.index(key)])
        self._pages[key] = page
        self.tabs.insertTab(index, page, title)
        self.back_all_btn.setVisible(len(self._pages) > 1)
        self.show_page(key)

    def current_key(self) -> str:
        page = self.tabs.currentWidget()
        return next((k for k, w in self._pages.items() if w is page), '')

    def show_page(self, key: str):
        if key in self._pages:
            self.tabs.setCurrentWidget(self._pages[key])

    def take_page(self, key: str) -> QWidget | None:
        page = self._pages.pop(key, None)
        if page is not None:
            self.tabs.removeTab(self.tabs.indexOf(page))
            self.back_all_btn.setVisible(len(self._pages) > 1)
        return page

    def is_empty(self) -> bool:
        return not self._pages

    def closeEvent(self, event):
        if not self._closing_for_exit:
            self.closed.emit()
        super().closeEvent(event)


class DualScreenComparePhotosWindow(QWidget):
    """獨立視窗的「照片挑選」頁：檢測比對說明＋照片瀏覽器（放在 SecondaryWindow 內）。"""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self.setMinimumSize(900, 520)      # 明確下限：避免內容把視窗撐出螢幕外

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        # 頂部精簡資訊條
        top = QFrame()
        top.setStyleSheet('QFrame{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}')
        tl = QHBoxLayout(top)
        tl.setContentsMargins(8, 4, 8, 4)
        self.header_lbl = QLabel('比對說明與現場照片（隨主視窗切橋自動同步）')
        self.header_lbl.setStyleSheet('font-weight:bold; color:#0f2c4c; border:none;')
        self.toggle_notes_btn = QPushButton('📊 隱藏比對說明')
        self.toggle_notes_btn.setCheckable(True)
        self.toggle_notes_btn.setChecked(True)
        self.toggle_notes_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        self.toggle_notes_btn.toggled.connect(self._on_toggle_notes)
        tl.addWidget(self.header_lbl, 1)
        tl.addWidget(self.toggle_notes_btn)
        root.addWidget(top)

        # 左：檢測劣化比對說明（U≧3 / U=2 / 過去維修與淨高）；右：照片瀏覽器容器
        self.notes_pane = QWidget()
        nl = QVBoxLayout(self.notes_pane)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(6)

        self.u3_box = self._make_section(nl, '🔴 U≧3 優先維修項目（依橋跨；粗體＝新增／U升級）', '#fff5f5', '#dc2626')
        self.u2_box = self._make_section(nl, '🟠 U=2 可併同修繕構件（依橋跨；粗體＝新增／U升級）', '#fffbeb', '#b45309')
        self.history_box = self._make_section(nl, '📜 過去維修紀錄・已維修狀況・梁下淨高', '#f8fafc', '#475569', stretch=1)

        self.photo_host = QWidget()
        self.content_layout = QVBoxLayout(self.photo_host)
        self.content_layout.setContentsMargins(0, 0, 0, 0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.notes_pane)
        self.splitter.addWidget(self.photo_host)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 6)
        self.splitter.setSizes([520, 840])
        root.addWidget(self.splitter, 1)

    @staticmethod
    def _make_section(parent_lay: QVBoxLayout, title: str, bg: str, accent: str, *, stretch: int = 2) -> QTextEdit:
        card = QFrame()
        card.setStyleSheet(f'QFrame{{background:{bg}; border:1px solid {accent}; border-radius:5px;}}')
        cl = QVBoxLayout(card)
        cl.setContentsMargins(7, 5, 7, 5)
        cl.setSpacing(3)
        lbl = QLabel(title)
        lbl.setStyleSheet(f'color:{accent}; font-weight:bold; font-size:9.3pt; border:none; background:transparent;')
        ed = QTextEdit()
        ed.setReadOnly(True)
        ed.setStyleSheet('QTextEdit{background:transparent; border:none; font-size:9.3pt;}')
        cl.addWidget(lbl)
        cl.addWidget(ed, 1)
        parent_lay.addWidget(card, stretch)
        return ed

    def _on_toggle_notes(self, visible: bool):
        self.notes_pane.setVisible(bool(visible))
        self.toggle_notes_btn.setText('📊 隱藏比對說明' if visible else '📊 顯示比對說明')

    def set_bridge_summary(self, bridge_name: str, sheet_name: str, values: dict | None, data=None):
        """同步目前橋梁的 U≧3、U=2 維修位置、過去維修紀錄與梁下淨高。

        data（workspace.BridgeData）有最新期檢測時，依橋跨→構件→樣態列出精確位置；沒有時沿用總表的劣化條列。"""
        v = dict(values or {})
        self.header_lbl.setText(f'比對說明與現場照片｜{bridge_name}（{sheet_name}）' if bridge_name else '比對說明與現場照片')

        def _join(parts: list[tuple[str, str]]) -> str:
            out = []
            for tag, txt in parts:
                s = str(txt or '').strip()
                if s and s not in ('無', '無劣化', '-'):
                    out.append(f'【{tag}】\n{s}')
            return '\n\n'.join(out) if out else '（無紀錄）'

        latest = getattr(data, 'latest', None)
        if latest:
            prior = data.prior
            groups = group_by_span(prior, latest, v.get('spans'))
            none = '<p>（無紀錄）</p>'
            self.u3_box.setHtml(render_html(groups[3]) or none)
            u2 = render_html(groups[2])
            missed = uninspected_lines(prior, roc_year(((prior or {}).get('header') or {}).get('檢測日期')))
            if missed:
                u2 += '<p style="margin:6px 0 2px 0;"><b>【前期檢測提醒】</b></p>' + ''.join(
                    f'<p style="margin:1px 0 1px 4px;">{escape(line)}</p>' for line in missed)
            self.u2_box.setHtml(u2 or none)
        else:
            self._set_list_texts(v, _join)
        h_prior, h_now = ('、'.join(str(v.get(k) or '').split()) or '未記錄' for k in ('height_prior', 'height_now'))
        self.history_box.setPlainText(_join([
            ('梁下淨高', f'前期：{h_prior} m\n本期：{h_now} m'),
            ('已維修構件狀況', v.get('repaired', '')),
            ('過去維修紀錄', v.get('repairs', '')),
        ]))

    def _set_list_texts(self, v: dict, _join):
        """尚無檢測資料：顯示總表的劣化條列。"""
        self.u3_box.setPlainText(_join([
            ('本期新增劣化 U≧3', v.get('new3', '')),
            ('前期觀測劣化 U≧3', v.get('prior3', '')),
        ]))
        self.u2_box.setPlainText(_join([
            ('本期新增劣化 U=2', v.get('new2', '')),
            ('前期觀測劣化 U=2', v.get('prior2', '')),
        ]))
