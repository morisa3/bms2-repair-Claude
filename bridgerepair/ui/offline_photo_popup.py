"""離線缺失照片與文字敘述檢視小窗（沿用填報助手 PhotoPopupDialog 版型，改為完全離線本機照片）。

特色：
- 單一非強制浮動小窗重複使用：在比對模式點擊不同列的 [照片] 即時切換內容。
- 支援「前一期」、「最新期」、「前後期並排」三種觀看模式。
- 保留完整劣化文字敘述（構件、位置、DERU、劣化類型、劣化位置、工法、數量單位、備註）與本機照片檢視；
  勾選「只看照片」時收合文字敘述，最大化照片觀看空間。
- 若該橋照片尚未下載，顯示提示並提供一鍵觸發「下載本橋系統照片」。
"""
from __future__ import annotations

from pathlib import Path
import re
import shutil

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QImageReader, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme

from ..core.compare import CompareRow

_BAD_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _clean_name_part(text: str) -> str:
    s = _BAD_FILENAME_RE.sub('_', str(text or '').strip())
    s = re.sub(r'\s+', ' ', s).strip(' ._')
    return s


def build_defect_photo_stem(component_name: str, deterioration: str, src_path: Path) -> str:
    """組裝複製至 05.otherPic 的檔名主幹：「構件_缺失樣態」（示意圖自動補 _示意圖）。"""
    comp = _clean_name_part(component_name)
    det = _clean_name_part(deterioration)
    if comp and det:
        stem = f'{comp}_{det}'
    else:
        stem = comp or det or _clean_name_part(src_path.stem) or '缺失照片'
    if '_示意圖' in src_path.stem and not stem.endswith('_示意圖'):
        stem = f'{stem}_示意圖'
    return stem[:110].rstrip(' ._') or '缺失照片'


