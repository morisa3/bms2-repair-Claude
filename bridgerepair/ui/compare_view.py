"""前後期並排比對檢核（離線版）：沿用橋梁填報助手 SideCompareWidget 原版型。

特色：
- 完整保留原填報助手 21 欄左右並排比對檢核介面（構件分組、位置排序、差異色標、跳至構件、搜尋與勾選篩選、HTML 匯出）。
- 內建「⬇ 下載系統照片」按鈕：針對目前要繪製的橋梁下載前一期／最新期劣化照片到 03.brigdePic。
- 點擊任一劣化列尾 [照片] 直接開啟離線浮動視窗（OfflinePhotoPopupDialog），保留完整文字敘述與本機照片觀看功能，
  不需要連網或開啟網站即可離線使用。
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

from bridgefill.core.local_files import LOG_DIR
from bridgefill.ui import theme

from ..core import compare
from .offline_photo_popup import OfflinePhotoPopupDialog


class CompareView(QWidget):
    download_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = None
        self.model: compare.SideCompareModel | None = None
        self.title = ''
        self._popup: OfflinePhotoPopupDialog | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 6)
        root.setSpacing(6)

        # ── 頂部資訊與動作條（原 SideCompareWidget 版型）──
        top_card = QFrame()
        top_card.setObjectName('BasicBar')
        top_lay = QHBoxLayout(top_card)
        top_lay.setContentsMargins(10, 6, 10, 6)
        top_lay.setSpacing(8)

        self.info_label = QLabel('')
        self.info_label.setWordWrap(True)
        self.info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top_lay.addWidget(self.info_label, 1)

        self.download_button = QPushButton('⬇ 下載系統照片')
        self.download_button.setToolTip('針對目前這座橋下載最新期與前一期劣化照片至本機 03.brigdePic（已下載會略過；需登入網站）')
        self.download_button.clicked.connect(self.download_requested)

        self.folder_button = QPushButton('📂 照片資料夾')
        self.folder_button.setToolTip('開啟本橋 03.brigdePic 照片資料夾')
        self.folder_button.clicked.connect(self.open_folder)

        self.export_btn = QPushButton('📄 匯出報表 (.html)…')
        self.export_btn.setToolTip('存成獨立 HTML 檔，可用瀏覽器開啟或列印成 PDF')
        self.export_btn.clicked.connect(self.export_html)

        for btn in (self.download_button, self.folder_button, self.export_btn):
            top_lay.addWidget(btn)
        root.addWidget(top_card)

        # ── 篩選、跳轉與選項列（原 SideCompareWidget 版型）──
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)

        filter_row.addWidget(QLabel('跳至構件'))
        self.comp_combo = QComboBox()
        self.comp_combo.setMinimumWidth(180)
        self.comp_combo.activated.connect(self._jump_to_component)
        filter_row.addWidget(self.comp_combo)

        self.u_box = QComboBox()
        self.u_box.addItems(['全部 U 值', 'U≧2', 'U≧3'])
        self.u_box.setCurrentIndex(0)
        self.u_box.setToolTip('依劣化嚴重度 U 值篩選（預設顯示全部，與原填報助手比對模式一致）')
        self.u_box.currentIndexChanged.connect(self.render)
        filter_row.addWidget(self.u_box)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText('搜尋位置（A1/P1/S1）、劣化類型、工法或備註…')
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(200)
        self.search_edit.textChanged.connect(self.render)
        filter_row.addWidget(self.search_edit, 1)

        self.only_diff_cb = QCheckBox('只看有差異構件')
        self.only_diff_cb.toggled.connect(self.render)
        self.show_good_cb = QCheckBox('顯示良好／無法檢測列')
        self.show_good_cb.setChecked(True)
        self.show_good_cb.toggled.connect(self.render)
        self.highlight_cb = QCheckBox('差異高亮標示')
        self.highlight_cb.setChecked(True)
        self.highlight_cb.toggled.connect(self.render)

        for cb in (self.only_diff_cb, self.show_good_cb, self.highlight_cb):
            filter_row.addWidget(cb)
        root.addLayout(filter_row)

        self.legend_label = QLabel(
            '圖例：黃底＝本期新增或欄位實質變動｜紅底＝U 值上升｜藍底＝U 值下降｜綠底＝已維修／已消失｜橘底＝前期獨有'
            '　｜　點擊列尾 [照片] 直接開啟離線文字敘述與照片檢視小窗'
        )
        self.legend_label.setWordWrap(True)
        self.legend_label.setStyleSheet('color:#475569; font-size:8.6pt;')
        root.addWidget(self.legend_label)

        # ── 主並排檢核檢視區（QTextBrowser，完全離線、零 WebEngine 開銷）──
        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor_clicked)
        root.addWidget(self.browser, 1)

        # 向下相容舊屬性名稱
        self.status = self.info_label
        self.query = self.search_edit

        self._sync_header_and_combo()
        self.render()

    def set_data(self, data, title: str = ''):
        self.data, self.title = data, title
        if data is None or (data.latest is None and data.prior is None):
            self.model = None
        else:
            self.model = compare.build_side_compare(
                data.prior, data.latest, data.photo_index().get('by_der', {}),
                bridge_title=title,
            )
        self._sync_header_and_combo()
        self.render()
        # 若離線照片小窗正開著（例：剛下載完本橋照片），同步刷新小窗內容
        if self._popup is not None and self._popup.isVisible() and self.model is not None and self._popup.last_key:
            sec_idx, row_idx = self._popup.last_key
            sec, ar = self.model.get_aligned_row(sec_idx, row_idx)
            if sec is not None and ar is not None:
                self._popup.show_item(
                    self._popup._mode,
                    section_name=sec.display_name,
                    prior_row=ar.left,
                    current_row=ar.right,
                    prior_date=self.model.prior_date,
                    current_date=self.model.current_date,
                    key=(sec_idx, row_idx),
                )

    def _sync_header_and_combo(self):
        m = self.model
        self.comp_combo.blockSignals(True)
        self.comp_combo.clear()
        if m is None:
            self.info_label.setText(
                '<b>前後期並排比對檢核（離線版）</b>　｜　這座橋尚未建檔（沒有劣化資料），請先登入網站後執行「① 建立總表資料」。'
            )
            self.export_btn.setEnabled(False)
            self.download_button.setEnabled(self.data is not None)
            self.folder_button.setEnabled(self.data is not None)
            self.comp_combo.addItem('（尚未載入橋梁）', '')
            self.comp_combo.blockSignals(False)
            return

        self.export_btn.setEnabled(True)
        self.download_button.setEnabled(True)
        self.folder_button.setEnabled(True)
        st = m.stats or {}
        inv_txt = f'（ID {m.inventory_id}）' if m.inventory_id else ''
        local_n = st.get('local_photos', 0)
        missing_n = st.get('missing_photos', 0)
        photo_note = f'本機照片 {local_n} 張' + (f'（<span style="color:#b45309;">尚有 {missing_n} 張未下載</span>）' if missing_n else '（已齊全，可離線觀看）')
        self.info_label.setText(
            f'<b>{m.bridge}</b>{inv_txt}　｜　{photo_note}<br>'
            f'構件 {st.get("sections", 0)} 項（異動 {st.get("diff_sections", 0)} 項）　｜　'
            f'前一期缺失 {st.get("prior_defects", 0)} 筆 → 最新期缺失 {st.get("current_defects", 0)} 筆　｜　'
            f'新增 {st.get("added", 0)}、變動 {st.get("changed", 0)}、已維修 {st.get("repaired", 0)}、前期獨有 {st.get("removed", 0)}'
        )
        if missing_n:
            self.download_button.setText(f'⬇ 下載系統照片（缺 {missing_n} 張）')
            theme.primary(self.download_button)
        else:
            self.download_button.setText('⬇ 下載系統照片')
            self.download_button.setProperty('role', '')
            self.download_button.style().unpolish(self.download_button)
            self.download_button.style().polish(self.download_button)

        self.comp_combo.addItem('（全部構件 — 回到頂部）', '')
        for idx, sec in enumerate(m.sections):
            badge, kind = sec.badge_text()
            mark = '' if kind == 'same' else f' [{badge}]'
            self.comp_combo.addItem(f'{idx + 1}. {sec.display_name}{mark}', f'comp-{idx}')
        self.comp_combo.blockSignals(False)

    def _jump_to_component(self, index: int):
        anchor = self.comp_combo.itemData(index)
        if not anchor:
            self.browser.verticalScrollBar().setValue(0)
            return
        self.browser.scrollToAnchor(str(anchor))

    def render(self, *_):
        if self.model is None:
            t = theme.tokens()
            self.browser.setHtml(
                f'<html><body style="background:{t["bg"]}; color:{t["text_muted"]}; font-family:Microsoft JhengHei; '
                f'text-align:center; padding-top:80px; font-size:10.5pt;">'
                f'這座橋尚未建檔（沒有最近兩期劣化資料）。<br><br>'
                f'請先登入左側網站後按上方「<b>① 建立總表資料</b>」建立劣化資料，再按「<b>⬇ 下載系統照片</b>」即可全程離線檢視。'
                f'</body></html>'
            )
            return
        vscroll = self.browser.verticalScrollBar().value()
        min_u = (0, 2, 3)[self.u_box.currentIndex()]
        html_doc = compare.render_side_compare_html(
            self.model,
            only_diff=self.only_diff_cb.isChecked(),
            show_good_unable=self.show_good_cb.isChecked(),
            highlight_diff=self.highlight_cb.isChecked(),
            search=self.search_edit.text(),
            min_u=min_u,
            dark=theme.is_dark(),
            with_photo_links=True,
        )
        self.browser.setHtml(html_doc)
        self.browser.verticalScrollBar().setValue(min(vscroll, self.browser.verticalScrollBar().maximum()))

    def _ensure_popup(self) -> OfflinePhotoPopupDialog:
        if self._popup is None:
            self._popup = OfflinePhotoPopupDialog(self)
            self._popup.download_requested.connect(self.download_requested)
        return self._popup

    def _on_anchor_clicked(self, url: QUrl):
        raw = url.toString()
        if not raw.startswith('photo://') or self.model is None:
            return
        parsed = urlparse(raw)
        side = parsed.netloc or 'current'
        qs = parse_qs(parsed.query)
        try:
            sec_idx = int((qs.get('s') or ['-1'])[0])
            row_idx = int((qs.get('r') or ['-1'])[0])
        except ValueError:
            return
        title = unquote((qs.get('t') or [''])[0])
        sec, ar = self.model.get_aligned_row(sec_idx, row_idx)
        if sec is None or ar is None:
            return
        # 預設：若兩側都有資料則依點擊側開啟（小窗可隨時一鍵切「前後期並排」）
        mode = 'prior' if side == 'prior' else 'current'
        popup = self._ensure_popup()
        popup.show_item(
            mode,
            section_name=sec.display_name,
            prior_row=ar.left,
            current_row=ar.right,
            prior_date=self.model.prior_date,
            current_date=self.model.current_date,
            title=title or f'{sec.display_name} {ar.position}',
            key=(sec_idx, row_idx),
        )

    def export_html(self):
        m = self.model
        if m is None:
            return
        default_dir = (self.data.folder if self.data is not None else LOG_DIR)
        safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in f'{m.current_date}-{m.bridge}-前後期並排比對.html')
        target, _ = QFileDialog.getSaveFileName(
            self, '匯出前後期並排比對報表', str(Path(default_dir) / safe), 'HTML 網頁報表 (*.html)',
        )
        if not target:
            return
        min_u = (0, 2, 3)[self.u_box.currentIndex()]
        html_doc = compare.render_side_compare_html(
            m,
            only_diff=self.only_diff_cb.isChecked(),
            show_good_unable=self.show_good_cb.isChecked(),
            highlight_diff=self.highlight_cb.isChecked(),
            search=self.search_edit.text(),
            min_u=min_u,
            dark=False,
            with_photo_links=False,
        )
        try:
            Path(target).write_text(html_doc, encoding='utf-8')
        except OSError as err:
            QMessageBox.warning(self, '匯出失敗', str(err))
            return
        if QMessageBox.question(
            self, '匯出完成',
            f'已匯出前後期並排比對報表：\n{target}\n\n要立即以瀏覽器開啟檢視嗎？',
        ) == QMessageBox.StandardButton.Yes:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_folder(self):
        if self.data is not None:
            target = self.data.photo_root if self.data.photo_root.is_dir() else self.data.folder
            target.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def release(self):
        if self._popup is not None:
            self._popup.close()
            self._popup = None
