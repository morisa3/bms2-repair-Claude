"""「獨立視窗」：把主視窗任一滑軌的內容移到獨立視窗（可放在副螢幕），主視窗隱藏該滑軌，收回後恢復。"""
from __future__ import annotations

from PySide6.QtGui import QActionGroup, QGuiApplication
from PySide6.QtWidgets import QMenu, QToolButton, QWidget

from bridgefill.ui import theme

from . import icons
from .dual_screen_dock import DualScreenComparePhotosWindow, SecondaryWindow

TRACKS = {'basic': '📋 基本資料', 'draw': '📐 繪圖工作', 'compare': '📊 比對資料', 'photos': '📷 照片挑選', 'budget': '📝 預算書編制'}
_FALLBACK = ('draw', 'basic', 'compare', 'photos', 'budget')       # 移出目前滑軌後，主視窗改停在哪一軌
_SECOND_FIRST = ('compare', 'photos', 'basic', 'draw', 'budget')    # 指定主螢幕後，獨立視窗先顯示哪一頁


class DetachMixin:
    """RepairWindow 的獨立視窗功能；滑軌、分頁與各頁元件由 RepairWindow 提供。"""

    def _init_detach(self):
        self._detached: list[str] = []
        self._second_win: SecondaryWindow | None = None
        self._second_geom = None
        self._photo_page: DualScreenComparePhotosWindow | None = None

    def _build_detach_button(self) -> QToolButton:
        btn = self.detach_btn = QToolButton()
        btn.setText('🗗 獨立視窗')
        btn.setCheckable(True)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        btn.setToolTip('把目前的滑軌移到獨立視窗（有副螢幕時自動放過去），主視窗先隱藏該滑軌；在獨立視窗按「收回主視窗」即恢復\n'
                       '按右側箭頭可指定主螢幕放哪一項（其餘全部移到副螢幕），或逐項移出、收回')
        btn.clicked.connect(self._on_detach_clicked)
        menu = QMenu(btn)
        menu.aboutToShow.connect(lambda: self._fill_detach_menu(menu))
        btn.setMenu(menu)
        return btn

    def _on_detach_clicked(self):
        self.detach_track(self._active_track)
        self._sync_rail_visibility()            # 按鈕亮起＝有滑軌在獨立視窗，不隨點按切換

    def _fill_detach_menu(self, menu: QMenu):
        menu.clear()
        for key, title in TRACKS.items():
            act = menu.addAction(icons.split_emoji(title)[1], lambda k=key: self.reattach_track(k) if self.is_detached(k) else self.detach_track(k))
            act.setCheckable(True)
            act.setChecked(self.is_detached(key))
        menu.addSeparator()
        menu.addAction('全部收回主視窗', self.reattach_all).setEnabled(bool(self._detached))
        sub = QMenu('指定主螢幕（其餘移到副螢幕）', menu)
        group = QActionGroup(sub)
        for key, title in (*TRACKS.items(), ('', '不指定（全部收回主視窗）')):
            if not key:
                sub.addSeparator()
            act = sub.addAction(icons.split_emoji(title)[1] if key else title, lambda k=key: self.choose_main_track(k))
            act.setCheckable(True)
            act.setChecked(self.settings.main_track == key)
            group.addAction(act)
        menu.addSeparator()
        menu.addMenu(sub)

    def is_detached(self, key: str) -> bool:
        return key in self._detached

    def detach_track(self, key: str) -> bool:
        """移到獨立視窗；已在獨立視窗時帶到最前。主視窗至少留一個滑軌。"""
        if self.is_detached(key):
            self._focus_second(key)
            return True
        rest = [k for k in _FALLBACK if k != key and not self.is_detached(k)]
        if not rest:
            theme.show_toast(self, '主視窗至少要留一個滑軌，請先收回其他項目', kind='info')
            return False
        target = self._active_track if self._active_track != key else rest[0]
        if key == 'budget' and self._active_track != key:       # 預算書要先載入目前的工作表
            self.switch_workspace_track(key)
            if self._active_track != key:                       # 取消離開目前的編輯
                return False
        if self._active_track != target:
            self.switch_workspace_track(target)
            if self._active_track != target:                    # 存檔失敗
                return False
        self._detached.append(key)
        self._add_second_page(key, self._take_out(key))
        self._show_track(target)
        self._after_detach_change()
        self._bring_to_front(self._second_win)
        if key == 'budget':
            self._on_budget_bridge()
        return True

    # ------------------------------------------------------------ 指定主螢幕
    def choose_main_track(self, key: str):
        """由選單指定主螢幕的滑軌：立即套用並記住，之後開啟程式自動套用；空白＝取消指定。"""
        if key and not self.apply_main_track(key):
            return
        if not key:
            self.reattach_all()
        self.settings.main_track = key
        try:
            self.settings.save()
        except OSError as error:
            self.log(f'主螢幕設定沒有存成功：{error}')

    def apply_main_track(self, key: str) -> bool:
        """主視窗只留這一個滑軌，其餘移到獨立視窗。"""
        if key not in TRACKS:
            return False
        if self.is_detached(key):
            self.reattach_track(key)
        self.switch_workspace_track(key)
        if self._active_track != key:                           # 存檔失敗或取消離開目前的編輯
            return False
        for k in TRACKS:
            if k != key and not self.is_detached(k) and not self.detach_track(k):
                return False
        first = next(k for k in _SECOND_FIRST if k != key)
        self._second_win.show_page(first)
        if self._second_win.screen() is not self.screen():      # 只有一個螢幕時，獨立視窗留在上面才看得到
            self._bring_to_front(self)
        return True

    def _restore_main_track(self):
        """開啟程式：有副螢幕時套用上次指定的主螢幕；沒有接副螢幕時維持單一視窗。"""
        if self.settings.main_track in TRACKS and len(QGuiApplication.screens()) > 1:
            self.apply_main_track(self.settings.main_track)

    def _take_out(self, key: str) -> QWidget:
        if key == 'basic':
            if not self.is_detached('draw'):
                self.tabs.insertTab(0, self.overview_panel.release_diagram(), TRACKS['draw'])
            self.overview_panel.set_workspace_mode('basic')
            return self.overview_panel
        if key == 'draw':
            return self.overview_panel.release_diagram()
        if key == 'compare':
            self.compare.release()                              # 照片小窗改隨新視窗開啟
            return self.compare
        if key == 'photos':
            page = self._photo_page = DualScreenComparePhotosWindow()
            page.content_layout.addWidget(self.own_explorer)
            self.own_explorer.show()
            return page
        return self.budget_page

    def reattach_track(self, key: str, save: bool = True):
        if not self.is_detached(key):
            return
        ok = True
        if key == 'budget':
            self._sync_budget()
            ok = not save or self.budget_page.save()
        elif key == 'compare':
            self.compare.release()
        self._detached.remove(key)
        page = self._second_win.take_page(key)
        if key == 'basic':
            self.tabs.insertTab(0, page, '📋 總覽')
            if not self.is_detached('draw'):
                self.overview_panel.restore_diagram()
        elif key == 'draw':
            if self.is_detached('basic'):
                self.tabs.insertTab(0, page, TRACKS['draw'])
            else:
                self.overview_panel.restore_diagram()
        elif key == 'compare':
            self._compare_dock_lay.addWidget(page)
        elif key == 'photos':
            self._own_dock_lay.addWidget(self.own_explorer)
            self.own_explorer.show()
            self._photo_page = None
            page.deleteLater()
        else:
            self._budget_dock.layout().addWidget(page)
            self.schedule_dxf_check(all_bridges=True)
        if key != 'photos':
            page.show()
            icons.iconize_tree(page)
        if self._second_win.is_empty():
            self._close_second()
        self._show_track(self._active_track if ok else 'budget')        # 沒存成功：留在預算書頁，內容不會因重新開啟而遺失
        self._after_detach_change()

    def reattach_all(self, save: bool = True):
        for key in list(self._detached):
            self.reattach_track(key, save=save)

    def _after_detach_change(self):
        self._sync_rail_visibility()
        self._update_detached_photo_title()
        self._update_second_title()

    def _sync_rail_visibility(self):
        """內容在獨立視窗的滑軌先隱藏，收回後恢復。"""
        for key, btn in self.rail_btns.items():
            btn.setVisible(not self.is_detached(key))
        self.detach_btn.setChecked(bool(self._detached))
        self._apply_top_styles()

    # ------------------------------------------------------------ 獨立視窗本身
    def _add_second_page(self, key: str, page: QWidget):
        win = self._second_win
        if win is None:
            win = self._second_win = SecondaryWindow()
            win.closed.connect(self.reattach_all)
            win.reattach_requested.connect(self.reattach_track)
            self._place_on_secondary_screen(win, self._second_geom)
        win.add_page(key, page, TRACKS[key])
        page.show()
        win.show_page(key)
        icons.iconize_tree(win)

    def _close_second(self):
        win = self._second_win
        self._second_geom = win.geometry()
        self._second_win = None
        win._closing_for_exit = True
        win.close()
        win.deleteLater()

    def _focus_second(self, key: str):
        if self._second_win is not None:
            self._second_win.show_page(key)
            self._bring_to_front(self._second_win)

    @staticmethod
    def _bring_to_front(win: QWidget | None):
        if win is not None:
            if win.isMinimized():
                win.showNormal()
            win.show()
            win.raise_()
            win.activateWindow()

    def _update_second_title(self):
        if self._second_win is None:
            return
        what = '＋'.join(icons.split_emoji(t)[1] for k, t in TRACKS.items() if self.is_detached(k))
        b = self.current
        self._second_win.setWindowTitle(what + (f' — {b.name}（{b.sheet}）' if b is not None else ''))
        self._second_win.title_lbl.setText(f'目前橋梁：{b.name}（{b.sheet}）' if b is not None else '')

    def _update_detached_photo_title(self):
        if self._photo_page is None:
            return
        if self.current is None:
            self._photo_page.set_bridge_summary('', '', {})
            return
        vals = dict(self.current.values or {})
        vals.update(self.overview_panel.current_form_values())
        self._photo_page.set_bridge_summary(self.current.name, self.current.sheet, vals, self.data)

    def _place_on_secondary_screen(self, win: QWidget, last_geom=None):
        """若偵測到多個螢幕，自動將獨立視窗擺放至副螢幕中央（保留上次拖移位置）。"""
        screens = QGuiApplication.screens()
        if last_geom is not None and any(s.availableGeometry().contains(last_geom.center()) for s in screens):
            win.setGeometry(last_geom)         # 該螢幕已拔除時改重新擺放
            return
        cur_screen = self.screen() or QGuiApplication.primaryScreen()
        secondary = next((s for s in screens if s is not cur_screen), None)
        if secondary is not None:
            avail = secondary.availableGeometry()
            w = max(900, int(avail.width() * 0.90))
            h = max(640, int(avail.height() * 0.88))
            x = avail.left() + (avail.width() - w) // 2
            y = avail.top() + (avail.height() - h) // 2
            win.setGeometry(x, y, w, h)
        else:
            avail = cur_screen.availableGeometry() if cur_screen else None
            w, h = 1160, 760
            if avail is not None:
                w = min(w, max(820, avail.width() - 80))
                h = min(h, max(560, avail.height() - 80))
                x = avail.left() + max(24, (avail.width() - w) // 2 + 40)
                y = avail.top() + max(24, (avail.height() - h) // 2 + 24)
                win.setGeometry(x, y, w, h)
            else:
                win.resize(w, h)