def _same_file_bytes(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def copy_photo_to_other_pic(
    src_path: str | Path,
    dest_dir: str | Path,
    component_name: str,
    deterioration: str,
) -> tuple[Path, bool]:
    """將比對模式系統照片複製至 05.otherPic，檔名改為「構件_缺失樣態」。

    回傳 (目標路徑, 是否實際複製)：
    - 若目標資料夾已有完全相同內容的照片（以同前綴比對），回傳 (既有檔路徑, False) 避免重複複製。
    - 若已有同名但不同內容的照片，自動加上 _2、_3… 編號，絕不覆蓋既有檔案。
    """
    src = Path(src_path)
    if not src.is_file():
        raise FileNotFoundError(f'找不到來源照片：{src}')
    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = build_defect_photo_stem(component_name, deterioration, src)
    suffix = src.suffix or '.jpg'

    # 檢查同前綴既有檔案是否已有完全相同的照片內容
    for existing in sorted(target_dir.glob(f'{stem}*{suffix}')):
        if existing.is_file() and _same_file_bytes(src, existing):
            return existing, False

    candidate = target_dir / f'{stem}{suffix}'
    n = 2
    while candidate.exists():
        candidate = target_dir / f'{stem}_{n}{suffix}'
        n += 1
    shutil.copy2(src, candidate)
    return candidate, True


def _load_pixmap(path: str, max_dim: int = 1600) -> QPixmap:
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and (size.width() > max_dim or size.height() > max_dim):
        size.scale(QSize(max_dim, max_dim), Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(size)
    img = reader.read()
    return QPixmap.fromImage(img) if not img.isNull() else QPixmap()


class _FitPhotoLabel(QLabel):
    """等比縮放到可用空間的照片預覽框，雙擊以系統預設程式開啟。"""

    double_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(240, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet('background:#1e2228; color:#cbd5e1; border-radius:4px;')
        self._pix: QPixmap | None = None

    def set_photo(self, path: str | None, placeholder: str = '（無照片）'):
        self._pix = _load_pixmap(path) if path and Path(path).is_file() else None
        self._placeholder = placeholder
        self._redraw()

    def _redraw(self):
        if self._pix is None or self._pix.isNull():
            self.setPixmap(QPixmap())
            self.setText(getattr(self, '_placeholder', '（無照片）'))
            return
        avail = self.size()
        if avail.width() < 20 or avail.height() < 20:
            return
        self.setPixmap(self._pix.scaled(
            avail, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
        ))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._pix is not None:
            self._redraw()

    def mouseDoubleClickEvent(self, event):
        self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)


class _SideDetailPane(QWidget):
    """單期（前一期或最新期）的劣化文字敘述＋本機照片檢視面板。"""

    download_requested = Signal()
    photo_copied = Signal(str)

    def __init__(self, banner_text: str, banner_style: str, parent=None):
        super().__init__(parent)
        self._photos: list[str] = []
        self._index = 0
        self._copy_target: Path | None = None
        self._section_name: str = ''
        self._row: CompareRow | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        banner_row = QHBoxLayout()
        banner_row.setContentsMargins(0, 0, 0, 0)
        banner_row.setSpacing(6)
        self.banner = QLabel(banner_text)
        self.banner.setStyleSheet(banner_style)
        self.banner.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.copy_text_btn = QPushButton('📋 複製文字說明')
        self.copy_text_btn.setToolTip('一鍵複製此筆劣化的完整文字說明（亦可直接用滑鼠選取下方任意欄位文字按 Ctrl+C）')
        self.copy_text_btn.setEnabled(False)
        self.copy_text_btn.clicked.connect(self.copy_description)
        banner_row.addWidget(self.banner, 1)
        banner_row.addWidget(self.copy_text_btn)
        lay.addLayout(banner_row)

        # ── 文字敘述區（與系統第二級檢視頁欄位一致；所有文字皆可滑鼠選取複製）──
        self.info_frame = QFrame()
        self.info_frame.setObjectName('BasicBar')
        grid = QGridLayout(self.info_frame)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(3)

        sel_flags = Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        self._fields: dict[str, QLabel] = {}
        rows_spec = (
            (('component', '構件'), ('position', '位置')),
            (('deru', 'DERU'), ('deterioration', '劣化類型')),
            (('method', '維修工法'), ('amount', '數量／單位')),
            (('d_location', '劣化位置'), None),
            (('remark', '備註敘述'), None),
        )
        for r_idx, pair in enumerate(rows_spec):
            left_spec, right_spec = pair
            k1, lbl1 = left_spec
            h1 = QLabel(f'<b>{lbl1}：</b>')
            h1.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
            v1 = QLabel('')
            v1.setWordWrap(True)
            v1.setTextInteractionFlags(sel_flags)
            self._fields[k1] = v1
            grid.addWidget(h1, r_idx, 0)
            if right_spec is None:
                grid.addWidget(v1, r_idx, 1, 1, 3)
            else:
                grid.addWidget(v1, r_idx, 1)
                k2, lbl2 = right_spec
                h2 = QLabel(f'<b>{lbl2}：</b>')
                h2.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
                v2 = QLabel('')
                v2.setWordWrap(True)
                v2.setTextInteractionFlags(sel_flags)
                self._fields[k2] = v2
                grid.addWidget(h2, r_idx, 2)
                grid.addWidget(v2, r_idx, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        lay.addWidget(self.info_frame)

        # ── 未下載照片提示條 ──
        self.missing_bar = QFrame()
        self.missing_bar.setStyleSheet('QFrame{background:#fff8e6; border:1px solid #e69500; border-radius:4px;}')
        mb_lay = QHBoxLayout(self.missing_bar)
        mb_lay.setContentsMargins(8, 4, 8, 4)
        self.missing_label = QLabel('')
        self.missing_label.setWordWrap(True)
        self.missing_label.setStyleSheet('color:#92400e; border:none;')
        self.missing_btn = QPushButton('⬇ 下載本橋系統照片')
        theme.primary(self.missing_btn)
        self.missing_btn.clicked.connect(self.download_requested)
        mb_lay.addWidget(self.missing_label, 1)
        mb_lay.addWidget(self.missing_btn)
        self.missing_bar.hide()
        lay.addWidget(self.missing_bar)

        # ── 大圖預覽 ──
        self.viewer = _FitPhotoLabel()
        self.viewer.double_clicked.connect(self.open_current_photo)
        lay.addWidget(self.viewer, 1)

        # ── 照片切換列與縮圖條 ──
        nav = QHBoxLayout()
        nav.setContentsMargins(4, 0, 4, 0)
        self.prev_btn = QPushButton('◀ 上一張')
        self.next_btn = QPushButton('下一張 ▶')
        self.copy_one_btn = QPushButton('📥 複製到 05.otherPic')
        self.copy_one_btn.setToolTip('將目前這張照片複製到本橋 05.otherPic，檔名自動改為「構件_缺失樣態」')
        self.copy_all_btn = QPushButton('📥 本筆全部')
        self.copy_all_btn.setToolTip('將此筆缺失的全部照片複製到 05.otherPic，檔名自動改為「構件_缺失樣態」')
        self.copy_all_btn.hide()
        self.open_btn = QPushButton('以預設程式開啟')
        self.photo_caption = QLabel('')
        self.photo_caption.setStyleSheet('color:#555; font-size:9pt;')
        self.photo_caption.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn.clicked.connect(lambda: self.step(1))
        self.copy_one_btn.clicked.connect(self.copy_current_photo)
        self.copy_all_btn.clicked.connect(self.copy_all_photos)
        self.open_btn.clicked.connect(self.open_current_photo)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.next_btn)
        nav.addWidget(self.photo_caption, 1)
        nav.addWidget(self.copy_one_btn)
        nav.addWidget(self.copy_all_btn)
        nav.addWidget(self.open_btn)
        lay.addLayout(nav)

        self.strip = QListWidget()
        self.strip.setFlow(QListWidget.Flow.LeftToRight)
        self.strip.setWrapping(False)
        self.strip.setIconSize(QSize(72, 54))
        self.strip.setFixedHeight(80)
        self.strip.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip.currentRowChanged.connect(self._select_photo)
        self.strip.itemDoubleClicked.connect(lambda _i: self.open_current_photo())
        lay.addWidget(self.strip)

    def set_copy_target(self, target: Path | None):
        self._copy_target = Path(target) if target else None
        self._update_copy_buttons()

    def _update_copy_buttons(self):
        can_copy = bool(self._copy_target and self._photos)
        self.copy_one_btn.setEnabled(can_copy)
        self.copy_all_btn.setVisible(len(self._photos) > 1)
        self.copy_all_btn.setEnabled(can_copy)
        if len(self._photos) > 1:
            self.copy_all_btn.setText(f'📥 複製全部({len(self._photos)})')

    def set_photos_only(self, on: bool):
        self.info_frame.setVisible(not on)

    def set_row(self, section_name: str, row: CompareRow | None, period_date: str = ''):
        self._section_name = section_name or ''
        self._row = row
        side_prefix = '【前一期' if '前期' in self.banner.text() or '前一期' in self.banner.text() else '【最新期'
        self.banner.setText(f'{side_prefix}{" " + period_date if period_date and period_date != "—" else ""}】')
        if row is None:
            for lbl in self._fields.values():
                lbl.setText('—')
            self.copy_text_btn.setEnabled(False)
            self._photos = []
            self.missing_bar.hide()
            self.strip.clear()
            self.strip.hide()
            self.viewer.set_photo(None, '（此期無對應劣化紀錄）')
            self.photo_caption.setText('')
            for b in (self.prev_btn, self.next_btn, self.open_btn):
                b.setEnabled(False)
            self._update_copy_buttons()
            return

        self.copy_text_btn.setEnabled(True)
        self._fields['component'].setText(section_name)
        self._fields['position'].setText(row.position or '—')
        self._fields['deru'].setText(f'D={row.d or "-"}  E={row.e or "-"}  R={row.r or "-"}  U={row.u or "-"}')
        self._fields['deterioration'].setText(row.deterioration or '—')
        self._fields['method'].setText(row.method or '—')
        qty = f'{row.amount} {row.unit}'.strip()
        self._fields['amount'].setText(qty or '—')
        self._fields['d_location'].setText(row.d_location or '—')
        self._fields['remark'].setText(row.remark or '—')

        self._photos = [p for p in (row.local_photos or []) if Path(p).is_file()]
        missing = max(0, len(row.remote_photos or []) - len(self._photos))
        if missing:
            self.missing_label.setText(f'系統有 {len(row.remote_photos)} 張照片，尚有 {missing} 張未下載至本機（03.brigdePic）。')
            self.missing_bar.show()
        else:
            self.missing_bar.hide()

        self.strip.blockSignals(True)
        self.strip.clear()
        for idx, p in enumerate(self._photos, 1):
            name = Path(p).name
            kind_txt = f'示意圖' if '_示意圖' in name else f'照片 {idx}'
            pix = _load_pixmap(p, max_dim=140)
            item = QListWidgetItem(kind_txt)
            if not pix.isNull():
                item.setIcon(pix)
            item.setToolTip(name)
            self.strip.addItem(item)
        self.strip.blockSignals(False)
        self.strip.setVisible(len(self._photos) > 1)

        if self._photos:
            self._index = 0
            self.strip.setCurrentRow(0)
            self._select_photo(0)
        else:
            self._index = 0
            msg = '（尚無本機照片：請按上方「下載本橋系統照片」）' if row.remote_photos else '（此筆缺失在系統中無附照片）'
            self.viewer.set_photo(None, msg)
            self.photo_caption.setText('0 張照片')
            for b in (self.prev_btn, self.next_btn, self.open_btn):
                b.setEnabled(False)
        self._update_copy_buttons()

    def _select_photo(self, index: int):
        if not (0 <= index < len(self._photos)):
            return
        self._index = index
        path = self._photos[index]
        self.viewer.set_photo(path)
        self.photo_caption.setText(f'{index + 1}／{len(self._photos)}　{Path(path).name}')
        multi = len(self._photos) > 1
        self.prev_btn.setEnabled(multi)
        self.next_btn.setEnabled(multi)
        self.open_btn.setEnabled(True)

    def step(self, delta: int):
        if len(self._photos) > 1:
            nxt = (self._index + delta) % len(self._photos)
            self.strip.setCurrentRow(nxt)

    def formatted_description(self) -> str:
        """組裝此筆缺失的完整文字說明（供一鍵複製）。"""
        comp = self._fields['component'].text().strip()
        if not comp or comp == '—':
            return ''
        parts = [self.banner.text().strip()]
        for key, title in (
            ('component', '構件'),
            ('position', '位置'),
            ('deru', 'DERU'),
            ('deterioration', '劣化類型'),
            ('method', '維修工法'),
            ('amount', '數量／單位'),
            ('d_location', '劣化位置'),
            ('remark', '備註敘述'),
        ):
            val = self._fields[key].text().strip()
            if val and val != '—':
                parts.append(f'{title}：{val}')
        return '\n'.join(parts)

    def copy_description(self) -> str:
        text = self.formatted_description()
        if not text:
            return ''
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        orig = self.copy_text_btn.text()
        self.copy_text_btn.setText('✓ 已複製')
        QTimer.singleShot(1400, self.copy_text_btn, lambda: self.copy_text_btn.setText(orig))
        return text

    def copy_current_photo(self) -> tuple[Path | None, bool]:
        """複製目前觀看照片至 05.otherPic，檔名為「構件_缺失樣態」。"""
        if not self._copy_target or not (0 <= self._index < len(self._photos)):
            return None, False
        det = self._row.deterioration if self._row is not None else ''
        try:
            dest, copied = copy_photo_to_other_pic(
                self._photos[self._index], self._copy_target, self._section_name, det,
            )
        except OSError as err:
            QMessageBox.warning(self, '複製照片失敗', str(err))
            return None, False
        if copied:
            self.photo_copied.emit(str(dest))
            self.copy_one_btn.setText('✓ 已複製')
        else:
            self.copy_one_btn.setText('✓ 已有相同照片')
        QTimer.singleShot(1600, self.copy_one_btn, lambda: self.copy_one_btn.setText('📥 複製到 05.otherPic'))
        return dest, copied

    def copy_all_photos(self) -> tuple[int, int]:
        """複製此筆缺失全部照片至 05.otherPic，檔名為「構件_缺失樣態」。"""
        if not self._copy_target or not self._photos:
            return 0, 0
        det = self._row.deterioration if self._row is not None else ''
        copied_n = skipped_n = 0
        for p in self._photos:
            try:
                dest, copied = copy_photo_to_other_pic(p, self._copy_target, self._section_name, det)
            except OSError as err:
                QMessageBox.warning(self, '複製照片失敗', str(err))
                break
            if copied:
                copied_n += 1
                self.photo_copied.emit(str(dest))
            else:
                skipped_n += 1
        label = f'✓ 已複製 {copied_n} 張' if copied_n else '✓ 均已存在'
        self.copy_all_btn.setText(label)
        QTimer.singleShot(1600, self.copy_all_btn, self._update_copy_buttons)
        return copied_n, skipped_n

    def open_current_photo(self):
        if 0 <= self._index < len(self._photos):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._photos[self._index]))


