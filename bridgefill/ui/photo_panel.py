"""② 橋梁照片：六格照片（跨水橋／陸橋），拖曳放入、格子間拖曳交換、自動產生可選拍照日期。"""
import html as html_mod
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QImageReader, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from . import theme
from ..core.bridge_photos import (VERSIONS, PhotoPlan, bridge_kind, date_choices, exif_date, is_image, iso, latest_dates,
                                  mark_uploaded, rename_plan, title_key, year_photos)

SLOT_MIME = 'application/x-bridgefill-slot'
THUMB = (220, 150)
PREVIEW_MAX = (1200, 900)


def thumbnail(path, size=THUMB):
    """縮圖（依 EXIF 方向轉正）；讀不到回傳 None。"""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        return None
    return QPixmap.fromImage(image).scaled(*size, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation)


def dropped_paths(mime):
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile() and is_image(url.toLocalFile())]


class PhotoBox(QLabel):
    """一格的照片區：接受檔案拖入；有照片時可拖到另一格交換，並隨格框大小自動等比填滿。"""
    files = Signal(list)
    swap = Signal(int)
    clicked = Signal()

    def __init__(self, index, parent=None):
        super().__init__(parent)
        self.index = index
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(110, 90)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setWordWrap(True)
        self.has_photo = False
        self._source_pixmap = None
        self.press = None
        self.highlight(False)

    def sizeHint(self):
        return QSize(THUMB[0], THUMB[1])

    def set_photo_pixmap(self, pixmap):
        self._source_pixmap = pixmap if (pixmap is not None and not pixmap.isNull()) else None
        self._update_scaled_pixmap()

    def clear_photo(self):
        self._source_pixmap = None
        self.clear()

    def _update_scaled_pixmap(self):
        if self._source_pixmap is None or self._source_pixmap.isNull():
            return
        rect = self.contentsRect()
        avail_w = max(rect.width() - 4, THUMB[0] if rect.width() < 40 else 40)
        avail_h = max(rect.height() - 4, THUMB[1] if rect.height() < 40 else 40)
        scaled = self._source_pixmap.scaled(
            avail_w, avail_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        super().setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._source_pixmap is not None:
            self._update_scaled_pixmap()

    def highlight(self, on):
        t = theme.tokens()
        border = f"2px solid {t['accent']}" if on else (f"1px solid {t['border_strong']}" if self.has_photo else f"2px dashed {t['border_strong']}")
        self._skip_retheme = True
        self.setStyleSheet(f"QLabel{{border:{border}; border-radius:4px; background:{t['surface_alt']}; color:{t['text_muted']};}}")

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if dropped_paths(mime) or (mime.hasFormat(SLOT_MIME) and int(bytes(mime.data(SLOT_MIME)).decode()) != self.index):
            event.acceptProposedAction()
            self.highlight(True)

    def dragLeaveEvent(self, event):
        self.highlight(False)

    def dropEvent(self, event):
        self.highlight(False)
        mime = event.mimeData()
        if mime.hasFormat(SLOT_MIME):
            self.swap.emit(int(bytes(mime.data(SLOT_MIME)).decode()))
        else:
            self.files.emit(dropped_paths(mime))
        event.acceptProposedAction()

    def mousePressEvent(self, event):
        self.press = event.position().toPoint()

    def mouseMoveEvent(self, event):
        if self.press is None or not self.has_photo:
            return
        if (event.position().toPoint() - self.press).manhattanLength() < 8:
            return
        mime = QMimeData()
        mime.setData(SLOT_MIME, str(self.index).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        if self.pixmap() is not None and not self.pixmap().isNull():
            drag.setPixmap(self.pixmap().scaled(110, 75, Qt.AspectRatioMode.KeepAspectRatio))
            drag.setHotSpot(QPoint(55, 37))
        self.press = None
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event):
        if self.press is not None:
            self.clicked.emit()
        self.press = None


class SlotWidget(QFrame):
    def __init__(self, index, panel):
        super().__init__()
        self.index, self.panel = index, panel
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.title = QLabel('')
        self.title.setStyleSheet('font-weight:bold;')
        self.box = PhotoBox(index)
        self.box.files.connect(lambda paths: panel.place(paths, index))
        self.box.swap.connect(lambda other: panel.swap(other, index))
        self.box.clicked.connect(self.browse)
        self.date = QComboBox(editable=True)
        self.date.setToolTip('拍照日期：自動列出照片拍攝日期（EXIF）、本期檢測日期與前後幾天、今天；也可直接輸入 YYYY-MM-DD')
        self.date.currentTextChanged.connect(self.changed)
        self.note = QLineEdit()
        self.note.setPlaceholderText('照片說明（選填）')
        self.note.textChanged.connect(self.changed)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        clear = QPushButton('清除')
        clear.setMinimumWidth(40)
        clear.clicked.connect(lambda: panel.clear(index))
        self.pick = QCheckBox('選取')
        self.pick.setToolTip('勾選的照片會在按「上傳選取的照片」時上傳（已上傳或網站已有的不能勾選）')
        self.pick.toggled.connect(lambda on: panel.set_picked(index, on))
        head = QHBoxLayout()
        head.addWidget(self.pick)
        head.addWidget(self.title, 1)
        head.addWidget(clear)
        dates = QHBoxLayout()
        dates.addWidget(QLabel('日期'))
        dates.addWidget(self.date, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)
        layout.addLayout(head)
        layout.addWidget(self.box, 1)
        layout.addLayout(dates)
        layout.addWidget(self.note)
        layout.addWidget(self.status)
        self.loading = False

    def browse(self):
        start = str(Path(self.panel.last_folder or Path.home()))
        slot_title = self.panel.plan.slots[self.index].title if self.index < len(self.panel.plan.slots) else self.title.text()
        paths, _ = QFileDialog.getOpenFileNames(self, f'選擇「{slot_title}」照片', start,
                                                '照片 (*.jpg *.jpeg *.png *.bmp *.gif)')
        if paths:
            self.panel.place(paths, self.index)

    def changed(self, *_):
        if self.loading:
            return
        slot = self.panel.plan.slots[self.index]
        if slot.is_remote_preview:
            return
        slot.date, slot.note = self.date.currentText().strip(), self.note.text().strip()
        self.date.setStyleSheet('' if not slot.path or iso(slot.date) else 'background:#f8cbad;')
        self.panel.changed.emit()

    def show_slot(self, slot, choices):
        self.loading = True
        remote_title = str(getattr(slot, 'remote_title', '') or '').strip()
        mismatched = bool(remote_title and title_key(remote_title) != title_key(slot.title))
        if mismatched:
            self.title.setTextFormat(Qt.TextFormat.RichText)
            self.title.setText(
                f"{html_mod.escape(slot.title)} "
                f"<span style='color:#b45309; font-weight:normal;'>（{html_mod.escape(remote_title)}）</span>"
            )
            self.title.setToolTip(
                f'目標標題：{slot.title}\n網站目前標題：{remote_title}（與目標不同，可拖曳調整位置後按「修正照片標題…」）'
            )
        else:
            self.title.setTextFormat(Qt.TextFormat.PlainText)
            self.title.setText(slot.title)
            self.title.setToolTip('')
        self.box.has_photo = bool(slot.path)
        picture = thumbnail(slot.path, size=PREVIEW_MAX) if slot.path else None
        if picture is not None:
            self.box.set_photo_pixmap(picture)
            if getattr(slot, 'is_remote_preview', False):
                self.box.setToolTip(
                    f'網站照片簿回讀預覽（暫存檔，修正標題後自動清除）\n'
                    f'網站標題：{remote_title or slot.title}\n'
                    '拖到其他格子可調整對應方向，再按「修正照片標題…」會自動帶入目標標題'
                )
            else:
                self.box.setToolTip(f'{slot.path}\n拖到其他格子可交換；點一下可換照片')
        else:
            self.box.clear_photo()
            self.box.setText(('讀不到照片：' + Path(slot.path).name) if slot.path else '把照片拖到這裡\n（或點一下選擇）')
            self.box.setToolTip('可從檔案總管拖入；一次拖多張會依序放進空的格子')
        self.box.highlight(False)
        self.date.clear()
        own = [exif_date(slot.path)] if slot.path and not getattr(slot, 'is_remote_preview', False) else []
        self.date.addItems(date_choices(self.panel.inspection_date, own + choices))
        self.date.setCurrentText(slot.date)
        self.date.setEnabled(bool(slot.path) and not getattr(slot, 'is_remote_preview', False))
        self.note.setText(slot.note)
        self.note.setReadOnly(bool(getattr(slot, 'is_remote_preview', False)))
        self.status.setText(slot.status)
        done = slot.status.startswith(('已上傳', '網站已有')) or bool(getattr(slot, 'is_remote_preview', False))
        self.status._skip_retheme = True
        self.status.setStyleSheet(
            f"color:{theme.adapt_fg('#b45309')};" if mismatched else (
                f"color:{theme.adapt_fg('#2e7d32')};" if done else (
                    f"color:{theme.adapt_fg('#c00000')};" if slot.status else ''
                )
            )
        )
        usable = slot.ready and not done
        self.pick.blockSignals(True)
        self.pick.setEnabled(usable)
        self.pick.setChecked(usable and self.index in self.panel.picked)
        self.pick.blockSignals(False)
        self._skip_retheme = True
        if self.pick.isChecked():
            self.setStyleSheet(f"SlotWidget{{border:2px solid {theme.tokens()['accent']};}}")
        elif mismatched:
            self.setStyleSheet(f"SlotWidget{{border:2px solid {theme.tokens()['warn_bd']}; background:{theme.tokens()['warn_bg']};}}")
        else:
            self.setStyleSheet('')
        self.loading = False
        self.date._skip_retheme = True
        self.date.setStyleSheet(
            '' if not slot.path or getattr(slot, 'is_remote_preview', False) or iso(slot.date)
            else f"background:{theme.adapt_bg('#f8cbad')}; color:{theme.tokens()['text']};"
        )


class PhotoPanel(QWidget):
    changed = Signal()
    upload = Signal()
    choose = Signal()                 # 選擇橋梁（輸入橋名或二代系統ID，不需掃描）
    choose_list = Signal()            # 從橋梁總表選擇橋梁（不需掃描）
    pull = Signal()                   # 從網站照片簿回讀本年度照片預覽（修正標題後自動清除暫存）
    rename = Signal()                 # 修正照片標題（照片簿本年度標題手動或自動修正）
    edit_titles = Signal()            # 各縣市政府自訂六張基本照片標題設定

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan = PhotoPlan.create('')
        self.site_river_cross, self.inspection_date, self.last_folder, self.agency = '', '', '', ''
        self.picked = set()             # 勾選要上傳的格子（多選上傳）
        explain = QLabel('不需掃描：按「選擇橋梁…」輸入橋名或二代系統ID，或按「從總表選橋…」挑選橋梁即可（也可沿用已掃描的橋）。依基本資料「是否為跨水橋」產生六張照片的格子。把照片從檔案總管拖到格子（一次拖多張會依序放入空格），'
                         '格子之間拖曳可交換；拍照日期自動帶照片拍攝日期，沒有則用本期檢測日期。'
                         '上傳到網站「照片簿」，已有同標題的照片不會重複上傳，程式不刪除照片。')
        explain.setWordWrap(True)
        self.kind = QComboBox()
        self.kind.addItems(list(VERSIONS))
        self.kind.setToolTip('預設：管理機關的縣市政府有自訂標題 → 自訂版本；雲林縣政府 → 雲林縣（陸橋用雲林縣陸橋）；'
                             '其他依基本資料「是否為跨水橋」：是 → 跨水橋，否 → 陸橋')
        self.kind.currentTextChanged.connect(self.set_kind)
        self.kind_note = QLabel('')
        self.all_date = QComboBox(editable=True)
        self.all_date.setMinimumContentsLength(10)
        self.all_date.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        apply = QPushButton('全部套用此日期')
        apply.clicked.connect(self.apply_date)
        self.upload_button = QPushButton('上傳選取的照片')
        self.upload_button.setToolTip('只上傳勾選「選取」的照片（一次最多六張），逐張：先核對照片簿 → 填入日期、標題、說明與照片 → 送出 → 重新讀照片簿核對')
        self.sync_list_check = QCheckBox('同步到總表')
        self.sync_list_check.setChecked(True)
        self.sync_list_check.setToolTip('本年度六張基本照片齊全時，自動將橋梁總表「六張基本照片拍攝」更新為「是」（若已為「是」則不再重複寫入）')
        pick_all, pick_none = QPushButton('全選'), QPushButton('全不選')
        pick_all.setToolTip('勾選所有可上傳的照片（已上傳、網站已有的除外）')
        pick_all.clicked.connect(lambda: self.pick_all(True))
        pick_none.clicked.connect(lambda: self.pick_all(False))
        self.upload_button.clicked.connect(self.upload.emit)
        self.kind_note.setWordWrap(True)
        self.bridge_label = QLabel('尚未選擇橋梁')
        self.bridge_label.setStyleSheet('font-weight:bold;')
        self.bridge_label.setWordWrap(True)
        self.bridge_label.setMinimumWidth(100)
        self.bridge_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.book_label = QLabel('')
        self.book_label.setWordWrap(True)
        self.book_dates = {}            # 照片簿各標題最新拍照日期（選擇橋梁或切到本頁時讀取）
        pick = QPushButton('選擇橋梁…')
        pick.setToolTip('不需掃描：輸入橋名或二代系統ID，程式只查詢並讀取基本資料就能上傳照片')
        pick.clicked.connect(self.choose.emit)
        pick_list = QPushButton('從總表選橋…')
        pick_list.setToolTip('直接從本機 Excel 或 Google 橋梁總表挑選橋梁（自動帶入二代系統ID與鄉鎮，不需掃描）')
        pick_list.clicked.connect(self.choose_list.emit)
        self.pick_button = pick
        self.pick_list_button = pick_list
        self.pull_button = QPushButton('回讀本期照片')
        self.pull_button.setToolTip('從網站照片簿下載本年度照片到暫存區預覽，若標題與目標不同會於上方括號顯示；修正照片標題後自動清除暫存檔')
        self.pull_button.clicked.connect(self.pull.emit)
        self.pull_button.setEnabled(False)
        self.rename_button = QPushButton('修正照片標題…')
        self.rename_button.setToolTip('檢視並修正網站照片簿本年度照片的標題（日期、說明、照片不動，不刪除）')
        self.rename_button.clicked.connect(self.rename.emit)
        self.rename_button.setEnabled(False)
        self.titles_button = QPushButton('各縣市標題設定…')
        self.titles_button.setToolTip('自訂各縣市政府跨水橋／陸橋的六張基本照片標題')
        self.titles_button.clicked.connect(self.edit_titles.emit)
        for btn in (apply, self.upload_button, pick_all, pick_none, pick, pick_list, self.pull_button, self.rename_button, self.titles_button):
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.book_photos, self.book_year = [], ''
        which = QHBoxLayout()
        which.addWidget(QLabel('橋梁'))
        which.addWidget(pick)
        which.addWidget(pick_list)
        which.addWidget(self.bridge_label, 1)
        top = QHBoxLayout()
        top.addWidget(QLabel('橋梁類型'))
        top.addWidget(self.kind)
        top.addWidget(self.titles_button)
        top.addWidget(self.kind_note, 1)
        date_group = QWidget()
        dg = QHBoxLayout(date_group)
        dg.setContentsMargins(0, 0, 0, 0)
        dg.setSpacing(6)
        dg.addWidget(QLabel('日期'))
        dg.addWidget(self.all_date)
        dg.addWidget(apply)
        actions = theme.FlowLayout(hspacing=6, vspacing=6)
        actions.addWidget(date_group)
        actions.addWidget(self.pull_button)
        actions.addWidget(self.rename_button)
        actions.addWidget(pick_all)
        actions.addWidget(pick_none)
        actions.addWidget(self.upload_button)
        actions.addWidget(self.sync_list_check)
        self.summary = QLabel('')
        self.summary.setWordWrap(True)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.slots = []
        for index in range(6):
            widget = SlotWidget(index, self)
            grid.addWidget(widget, index // 3, index % 3)
            self.slots.append(widget)
        layout = QVBoxLayout(self)
        layout.addWidget(explain)
        layout.addLayout(which)
        layout.addWidget(self.book_label)
        layout.addLayout(top)
        layout.addLayout(actions)
        layout.addLayout(grid, 1)
        layout.addWidget(self.summary)
        self.setAcceptDrops(True)
        self.refresh()

    # 拖到格子以外的地方：依序放進空格
    def dragEnterEvent(self, event):
        if dropped_paths(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.place(dropped_paths(event.mimeData()), 0, single_here=False)
        event.acceptProposedAction()

    def set_context(self, river_cross='', inspection_date='', plan=None, agency=''):
        """掃描或開啟掃描檔後：依管理機關（雲林縣政府）與基本資料決定版本；plan 為上次存的安排。"""
        self.site_river_cross, self.inspection_date, self.agency = river_cross, inspection_date, agency or ''
        if plan is None:
            plan = PhotoPlan.create(river_cross, agency=agency)
        elif not plan.kind:
            plan.kind = bridge_kind(plan.river_cross or river_cross, agency)
        self.plan = plan
        self.picked = {i for i in range(len(self.plan.slots)) if self.usable(i)}
        self.kind.blockSignals(True)
        self.kind.setCurrentText(self.plan.kind)
        self.kind.blockSignals(False)
        self.refresh()

    def set_bridge(self, text):
        self.bridge_label.setText(text)
        self.book_dates = {}
        self.book_photos = []
        self.book_year = ''
        self.book_label.setText('')
        self.pull_button.setText('回讀本期照片')
        self.pull_button.setEnabled(False)

    def set_book(self, photos, year, error=''):
        """網站照片簿：顯示最新照片的拍照日期與各標題最新日期；本年度已有的標「網站已有」並取消勾選。"""
        if error:
            self.book_dates = {}
            self.book_label.setText(f'照片簿：讀取失敗（{error}）')
            self.book_label.setStyleSheet('color:#c00000;')
            return []
        self.book_dates, newest = latest_dates(photos)
        self.book_photos, self.book_year = list(photos), str(year)
        renames = rename_plan(photos, year, self.plan.kind or self.kind.currentText())
        yr_items = year_photos(photos, year)
        has_year = bool(yr_items)
        self.pull_button.setText(f'回讀本期照片（{len(yr_items)} 張）' if yr_items else '回讀本期照片')
        self.pull_button.setEnabled(has_year)
        self.rename_button.setText(f'修正照片標題（建議 {len(renames)} 張）…' if renames else '修正照片標題…')
        self.rename_button.setEnabled(bool(renames or has_year))
        self.rename_button.setVisible(True)
        marked = mark_uploaded(self.plan, photos, year)
        self.picked = {i for i in self.picked if self.usable(i)}
        if not photos:
            text = '照片簿：目前沒有照片'
        else:
            text = f'照片簿最新照片：{newest}' + ('（本年度已上傳過）' if newest.startswith(str(year)) else f'（{year} 年尚未上傳）')
            mine = [f'{t} {self.book_dates[t]}' for t in (s.title for s in self.plan.slots) if t in self.book_dates]
            if mine:
                text += '；各張最新：' + '、'.join(mine)
        self.book_label.setText(text)
        self.book_label.setStyleSheet('color:#2e7d32;' if newest.startswith(str(year)) else 'color:#7a4d00;')
        self.refresh()
        return marked

    def refresh_kinds(self):
        """版本清單（含各縣市政府自訂）改變後重新列出，維持目前選的版本。"""
        current = self.kind.currentText()
        self.kind.blockSignals(True)
        self.kind.clear()
        self.kind.addItems(list(VERSIONS))
        self.kind.setCurrentText(current if current in VERSIONS else (self.plan.kind or '跨水橋'))
        self.kind.blockSignals(False)

    def set_kind(self, text):
        self.plan = PhotoPlan.create(self.plan.river_cross or self.site_river_cross, self.plan, kind=text)
        if self.book_year:                               # 換版本：重新判斷要修正標題的照片
            renames = rename_plan(self.book_photos, self.book_year, text)
            has_year = any(str(p.get('date') or '').startswith(str(self.book_year)) for p in self.book_photos)
            self.rename_button.setText(f'修正照片標題（建議 {len(renames)} 張）…' if renames else '修正照片標題…')
            self.rename_button.setEnabled(bool(renames or has_year))
            self.rename_button.setVisible(True)
        self.refresh()
        self.changed.emit()

    def place(self, paths, index, single_here=True):
        paths = [p for p in paths if is_image(p)]
        if not paths:
            return
        self.last_folder = str(Path(paths[0]).parent)
        if not single_here and len(paths) == 1:
            index = next((i for i, s in enumerate(self.plan.slots) if not s.path), index)
        before = {i for i, s in enumerate(self.plan.slots) if s.path}
        rest = self.plan.place(paths, self.inspection_date, index)
        self.picked |= {i for i, s in enumerate(self.plan.slots) if s.path and (i not in before or i == index)}   # 新放入的預設勾選
        self.refresh(f'有 {len(rest)} 張沒有空格可放：' + '、'.join(Path(p).name for p in rest) if rest else '')
        self.changed.emit()

    def swap(self, a, b):
        self.plan.swap(a, b)
        if (a in self.picked) != (b in self.picked):
            self.picked ^= {a, b}
        self.refresh()
        self.changed.emit()

    def clear(self, index):
        slot = self.plan.slots[index]
        slot.path, slot.date, slot.note, slot.status = '', '', '', ''
        slot.remote_title, slot.remote_id, slot.is_remote_preview = '', '', False
        self.refresh()
        self.changed.emit()

    def clear_remote_previews(self):
        """清除所有網站回讀暫存預覽格（不影響使用者自行放入的本機照片）。"""
        changed = False
        for slot in self.plan.slots:
            if slot.is_remote_preview:
                slot.path, slot.date, slot.note = '', '', ''
                slot.remote_title, slot.remote_id, slot.is_remote_preview = '', '', False
                changed = True
        if changed:
            self.refresh()
        return changed

    def usable(self, index):
        slot = self.plan.slots[index]
        return slot.ready and not slot.status.startswith(('已上傳', '網站已有'))

    def set_picked(self, index, on):
        (self.picked.add if on else self.picked.discard)(index)
        self.refresh()

    def pick_all(self, on):
        self.picked = {i for i in range(len(self.plan.slots)) if self.usable(i)} if on else set()
        self.refresh()

    def selected_slots(self):
        """勾選且可上傳的照片（依格子順序）。"""
        return [self.plan.slots[i] for i in sorted(self.picked) if i < len(self.plan.slots) and self.usable(i)]

    def apply_date(self):
        value = iso(self.all_date.currentText())
        if not value:
            return
        for slot in self.plan.slots:
            if slot.path:
                slot.date = value
        self.refresh()
        self.changed.emit()

    def refresh(self, message=''):
        photo_dates = [exif_date(s.path) for s in self.plan.slots if s.path]
        for widget, slot in zip(self.slots, self.plan.slots):
            widget.show_slot(slot, photo_dates)
        current = self.all_date.currentText()
        self.all_date.clear()
        self.all_date.addItems(date_choices(self.inspection_date, photo_dates))
        if current:
            self.all_date.setCurrentText(current)
        site = self.site_river_cross
        notes = []
        if '雲林' in self.agency:
            notes.append(f'管理機關：{self.agency}（雲林縣版本）')
        notes.append(f'是否為跨水橋＝{site}' if site else '尚未讀到基本資料，請確認類型')
        self.kind_note.setText('（' + '；'.join(notes) + '）')
        ready = sum(s.ready for s in self.plan.slots)
        filled = sum(bool(s.path) for s in self.plan.slots)
        done = sum(s.status.startswith(('已上傳', '網站已有')) for s in self.plan.slots)
        chosen = len(self.selected_slots())
        self.summary.setText((message + '\n' if message else '') +
                             f'已放入 {filled}／6 張，可上傳 {ready} 張，已選取 {chosen} 張，已完成 {done} 張')
        self.upload_button.setText(f'上傳選取的照片（{chosen}）')
        self.upload_button.setEnabled(chosen > 0)
