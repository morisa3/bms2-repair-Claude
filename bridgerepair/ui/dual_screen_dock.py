"""副螢幕整合獨立視窗：左半「檢測比對說明（U≧3 優先維修／U=2 可併同修繕／過去維修與淨高）」＋ 右半「自行拍攝照片與 05.otherPic」。

主螢幕專注全畫面製圖標註，副螢幕同步鎖定目前橋梁一次對照劣化說明與現場照片。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)


class DualScreenComparePhotosWindow(QWidget):
    """副螢幕「比對資料＋照片」整合獨立視窗（關閉時自動將照片瀏覽器收回主視窗）。"""

    reattach_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self._closing_for_exit = False
        self.setWindowTitle('📺 副螢幕：比對資料 ＋ 現場照片')
        self.setMinimumSize(900, 520)      # 明確下限：避免內容把視窗撐出副螢幕外
        self.resize(1380, 860)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        # 頂部精簡資訊條
        top = QFrame()
        top.setStyleSheet('QFrame{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}')
        tl = QHBoxLayout(top)
        tl.setContentsMargins(8, 4, 8, 4)
        self.header_lbl = QLabel('📺 副螢幕輔助視窗（隨主視窗切橋自動同步）')
        self.header_lbl.setStyleSheet('font-weight:bold; color:#0f2c4c; border:none;')
        self.toggle_notes_btn = QPushButton('📊 隱藏比對說明')
        self.toggle_notes_btn.setCheckable(True)
        self.toggle_notes_btn.setChecked(True)
        self.toggle_notes_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        self.toggle_notes_btn.toggled.connect(self._on_toggle_notes)
        reattach_btn = QPushButton('↩ 收回主視窗')
        reattach_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        reattach_btn.clicked.connect(self.reattach_requested)
        tl.addWidget(self.header_lbl, 1)
        tl.addWidget(self.toggle_notes_btn)
        tl.addWidget(reattach_btn)
        root.addWidget(top)

        # 左：檢測劣化比對說明（U≧3 / U=2 / 過去維修與淨高）；右：照片瀏覽器容器
        self.notes_pane = QWidget()
        nl = QVBoxLayout(self.notes_pane)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(6)

        self.u3_box = self._make_section(nl, '🔴 U≧3 優先維修項目（本期新增／前期觀測）', '#fff5f5', '#dc2626')
        self.u2_box = self._make_section(nl, '🟠 U=2 可併同修繕構件（本期新增／前期觀測）', '#fffbeb', '#b45309')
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
    def _make_section(parent_lay: QVBoxLayout, title: str, bg: str, accent: str, *, stretch: int = 2) -> QPlainTextEdit:
        card = QFrame()
        card.setStyleSheet(f'QFrame{{background:{bg}; border:1px solid {accent}; border-radius:5px;}}')
        cl = QVBoxLayout(card)
        cl.setContentsMargins(7, 5, 7, 5)
        cl.setSpacing(3)
        lbl = QLabel(title)
        lbl.setStyleSheet(f'color:{accent}; font-weight:bold; font-size:9.3pt; border:none; background:transparent;')
        ed = QPlainTextEdit()
        ed.setReadOnly(True)
        ed.setStyleSheet('QPlainTextEdit{background:transparent; border:none; font-size:9.3pt;}')
        cl.addWidget(lbl)
        cl.addWidget(ed, 1)
        parent_lay.addWidget(card, stretch)
        return ed

    def _on_toggle_notes(self, visible: bool):
        self.notes_pane.setVisible(bool(visible))
        self.toggle_notes_btn.setText('📊 隱藏比對說明' if visible else '📊 顯示比對說明')

    def set_bridge_summary(self, bridge_name: str, sheet_name: str, values: dict | None):
        """同步目前橋梁的 U≧3、U=2 劣化說明、過去維修紀錄與梁下淨高。"""
        v = dict(values or {})
        self.header_lbl.setText(f'📺 副螢幕：比對資料 ＋ 現場照片｜{bridge_name}（{sheet_name}）' if bridge_name else '📺 副螢幕：比對資料 ＋ 現場照片')

        def _join(parts: list[tuple[str, str]]) -> str:
            out = []
            for tag, txt in parts:
                s = str(txt or '').strip()
                if s and s not in ('無', '無劣化', '-'):
                    out.append(f'【{tag}】\n{s}')
            return '\n\n'.join(out) if out else '（無紀錄）'

        self.u3_box.setPlainText(_join([
            ('本期新增劣化 U≧3', v.get('new3', '')),
            ('前期觀測劣化 U≧3', v.get('prior3', '')),
        ]))
        self.u2_box.setPlainText(_join([
            ('本期新增劣化 U=2', v.get('new2', '')),
            ('前期觀測劣化 U=2', v.get('prior2', '')),
        ]))
        h_prior = str(v.get('height_prior') or '').strip() or '未記錄'
        h_now = str(v.get('height_now') or '').strip() or '未記錄'
        self.history_box.setPlainText(_join([
            ('梁下淨高', f'前期：{h_prior} m ／ 本期：{h_now} m'),
            ('已維修構件狀況', v.get('repaired', '')),
            ('過去維修紀錄', v.get('repairs', '')),
        ]))

    def closeEvent(self, event):
        if not self._closing_for_exit:
            self.reattach_requested.emit()
        super().closeEvent(event)