class OfflinePhotoPopupDialog(QDialog):
    """離線缺失照片與文字敘述彈出視窗（單一浮動小窗重複使用）。"""

    download_requested = Signal()
    photo_copied = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = 'current'
        self._has_prior = False
        self._has_current = False
        self._last_key: tuple[int, int] | None = None

        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowTitle('缺失文字敘述與照片（離線）')

        self._mode_width: dict[str, int] = {}      # 單期／並排各自的視窗寬度
        self._fitted_key = ''                      # 目前寬度對應的模式（相同時不更動使用者調整的大小）
        self._saved_geom: QRect | None = None      # 關閉前的一般（非最大化）位置大小
        self._saved_max = False
        self._restore_geom: QRect | None = None    # 重開即最大化時，之後還原要用的一般位置大小
        self.resize(self._default_size())

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        bar = QFrame()
        bar.setObjectName('BasicBar')
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(8, 5, 8, 5)
        bar_lay.setSpacing(6)

        self.title_label = QLabel('缺失照片與文字敘述')
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet('font-weight:bold; font-size:9.5pt;')
        bar_lay.addWidget(self.title_label, 1)

        self.btn_prior = QPushButton('前一期')
        self.btn_current = QPushButton('最新期')
        self.btn_both = QPushButton('前後期並排')
        for btn, mode in ((self.btn_prior, 'prior'), (self.btn_current, 'current'), (self.btn_both, 'compare')):
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, m=mode: self._switch_mode(m))
            bar_lay.addWidget(btn)

        self.only_photos_cb = QCheckBox('只看照片')
        self.only_photos_cb.setChecked(False)
        self.only_photos_cb.setToolTip('勾選時隱藏上方文字敘述區，最大化照片觀看空間')
        self.only_photos_cb.toggled.connect(self._toggle_photos_only)
        bar_lay.addWidget(self.only_photos_cb)

        self.download_btn = QPushButton('⬇ 下載系統照片')
        self.download_btn.setToolTip('從網站下載這座橋的前一期與最新期劣化照片到本機 03.brigdePic（需登入）')
        self.download_btn.clicked.connect(self.download_requested)
        bar_lay.addWidget(self.download_btn)
        root.addWidget(bar)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.prior_pane = _SideDetailPane(
            '【前一期】',
            'background:#fef3c7; color:#92400e; font-weight:bold; font-size:9pt; padding:4px 8px; border-bottom:1px solid #f59e0b;',
        )
        self.current_pane = _SideDetailPane(
            '【最新期】',
            'background:#e0f2fe; color:#075985; font-weight:bold; font-size:9pt; padding:4px 8px; border-bottom:1px solid #38bdf8;',
        )
        self.prior_pane.download_requested.connect(self.download_requested)
        self.current_pane.download_requested.connect(self.download_requested)
        self.prior_pane.photo_copied.connect(self.photo_copied)
        self.current_pane.photo_copied.connect(self.photo_copied)
        self.splitter.addWidget(self.prior_pane)
        self.splitter.addWidget(self.current_pane)
        root.addWidget(self.splitter, 1)

        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._step_active(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._step_active(1))

    def _default_size(self) -> QSize:
        owner = self.parentWidget()
        screen = (owner.screen() if owner is not None else None) or QGuiApplication.primaryScreen()
        if screen is None:
            return QSize(1040, 720)
        avail = screen.availableGeometry()
        return QSize(min(1180, max(820, int(avail.width() * 0.68))), min(800, max(580, int(avail.height() * 0.76))))

    def done(self, result: int):
        """關閉（×、Esc）前記住位置大小；系統重新建立視窗時不一定會還原，最大化／最小化後關閉尤其如此。"""
        if self.isVisible():
            special = self.isMaximized() or self.isMinimized()
            self._saved_geom = QRect((self._restore_geom or self.normalGeometry()) if special else self.geometry())
            self._remember_width()
            self._saved_max = bool(self.windowState() & Qt.WindowState.WindowMaximized)
        super().done(result)

    # ---- 單期／並排各自的寬度
    def _width_key(self) -> str:
        both = self.prior_pane.isVisibleTo(self) and self.current_pane.isVisibleTo(self)
        return 'both' if both else 'single'

    def _remember_width(self):
        if self.isVisible() and not (self.isMaximized() or self.isMinimized()):
            self._mode_width[self._width_key()] = self.width()

    def _fit_width(self):
        """並排時加寬、切回單期時縮回原寬（最大化中不動，還原後再套用）。"""
        if not self.isVisible() or self.isMaximized() or self.isMinimized():
            return
        if self._restore_geom is not None:
            self.setGeometry(self._restore_geom)
            self._restore_geom = None
        key, area = self._width_key(), self.screen().availableGeometry()
        if key == self._fitted_key:
            return
        self._fitted_key = key
        want = self._mode_width.get(key)
        if want is None:
            if key == 'single':
                want = self._default_size().width()
            else:
                want = int(self._mode_width.get('single', self.width()) * 1.5)
        self.splitter.updateGeometry()
        self.layout().activate()
        want = max(min(want, area.width() - 20), self.minimumSizeHint().width())
        if want != self.width():
            self.resize(want, self.height())
        over = self.frameGeometry().right() - area.right()
        if over > 0:
            self.move(max(area.left(), self.x() - over), self.y())
        if key == 'both':
            self.splitter.setSizes([1, 1])

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            QTimer.singleShot(0, self, self._fit_width)

    def _present(self):
        """顯示並帶到最前：重開時還原關閉前的大小；最小化中則還原，不停留在工作列。"""
        if not self.isVisible() and self._saved_geom is not None:
            geom = self._saved_geom
            self._fitted_key = ''
            self.setWindowState(Qt.WindowState.WindowNoState)
            least = self.minimumSizeHint()
            if geom.width() < least.width() or geom.height() < least.height():
                geom = QRect(geom.topLeft(), self._default_size())
            if any(s.availableGeometry().contains(geom.center()) for s in QGuiApplication.screens()):
                self.setGeometry(geom)
            else:                                  # 原螢幕已拔除：移回比對資料視窗上
                self.resize(geom.size())
                owner = self.parentWidget()
                if owner is not None:
                    self.move(owner.window().geometry().center() - self.rect().center())
            self._restore_geom = QRect(geom) if self._saved_max else None
            self.showNormal()                      # 先建立一般視窗再最大化，畫面才會確實放大
            if self._saved_max:
                self.showMaximized()
        elif self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
            self.show()
        else:
            self.show()
        self._fit_width()
        self.raise_()
        self.activateWindow()

    @property
    def last_key(self) -> tuple[int, int] | None:
        return self._last_key

    def show_item(
        self,
        mode: str,
        *,
        section_name: str,
        prior_row: CompareRow | None,
        current_row: CompareRow | None,
        prior_date: str = '',
        current_date: str = '',
        title: str = '',
        key: tuple[int, int] | None = None,
        copy_target: Path | None = None,
    ):
        self._last_key = key
        self._has_prior = prior_row is not None
        self._has_current = current_row is not None
        if title:
            self.title_label.setText(title)
            self.setWindowTitle(f'缺失文字與照片（離線）— {title}')
        self.prior_pane.set_copy_target(copy_target)
        self.current_pane.set_copy_target(copy_target)
        self.prior_pane.set_row(section_name, prior_row, prior_date)
        self.current_pane.set_row(section_name, current_row, current_date)
        self._toggle_photos_only(self.only_photos_cb.isChecked())

        # 若兩側都有資料且未特別指定單側，若要求 compare 則並排；單側缺失則自動退回有資料的那側
        if mode == 'compare' and not (self._has_prior and self._has_current):
            mode = 'current' if self._has_current else 'prior'
        elif mode == 'prior' and not self._has_prior and self._has_current:
            mode = 'current'
        elif mode == 'current' and not self._has_current and self._has_prior:
            mode = 'prior'

        self.btn_prior.setEnabled(self._has_prior)
        self.btn_current.setEnabled(self._has_current)
        self.btn_both.setEnabled(self._has_prior and self._has_current)
        self._switch_mode(mode)
        self._present()

    def _switch_mode(self, mode: str):
        self._remember_width()
        self._mode = mode
        for btn, m in ((self.btn_prior, 'prior'), (self.btn_current, 'current'), (self.btn_both, 'compare')):
            btn.blockSignals(True)
            btn.setChecked(mode == m)
            btn.blockSignals(False)
        show_p = mode in ('prior', 'compare') and self._has_prior
        show_c = mode in ('current', 'compare') and self._has_current
        self.prior_pane.setVisible(show_p)
        self.current_pane.setVisible(show_c)
        self._fit_width()

    def _toggle_photos_only(self, on: bool):
        self.prior_pane.set_photos_only(on)
        self.current_pane.set_photos_only(on)

    def _step_active(self, delta: int):
        if self.current_pane.isVisible() and not self.prior_pane.isVisible():
            self.current_pane.step(delta)
        elif self.prior_pane.isVisible() and not self.current_pane.isVisible():
            self.prior_pane.step(delta)
        else:
            self.current_pane.step(delta)
