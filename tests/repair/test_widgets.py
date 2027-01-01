"""維修設計助手獨立元件畫面測試（不需 QtWebEngineWidgets，可在任何 Qt 環境執行）。"""
from __future__ import annotations

import shutil
import time

from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from bridgerepair.core import folders, photos, repair_list, workspace
from bridgerepair.ui.compare_view import CompareView
from bridgerepair.ui.overview_panel import OverviewPanel
from bridgerepair.ui.photo_viewer import ShortcutPhotoExplorer
from repair.samples import basic, lnk_bytes, make_list, scans

APP = QApplication.instance() or QApplication([])


def pump(ms: int):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_for(check, timeout_ms: int = 10000):
    """等背景載入完成（慢速主機不受固定等待時間影響）；逾時由後面的 assert 指出問題。

    整批測試累積的視窗元件會讓第一次處理事件花十幾秒，背景結果還排在後面；因此至少處理 20 次才算逾時。
    """
    end, turns = time.perf_counter() + timeout_ms / 1000.0, 0
    while not check() and (turns < 20 or time.perf_counter() < end):
        pump(30)
        turns += 1


def test_overview_panel_sheets_names_and_inline_edit(tmp_path):
    """總覽表：依 Excel sheet 切換、清單只顯示橋名、點選橋名顯示總表欄位並可編輯回存。"""
    lst = tmp_path / '待維修總表.xlsx'
    make_list(lst)
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.set_workbook(bridges, sheets, has_file=True)

    # 應依工作表建立分頁（2 張表 + 全部工作表）
    assert panel.sheet_bar.count() == 3
    assert panel.sheet_bar.tabData(0) == '北港待維修橋梁總表'
    assert panel.sheet_bar.tabData(1) == '斗六待維修橋梁總表'

    # 北港清單只顯示橋名（2 座）
    assert panel.bridge_list.count() == 2
    assert [panel.bridge_list.item(i).text() for i in range(2)] == ['過港橋', '四湖N40']

    # 切換到斗六工作表 → 只剩鹿窟三號橋
    panel.sheet_bar.setCurrentIndex(1)
    assert panel.bridge_list.count() == 1
    assert panel.bridge_list.item(0).text() == '鹿窟三號橋'

    # 切回北港並顯示四湖N40，驗證右側欄位編輯與回存訊號
    panel.sheet_bar.setCurrentIndex(0)
    target = bridges[1]
    panel.show_bridge_detail(target, None)
    assert not panel._dirty

    saved_calls = []
    panel.save_edits_requested.connect(lambda b, e: saved_calls.append((b, e)))
    # 找到「大梁高度(m)」編輯框並填入數值
    gh_col = next(col for col, (key, _w) in panel._editors.items() if key == 'girder_height')
    panel._editors[gh_col][1].setText('1.45')
    assert panel._dirty and panel.save_btn.isEnabled()
    panel._save_edits()
    assert len(saved_calls) == 1 and saved_calls[0][1][gh_col] == '1.45'

    # 寫回 Excel 驗證
    repair_list.save_manual_edits(lst, target, saved_calls[0][1])
    panel.mark_saved()
    assert not panel._dirty
    assert repair_list.read_list(lst)[1].values['girder_height'] == '1.45'


def test_offline_compare_view_and_photo_popup(tmp_path):
    """離線比對模式（原填報助手 21 欄版型）＋點擊 [照片] 開啟離線文字敘述與照片彈窗。"""
    prior, latest = scans()
    folder = folders.ensure(tmp_path / 'bridge')
    workspace.save_meta(folder, inventory_id='31132', county='雲林縣政府')
    workspace.save_basic(folder, '31132', latest['header'], basic())
    workspace.save_scan(folder, '最新期', latest)
    workspace.save_scan(folder, '前一期', prior)

    sample_img = tmp_path / 'sample.jpg'
    img = QImage(120, 90, QImage.Format.Format_RGB32)
    img.fill(QColor('#3b82f6'))
    img.save(str(sample_img))

    items = photos.plan(latest, '最新期')
    for it in items:
        dest = folder / folders.PHOTOS / it.file
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(sample_img, dest)
    photos.write_index(folder / folders.PHOTOS, items)

    data = workspace.load(folder)
    view = CompareView()
    view.set_data(data, '北港 02.四湖N40')
    assert view.model is not None
    assert '本機照片 3 張' in view.info_label.text()
    html_text = view.browser.toHtml()
    assert '前一期檢測紀錄' in html_text and '最新期檢測紀錄' in html_text

    # 模擬點擊第一筆有照片的 [照片] 連結
    sec_idx = next(i for i, s in enumerate(view.model.sections) if any(ar.right and ar.right.local_photos for ar in s.aligned_rows))
    row_idx = next(i for i, ar in enumerate(view.model.sections[sec_idx].aligned_rows) if ar.right and ar.right.local_photos)
    view._on_anchor_clicked(QUrl(f'photo://current?s={sec_idx}&r={row_idx}&t=主梁'))
    assert view._popup is not None and view._popup.isVisible()
    assert view._popup.current_pane.info_frame.isVisible()
    assert len(view._popup.current_pane._photos) >= 1

    # 比對模式與離線詳情小窗文字可選取與一鍵複製
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    assert bool(view.browser.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)
    view.browser.selectAll()
    copied_all = view.copy_selected_text()
    assert '前一期檢測紀錄' in copied_all and '[照片(' not in copied_all
    assert QGuiApplication.clipboard().text() == copied_all
    pane_desc = view._popup.current_pane.copy_description()
    assert '構件：' in pane_desc and '劣化類型：' in pane_desc
    assert QGuiApplication.clipboard().text() == pane_desc

    # 比對模式照片複製至 05.otherPic（檔名為「構件_缺失樣態」，同圖略過、不同圖自動 _2 編號）
    pane = view._popup.current_pane
    expected_prefix = f'{pane._section_name}_{pane._row.deterioration}'
    dest_p, did_copy = pane.copy_current_photo()
    assert did_copy and dest_p is not None and dest_p.is_file()
    assert dest_p.parent == folder / folders.OTHER
    assert dest_p.stem.startswith(expected_prefix)
    # 同一張再複製一次應自動略過不重複產生
    dest_p2, did_copy2 = pane.copy_current_photo()
    assert not did_copy2 and dest_p2 == dest_p
    # 不同內容但同構件＋同缺失樣態應自動編號 _2
    from bridgerepair.ui.offline_photo_popup import copy_photo_to_other_pic
    diff_img = tmp_path / 'diff_defect.jpg'
    im2 = QImage(40, 30, QImage.Format.Format_RGB32)
    im2.fill(QColor('#ef4444'))
    im2.save(str(diff_img))
    dest_p3, did_copy3 = copy_photo_to_other_pic(
        diff_img, folder / folders.OTHER, pane._section_name, pane._row.deterioration,
    )
    assert did_copy3 and dest_p3.name == f'{expected_prefix}_2.jpg'

    # 勾選「只看照片」→ 隱藏文字敘述區
    view._popup.only_photos_cb.setChecked(True)
    assert not view._popup.current_pane.info_frame.isVisible()
    view.release()


def test_shortcut_explorer_folder_mode_and_async_many_photos(tmp_path):
    """自行拍攝照片：檔案總管模式（先顯示資料夾與捷徑）＋大量照片非同步載入不卡頓。"""
    photo_root = tmp_path / 'remote_bridge'
    sub = photo_root / 'A1橋台'
    sub.mkdir(parents=True)
    base_img = QImage(80, 60, QImage.Format.Format_RGB32)
    base_img.fill(QColor('#10b981'))
    first = sub / 'IMG_001.jpg'
    base_img.save(str(first))
    for i in range(2, 65):
        shutil.copy(first, sub / f'IMG_{i:03d}.jpg')

    links_root = tmp_path / '待維修橋梁照片'
    (links_root / '北港').mkdir(parents=True)
    (links_root / '北港' / '02. 19-053 四湖N40 1150119.lnk').write_bytes(lnk_bytes(str(photo_root)))

    explorer = ShortcutPhotoExplorer()
    explorer.resize(900, 600)
    explorer.set_root(links_root)
    wait_for(lambda: [e.name for e in explorer.entries] == ['北港'])

    # 1. 根目錄應顯示「北港」資料夾，而不是直接顯示照片
    assert [e.name for e in explorer.entries] == ['北港']
    assert explorer.files == []

    # 2. 雙擊進入「北港」→ 顯示捷徑資料夾
    explorer._on_item_double_clicked(explorer.list.item(0))
    wait_for(lambda: len(explorer.entries) == 1 and explorer.entries[0].kind == 'shortcut')
    assert len(explorer.entries) == 1 and explorer.entries[0].kind == 'shortcut'

    # 3. 雙擊進入捷徑 → 顯示「A1橋台」子資料夾（不扁平化遞迴）
    explorer._on_item_double_clicked(explorer.list.item(0))
    wait_for(lambda: [e.name for e in explorer.entries] == ['A1橋台'])
    assert [e.name for e in explorer.entries] == ['A1橋台']

    # 4. 雙擊進入「A1橋台」（64 張照片）→ 主執行緒瞬間完成、背景非同步載入縮圖與預覽
    t0 = time.perf_counter()
    explorer._on_item_double_clicked(explorer.list.item(0))
    assert (time.perf_counter() - t0) < 0.5  # 絕不阻塞 UI
    wait_for(lambda: len(explorer.files) == 64)
    assert len(explorer.files) == 64
    explorer.list.setCurrentRow(0)
    wait_for(lambda: explorer.preview._image is not None)
    assert explorer.preview._image is not None and not explorer.preview._image.isNull()
    explorer.go_up()
    wait_for(lambda: [e.name for e in explorer.entries] == ['A1橋台'])
    assert [e.name for e in explorer.entries] == ['A1橋台']


def test_shortcut_explorer_thumbs_load_after_scroll_and_mark_unreadable(tmp_path):
    """捲動到下方後可見照片縮圖仍會載入（舊版只載入前幾十張）；無法解碼的照片顯示「無法預覽」；列號位移以路徑校正。"""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QImageReader

    from bridgerepair.ui.photo_viewer import _THUMB_FAILED_TEXT

    folder = tmp_path / 'photos'
    folder.mkdir()
    img = QImage(64, 48, QImage.Format.Format_RGB32)
    img.fill(QColor(200, 30, 30))
    first = folder / 'IMG_0000.jpg'
    img.save(str(first))
    for i in range(1, 300):
        shutil.copy(first, folder / f'IMG_{i:04d}.jpg')
    (folder / 'IMG_9999.jpg').write_bytes(b'not really a jpeg')   # 例 HEIC 改副檔名、雲端未下載的佔位檔
    assert QImageReader.allocationLimit() >= 1024                   # 大尺寸 PNG／TIFF 不再被 256MB 上限拒絕

    explorer = ShortcutPhotoExplorer()
    explorer.resize(1500, 800)
    explorer.show()
    explorer.set_root(folder)
    pump(300)
    explorer.set_thumb(70)
    pump(300)
    assert len(explorer.files) == 301

    def loaded(row):
        px = explorer.list.item(row).icon().pixmap(QSize(explorer.thumb, explorer.thumb)).toImage()
        c = px.pixelColor(px.width() // 2, px.height() // 2)
        return abs(c.red() - 200) <= 10 and c.green() < 60

    def visible_rows():
        vp = explorer.list.viewport().rect()
        return [r for r in range(explorer.list.count())
                if explorer.list.visualItemRect(explorer.list.item(r)).intersects(vp)]

    sb = explorer.list.verticalScrollBar()
    for frac in (0.5, 1.0):
        sb.setValue(int(sb.maximum() * frac))
        pump(500)
        rows = visible_rows()
        assert rows and all(loaded(r) for r in rows if r != 300), frac
    # 最後一張為無法解碼的檔案
    assert 300 in visible_rows() and not loaded(300)
    assert '無法讀取此照片' in explorer.list.item(300).toolTip()
    assert _THUMB_FAILED_TEXT == '無法預覽'

    # 列號位移（例 刪除第一張後尚未完成的縮圖才回來）：依路徑貼到正確的列
    explorer._on_thumb_ready(explorer._dir_gen, 0, QImage(), str(explorer.entries[5].path))
    assert '無法讀取此照片' in explorer.list.item(5).toolTip()
    assert '無法讀取此照片' not in explorer.list.item(0).toolTip()
    explorer.deleteLater()


def test_overview_section_rules_live_diagram_and_width_guard(tmp_path):
    """總覽頁：實心板梁自動填0、預力I梁輸入高度依跨徑套用表4、T梁間距連動、超寬阻擋儲存與即時斷面繪圖。"""
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QMessageBox

    lst = tmp_path / '新版總表.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['鹿窟三號橋', '馬西橋', '北馬光橋'])])
    # 預填基本參數模擬已掃描完畢
    bridges = repair_list.read_list(lst)
    repair_list.save_manual_edits(lst, bridges[0], {
        'distribution': '1@35M+1@35.5M', 'full_width': '7.9', 'width_min': '7.5',
        'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_count': '3',
        'railing': '1.1', 'deck': '0.15',
    })
    repair_list.save_manual_edits(lst, bridges[1], {
        'distribution': '1@15M', 'full_width': '8.5', 'width_min': '7.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '3',
        'railing': '1.0', 'deck': '0.3',
    })
    repair_list.save_manual_edits(lst, bridges[2], {
        'distribution': '1@6.3M', 'full_width': '10.1', 'width_min': '9.7',
        'girder_type': '實心板梁', 'girder_material': '鋼筋混凝土',
        'railing': '0.9', 'deck': '0.4',
    })

    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1200, 760)
    panel.set_workbook(bridges, sheets, has_file=True)

    # 1. 實心板梁（北馬光橋）：自動將主梁數量與大梁高度設為 0，且除板厚外其餘大梁欄位皆隱藏
    panel.show_bridge_detail(bridges[2], None)
    assert panel._text_of_key('girder_count') == '0'
    assert panel._text_of_key('girder_height') == '0'
    assert '實心板梁' in panel.section_diagram.status_lbl.text()
    assert not panel._by_key['deck'].isHidden()
    for hk in ('girder_count', 'girder_height', 'girder_width', 'girder_spacing',
               'cantilever_width', 'inner_slab_width', 't_haunch_height', 'pci_dimensions'):
        assert panel._by_key[hk].isHidden(), f'實心板梁應隱藏 {hk}'
    assert panel._auto_w_btn.isHidden() and panel._pci_row_widget.isHidden()

    # 2. 預力混凝土 I 型梁（鹿窟三號橋，跨徑 35.5m）：隱藏 T 梁斜板高；輸入大梁高度 2.0 後自動套用 Type IV 表 4 尺寸
    panel.show_bridge_detail(bridges[0], None)
    assert panel._by_key['t_haunch_height'].isHidden()
    assert not panel._by_key['pci_dimensions'].isHidden()
    assert not panel._pci_row_widget.isHidden()
    panel._by_key['girder_height'].setText('2.0')
    pci_txt = panel._text_of_key('pci_dimensions')
    assert 'Type IV' in pci_txt and 'GTF=110' in pci_txt and 'GBF=67' in pci_txt and 'GHT=200' in pci_txt
    assert panel._text_of_key('girder_width') == '1.1'

    # 3. T 型梁（馬西橋，全寬 8.5m）：隱藏預力I梁尺寸資料、顯示 T 梁斜板高；輸入懸臂板寬自動換算梁間距，超寬阻擋儲存
    panel.show_bridge_detail(bridges[1], None)
    assert not panel._by_key['t_haunch_height'].isHidden()
    assert panel._by_key['pci_dimensions'].isHidden()
    assert panel._pci_row_widget.isHidden()
    panel._by_key['girder_height'].setText('1.2')
    panel._by_key['girder_width'].setText('0.5')
    panel._by_key['cantilever_width'].setText('1.0')
    # 剩餘寬度 = 8.5 - 2*1.0 - 3*0.5 = 5.0 → 2 個內間距各 2.5m，中心距 = 0.5 + 2.5 = 3.0m
    assert panel._text_of_key('inner_slab_width') == '2.5'
    assert panel._text_of_key('girder_spacing') == '3'
    assert not panel._section_model.exceeds_full_width
    panel._by_key['cantilever_width'].setText('2.0')
    assert panel._text_of_key('inner_slab_width') == '1.5'
    assert panel._text_of_key('girder_spacing') == '2'
    panel._by_key['girder_spacing'].setText('3.5')  # 手動覆寫為超寬：2*2 + 3*0.5 + 2*3 = 11.5 > 8.5
    assert panel._text_of_key('inner_slab_width') == '3'
    assert panel._section_model.exceeds_full_width
    assert '超出全寬' in panel.section_diagram.status_lbl.text()

    # 驗證超寬時 _save_edits 阻擋存檔（不發出 save_edits_requested）
    saved = []
    warned = []
    panel.save_edits_requested.connect(lambda b, e: saved.append((b, e)))
    orig_warn = QMessageBox.warning
    QMessageBox.warning = staticmethod(lambda *a, **k: warned.append(a[1:3]))
    try:
        panel._save_edits()
    finally:
        QMessageBox.warning = orig_warn
    assert not saved and warned

    # 按「依全寬自動分配」修正寬度 → 不超寬且可正常繪製與儲存
    panel._auto_distribute_width()
    assert not panel._section_model.exceeds_full_width
    assert abs(panel._section_model.allocated_width - 8.5) < 0.01

    # 驗證向量畫布渲染不報錯（實測繪製到離屏 QImage）
    img = QImage(600, 400, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    panel.section_diagram.bridge_canvas.render_to(p, img.rect())
    panel.section_diagram.detail_canvas.render_to(p, img.rect())
    p.end()

    # 4. 即時斷面預覽區可切換隱藏／顯示
    vis_events = []
    panel.diagram_visibility_changed.connect(vis_events.append)
    assert panel.is_diagram_visible() and panel.diagram_toggle_btn.text() == '隱藏預覽'
    panel.diagram_toggle_btn.click()
    assert not panel.is_diagram_visible() and panel._diagram_stack.isHidden()
    assert panel.diagram_toggle_btn.text() == '顯示預覽' and vis_events == [False]
    panel.diagram_toggle_btn.click()
    assert panel.is_diagram_visible() and not panel._diagram_stack.isHidden()
    assert panel.diagram_toggle_btn.text() == '隱藏預覽' and vis_events == [False, True]

    # 5. 擴建分段模式（方案 B：2+3、輸入後需按「✓ 套用」確認執行不誤觸、進度表提示、鎖定梁間距連動、主梁起算模式切換、即時繪圖）
    panel._group_edit.setText('2+')  # 輸入中：尚未確認不切換、亮起套用鈕並顯示引導提示
    assert not panel._section_model.is_widened and panel._apply_group_btn.isEnabled()
    assert '輸入分組中' in panel._rule_hint_lbl.text()

    panel._group_edit.setText('2+3')  # 尚未按「✓ 套用」前不自動切換，避免打錯誤觸
    assert not panel._section_model.is_widened and panel._apply_group_btn.isEnabled()
    assert '✓ 套用' in panel._rule_hint_lbl.text()

    panel._apply_group_btn.click()    # 按下「✓ 套用」後正式切換為 2+3 擴建分段模式
    assert not panel._apply_group_btn.isEnabled()
    assert panel._section_model.is_widened and len(panel._section_model.segments) == 2
    assert not panel._widened_editor.isHidden()
    assert panel._by_key['girder_height'].isHidden()  # 單一斷面細部欄位應自動隱藏
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    panel.section_diagram.show_tab(TAB_SECTION)
    assert not panel.section_diagram.detail_seg_box.isHidden()

    # 進度表：初始建置已自動帶入段寬與預設懸臂，段寬配平且進度條 > 0；預設採「鎖定梁間距 → 自動調段寬」
    assert panel._widened_editor.progress_bar.value() >= 45
    assert panel._widened_editor.lock_mode_box.currentData() == 'spacing'

    # 預設鎖定梁間距模式：設定左懸臂 0.6、右懸臂 0.15、梁寬 0.5、梁間距 2.2 → 段寬自動算為 3.45m（不失鎖）
    t0 = panel._widened_editor._tabs_list[0]
    t1 = panel._widened_editor._tabs_list[1]
    t0.edits['girder_width'].setText('0.5')
    t0.edits['left_cantilever'].setText('0.6')
    t0.edits['right_cantilever'].setText('0.15')
    t0.edits['girder_spacing'].setText('2.2')
    assert t0.edits['inner_slab_width'].text() == '1.7'
    assert t0.edits['width'].text() == '3.45'

    # 再修改左懸臂為 0.8 → 梁間距維持鎖定 2.2，段寬自動更新為 3.65m
    t0.edits['left_cantilever'].setText('0.8')
    assert t0.edits['girder_spacing'].text() == '2.2'
    assert t0.edits['width'].text() == '3.65'

    # 還原左懸臂 0.6 → 段寬回到 3.45；在段2按「餘寬填入本段」→ 自動填入 8.5 - 3.45 - 0.05 = 5.0m
    t0.edits['left_cantilever'].setText('0.6')
    assert t0.edits['width'].text() == '3.45'
    t1.fill_rest_btn.click()
    assert t1.edits['width'].text() == '5'
    assert not panel._section_model.exceeds_full_width
    assert panel._widened_editor.progress_bar.value() == 100
    assert '全部區段設定與主梁起算標註已完成' in panel._widened_editor.progress_next_lbl.text()

    # 切換到「鎖定段寬」模式：改左懸臂重算梁間距；手動改梁間距時仍同步調段寬不失鎖
    panel._widened_editor.lock_mode_box.setCurrentIndex(1)
    t0.edits['left_cantilever'].setText('0.7')  # 3.45 - 0.7 - 0.15 - 1.0 = 1.6 -> spacing 2.1
    assert t0.edits['width'].text() == '3.45'
    assert t0.edits['inner_slab_width'].text() == '1.6'
    assert t0.edits['girder_spacing'].text() == '2.1'
    t0.edits['girder_spacing'].setText('2.2')   # 改梁間距同步更新段寬 = 3.55（鎖定不失效）
    assert t0.edits['width'].text() == '3.55'

    # 切回鎖定梁間距模式並恢復段寬配平，驗證右起標註
    panel._widened_editor.lock_mode_box.setCurrentIndex(0)
    t0.edits['left_cantilever'].setText('0.6')
    assert t0.edits['width'].text() == '3.45'

    # 切換「主梁起算」為由右而左，驗證標註即時更新為 G5,G4 | G3,G2,G1
    panel._widened_editor.origin_box.setCurrentIndex(1)
    assert panel._section_model.girder_labels == ['G5', 'G4', 'G3', 'G2', 'G1']
    assert 'G5,G4' in panel.section_diagram.status_lbl.text()

    # 在段1改為「實心板梁」（異型擴建）→ 段1 隱藏大梁高寬與主梁標註列
    t0.gt_box.setCurrentText('實心板梁')
    assert t0.edits['girder_height'].isHidden() and t0.num_frame.isHidden()

    # 驗證 T 梁多邊形：懸臂側為垂直線（5 點），雙側內梁為 6 點
    from bridgerepair.ui.section_style import _new_jersey_railing_points
    from bridgerepair.ui.girder_shapes import _t_girder_polygon_points
    pts_edge_l = _t_girder_polygon_points(100, 50, 0.5, 1.2, 0.25, 100, left_haunch=False, right_haunch=True)
    pts_inner = _t_girder_polygon_points(100, 50, 0.5, 1.2, 0.25, 100, left_haunch=True, right_haunch=True)
    assert len(pts_edge_l) == 5 and abs(pts_edge_l[0][0] - pts_edge_l[4][0]) < 1e-6  # 左懸臂側垂直
    assert len(pts_inner) == 6  # 內梁雙側 45° 斜板

    # 驗證紐澤西護欄 Type-A/B 幾何點與全部 9 種欄杆型式即時切換與繪圖
    from bridgerepair.core.section import RAILING_BLOCK_SPACED, RAILING_TYPES
    from bridgerepair.ui.railing_shapes import _new_jersey_b_points, _spaced_block_railing_points
    nj_l = _new_jersey_railing_points(0, 100, 40, 100, 'left', 0.40)
    nj_r = _new_jersey_railing_points(200, 100, 40, 100, 'right', 0.40)
    assert len(nj_l) == 6 and nj_l[0][0] == 0 and nj_l[5][0] == 40
    assert len(nj_r) == 6 and nj_r[0][0] == 240 and nj_r[5][0] == 200
    # Type-A 隨 (全寬-淨寬) 變寬時頂寬同步拉寬
    nj_wide = _new_jersey_railing_points(0, 100, 55, 100, 'left', 0.55)
    assert nj_wide[2][0] > nj_l[2][0] + 10
    assert len(_new_jersey_b_points(0, 100, 30, 85, 'left')) == 8
    assert len(_spaced_block_railing_points(0, 100, 35, 50, 'left')) == 6

    rail_box = panel._by_key['railing_type']
    assert rail_box.count() == 9
    for rtype in RAILING_TYPES:
        rail_box.setCurrentText(rtype)
        assert panel._section_model.railing_type == rtype
        if rtype == RAILING_BLOCK_SPACED:
            assert not panel._by_key['railing_spacing'].isHidden()
            assert panel._text_of_key('railing_spacing') == '0.5'
        else:
            assert panel._by_key['railing_spacing'].isHidden()
        img_r = QImage(700, 440, QImage.Format.Format_ARGB32)
        pr = QPainter(img_r)
        panel.section_diagram.bridge_canvas.render_to(pr, img_r.rect())
        panel.section_diagram.detail_canvas.render_to(pr, img_r.rect())
        pr.end()


def test_overview_ux_adjustments_v13(tmp_path):
    """v1.3 UX 調整：淨高移入前後期劣化群組且精簡單行、劣化紀錄依字數自動調高、篩選旁新增鈕不被擠壓。"""
    from PySide6.QtWidgets import QGroupBox

    lst = tmp_path / 'ux_test.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['馬西橋'])])
    b0 = repair_list.read_list(lst)[0]
    long_defects = '\n'.join(f'{i}.S1主梁混凝土剝落鋼筋外露(114年)' for i in range(1, 9))
    repair_list.save_manual_edits(lst, b0, {
        'height_prior': '1.8',
        'height_now': '1.8',
        'prior2': '無',
        'new2': long_defects,
        'railing_type': '紐澤西護欄',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1200, 760)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)

    # 1. 篩選橋名旁新增鈕文字清楚、不被強制壓縮成 28px
    assert '新增' in panel.add_bridge_btn.text()
    assert panel.add_bridge_btn.sizeHint().width() >= 48

    # 2. 梁下淨高已移入「前後期劣化、梁下淨高與維修紀錄」群組，且單跨數字僅佔精簡單行高度（< 52px）
    groups = panel.form_host.findChildren(QGroupBox)
    det_group = next(g for g in groups if '前後期劣化、梁下淨高與維修紀錄' in g.title())
    assert det_group.isAncestorOf(panel._by_key['height_prior'])
    assert det_group.isAncestorOf(panel._by_key['height_now'])
    assert panel._by_key['height_prior'].height() < 52
    assert panel._by_key['height_now'].height() < 52

    # 3. 欄杆型式從總表正確載入（舊版「紐澤西護欄」自動對應為「紐澤西護欄(Type-A)」且不誤判未儲存修改）
    assert panel._text_of_key('railing_type') == '紐澤西護欄(Type-A)'
    assert not panel._dirty
    assert panel._by_key['railing_spacing'].isHidden()
    panel._by_key['railing_type'].setCurrentText('穿透式三管護欄')
    assert panel._dirty and panel._section_model.railing_type == '穿透式三管護欄'
    panel._by_key['railing_type'].setCurrentText('塊狀護欄(間隔式)')
    assert not panel._by_key['railing_spacing'].isHidden() and panel._text_of_key('railing_spacing') == '0.5'

    # 4. 前後期劣化與維修紀錄依文字多寡自動調整高度（8 行遠高於 1 行，且動態編輯立即縮放）
    h_short = panel._by_key['prior2'].height()
    h_long = panel._by_key['new2'].height()
    assert h_short < 52
    assert h_long > h_short + 80
    panel._by_key['prior2'].setPlainText('1.A1橋台裂縫\n2.S1主梁剝落\n3.P1帽梁滲水\n4.R1護欄破損')
    assert panel._by_key['prior2'].height() > h_short + 30

    # 5. 舊版 31 欄總表（尚無欄杆型式／斷面分組／擴建斷面資料欄）修改斷面與護欄仍可存檔並自動補欄
    legacy_path = tmp_path / 'legacy_31.xlsx'
    make_list(legacy_path)
    l_bridges, l_sheets = repair_list.read_workbook(legacy_path)
    panel.set_workbook(l_bridges, l_sheets, has_file=True)
    panel.show_bridge_detail(l_bridges[0], None)
    assert not panel.save_btn.isEnabled() and not panel._section_save_btn.isEnabled()

    captured = []
    panel.save_edits_requested.connect(lambda b, e: captured.append((b, e)))
    panel._by_key['railing_type'].setCurrentText('塊狀護欄(間隔式)')
    assert panel._dirty and panel.save_btn.isEnabled() and panel._section_save_btn.isEnabled()
    panel._section_save_btn.click()
    assert len(captured) == 1
    b_saved, edits_saved = captured[0]
    assert edits_saved['railing_type'] == '塊狀護欄(間隔式)' and edits_saved['railing_spacing'] == '0.5'
    changed = repair_list.save_manual_edits(legacy_path, b_saved, edits_saved)
    assert changed == 2
    reloaded = repair_list.read_list(legacy_path)[0]
    assert reloaded.values['railing_type'] == '塊狀護欄(間隔式)'
    assert reloaded.values['railing_spacing'] == '0.5'


def test_wheel_guard_locks_closed_dropdowns(tmp_path):
    """外層捲動滑鼠滾輪時，未展開的下拉式選單與未聚焦的數字微調框必須鎖定（不誤改選項並交還外層捲動）。"""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox
    from bridgerepair.ui.wheel_guard import WheelSafeCombo

    lst = tmp_path / 'wheel_test.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['馬西橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '11.9',
        'girder_type': 'T型梁',
        'girder_count': '5',
        'section_group': '2+3',
        'railing_type': '紐澤西護欄(Type-A)',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1200, 760)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)

    def send_wheel(widget):
        pt = QPointF(widget.rect().center())
        g = QPointF(widget.mapToGlobal(QPoint(5, 5)))
        ev = QWheelEvent(
            pt, g, QPoint(0, 0), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase, False,
        )
        APP.sendEvent(widget, ev)
        return ev

    # 1. 表單內所有下拉式選單皆為 WheelSafeCombo 且採 StrongFocus
    combos = panel.findChildren(QComboBox)
    assert len(combos) >= 8
    for cb in combos:
        assert isinstance(cb, WheelSafeCombo)
        assert cb.focusPolicy() == Qt.FocusPolicy.StrongFocus

    # 2. 護欄型式下拉選單在未展開時（即使有焦點）滾輪不會改值，且 event.ignore() 交還外層捲動
    rail_box = panel._by_key['railing_type']
    orig_rail = rail_box.currentText()
    ev1 = send_wheel(rail_box)
    assert rail_box.currentText() == orig_rail
    assert not ev1.isAccepted()
    rail_box.setFocus()
    APP.processEvents()
    ev2 = send_wheel(rail_box)
    assert rail_box.currentText() == orig_rail
    assert not ev2.isAccepted()

    # 3. 擴建分段內的可編輯下拉選單與起號 SpinBox 同樣鎖定滾輪
    seg0 = panel._widened_editor._tabs_list[0]
    orig_gt = seg0.gt_box.currentText()
    ev3 = send_wheel(seg0.gt_box)
    assert seg0.gt_box.currentText() == orig_gt
    assert not ev3.isAccepted()

    orig_spin = seg0.start_spin.value()
    seg0.start_spin.clearFocus()
    ev4 = send_wheel(seg0.start_spin)
    assert seg0.start_spin.value() == orig_spin
    assert not ev4.isAccepted()


def test_overview_diaphragm_and_pier_editors_and_canvases(tmp_path):
    """v1.6：總覽頁橫隔梁勾選表單、橋墩與防落設施表單、三圖分頁即時繪圖與 Excel 回存。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core.pier import PIER_MULTI_COL, PIER_PILE_BENT, PIER_SINGLE_COL, PIER_WALL

    lst = tmp_path / 'v16_ui.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['馬西橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '3',
        'length': '45',
        'distribution': '3@15M',
        'full_width': '8.5',
        'width_min': '7.5',
        'girder_type': 'T型梁',
        'girder_material': '鋼筋混凝土',
        'girder_count': '3',
        'girder_height': '0.9',
        'girder_width': '0.3',
        'girder_spacing': '3',
        'cantilever_width': '0.9',
        'inner_slab_width': '2.7',
        'height_now': '3.4',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1280, 800)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)

    assert not panel._dirty
    assert panel._diaphragm_editor is not None and panel._pier_editor is not None
    assert panel.section_diagram.diagram_tabs.count() == 9

    # 1. T 型梁橫隔梁預設勾選兩端懸臂＋梁間，最左懸臂編碼為 1D1-1；取消跨中左懸臂格位應立即同步並標記已修改
    de = panel._diaphragm_editor
    assert de._cell_checks[('r1', 'L')].isChecked()
    assert any(d.code == '1D1-1' and d.bay_id == 'L' for d in panel.section_diagram._plan_model.diaphragms)
    de._cell_checks[('r1', 'L')].setChecked(False)
    assert panel._dirty
    assert not any(d.row_index == 2 and d.bay_id == 'L' for d in panel.section_diagram._plan_model.diaphragms)
    assert any(d.code == '1D2-1' and d.bay_id == '1' for d in panel.section_diagram._plan_model.diaphragms)
    de.row_count_spin.setValue(7)
    assert panel.section_diagram._plan_model.row_count == 7
    assert any(d.code == '1D7-2' for d in panel.section_diagram._plan_model.diaphragms)
    de.cant_ends_btn.click()
    assert de._cell_checks[('r0', 'L')].isChecked() and not de._cell_checks[('r3', 'L')].isChecked()
    assert de._cell_checks[('r6', 'R')].isChecked()
    de.view_btn.click()
    assert panel.basic_preview.tabs.currentIndex() == 1

    # 2. 橋墩表單切換 4 種型式並勾選防落設施（含左懸臂手動寬高）
    pe = panel._pier_editor
    for pt in (PIER_PILE_BENT, PIER_SINGLE_COL, PIER_MULTI_COL, PIER_WALL):
        pe.type_box.setCurrentText(pt)
        assert panel.section_diagram._pier_model.pier_type == pt
    pe.type_box.setCurrentText(PIER_SINGLE_COL)
    assert pe.cap_short_edit.isVisible() or not panel.isVisible()
    pe.cap_short_edit.setText('1.5')
    pe.cap_short_edit.editingFinished.emit()
    assert abs(panel.section_diagram._pier_model.cap_short_m - 1.5) < 1e-9
    pe.cap_short_edit.setText('')
    pe.cap_short_edit.editingFinished.emit()
    pe.af_cb.setChecked(True)
    pe.lc_af_cb.setChecked(True)
    pe.lc_af_w_edit.setText('0.35')
    pe.lc_af_h_edit.setText('0.45')
    pm = panel.section_diagram._pier_model
    assert pm.has_anti_fall and len(pm.anti_fall_blocks) == 3  # 2 梁間(板寬2.7) + 1 左懸臂(0.35x0.45)
    assert any(b.position == 'left_cant' and abs(b.width - 0.35) < 0.001 for b in pm.anti_fall_blocks)
    pe.view_btn.click()      # 基本資料頁：切換即時幾何預覽的橋墩分頁
    assert panel.basic_preview.tabs.currentIndex() == panel.basic_preview.TAB_PIER

    # 3. 兩張新畫布離屏渲染無誤
    img = QImage(900, 620, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    panel.section_diagram.plan_canvas.render_to(painter, img.rect())
    panel.section_diagram.pier_canvas.render_to(painter, img.rect())
    painter.end()

    # 4. 儲存回總表並重新讀取驗證
    captured = []
    panel.save_edits_requested.connect(lambda b, e: captured.append((b, e)))
    panel._save_edits()
    assert len(captured) == 1
    b_saved, edits = captured[0]
    assert len(edits) >= 2
    assert repair_list.save_manual_edits(lst, b_saved, edits) >= 2
    reloaded = repair_list.read_list(lst)[0]
    assert reloaded.values['diaphragm_data'] and reloaded.values['pier_data']

    # 5. 單跨橋梁自動隱藏橋墩設計表單與右側「橋墩立面圖」分頁；改回多跨立即顯示
    from bridgerepair.ui.diagram_tabs import TAB_PIER, TAB_PLAN
    assert not panel._pier_group_box.isHidden()
    assert panel.section_diagram.diagram_tabs.isTabVisible(TAB_PIER)
    panel._by_key['spans'].setText('1')
    assert panel._pier_group_box.isHidden()
    assert not panel.section_diagram.diagram_tabs.isTabVisible(TAB_PIER)
    assert panel.section_diagram.diagram_tabs.currentIndex() == TAB_PLAN
    panel._by_key['spans'].setText('2')
    assert not panel._pier_group_box.isHidden()
    assert panel.section_diagram.diagram_tabs.isTabVisible(TAB_PIER)


def test_no_stray_toplevel_windows_on_bridge_switch(tmp_path):
    """開啟與切換各型橋梁（含擴建分段與 4 種橋墩切換）絕不可產生無父層頂層視窗閃爍。"""
    from PySide6.QtCore import QEvent, QObject
    from bridgerepair.core.pier import PIER_TYPES

    stray: list[tuple[str, str]] = []

    class _Watch(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.Show and obj.isWidgetType() and obj.isWindow():
                stray.append((type(obj).__name__, getattr(obj, 'text', lambda: '')() if hasattr(obj, 'text') else ''))
            return False

    lst = tmp_path / 'flicker_guard.xlsx'
    repair_list.create_workbook(lst, [('斗六', ['T梁橋', '擴建橋', '板橋', 'PCI橋'])])
    rows = repair_list.read_list(lst)
    repair_list.save_manual_edits(lst, rows[0], {'girder_type': 'T型梁', 'girder_count': '3', 'full_width': '8.5'})
    repair_list.save_manual_edits(lst, rows[1], {'girder_type': 'T型梁', 'girder_count': '5', 'full_width': '11.9', 'section_group': '2+3'})
    repair_list.save_manual_edits(lst, rows[2], {'girder_type': '實心板梁', 'full_width': '8.0'})
    repair_list.save_manual_edits(lst, rows[3], {'girder_type': 'I型梁', 'girder_material': '預力混凝土', 'girder_count': '4', 'full_width': '10.0'})
    bridges, sheets = repair_list.read_workbook(lst)

    panel = OverviewPanel()
    panel.show()
    watch = _Watch()
    APP.installEventFilter(watch)
    try:
        panel.set_workbook(bridges, sheets, has_file=True)
        for b in bridges:
            panel.show_bridge_detail(b, None)
            APP.processEvents()
            for pt in PIER_TYPES:
                panel._pier_editor.type_box.setCurrentText(pt)
            panel._pier_editor.af_cb.setChecked(True)
    finally:
        APP.removeEventFilter(watch)
        panel.close()

    assert stray == [], f'偵測到未指定父層導致頂層視窗閃爍：{stray}'


def test_shortcut_explorer_rename_single_and_batch(tmp_path):
    """v1.7：自行拍攝照片單張修改名稱、多選批次編號改名、非法字元／同名保護與就地刷新。"""
    import time
    from PySide6.QtGui import QColor, QImage
    from bridgerepair.ui.photo_viewer import ShortcutPhotoExplorer
    from bridgerepair.ui.photo_files import batch_rename_photo_files, rename_photo_file

    folder = tmp_path / '橋梁照片'
    folder.mkdir()
    for name in ('DSCN0001.JPG', 'DSCN0002.JPG', 'DSCN0003.png'):
        img = QImage(32, 24, QImage.Format.Format_RGB32)
        img.fill(QColor('#93c5fd'))
        img.save(str(folder / name))

    explorer = ShortcutPhotoExplorer()
    explorer.set_root(folder)
    deadline = time.time() + 4.0
    while len(explorer.files) < 3 and time.time() < deadline:
        APP.processEvents()
        time.sleep(0.02)
    assert len(explorer.files) == 3

    renamed_events: list[tuple[str, str]] = []
    explorer.photos_renamed.connect(renamed_events.extend)

    # 1. 單張改名（自動保留 .JPG 副檔名並就地刷新清單與預覽標題）
    explorer.list.setCurrentRow(0)
    assert explorer.rename_btn.isEnabled()
    new_p = explorer.rename_photo(0, 'S1主梁剝落')
    assert new_p.name == 'S1主梁剝落.JPG' and new_p.is_file()
    assert not (folder / 'DSCN0001.JPG').exists()
    assert explorer.list.item(0).text() == 'S1主梁剝落.JPG'
    assert 'S1主梁剝落.JPG' in explorer.caption.text()
    assert len(renamed_events) == 1

    # 2. 非法字元與同名衝突保護
    for bad in ('', '   ', 'A1:裂縫', 'P1/2', 'CON', '結尾點.'):
        try:
            rename_photo_file(new_p, bad)
            raise AssertionError(f'應拒絕非法檔名：{bad!r}')
        except ValueError:
            pass
    try:
        rename_photo_file(new_p, 'DSCN0002')
        raise AssertionError('應拒絕覆蓋同資料夾既有檔名')
    except FileExistsError:
        pass

    # 3. 批次編號改名（含保留各自副檔名 .JPG / .png）與對話框預覽
    p2, p3 = folder / 'DSCN0002.JPG', folder / 'DSCN0003.png'
    pairs = batch_rename_photo_files([p2, p3], ['P1_01', 'P1_02'])
    assert [d.name for _, d in pairs] == ['P1_01.JPG', 'P1_02.png']
    assert (folder / 'P1_01.JPG').is_file() and (folder / 'P1_02.png').is_file()
    explorer._apply_renamed_in_place(pairs)
    assert {p.name for p in explorer.files} == {'S1主梁剝落.JPG', 'P1_01.JPG', 'P1_02.png'}

    # 4. 原始照片資料夾嚴格禁止刪除（按鈕隱藏且呼叫丟出 PermissionError）
    assert not explorer.is_in_other_pic()
    assert explorer.delete_btn.isHidden()
    try:
        explorer.delete_photos([0], confirm=False)
        raise AssertionError('不應允許刪除原始照片資料夾內的檔案')
    except PermissionError:
        pass

    # 5. 切換至 05.otherPic 後開放刪除（單張與多選刪除、就地更新清單與發送訊號）
    other_dir = tmp_path / '05.otherPic'
    other_dir.mkdir()
    for nm in ('主梁_剝落.jpg', '橋面板_裂縫.jpg', '護欄_生銹.jpg'):
        img = QImage(32, 24, QImage.Format.Format_RGB32)
        img.fill(QColor('#f59e0b'))
        img.save(str(other_dir / nm))
    explorer.set_bridge_context(copy_target=other_dir, bridge_label='測試橋', has_shortcut=False)
    explorer._navigate_stack([('05.otherPic（測試橋）', other_dir)], record_history=False)
    deadline = time.time() + 4.0
    while not (len(explorer.files) == 3 and explorer.files[0].parent == other_dir) and time.time() < deadline:
        APP.processEvents()
        time.sleep(0.02)
    explorer.list.setCurrentRow(0)
    assert explorer.is_in_other_pic()
    assert not explorer.delete_btn.isHidden() and explorer.delete_btn.isEnabled()

    deleted_events: list[str] = []
    explorer.photo_deleted.connect(deleted_events.append)
    removed = explorer.delete_photos([0], confirm=False)
    assert len(removed) == 1 and not removed[0].exists()
    assert len(explorer.files) == 2 and explorer.list.count() == 2
    assert len(deleted_events) == 1
    # v2.24.000：按鈕／Delete 鍵直接刪除，不跳確認視窗（移至資源回收筒，刪錯可還原或重新複製）
    from bridgerepair.ui import photo_viewer as _pv

    def _no_dialog(*_a, **_k):
        raise AssertionError('刪除不應再跳確認視窗')

    orig_q = _pv.QMessageBox.question
    _pv.QMessageBox.question = _no_dialog
    try:
        explorer.list.selectAll()
        explorer.delete_selected()
    finally:
        _pv.QMessageBox.question = orig_q
    assert explorer.files == [] and explorer.list.count() == 0 and len(deleted_events) == 3


def test_ux_streamlining_collapsible_drawer_filters_and_quick_jump(tmp_path):
    """UI/UX Pro Max 版面瘦身：折疊卡片記憶、側邊清單抽屜、狀態快篩、圖表連動與 Ctrl+K 快速跳橋。"""
    from bridgerepair.ui.main_window import _QuickJumpDialog

    lst = tmp_path / 'ux_pro.xlsx'
    make_list(lst)
    bridges, sheets = repair_list.read_workbook(lst)
    bridges[1].done = True  # 四湖N40 標記為已建檔

    panel = OverviewPanel()
    panel.resize(1280, 800)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[1], None)

    # 1. 基本識別與定位預設收合，斷面尺寸預設展開
    basic_box = panel._group_boxes['基本識別與定位']
    sec_box = next(b for k, b in panel._group_boxes.items() if '斷面尺寸' in k)
    assert basic_box.is_collapsed()
    assert not sec_box.is_collapsed()

    # 展開後切換橋梁仍記憶狀態
    basic_box.toggle_collapsed()
    assert not basic_box.is_collapsed()
    panel.show_bridge_detail(bridges[0], None)
    assert not panel._group_boxes['基本識別與定位'].is_collapsed()

    # 2. 左側橋名清單一鍵收合與展開
    assert panel.is_list_visible()
    panel.toggle_list()
    assert not panel.is_list_visible() and panel._left_pane.isHidden()
    panel.toggle_list()
    assert panel.is_list_visible() and not panel._left_pane.isHidden()

    # 3. 狀態快篩膠囊（全部 / 已建檔 / 待建檔）
    panel._set_status_filter('done')
    assert panel.bridge_list.count() == 1 and panel.bridge_list.item(0).text() == '四湖N40'
    panel._set_status_filter('todo')
    assert panel.bridge_list.count() == 1 and panel.bridge_list.item(0).text() == '過港橋'
    panel._set_status_filter('all')
    assert panel.bridge_list.count() == 2

    # 4. Ctrl+K 快速跳橋面板模糊篩選
    dlg = _QuickJumpDialog(bridges, bridges[0])
    dlg.query.setText('鹿窟')
    assert dlg.listing.count() == 1
    dlg._accept_current()
    assert dlg.chosen is not None and dlg.chosen.name == '鹿窟三號橋'

    # 5. 工作表分頁列高度不被壓成 0，且可獨立切換各工作表
    panel.show()
    APP.processEvents()
    assert panel.sheet_bar.height() >= 24
    panel.sheet_bar.setCurrentIndex(1)
    assert panel.bridge_list.count() == 1 and panel.bridge_list.item(0).text() == '鹿窟三號橋'

    # 6. 製圖區交給獨立視窗：這一頁停在基本資料，收回後恢復
    diagram = panel.release_diagram()
    panel.set_workspace_mode('draw')
    assert panel._diagram_stack.indexOf(diagram) < 0 and panel._diagram_stack.currentWidget() is panel.basic_preview and not panel.scroll.isHidden()
    panel.restore_diagram()
    panel.set_workspace_mode('draw')
    assert panel._diagram_stack.currentWidget() is diagram and panel.scroll.isHidden()
    panel.set_workspace_mode('basic')

    # 7. Excel 缺少擴建／橫隔梁／護欄欄位時，自動從 cad.json 還原不遺失
    from bridgerepair.core import workspace as ws_mod
    fake_data = ws_mod.BridgeData(
        folder=tmp_path,
        cad={
            'dimensions': {
                'section_group': '3+2',
                'railing_type': '舊式穿透式護欄',
            }
        },
    )
    panel.show_bridge_detail(bridges[1], fake_data)
    assert panel._section_model.is_widened and panel._section_model.section_group == '3+2'
    assert panel._text_of_key('railing_type') == '舊式穿透式護欄'
    assert panel._dirty


def test_interactive_rebar_annotations_and_cad_import(tmp_path):
    """v1.10：鋼筋外露修補 (m²) 即時拖動標註（平面左下 X/Y、立面左右側 xL/xR）、微調條、cad.json 匯出與手動還原。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import annotations as ann_mod
    from bridgerepair.core import folders, workspace as ws_mod
    from bridgerepair.core.annotations import VIEW_PLAN, VIEW_SECTION, DefectAnnotation

    # 1. 備註尺寸解析與鋼筋外露擷取
    assert ann_mod.parse_size_from_text('混凝土剝落鋼筋外露 1.2m*0.8m') == (1.2, 0.8)
    assert ann_mod.parse_size_from_text('保護層剝落 80cm×50cm') == (0.8, 0.5)
    assert ann_mod.parse_size_from_text('修補面積 0.64m2') == (0.8, 0.8)

    lst = tmp_path / 'ann_test.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['馬光二號橋-鄉'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '1',
        'length': '15',
        'distribution': '1@15M',
        'full_width': '11.9',
        'width_min': '10.8',
        'girder_type': 'T型梁',
        'girder_material': '鋼筋混凝土',
        'girder_count': '5',
        'girder_height': '1.0',
        'girder_width': '0.3',
        'cantilever_width': '0.5',
        'inner_slab_width': '2.35',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1360, 840)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)

    # 單跨橋梁：橋墩表單與橋墩圖分頁完全隱藏
    from bridgerepair.ui.diagram_tabs import TAB_PIER, TAB_PLAN, TAB_SECTION
    assert panel._pier_group_box.isHidden()
    assert not panel.section_diagram.diagram_tabs.isTabVisible(TAB_PIER)

    # 2. 在平面圖新增鋼筋外露標註（左下角 X/Y）並透過微調條修改尺寸
    sd = panel.section_diagram
    sd.show_tab(TAB_PLAN)
    ann_plan = sd.add_rebar_annotation(view=VIEW_PLAN)
    assert sd.is_annotate_mode()
    assert ann_plan.view == VIEW_PLAN and ann_plan.area_m2 == 0.60
    sd.ann_x_spin.setValue(2.40)
    sd.ann_y_spin.setValue(5.10)
    sd.ann_w_spin.setValue(1.50)
    sd.ann_h_spin.setValue(0.80)
    assert ann_plan.x == 2.40 and ann_plan.y == 5.10 and ann_plan.area_m2 == 1.20
    assert '1.20 m²' in sd.ann_summary_lbl.text()

    # 3. 在橫斷面立面圖新增標註（區分左側 xL / 右側 xR）並模擬即時拖動至右側
    sd.show_tab(TAB_SECTION)
    img = QImage(720, 420, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    sd.bridge_canvas.render_to(p, img.rect())
    p.end()
    tf = sd.bridge_canvas.overlay.transform()
    assert tf is not None

    ann_sec = sd.add_rebar_annotation(view=VIEW_SECTION)
    assert ann_sec.resolved_side(11.9) == 'L'
    # 模擬拖曳至右側（x = 9.2m）
    ov = sd.bridge_canvas.overlay
    ov._drag_ann = ann_sec
    ov._drag_mode = 'move'
    ov._drag_start_world = (ann_sec.x, ann_sec.y)
    ov._drag_orig_box = (ann_sec.x, ann_sec.y, ann_sec.width, ann_sec.height)
    target_px = tf.to_px(9.2, 0.6)
    ov._apply_drag(QPointF(target_px.x(), target_px.y()), 0.05)
    assert ann_sec.side == 'R'
    assert ann_sec.x_right_m(11.9) < 2.5

    # 4. 儲存至 annotations.json 與 cad.json 並驗證可透過 apply_cad_json_dict 完整還原
    folder = folders.ensure(tmp_path / 'bridge_dir')
    ws_mod.save_bridge_annotations(folder, sd.annotations(), ref_width_m=11.9)
    loaded_anns = ann_mod.load_annotations(folder)
    assert len(loaded_anns) == 2
    data = ws_mod.load(folder)
    cad_path = ws_mod.save_cad(data, 'test', excel_values=bridges[0].values, defect_annotations=loaded_anns)
    import json
    cad_obj = json.loads(cad_path.read_text(encoding='utf-8'))
    assert len(cad_obj['defect_annotations']) == 2
    assert cad_obj['defect_annotation_summary']['total_area_m2'] == round(ann_plan.area_m2 + ann_sec.area_m2, 2)
    assert cad_obj['defect_annotations'][0]['origin'] == 'bottom_left'
    assert cad_obj['defect_annotations'][1]['coord_mode'] == 'xLR_z'
    assert cad_obj['defect_annotations'][1]['side'] == 'R'

    # 手動匯入 cad.json 還原設定（含 3+2 擴建＋標註）
    cad_obj['dimensions']['section_group'] = '3+2'
    restored_cnt = panel.apply_cad_json_dict(cad_obj)
    assert restored_cnt >= 3
    assert panel._section_model.is_widened and panel._section_model.section_group == '3+2'
    assert len(panel.section_diagram.annotations()) == 2


def test_sheet_layout_composer_v112(tmp_path):
    """v1.12：第 4 分頁「出圖排版預覽」互動操作（比例切換、新增附頁、跨頁搬移、座標微調、繪製與匯出訊號）。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import repair_list, sheet_layout
    from bridgerepair.core import layout_arrange
    from bridgerepair.ui.overview_panel import OverviewPanel

    lst = tmp_path / 'layout_ui.xlsx'
    repair_list.create_workbook(lst, [('測試鄉', ['排版測試橋'])])
    bridges, sheets = repair_list.read_workbook(lst)
    repair_list.save_manual_edits(lst, bridges[0], {
        'spans': '1', 'length': '15', 'distribution': '1@15M',
        'full_width': '9.5', 'width_min': '8.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '1.0', 'girder_width': '0.35',
        'cantilever_width': '0.8', 'inner_slab_width': '2.1',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1360, 840)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)

    sd = panel.section_diagram
    assert sd.diagram_tabs.count() == 9

    # 測試平面圖上構/下構切換與繪製
    from bridgerepair.ui.diagram_tabs import TAB_LAYOUT, TAB_PLAN, TAB_SIDE
    sd.show_tab(TAB_PLAN)
    sd.plan_layer_box.setCurrentIndex(sd.plan_layer_box.findData('upper'))
    assert sd.plan_canvas.layer_mode() == 'upper'
    img_up = QImage(720, 480, QImage.Format.Format_ARGB32)
    p_up = QPainter(img_up)
    sd.plan_canvas.render_to(p_up, img_up.rect())
    p_up.end()

    # 測試左側視圖／右側視圖與標註
    sd.show_tab(TAB_SIDE)
    sd.side_view_box.setCurrentIndex(0)
    ann_l = sd.add_rebar_annotation()
    assert ann_l.view == 'side_left'
    sd.side_view_box.setCurrentIndex(1)
    img_side = QImage(720, 420, QImage.Format.Format_ARGB32)
    p_side = QPainter(img_side)
    sd.side_canvas.render_to(p_side, img_side.rect())
    p_side.end()

    # 測試出圖排版預覽（比例切換、新增附頁、旋轉 90°、圖面勾選、匯出訊號）
    sd.show_tab(TAB_LAYOUT)
    comp = sd.layout_composer
    assert comp.plan().block_of(sheet_layout.BLOCK_PIER) is None

    changed_events = []
    export_events = []
    panel.sheet_layout_changed.connect(changed_events.append)
    panel.export_layout_requested.connect(export_events.append)

    comp.scale_box.setCurrentIndex(2)
    assert comp.plan().scale == 200 and len(changed_events) >= 1

    # 選取上構平面並旋轉 90°
    up_idx = comp.block_box.findData('plan_upper')
    assert up_idx >= 0
    comp.block_box.setCurrentIndex(up_idx)
    assert comp.rotate_btn.isEnabled()
    comp.rotate_btn.click()
    assert comp.plan().block_of(sheet_layout.BLOCK_PLAN_UPPER).rotation == 90

    # 勾選啟用左側視圖、取消橫斷面
    def _draw_item(key):
        for i in range(comp.drawing_list.count()):
            it = comp.drawing_list.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == key:
                return it
        return None

    _draw_item('side_left').setCheckState(Qt.CheckState.Checked)
    _draw_item('section').setCheckState(Qt.CheckState.Unchecked)
    assert comp.plan().block_of(sheet_layout.BLOCK_SIDE_LEFT).visible is True
    assert comp.plan().block_of(sheet_layout.BLOCK_SIDE_LEFT).page == comp._page
    assert comp.plan().block_of(sheet_layout.BLOCK_SECTION).visible is False

    # ④ 確認本頁配置：無超框重疊時標示已確認，移動區塊後需重新確認
    layout_arrange.auto_arrange_page(comp.plan(), comp._page)
    comp._after_page_content_changed()
    comp.confirm_current_page()
    cur_page = comp._page
    if not sheet_layout.page_issues(comp.plan(), cur_page):
        assert cur_page in comp.plan().confirmed_pages
        comp._mark_page_changed()
        assert cur_page not in comp.plan().confirmed_pages

    prev_pages = comp.plan().page_count
    comp.add_page_btn.click()
    assert comp.plan().page_count == prev_pages + 1
    comp.block_page_box.setCurrentIndex(comp.plan().page_count - 1)
    comp.x_spin.setValue(6.5)
    comp.y_spin.setValue(12.0)
    sel = comp._selected_block()
    assert sel is not None and sel.x == 6.5 and sel.y == 12.0

    img = QImage(900, 640, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    comp.canvas.render_to(p, img.rect())
    p.end()

    comp.export_btn.click()
    assert len(export_events) == 1 and export_events[0] is comp.plan()












def test_abutment_editor_tab_and_section_toggle():
    from PySide6.QtGui import QPainter
    from bridgerepair.core.abutment import compute_abutment_model
    from bridgerepair.core.section import KIND_T_GIRDER, SectionModel
    from bridgerepair.ui.abutment_editor import AbutmentEditor
    from bridgerepair.ui.diagram_tabs import TAB_ABUT
    from bridgerepair.ui.section_diagram import SectionDiagramWidget

    sec = SectionModel()
    sec.kind = KIND_T_GIRDER
    sec.girder_height = 1.0
    ed = AbutmentEditor()
    got = []
    ed.spec_changed.connect(got.append)
    ed.set_context_and_spec(sec, '', site_abut_type='半重力式', clearance_m=3.0)
    assert ed.type_box.currentText() == '重力式'
    assert [ed.seat_box.itemData(i) for i in range(ed.seat_box.count())] == [40, 50, 60, 70, 80, 90, 100]
    ed.type_box.setCurrentText('懸臂式')
    assert got and got[-1]['abut_type'] == '懸臂式' and got[-1]['backwall_cm'] == 35 and got[-1]['ledge_proj_cm'] == 5
    assert ed.seat_box.count() == 9 and ed.seat_lbl.text() == 'B2+B3'
    ed.ledge_cb.setChecked(False)
    assert got[-1]['ledge_on'] is False
    assert 'HF5' in ed.calc_lbl.text()

    sd = SectionDiagramWidget()
    sd.resize(900, 600)
    sd.set_model(sec, '測試橋')
    abut = compute_abutment_model(sec, got[-1])
    sd.set_abutment_model(sec, abut)
    assert sd.diagram_tabs.tabText(TAB_ABUT).endswith('局部斷面圖')
    sd.show_tab(TAB_ABUT)
    assert sd.diagram_tabs.currentIndex() == TAB_ABUT and not sd.annotate_btn.isVisible()
    assert '懸臂式' in sd.abut_status_lbl.text()
    sd.show_tab(0)
    assert sd.bridge_canvas.abutment_shown()   # v3.30：繪圖工作橋台立面圖預設顯示橋台
    sd.show_abut_cb.setChecked(False)
    assert not sd.bridge_canvas.abutment_shown()
    sd.show_abut_cb.setChecked(True)
    assert sd.bridge_canvas.abutment_shown()
    for cv in (sd.bridge_canvas, sd.abut_canvas, sd.side_canvas, sd.plan_canvas):
        img = QImage(800, 500, QImage.Format.Format_ARGB32)
        p = QPainter(img)
        cv.render_to(p, img.rect())
        p.end()


def test_widened_section_canvas_shows_shared_abutment():
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import abutment as ab, section
    from bridgerepair.core import widened_spec
    from bridgerepair.ui.cross_section_canvas import _BridgeCrossSectionCanvas
    spec_w = widened_spec.build_default_widened_spec(
        [3, 2], 11.9, {'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'full_width': '11.9',
                       'girder_height': '1.0', 'girder_width': '0.3'})
    sec = section.compute_section_model({
        'full_width': '11.9', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '5',
        'section_group': '3+2', 'widened_section': widened_spec.format_widened_spec(spec_w), 'spans': '2'})
    cv = _BridgeCrossSectionCanvas()
    cv.set_model(sec)
    cv.set_abutment(ab.compute_abutment_model(sec, {}, clearance_m=3.0), [], 0.6, [(0.0, 0.8, True, 0.1)])
    cv.set_show_abutment(True)
    assert sec.is_widened and cv.abutment_shown()
    img = QImage(900, 520, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    cv.render_to(p, img.rect())
    p.end()


def test_annotation_note_dialog_zoom_keys_groups_and_side_sync(tmp_path, monkeypatch):
    """v2.7.000：方向鍵微調、圖面放大、連點兩下備註視窗、輸出分組重複出圖、主梁／懸臂端同步側視圖。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtTest import QTest
    from bridgerepair.core.annotations import REPAIR_TYPE_RAIL, VIEW_PLAN
    from bridgerepair.ui import annotation_note_dialog as nd

    lst = tmp_path / 'note_test.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '1', 'length': '15', 'distribution': '1@15M', 'full_width': '11.9', 'width_min': '10.8',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '5', 'girder_height': '1.0',
        'girder_width': '0.3', 'cantilever_width': '0.5', 'inner_slab_width': '2.35',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1360, 840)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    sd = panel.section_diagram
    sd.show_tab(1)
    ann = sd.add_rebar_annotation(view=VIEW_PLAN)
    sd.ann_x_spin.setValue(0.00)           # 緊貼懸臂板（左緣，右移 0.05 後仍在 0.06m 容差內）
    sd.ann_y_spin.setValue(3.00)
    img = QImage(900, 700, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    sd.plan_canvas.render_to(p, img.rect())
    p.end()

    # 方向鍵微調（0.05m；Shift 0.01m；Ctrl 調寬）
    x0, y0, w0 = ann.x, ann.y, ann.width
    QTest.keyClick(sd.plan_canvas, Qt.Key.Key_Right)
    QTest.keyClick(sd.plan_canvas, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(sd.plan_canvas, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert abs(ann.x - (x0 + 0.05)) < 1e-6 and abs(ann.y - (y0 + 0.01)) < 1e-6 and abs(ann.width - (w0 + 0.05)) < 1e-6

    # 放大圖面：畫布變大、可捲動
    sd.plan_zoom.resize(800, 600)
    sd.plan_zoom.set_zoom(2.0)
    assert sd.plan_zoom.zoom() == 2.0 and sd.plan_canvas.width() >= 2 * sd.plan_zoom.viewport().width() - 2
    sd.plan_zoom.reset_zoom()

    # 連點兩下 → 備註視窗：照片標題帶入、輸出分組、90° 轉折、尺寸線位置
    seen = {}

    def fake_exec(dlg):
        dlg.src_box.addItem('📷 No.4 S1橋面板-懸臂端混凝土剝落鋼筋外露', ('photo', 'No.4 S1橋面板-懸臂端混凝土剝落鋼筋外露'))
        dlg.src_box.setCurrentIndex(dlg.src_box.count() - 1)
        dlg._apply_source()
        dlg.group_box.setCurrentText('橋面板')
        dlg.wrap_l.setValue(15)
        dlg.dim_h_box.setCurrentIndex(1)
        seen['preview'] = dlg.preview.toPlainText()
        return True

    monkeypatch.setattr(nd.AnnotationNoteDialog, 'exec', fake_exec)
    sd.plan_canvas.overlay.edit_requested.emit(ann.id)
    new = next(a for a in sd.annotations() if a.id == ann.id)
    assert new.target_no == 'No.4' or new.target_no == ann.target_no
    assert new.location_text == 'S1橋面板-懸臂端' and new.deterioration == '混凝土剝落鋼筋外露'
    assert new.output_group == '橋面板' and new.wrap_left_m == 0.15 and new.dim_h_pos == 'above'
    assert '維修位置:S1橋面板-懸臂端' in seen['preview'] and '0.15m*2' not in seen['preview']
    assert abs(new.area_m2 - round((new.width + 0.15) * new.height, 2)) < 1e-9

    # 下構平面各構件圖面固定列在出圖清單，同名輸出分組不重複列
    assert sum(1 for it in sd.layout_composer._catalog() if it.out_group == '橋面板') == 1

    # v4.40.003：已移除平面圖下方同步側視預覽以最大化平面圖版面；轉折側面於「橋跨側視圖」同步顯示
    sd._on_overlay_selection_changed(new.id)
    assert sd.plan_side_canvas.isHidden() and not hasattr(sd, 'plan_side_toggle_btn')
    assert sd.side_canvas._wrap_strips and abs(sd.side_canvas._wrap_strips[0][4] - 0.15) < 1e-9

    # 金屬護欄損傷（m）可新增
    rail = sd.add_rebar_annotation(view=VIEW_PLAN, repair_type=REPAIR_TYPE_RAIL)
    assert rail.unit == 'm' and rail.quantity == max(rail.width, rail.height)
    _ = QPointF


def test_v28_cad_mirror_leader_merge_undo_and_side_sync_ui(tmp_path, monkeypatch):
    """v2.8.000：CAD 鏡像（含兩點指定軸線）、相同劣化引線合併、復原／重做、快切下拉與同步側視圖修正。"""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtTest import QTest
    from bridgerepair.core.annotations import REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, VIEW_PLAN, callout_group_key
    from bridgerepair.ui import annotation_note_dialog as nd

    lst = tmp_path / 'v28_test.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['板橋測試'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '1', 'length': '6.3', 'distribution': '1@6.3M', 'full_width': '10.1', 'width_min': '9.5',
        'girder_type': '實心板梁', 'girder_material': '鋼筋混凝土', 'deck': '0.45', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1360, 840)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    from bridgerepair.ui.diagram_tabs import TAB_PLAN
    sd = panel.section_diagram
    sd.show_tab(TAB_PLAN)

    # 1. 建立左側邊緣 S1-L（90° 左側面 20cm），測試橋跨側視圖同步與鏡像到 S1-R
    a1 = sd.add_rebar_annotation(view=VIEW_PLAN, repair_type=REPAIR_TYPE_REBAR)
    a1.x, a1.y, a1.width, a1.height = 0.0, 0.70, 0.30, 5.00
    a1.location_text = 'S1-L'
    a1.wrap_left_m = 0.20
    sd._sync_overlays()
    sd._refresh_wrap_strips()
    assert sd.plan_side_canvas.isHidden()
    assert sd.side_canvas._wrap_strips and abs(sd.side_canvas._wrap_strips[0][1] - 0.70) < 1e-6

    # 一鍵左右鏡像（沿橋中心線）：產生 S1-R、自動換成右側面 20cm，右側視圖同步更新（X＝0.60m）
    mirrored = sd.mirror_selected('vertical', keep_source=True)
    assert len(mirrored) == 1
    m1 = mirrored[0]
    assert abs(m1.x - 9.80) < 1e-6 and m1.location_text == 'S1-R' and abs(m1.wrap_right_m - 0.20) < 1e-6
    assert sd.side_canvas_right._wrap_strips and abs(sd.side_canvas_right._wrap_strips[0][1] - 0.60) < 1e-6

    # 2. CAD 兩點指定鏡像軸互動模式
    img_plan = QImage(900, 620, QImage.Format.Format_ARGB32)
    pp = QPainter(img_plan)
    sd.plan_canvas.render_to(pp, img_plan.rect())
    pp.end()
    sd.plan_canvas.resize(900, 620)
    sd._on_overlay_selection_changed(a1.id)
    sd.start_cad_mirror(keep_source=True)
    assert sd.plan_canvas.overlay.is_mirror_mode()
    tf = sd.plan_canvas.overlay.transform()
    p1 = tf.to_px(5.05, 1.0).toPoint()
    p2 = tf.to_px(5.05, 5.0).toPoint()
    QTest.mouseClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=p1)
    QTest.mouseMove(sd.plan_canvas, pos=p2)
    QTest.mouseClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=p2)
    assert not sd.plan_canvas.overlay.is_mirror_mode()
    assert len(sd.annotations()) == 3

    # 復原（Ctrl+Z）移除兩點鏡像新增的標註，重做恢復
    sd.undo_annotations()
    assert len(sd.annotations()) == 2
    sd.redo_annotations()
    assert len(sd.annotations()) == 3
    sd.undo_annotations()
    assert len(sd.annotations()) == 2

    # 3. 相同劣化引線合併（保留原編號 No.1、No.2）＋ 不同劣化不受影響 ＋ 解除合併
    a3 = sd.add_rebar_annotation(view=VIEW_PLAN, repair_type=REPAIR_TYPE_REBAR)
    a3.target_no = 'No.2'
    a4 = sd.add_rebar_annotation(view=VIEW_PLAN, repair_type=REPAIR_TYPE_VEG)
    a4.target_no = 'No.3'
    gcnt, aff = sd.auto_merge_current_view(unify_no=False)
    assert gcnt == 1 and aff == 3
    cur_a1 = next(a for a in sd.annotations() if a.id == a1.id)
    assert callout_group_key(cur_a1) == callout_group_key(a3)
    assert callout_group_key(a4) != callout_group_key(cur_a1)

    # 編輯備註時「同步至同引線群組」生效
    def fake_exec(dlg):
        assert not dlg.sync_group_cb.isHidden() and dlg.sync_group_cb.isChecked()
        dlg.meth_edit.setText('混凝土剝落(鋼筋裸露)修補，詳ST-9a')
        return True

    monkeypatch.setattr(nd.AnnotationNoteDialog, 'exec', fake_exec)
    sd.open_note_dialog(a3.id)
    assert all(a.method == '混凝土剝落(鋼筋裸露)修補，詳ST-9a' for a in sd.annotations() if a.id in (a1.id, m1.id, a3.id))

    # 解除合併
    sd._on_overlay_selection_changed(a3.id)
    assert sd.unmerge_selected_leaders() == 1
    assert callout_group_key(sd._selected_annotation()) != callout_group_key(next(a for a in sd.annotations() if a.id == a1.id))

    # 快切下拉可直接選取標註
    idx_a4 = sd.ann_pick_box.findData(a4.id)
    assert idx_a4 > 0
    sd.ann_pick_box.setCurrentIndex(idx_a4)
    assert sd._selected_ann_id == a4.id
    _ = QPoint


def test_v28_out_of_bounds_extension_lines_and_flow_ui(tmp_path):
    """v2.8.000：橋體外側標註（負座標／拖曳跨界）、CAD 兩點延伸線段繪製與刪除、水流方向標註 UI 與畫布渲染。"""
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtTest import QTest
    from bridgerepair.core.flow import FLOW_L2R, FLOW_R2L, FLOW_T2B
    from bridgerepair.core.annotations import REPAIR_TYPE_VEG, VIEW_PLAN

    lst = tmp_path / 'v28_flow.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['植生水流橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '2', 'length': '20', 'distribution': '2@10M', 'full_width': '10.1', 'width_min': '9.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '4',
        'girder_height': '0.9', 'deck': '0.25', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1360, 840)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    from bridgerepair.ui.diagram_tabs import TAB_PLAN
    sd = panel.section_diagram
    sd.show_tab(TAB_PLAN)

    # 1. 新增木本植生並透過微調條移動至 (0,0) 外側 (-0.30, -0.30)，不再被邊界卡回 0.0
    veg = sd.add_rebar_annotation(view=VIEW_PLAN, repair_type=REPAIR_TYPE_VEG)
    sd.ann_x_spin.setValue(-0.30)
    sd.ann_y_spin.setValue(-0.30)
    assert abs(veg.x - (-0.30)) < 1e-6 and abs(veg.y - (-0.30)) < 1e-6

    # 方向鍵往左移可繼續負方向跨出邊界
    sd.plan_canvas.resize(900, 620)
    img = QImage(900, 620, QImage.Format.Format_ARGB32)
    p = QPainter(img)
    sd.plan_canvas.render_to(p, img.rect())
    p.end()
    QTest.keyClick(sd.plan_canvas, Qt.Key.Key_Left)
    assert veg.x < -0.30

    # 2. CAD 兩點延伸線段互動模式（點擊 (0,0) → (-1.5, 0)）＋ 點選線段按 Del 刪除 ＋ 復原
    sd.start_extension_line_mode()
    assert sd.plan_canvas.overlay.is_line_mode()
    tf = sd.plan_canvas.overlay.transform()
    p1 = tf.to_px(0.0, 0.0).toPoint()
    p2 = tf.to_px(-1.50, 0.0).toPoint()
    QTest.mouseClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=p1)
    QTest.mouseMove(sd.plan_canvas, pos=p2)
    QTest.mouseClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=p2)
    assert not sd.plan_canvas.overlay.is_line_mode()
    assert len(sd.extension_lines()) == 1
    ln = sd.extension_lines()[0]
    assert abs(ln.x1 - 0.0) < 1e-6 and ln.x2 < -0.5

    # 點選線段中點並按 Del 刪除，再復原回來
    mid_px = tf.to_px((ln.x1 + ln.x2) / 2.0, (ln.y1 + ln.y2) / 2.0).toPoint()
    QTest.mouseClick(sd.plan_canvas, Qt.MouseButton.LeftButton, pos=mid_px)
    QTest.keyClick(sd.plan_canvas, Qt.Key.Key_Delete)
    assert len(sd.extension_lines()) == 0
    sd.undo_annotations()
    assert len(sd.extension_lines()) == 1

    # 一鍵延伸橋台邊界線（左右各 1 條）與清除
    added = sd.add_boundary_extension_guides(1.5)
    assert len(added) == 2 and len(sd.extension_lines()) == 3
    assert sd.clear_view_extension_lines() == 3 and len(sd.extension_lines()) == 0

    # 3. 水流方向切換（v2.18.005：各圖面獨立設定；於平面圖設定僅影響目前平面圖層，不自動污染斷面圖）
    idx_l2r = sd.flow_dir_box.findData(FLOW_L2R)
    assert idx_l2r > 0
    sd.flow_dir_box.setCurrentIndex(idx_l2r)
    assert sd.plan_canvas._flow_dir == FLOW_L2R
    assert sd.plan_flows() == {'lower@1': {'dir': FLOW_L2R, 'offset': [0.0, 0.0]}}
    assert sd.bridge_canvas._flow_dir == ''
    sd.set_flow_direction(FLOW_L2R, emit=False, scope='all')
    assert sd.flow_direction() == FLOW_L2R
    assert sd.bridge_canvas._flow_dir == FLOW_L2R
    assert sd.pier_canvas._flow_dir == FLOW_L2R
    assert sd.side_canvas._flow_dir == FLOW_L2R

    for fd in (FLOW_L2R, FLOW_R2L, FLOW_T2B):
        sd.set_flow_direction(fd, emit=False)
        for canvas in (sd.plan_canvas, sd.bridge_canvas, sd.pier_canvas, sd.side_canvas):
            im = QImage(820, 520, QImage.Format.Format_ARGB32)
            qp = QPainter(im)
            canvas.render_to(qp, im.rect())
            qp.end()


def test_v29_rotated_plan_and_girder_dual_side_views():
    """v2.9：製圖區 90° 旋轉標註、主梁左／右側視圖並覽與備註視窗預設工法下拉。"""
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core.annotations import (
        REPAIR_TYPE_CLEAN, REPAIR_TYPE_OTHER, REPAIR_TYPE_REBAR,
        VIEW_PLAN, VIEW_SIDE_LEFT, DefectAnnotation,
    )
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    from bridgerepair.ui.overlay_paint import WorldTransform
    from bridgerepair.ui.section_diagram import SectionDiagramWidget

    # 1. WorldTransform 90° 座標雙向轉換精確往返
    tf = WorldTransform(500.0, 300.0, 20.0, 15.0, 8.0, 15.0, rotation_deg=90)
    pt = tf.to_px(2.5, 6.0)
    wx, wy = tf.to_world(pt.x(), pt.y())
    assert abs(wx - 2.5) < 1e-6 and abs(wy - 6.0) < 1e-6

    # 2. 平面圖 90° 旋轉切換與渲染
    sd = SectionDiagramWidget()
    sec = compute_section_model({'spans': '1', 'length': '15', 'full_width': '8.5',
                                 'girder_type': 'T型梁', 'girder_count': '3', 'girder_height': '0.9', 'deck': '0.25'})
    pm = compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[15.0])
    sd.set_model(sec)
    sd.set_plan_model(pm)
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(90))
    assert sd.plan_canvas.rotation() == 90
    im = QImage(820, 520, QImage.Format.Format_ARGB32)
    qp = QPainter(im)
    sd.plan_canvas.render_to(qp, im.rect())
    qp.end()
    # 2b. 平面圖 270° (A1在左) 旋轉切換與渲染
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(270))
    assert sd.plan_canvas.rotation() == 270
    qp2 = QPainter(im)
    sd.plan_canvas.render_to(qp2, im.rect())
    qp2.end()

    # 3. 側視圖選取單根主梁 1G1 → 自動開啟左＋右側並覽，並於新增標註時自動帶入 output_group='1G1'
    idx_g1 = sd.side_girder_box.findData('1G1')
    assert idx_g1 > 0
    sd.diagram_tabs.setCurrentIndex(3)
    sd.side_girder_box.setCurrentIndex(idx_g1)
    assert sd.side_view_box.currentData() == 'both'
    assert not sd.side_zoom_right.isHidden()
    assert sd.side_canvas.girder_code() == '1G1' and sd.side_canvas_right.girder_code() == '1G1'
    ann = sd.add_rebar_annotation(view=VIEW_SIDE_LEFT, repair_type=REPAIR_TYPE_REBAR)
    assert ann.output_group == '1G1' and ann.component_code == '1G1'

    # 4. 備註視窗預設工法下拉（鋼筋外露 2 項、其他損傷 3 項）與橋面清理
    d_rebar = AnnotationNoteDialog(DefectAnnotation(id='a1', view=VIEW_PLAN, repair_type=REPAIR_TYPE_REBAR))
    assert not d_rebar.meth_preset_box.isHidden() and d_rebar.meth_preset_box.count() == 3
    d_other = AnnotationNoteDialog(DefectAnnotation(id='a2', view=VIEW_PLAN, repair_type=REPAIR_TYPE_OTHER))
    assert not d_other.meth_preset_box.isHidden() and d_other.meth_preset_box.count() == 7
    d_clean = AnnotationNoteDialog(DefectAnnotation(id='a3', view=VIEW_PLAN, repair_type=REPAIR_TYPE_CLEAN))
    assert d_clean.loc_edit.placeholderText() == '橋梁路面'


def test_v216_layout_ui_seal_corridor_and_align_presets(tmp_path):
    """v2.16.000：出圖排版步驟③新增連動對齊側視與純拉線標準排版鈕、旋轉夾回黃框、畫布繪製技師圖記與引線區。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import sheet_layout
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer

    comp = SheetLayoutComposer()
    comp.resize(1100, 720)
    comp.set_bridge_context(
        bridge_name='整合測試橋', full_width_m=9.0, span_length_m=14.0, span_count=1,
        photo_count=8, annotation_count=2, callout_kinds=(sheet_layout.BLOCK_PLAN_LOWER,),
    )
    # 靠右邊緣旋轉平面圖仍自動夾回黃框內
    lo = comp.plan().block_of(sheet_layout.BLOCK_PLAN_LOWER)
    lo.page = 0
    lo.x = 70.0
    comp._selected_id = lo.id
    comp.rotate_selected_block()
    assert not comp.plan().block_out_of_frame(lo)

    # v11.30 三個一鍵排版按鈕移除，匯出按鈕在出圖數量上方
    assert not any(hasattr(comp, n) for n in ('arrange_btn', 'align_side_btn', 'leader_preset_btn'))
    comp.show()
    APP.processEvents()
    assert comp.export_btn.mapTo(comp, comp.export_btn.rect().bottomLeft()).y() <= comp.page_list.mapTo(comp, comp.page_list.rect().topLeft()).y()

    img = QImage(960, 660, QImage.Format.Format_ARGB32)
    qp = QPainter(img)
    comp.canvas.render_to(qp, img.rect())
    qp.end()


def test_v217_live_cad_preview_rendering_and_overflow_ui():
    """v2.17.000：出圖排版預覽即時 CAD 實圖渲染（日間白紙高對比／夜間黑底）與紅框越界警示 UI。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import annotations as ann_mod
    from bridgerepair.core import cad_export, sheet_layout
    from bridgerepair.core import layout_arrange
    from bridgerepair.ui.cad_preview_render import _darken_for_white_paper, render_dxf_page_image
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer

    # 1. 白紙對比轉換：亮黃／亮青／亮綠壓深為高對比墨色
    assert _darken_for_white_paper('#ffff00') == '#1e293b'
    assert _darken_for_white_paper('#00ffff') == '#0369a1'
    assert _darken_for_white_paper('#00ff00') == '#15803d'

    vals = {
        'spans': '1', 'length': '16', 'distribution': '1@16M',
        'full_width': '8.5', 'width_min': '7.5',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '4', 'girder_height': '1.0', 'girder_width': '0.35',
        'cantilever_width': '0.7', 'inner_slab_width': '1.9',
    }
    anns = [
        ann_mod.DefectAnnotation(
            id='a1', view=ann_mod.VIEW_PLAN, span_index=1, component_code='1D1',
            target_no='No.1', x=2.0, y=4.0, width=1.2, height=0.8, leader_side='top',
        ),
    ]

    comp = SheetLayoutComposer()
    comp.resize(1100, 740)
    assert comp.live_cad_chk.isChecked()
    comp.set_bridge_context(
        bridge_name='實圖測試橋', full_width_m=8.5, span_length_m=16.0, span_count=1,
        girder_height_m=1.0, pier_height_m=3.5, annotation_count=1,
        callout_kinds=(sheet_layout.BLOCK_PLAN_LOWER,),
    )
    layout_arrange.apply_leader_standard_layout(comp.plan(), annotation_count=1)
    comp.set_plan(comp.plan())
    comp.set_cad_preview_source(excel_values=vals, annotations=anns, immediate=True)

    assert comp.canvas._live_cad_enabled
    assert comp.canvas._cad_image is not None and not comp.canvas._cad_image.isNull()
    assert comp._cad_overflows == []
    assert 'CAD 實圖無壓框／切邊' in comp.status_lbl.text()

    # 夜間黑底渲染同樣輸出有效圖像
    doc, active = cad_export.build_preview_dxf_doc(
        None, '實圖測試橋', vals, scale=100, annotations=anns, layout_plan=comp.plan(),
    )
    dark_img = render_dxf_page_image(doc, active, 0, 800, 560, dark=True)
    assert dark_img is not None and not dark_img.isNull()

    # 故意把橫斷面拖進技師執業圖記 → 立即出現 CAD 實測紅框警示與狀態列提示
    sec = comp.plan().block_of(sheet_layout.BLOCK_SECTION)
    assert sec is not None
    sec.visible, sec.page, sec.x, sec.y = True, 0, 68.0, 4.8
    ovs = comp.refresh_cad_preview()
    assert ovs and any('技師執業圖記' in o['reason'] for o in ovs)
    assert 'CAD實測' in comp.status_lbl.text()

    out = QImage(960, 660, QImage.Format.Format_ARGB32)
    qp = QPainter(out)
    comp.canvas.render_to(qp, out.rect())
    qp.end()

    # 關閉實圖預覽切回傳統示意框
    comp.live_cad_chk.setChecked(False)
    assert not comp.canvas._live_cad_enabled
    assert comp._cad_overflows == []






def test_annotation_note_dialog_photo_link_and_clear():
    """備註彈窗：帶入照片建立關聯、可清除關聯（修正誤選或舊版合併殘留）。"""
    from bridgerepair.core.annotations import VIEW_PLAN, DefectAnnotation
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog

    QApplication.instance() or QApplication([])
    ann = DefectAnnotation(id='a', view=VIEW_PLAN, target_no='No.2', photo_refs=['old.jpg'])
    dlg = AnnotationNoteDialog(ann, photos=[{'filename': '01_S1G1剝落.jpg', 'caption': '01 S1G1剝落'}])
    assert dlg.photo_clear_btn.isEnabled() and 'old.jpg' in dlg.photo_clear_btn.toolTip()
    dlg.photo_clear_btn.click()
    assert dlg.result_annotation().photo_refs == [] and not dlg.photo_clear_btn.isEnabled()
    dlg.src_box.setCurrentIndex(1)
    dlg.src_btn.click()
    assert dlg.result_annotation().photo_refs == ['01_S1G1剝落.jpg']
    assert dlg.photo_clear_btn.text() == '清除照片關聯 (1)'
    dlg.deleteLater()


def test_annotation_note_dialog_depth_and_volume_unit():
    """備註彈窗：修補深度（cm）即時顯示體積，單位可選 m³ 並寫回標註。"""
    from bridgerepair.core.annotations import UNIT_M3, VIEW_PLAN, DefectAnnotation
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog

    QApplication.instance() or QApplication([])
    ann = DefectAnnotation(id='a', view=VIEW_PLAN, target_no='No.1', width=0.5, height=0.5)
    dlg = AnnotationNoteDialog(ann)
    assert dlg.depth_spin.value() == 0 and dlg.volume_lbl.text() == 'A=0.25m²'
    dlg.depth_spin.setValue(5.0)
    assert dlg.volume_lbl.text() == 'A=0.25m²，V=0.01m³'
    assert 'V=0.5m*0.5m*0.05m=0.01m³' in dlg.preview.toPlainText()
    dlg.unit_box.setCurrentIndex(dlg.unit_box.findData(UNIT_M3))
    res = dlg.result_annotation()
    assert res.depth_m == 0.05 and res.unit == UNIT_M3 and res.quantity_text() == '0.01m³'
    dlg.depth_spin.setValue(0.0)
    assert '須填修補深度' in dlg.volume_lbl.text()
    dlg.deleteLater()


def test_photo_rename_updates_annotation_photo_links(tmp_path):
    """05.otherPic 照片更名後，缺失標註的照片關聯同步改為新檔名並送出 annotations_changed（存檔）。"""
    from bridgerepair.core.annotations import VIEW_PLAN, DefectAnnotation

    QApplication.instance() or QApplication([])
    panel = OverviewPanel()
    sd = panel.section_diagram
    sd.set_annotations([
        DefectAnnotation(id='a', view=VIEW_PLAN, target_no='No.1', photo_refs=['IMG_01.jpg', 'x.jpg']),
        DefectAnnotation(id='b', view=VIEW_PLAN, target_no='No.2', photo_refs=['y.jpg']),
    ])
    emitted = []
    panel.annotations_changed.connect(lambda anns: emitted.append(anns))
    assert panel.rename_photo_refs({'img_01.JPG': '03_S1G1剝落.jpg'}) == 1
    refs = {a.id: a.photo_refs for a in emitted[-1]}
    assert refs == {'a': ['03_S1G1剝落.jpg', 'x.jpg'], 'b': ['y.jpg']}
    assert panel.rename_photo_refs({'nothing.jpg': 'z.jpg'}) == 0 and len(emitted) == 1
    panel.deleteLater()


def test_v219_ux_layout_overscroll_manual_side_and_scale_callout():
    """v2.19.000：基本資料表單收合、ZoomArea 放大外圍留白緩衝、轉角側視手動開關與真實出圖比例尺文字換算。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core.annotations import DefectAnnotation, VIEW_PLAN
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.overlay_paint import WorldTransform

    QApplication.instance() or QApplication([])
    panel = OverviewPanel()
    panel.resize(1280, 760)
    # 1. 基本資料表單一鍵收合與恢復
    ev_form = []
    panel.form_visibility_changed.connect(ev_form.append)
    assert panel.is_form_visible() and panel.form_toggle_btn.text() == '📋 隱藏基本資料'
    panel.form_toggle_btn.click()
    assert not panel.is_form_visible() and panel.scroll.isHidden()
    assert panel.form_toggle_btn.text() == '📋 顯示基本資料' and ev_form == [False]
    panel.form_toggle_btn.click()
    assert panel.is_form_visible() and not panel.scroll.isHidden() and ev_form == [False, True]

    # 2. ZoomArea 放大外圍留白緩衝（Overscroll Padding）
    sd = panel.section_diagram
    sec = compute_section_model({
        'spans': '1', 'length': '16', 'full_width': '8.5',
        'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25',
    })
    pm = compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[16.0])
    sd.set_model(sec)
    sd.set_plan_model(pm)
    sd.show_tab(1)
    sd.plan_zoom.resize(800, 540)
    assert sd.plan_zoom.overscroll_padding() == (0, 0)
    sd.plan_zoom.set_zoom(2.0)
    px, py = sd.plan_zoom.overscroll_padding()
    assert px >= 160 and py >= 120
    assert sd.plan_zoom._stage.width() == sd.plan_canvas.width() + 2 * px
    sd.plan_zoom.reset_zoom()
    assert sd.plan_zoom.overscroll_padding() == (0, 0)

    # 3. 引線文字依出圖比例尺（1:100 vs 1:200）換算真實 CAD 字高與換行欄寬
    ov = sd.plan_canvas.overlay
    tf = WorldTransform(800.0, 540.0, 20.0, 20.0, 8.5, 16.0)
    ov.set_sheet_scale(100)
    f100, w100 = ov._callout_font_and_wrap(tf)
    ov.set_sheet_scale(200)
    f200, w200 = ov._callout_font_and_wrap(tf)
    assert f200.pixelSize() > f100.pixelSize()
    assert w200 > w100

    # 渲染確認不報錯
    sd.set_annotations([
        DefectAnnotation(id='a1', view=VIEW_PLAN, span_index=1, x=1.0, y=2.0, width=1.2, height=0.8, target_no='No.1'),
    ])
    img = QImage(820, 560, QImage.Format.Format_ARGB32)
    qp = QPainter(img)
    sd.plan_canvas.render_to(qp, img.rect())
    qp.end()
    panel.deleteLater()


def test_v226_001_settings_portable_path_fallback(tmp_path):
    """v2.26.001：跨電腦遷移時，不存在的 work_root 與 list_path 自動回退至本機對應路徑；存在者保持不變。"""
    import json
    from pathlib import Path
    from bridgerepair.ui.settings import Settings

    app_dir = tmp_path / 'bms2-repair'
    local_wr = app_dir / 'workspace' / 'repair'
    local_wr.mkdir(parents=True)
    local_sheet = app_dir / 'sheet' / '115年待維修橋梁總表.xlsx'
    local_sheet.parent.mkdir(parents=True)
    local_sheet.write_bytes(b'dummy')

    # 1. 舊電腦絕對路徑不存在 → 自動回退本機 workspace/repair 與 sheet/同名總表
    cfg = tmp_path / 'repair_settings.json'
    cfg.write_text(json.dumps({
        'work_root': 'Z:/不存在的舊電腦路徑/workspace/repair',
        'list_path': 'Z:/不存在的舊電腦路徑/sheet/115年待維修橋梁總表.xlsx',
    }, ensure_ascii=False), encoding='utf-8')
    s = Settings.load(cfg, app_dir=app_dir, default_root=local_wr)
    assert Path(s.work_root) == local_wr
    assert Path(s.list_path) == local_sheet
    assert len(getattr(s, '_portable_notes', [])) == 2

    # 2. 原路徑存在時維持原設定不亂改
    custom_wr = tmp_path / 'custom_workspace'
    custom_wr.mkdir()
    cfg2 = tmp_path / 'repair_settings_2.json'
    cfg2.write_text(json.dumps({
        'work_root': str(custom_wr),
        'list_path': str(local_sheet),
    }, ensure_ascii=False), encoding='utf-8')
    s2 = Settings.load(cfg2, app_dir=app_dir, default_root=local_wr)
    assert Path(s2.work_root) == custom_wr
    assert Path(s2.list_path) == local_sheet
    assert getattr(s2, '_portable_notes', []) == []


def test_v227_phase1_backup_photo_match_notes_and_flipped_drag(tmp_path):
    """v2.27.000 Phase 1：cad_export 備份、空資料夾回退、照片 No. 配對、續頁 5 張排版、側視反轉拉縮與全橋側視圖。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QImage, QPainter
    from bridgerepair.core import cad_export, folders, sheet_layout as sl, workspace
    from bridgerepair.core import layout_arrange
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import DefectAnnotation, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, VIEW_PLAN, VIEW_SIDE_LEFT
    from bridgerepair.core.cad.sheet import _dynamic_general_note, format_cad_photo_caption
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.overlay_paint import WorldTransform

    QApplication.instance() or QApplication([])

    # 1. 維修資料夾 cad_export 雙份備份 ＋ 空 05.otherPic 自動回退程式工作資料夾
    work = folders.ensure(tmp_path / 'work' / '01.備份測試橋')
    rep = tmp_path / 'repair' / '備份測試橋'
    (rep / folders.OTHER).mkdir(parents=True)
    im0 = QImage(320, 240, QImage.Format.Format_RGB32)
    im0.fill(QColor('#64748b'))
    im0.save(str(work / folders.OTHER / '01_橋頭照.jpg'))
    workspace.set_repair_folder(work, str(rep))
    d = workspace.load(work)
    assert d.other_photos == work / folders.OTHER   # 維修資料夾 05.otherPic 為空時自動回退工作資料夾
    res = cad_export.export_zwcad_package(
        d, '備份測試橋', {'spans': '1', 'length': '15', 'full_width': '8.5', 'girder_type': 'T型梁', 'girder_count': '4'},
        export_dir=d.cad_export_dir(),
    )
    assert res.backup_export_dir == d.work_cad_export_dir()
    assert (d.work_cad_export_dir() / res.dxf_path.name).is_file()

    # 2. 照片 No. 配對（A2 / 橋面版↔橋面板）＋ 動態鋼筋外露通則說明
    anns = [
        DefectAnnotation(id='a1', view=VIEW_PLAN, target_no='No.1', component_code='1S1', location_text='1S1橋面板', repair_type=REPAIR_TYPE_REBAR),
        DefectAnnotation(id='a2', view=VIEW_PLAN, target_no='No.2', component_code='A2', location_text='A2-下游', repair_type=REPAIR_TYPE_VEG),
    ]
    assert format_cad_photo_caption('02_1S1橋面版剝落', anns, '02_1S1橋面版剝落.jpg').startswith('%%UNo.1 ')
    assert format_cad_photo_caption('03_A2下游植生', anns, '03_A2下游植生.jpg').startswith('%%UNo.2 ')
    note = _dynamic_general_note(anns)
    assert '本橋鋼筋外露維修構件為橋面板' in note and '開挖機工時' not in note

    # 3. 續頁 5 張照片單列整齊對齊（同 S-5a）
    plan = layout_catalog.build_default_layout(full_width_m=8.5, span_length_m=15.0, span_count=1, photo_count=11, scale=100)
    p1_photos = [b for b in plan.blocks_on_page(1) if b.kind == sl.BLOCK_PHOTO]
    for b in plan.blocks_of(sl.BLOCK_PHOTO):
        if b.page >= 1:
            b.page = 1
    layout_arrange.auto_arrange_page(plan, 1)
    p1_photos = [b for b in plan.blocks_on_page(1) if b.kind == sl.BLOCK_PHOTO]
    assert len(p1_photos) == 5 and len({round(b.y, 2) for b in p1_photos}) == 1

    # 4. 側視圖 A1在右側（flip_x=True）拉右緣控制點應往右擴大（減少世界 x、增加 width），不再左右顛倒
    panel = OverviewPanel()
    sd = panel.section_diagram
    sec = compute_section_model({'spans': '2', 'length': '32', 'distribution': '2@16M', 'full_width': '8.5',
                                 'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25'})
    pm = compute_deck_plan_model(sec, None, span_index=1, span_count=2, span_lengths=[16.0, 16.0])
    sd.set_model(sec)
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.set_plan_model(pm, span_lengths=[16.0, 16.0])
    sd.show_tab(TAB_SIDE)
    assert sd.span_box.itemText(0).startswith('全橋側視圖')
    sd.span_box.setCurrentIndex(0)   # 切到全橋側視圖並渲染驗證不報錯
    img_full = QImage(900, 420, QImage.Format.Format_ARGB32)
    qp = QPainter(img_full)
    sd.side_canvas.render_to(qp, img_full.rect())
    qp.end()

    # 劣化帶入不寫入備註欄
    imp = sd.add_rebar_annotation(target={'target_no': 'No.1', 'der_id': 'D1', 'code': '1G1',
                                          'label': '1G1鋼筋外露', 'width': 1.0, 'height': 0.5, 'repair_type': REPAIR_TYPE_REBAR})
    assert imp.note == ''

    # flip_x 拖曳右側控制點 'r' → 往右移動 (+20px) 在 flip_x 下應縮減 world x (dx < 0) 並擴大寬度
    ov = sd.side_canvas.overlay
    tf = WorldTransform(500.0, 300.0, 20.0, 20.0, 16.0, 4.0, flip_x=True)
    ov.set_transform(tf)
    a_flip = DefectAnnotation(id='af', view=VIEW_SIDE_LEFT, span_index=1, x=4.0, y=0.5, width=2.0, height=0.6)
    ov._drag_ann = a_flip
    ov._drag_mode = 'r'
    ov._drag_orig_box = (a_flip.x, a_flip.y, a_flip.width, a_flip.height)
    p_start = tf.to_px(a_flip.x, a_flip.y)
    ov._drag_start_world = tf.to_world(p_start.x(), p_start.y())
    ov._apply_drag(QPointF(p_start.x() + 20.0, p_start.y()), 0.05)   # 螢幕往右拉 1m
    assert abs(a_flip.x - 3.0) < 1e-6 and abs(a_flip.width - 3.0) < 1e-6
    panel.deleteLater()


def test_v300_qty_table_local_details_tabs_and_girder_side():
    """v3.00 Phase 2：維修數量統計表 DXF、局部彎折斷面勾選入排版、橫斷面預設全橋整體與獨立主梁兩側視圖。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core import cad_export, sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.annotations import DefectAnnotation, REPAIR_TYPE_CLEAN, REPAIR_TYPE_REBAR, VIEW_PLAN
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.qty_table import build_repair_qty_rows
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.diagram_tabs import TAB_ABUT, TAB_GIRDER_SIDE, TAB_PLAN, TAB_SECTION, TAB_SIDE

    QApplication.instance() or QApplication([])

    # 1. 維修數量統計表彙整（同種不同工法分列）＋ DXF 匯出
    anns = [
        DefectAnnotation(id='q1', view=VIEW_PLAN, target_no='No.1', component_code='1G1',
                         width=1.0, height=1.5, repair_type=REPAIR_TYPE_REBAR,
                         method='混凝土剝落(鋼筋裸露)修補，詳圖ST-9a'),
        DefectAnnotation(id='q2', view=VIEW_PLAN, target_no='No.2', component_code='1D1',
                         width=1.0, height=2.0, repair_type=REPAIR_TYPE_REBAR,
                         method='UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b'),
        DefectAnnotation(id='q3', view=VIEW_PLAN, target_no='No.3', repair_type=REPAIR_TYPE_CLEAN),
    ]
    rows = build_repair_qty_rows(anns)
    assert len(rows) == 3
    assert rows[0].qty_text == '1.50' and rows[1].qty_text == '2.00' and rows[2].qty_text == '1'

    # 2. 分頁重組、預設全橋橫斷面、局部斷面勾選入排版與獨立主梁兩側視圖（隱藏護欄）
    panel = OverviewPanel()
    sd = panel.section_diagram
    assert sd.diagram_tabs.tabText(TAB_SECTION).endswith('橋台立面圖')
    assert sd.diagram_tabs.tabText(TAB_PLAN).endswith('橋跨平面圖')
    assert sd.diagram_tabs.tabText(TAB_SIDE).endswith('橋跨側視圖')
    assert sd.diagram_tabs.tabText(TAB_ABUT).endswith('局部斷面圖')
    assert sd.diagram_tabs.tabText(TAB_GIRDER_SIDE).endswith('主梁兩側視圖')
    assert sd.detail_canvas.isHidden()

    sec = compute_section_model({'spans': '1', 'length': '15', 'full_width': '8.5',
                                 'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25'})
    pm = compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[15.0])
    sd.set_model(sec)
    sd.set_plan_model(pm)
    assert not sd.girder_left_canvas.show_railing() and not sd.girder_right_canvas.show_railing()
    assert sd.girder_only_box.count() == 4

    # 排版清單列出與局部斷面圖頁相同的圖；在局部斷面圖頁勾選＝插入圖頁
    cat0 = {it.key for it in sd.layout_composer._catalog()}
    assert sl.BLOCK_QTY_TABLE in cat0
    assert {'local_detail_2', 'local_detail_4'} <= cat0 and not sd.layout_composer.plan().placed_details()
    sd._local_detail_chks['detail_nj_typeb'].setChecked(True)
    sd._local_detail_chks['detail_girder_sides'].setChecked(True)
    sd._local_bend_spins['detail_girder_sides'].setValue(55)
    assert sd.layout_composer.plan().detail_h_girder_cm == 55
    assert sd.layout_composer.plan().placed_details() == {'detail_nj_typeb', 'detail_girder_sides'}

    # 渲染 LocalDetailCanvas 與 DXF（含統計表＋局部斷面）皆零錯誤
    im_loc = QImage(720, 480, QImage.Format.Format_ARGB32)
    qp = QPainter(im_loc)
    sd.local_detail_canvas.render_to(qp, im_loc.rect())
    qp.end()

    plan = sd.layout_composer.plan()
    cat_map = {it.key: it for it in sd.layout_composer._catalog()}
    layout_catalog.place_drawing(plan, cat_map[sl.BLOCK_QTY_TABLE], 0, context={'full_width_m': 8.5, 'span_length_m': 15.0})
    layout_catalog.place_drawing(plan, cat_map['local_detail_2'], 0, context={'full_width_m': 8.5, 'span_length_m': 15.0})
    doc, _active = cad_export.build_preview_dxf_doc(
        None, '統計表測試橋', {'spans': '1', 'length': '15', 'full_width': '8.5', 'girder_type': 'T型梁', 'girder_count': '4'},
        scale=100, annotations=anns, layout_plan=plan,
    )
    assert len(doc.audit().errors) == 0
    txts = [e.dxf.text for e in doc.modelspace() if e.dxftype() == 'TEXT']
    assert any('維修數量統計表' in t for t in txts)
    assert any('護欄橫斷面修補示意圖' in t for t in txts)
    panel.deleteLater()


def test_v310_phase3_ui_quick_scale_dual_screen_and_no_dup_export():
    """v3.10 Phase 3：隱藏重複匯出鈕、出圖排版單塊快捷比例條、副螢幕比對資料＋照片整合視窗。"""
    from bridgerepair.core import sheet_layout as sl
    from bridgerepair.ui.dual_screen_dock import DualScreenComparePhotosWindow
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer

    QApplication.instance() or QApplication([])

    # 1. 重複的「匯出 ZWCAD」按鈕已隱藏，統一由出圖排版頁匯出
    panel = OverviewPanel()
    assert panel.export_zwcad_btn.isHidden()

    # 2. 出圖排版「本塊比例快捷條」獨立調整單一圖塊比例而不影響整頁比例
    comp = SheetLayoutComposer()
    comp.set_bridge_context(bridge_name='快捷比例橋', full_width_m=8.5, span_length_m=15.0, span_count=1)
    lo = comp.plan().block_of(sl.BLOCK_PLAN_LOWER)
    assert lo is not None
    comp._selected_id = lo.id
    comp._sync_block_inspector()
    comp._quick_scale_btns[150].click()
    assert abs(lo.custom_scale - 0.667) < 1e-6 and comp._quick_scale_btns[150].isChecked() and not comp._quick_scale_btns[100].isChecked()
    assert comp.plan().scale == 100   # 整頁比例不受影響

    # 3. 副螢幕「比對資料＋照片」整合獨立視窗：U≧3／U=2／過去維修與淨高清楚分區
    win = DualScreenComparePhotosWindow()
    win.set_bridge_summary('馬西橋', '斗六', {
        'new3': '1G1 鋼筋外露', 'prior3': '',
        'new2': '1S2-1 橋面板剝落', 'prior2': '護欄裂縫',
        'height_prior': '2.80', 'height_now': '2.80',
        'repairs': '111年伸縮縫填縫',
    })
    assert '1G1 鋼筋外露' in win.u3_box.toPlainText()
    assert '1S2-1 橋面板剝落' in win.u2_box.toPlainText() and '護欄裂縫' in win.u2_box.toPlainText()
    assert '2.80' in win.history_box.toPlainText() and '111年伸縮縫填縫' in win.history_box.toPlainText()
    win.toggle_notes_btn.setChecked(False)
    assert win.notes_pane.isHidden()
    win.close()
    win.deleteLater()
    panel.deleteLater()


def test_v320_four_track_ui_local_detail_filter_collapsible_and_flow_drag(tmp_path):
    """v3.20：四軌工作區切換、分頁順序、板橋自動隱藏主梁局部斷面、基本識別收合展開修復與水流箭頭拖曳。"""
    from bridgerepair.core.flow import FLOW_L2R
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.diagram_tabs import TAB_ABUT, TAB_GIRDER_SIDE, TAB_LAYOUT, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

    QApplication.instance() or QApplication([])

    # 1. 分頁順序（v4.40.003）：橋跨平面圖(0) → 橋跨側視圖(1) → 主梁兩側視圖(2) → 橋台立面圖(3) → 橋墩立面圖(4) → 局部斷面圖(5) → 出圖排版預覽(6)
    panel = OverviewPanel()
    panel.resize(1360, 820)
    sd = panel.section_diagram
    assert (TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE, TAB_SECTION, TAB_PIER, TAB_ABUT, TAB_LAYOUT) == (0, 1, 2, 3, 4, 5, 6)
    assert sd.diagram_tabs.tabText(TAB_GIRDER_SIDE).endswith('主梁兩側視圖')
    assert sd.diagram_tabs.tabText(TAB_SECTION).endswith('橋台立面圖')
    assert sd.diagram_tabs.tabText(TAB_PIER).endswith('橋墩立面／側視圖')
    assert sd.diagram_tabs.tabText(TAB_ABUT).endswith('局部斷面圖')
    assert sd.diagram_tabs.tabText(TAB_LAYOUT).endswith('出圖排版預覽')

    # 2. 實心板橋自動隱藏主梁／橫隔梁局部修補斷面選項
    slab_sec = compute_section_model({
        'spans': '1', 'length': '12', 'full_width': '8.2',
        'girder_type': '實心板梁', 'girder_count': '0', 'girder_height': '0', 'deck': '0.3',
    })
    sd.set_model(slab_sec)
    assert sd._local_detail_chks['detail_diaphragm'].isHidden()
    assert sd._local_detail_chks['detail_girder_sides'].isHidden()
    assert not sd._local_detail_chks['detail_slab_sides'].isHidden()

    # 3. 四軌模式切換：'draw' 隱藏清單／工作表列／表單／標頭列，100% 給製圖區；'basic' 恢復三分切版
    panel.set_workspace_mode('draw')
    assert panel._sheet_row_wrap.isHidden() and panel._left_pane.isHidden()
    assert panel.scroll.isHidden()
    assert not panel.section_diagram.isHidden()
    panel.set_workspace_mode('basic')
    assert not panel._sheet_row_wrap.isHidden() and not panel.scroll.isHidden()

    # 4. _CollapsibleGroupBox 收合展開使用 _body 容器，不破壞子元件可見狀態
    from PySide6.QtWidgets import QLabel
    from bridgerepair.ui.form_widgets import _CollapsibleGroupBox
    gb = _CollapsibleGroupBox('基本識別與定位', collapsed=True, summary='摘要')
    lbl = QLabel('欄位A')
    gb.body_layout().addWidget(lbl)
    gb.apply_initial_collapse()
    assert gb._body.isHidden() and not lbl.isHidden()   # 子元件本身未遭 setVisible(False) 污染
    gb.set_collapsed(False)
    assert not gb._body.isHidden()

    # 5. 橋台立面與橋墩立面水流箭頭具備拖曳偏移狀態
    sd.bridge_canvas.set_flow_direction(FLOW_L2R)
    sd.pier_canvas.set_flow_direction(FLOW_L2R)
    assert hasattr(sd.bridge_canvas, '_flow_rel') and hasattr(sd.pier_canvas, '_flow_rel')
    panel.deleteLater()


def test_v221002_zoom_keeps_anchor_and_section_side_reserve_callout_room(tmp_path):
    """v2.21.002：放大以游標焦點為中心（不再跳回左上角）；橫斷面／側視有引線說明時預留右側文字欄。"""
    from PySide6.QtCore import QPointF
    from bridgerepair.core.annotations import VIEW_SECTION, VIEW_SIDE_LEFT, DefectAnnotation

    QApplication.instance() or QApplication([])
    lst = tmp_path / 'p.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'girder_height': '1.0', 'girder_width': '0.3', 'cantilever_width': '0.5',
        'inner_slab_width': '2.35', 'spans': '2', 'length': '30', 'distribution': '2@15M', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1500, 950)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    panel.set_workspace_mode('draw')
    panel.show()
    sd = panel.section_diagram

    # 1. 放大：焦點下的世界座標不變（首次放大時捲軸範圍尚未更新也不可跳到左上角）
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    sd.show_tab(TAB_SECTION)
    sd.show_abut_cb.setChecked(False)
    pump(30)
    za, c = sd.bridge_zoom, sd.bridge_canvas
    vp = za.viewport()
    anchor = QPointF(vp.width() * 0.7, vp.height() * 0.6)

    def world_at():
        pump(10)
        c.repaint()
        pc = c.mapFrom(vp, anchor.toPoint())
        return c.overlay.transform().to_world(pc.x(), pc.y())

    w0 = world_at()
    for z in (1.25, 1.5625, 2.44):
        za.set_zoom(z, anchor)
        w1 = world_at()
        assert abs(w1[0] - w0[0]) < 0.1 and abs(w1[1] - w0[1]) < 0.1, (z, w0, w1)
    assert za.horizontalScrollBar().value() > 0
    za.reset_zoom()

    # 2. 有引線說明時右側預留文字欄（平面已有；橫斷面、側視不再只留 64～98px）
    ov_sec = sd.bridge_canvas.overlay
    ov_side = sd.side_canvas.overlay
    assert ov_sec.callout_pad_r(900.0, 98.0) == 98.0
    sd.set_annotations([
        DefectAnnotation(id='s1', view=VIEW_SECTION, span_index=1, x=2.0, y=0.0, width=1.5, height=0.5, target_no='No.2'),
        DefectAnnotation(id='s2', view=VIEW_SECTION, span_index=1, x=6.0, y=0.6, width=1.0, height=0.3, target_no='No.3'),
        DefectAnnotation(id='l1', view=VIEW_SIDE_LEFT, span_index=1, x=3.0, y=0.2, width=2.0, height=0.6, target_no='No.4'),
    ])
    assert ov_sec.callout_pad_r(900.0, 98.0) >= 260.0
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.show_tab(TAB_SIDE)
    pump(30)
    assert ov_side.callout_pad_r(900.0, 64.0) >= 220.0
    # 說明文字區塊不超出畫布、多組不重疊
    sd.show_tab(TAB_SECTION)
    pump(30)
    c.repaint()
    rects = [r for r, _g in ov_sec._callout_rects]
    assert len(rects) == 2
    for r in rects:
        assert r.right() <= c.width() + 6 and r.bottom() <= c.height() + 6
    assert not rects[0].intersects(rects[1].adjusted(0, 3, 0, -3))
    panel.deleteLater()


def test_v221003_callout_font_consistent_and_manual_line_wrap():
    """v2.21.003：各製圖區引線說明字高一致（上限 13px×放大倍率）；說明文字自行依字寬斷行，不靠 Qt 自動換行。"""
    from bridgerepair.core.cad.callout_text import wrap_text_lines
    from bridgerepair.ui.overlay_paint import WorldTransform
    from bridgerepair.ui.section_diagram import SectionDiagramWidget

    QApplication.instance() or QApplication([])
    measure = lambda s: 10.0 * len(s)  # noqa: E731
    lines = wrap_text_lines('維修位置:主梁／上構（xR=1.10m, Z=0.60m）\n劣化類型:混凝土剝落鋼筋外露', 120.0, measure)
    assert all(measure(ln) <= 120.0 for ln in lines)
    assert ''.join(lines).replace(' ', '') == '維修位置:主梁／上構（xR=1.10m,Z=0.60m）劣化類型:混凝土剝落鋼筋外露'
    assert '1.10m' in ''.join(lines)          # 英數字串不拆開
    assert any('1.10m' in ln for ln in lines)

    sd = SectionDiagramWidget()
    small = WorldTransform(80.0, 60.0, 70.0, 70.0, 8.0, 3.0)        # 橫斷面：每公尺像素多
    big = WorldTransform(80.0, 60.0, 30.0, 30.0, 8.0, 16.0)         # 平面圖
    f_sec, w_sec = sd.bridge_canvas.overlay._callout_font_and_wrap(small)
    f_plan, _w = sd.plan_canvas.overlay._callout_font_and_wrap(big)
    assert f_sec.pixelSize() <= 13 and f_plan.pixelSize() <= 13
    assert abs(f_sec.pixelSize() - f_plan.pixelSize()) <= 2
    assert w_sec < 420.0
    sd.bridge_zoom.set_zoom(2.0)
    f_z, _ = sd.bridge_canvas.overlay._callout_font_and_wrap(small)
    assert f_z.pixelSize() > f_sec.pixelSize()
    sd.deleteLater()


def test_v222_section_a1_a2_pages_plan_pages_and_component_pick(tmp_path):
    """v2.22.000：橫斷面 A1／A2 獨立標註圖面、平面圖新增圖面、點選構件帶入範圍、移動到橫隔梁自動判讀編號。"""
    from bridgerepair.core.layout_catalog import output_groups_of

    QApplication.instance() or QApplication([])
    lst = tmp_path / 'p.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '8.1', 'width_min': '7.4', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '3', 'girder_height': '1.0', 'girder_width': '0.4', 'cantilever_width': '1.0',
        'inner_slab_width': '2.45', 'spans': '2', 'length': '30', 'distribution': '2@15M', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1500, 950)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    panel.set_workspace_mode('draw')
    panel.show()
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    sd = panel.section_diagram
    sd.show_tab(TAB_SECTION)
    sd.show_abut_cb.setChecked(True)
    pump(30)
    c = sd.bridge_canvas
    c.repaint()
    assert sd._section_group() == 'A1'
    shapes = c.component_shapes()
    trap = next(s for s in shapes if s.kind == 'cant_diaphragm')
    x0, y0, w, h = trap.bbox()

    # 1. 點選梯形懸臂隔梁：自動帶入範圍、面積與編號，屬 A1 圖面
    sd.set_annotate_mode(True)
    ann = sd._on_component_picked(x0 + w * 0.5, y0 + h * 0.8)
    assert ann.component_code.startswith('1D1') and ann.shape_valid and ann.output_group == 'A1'
    assert abs(ann.area_m2 - round(trap.area, 2)) < 1e-9
    assert sd._on_component_picked(-5.0, -5.0) is None        # 點在構件外不新增

    # 2. 移動到梁間橫隔梁：自動判讀編號（顯示橋台時）
    dia = next(s for s in shapes if s.kind == 'diaphragm')
    bx, by, bw, bh = dia.bbox()
    assert c.overlay.component_detector(bx + 0.2, by + 0.1, 0.4, 0.3) == dia.code
    plain = sd.add_rebar_annotation()
    assert plain.output_group == 'A1'
    assert {a.id for a in c.overlay.visible_items()} == {ann.id, plain.id}

    # 3. 切到 A2：獨立圖面（不顯示 A1 的標註），新增標註屬 A2；關閉橋台＝一般橫斷面
    sd.sec_abut_end_box.setCurrentIndex(sd.sec_abut_end_box.findData('A2'))
    pump(10)
    assert c.overlay.visible_items() == []
    a2 = sd.add_rebar_annotation()
    assert a2.output_group == 'A2' and [a.id for a in c.overlay.visible_items()] == [a2.id]
    sd.show_abut_cb.setChecked(False)
    pump(10)
    assert c.overlay.visible_items() == []
    a0 = sd.add_rebar_annotation()
    assert a0.output_group == '' and [a.id for a in c.overlay.visible_items()] == [a0.id]

    # 4. 平面圖：點選主梁＝底面扣 B2＋兩側面；位置代碼 1G1-…~…；下構依構件分張
    from bridgerepair.ui.diagram_tabs import TAB_PLAN
    sd.show_tab(TAB_PLAN)
    pump(30)
    g1 = sd._plan_model.girders[0]
    pa = sd._on_component_picked(g1.center_x, 5.0)
    assert pa.component_code == g1.code and pa.wrap_left_m > 0 and pa.shape_valid
    assert pa.location_code().startswith(f'{g1.code}-')
    ids = lambda: {a.id for a in sd.plan_canvas.overlay.visible_items()}
    assert not hasattr(sd, 'plan_page_box')
    assert [sd.plan_layer_box.itemText(i) for i in range(sd.plan_layer_box.count())] == [
        '上構：路面＋護欄', '下構：主梁＋隔梁＋橋面板', '下構：主梁', '下構：橫隔梁', '下構：橋面板']
    pick = lambda d: (sd.plan_layer_box.setCurrentIndex(sd.plan_layer_box.findData(d)), pump(10))
    pick('lower:橋面板')
    assert ids() == set()
    pb = sd.add_rebar_annotation()                      # 橋面板圖面：構件只從橋面板判讀
    assert 'S' in pb.component_code and ids() == {pb.id}
    assert [a.id for a in sd._current_view_items()] == [pb.id]      # 「本圖」清單與畫布一致
    pick('lower:主梁')
    assert ids() == {pa.id}
    pick('lower:橫隔梁')
    assert ids() == set()
    pick('lower')
    legacy = sd.add_rebar_annotation()                  # 自訂輸出分組仍顯示在下構總圖
    legacy.output_group = '自訂組'
    sd._sync_overlays()
    assert {pa.id, pb.id, legacy.id} <= ids()
    panel.deleteLater()


def test_v222002_legacy_section_annotations_move_to_a1_once():
    """v2.22.002：先前在「顯示橋台」狀態下做的橫斷面標註（未分組）載入時一次性歸到 A1；已轉換或未顯示橋台者不動。"""
    from bridgerepair.core.annotations import VIEW_PLAN, VIEW_SECTION, DefectAnnotation
    from bridgerepair.ui.section_diagram import SectionDiagramWidget

    QApplication.instance() or QApplication([])
    sd = SectionDiagramWidget()
    emitted = []
    sd.annotations_changed.connect(emitted.append)

    def anns():
        return [DefectAnnotation(id='s1', view=VIEW_SECTION, target_no='No.1'),
                DefectAnnotation(id='s2', view=VIEW_SECTION, target_no='No.2', output_group='A2'),
                DefectAnnotation(id='p1', view=VIEW_PLAN, target_no='No.3')]

    sd.set_annotations(anns(), diagram_state={'show_abutment': True})
    pump(20)
    got = {a.id: a.output_group for a in sd.annotations()}
    assert got == {'s1': 'A1', 's2': 'A2', 'p1': ''}
    assert emitted and sd.diagram_state()['section_groups_v222'] is True     # 寫回存檔且標記已轉換

    emitted.clear()
    sd.set_annotations(anns(), diagram_state={'show_abutment': True, 'section_groups_v222': True})
    pump(20)
    assert {a.id: a.output_group for a in sd.annotations()}['s1'] == '' and not emitted
    sd.set_annotations(anns(), diagram_state={'show_abutment': False})
    pump(20)
    assert {a.id: a.output_group for a in sd.annotations()}['s1'] == '' and not emitted
    sd.deleteLater()


def test_v223000_click_callout_text_opens_note_and_uhpc_st9b(tmp_path):
    """v2.23.000：連點兩下引線說明文字即選取並開啟備註視窗（同缺失框）；點一下／拖曳仍只移動說明框。UHPC 預設工法改詳圖 ST-9b。"""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from bridgerepair.core.annotations import DEFAULT_METHOD_OPTIONS, REPAIR_TYPE_REBAR, VIEW_SECTION, DefectAnnotation

    assert 'UHPC混凝土剝落(鋼筋裸露)修補，詳圖ST-9b' in DEFAULT_METHOD_OPTIONS[REPAIR_TYPE_REBAR]
    assert not any('UHPC' in m and 'ST-9a' in m for m in DEFAULT_METHOD_OPTIONS[REPAIR_TYPE_REBAR])

    QApplication.instance() or QApplication([])
    lst = tmp_path / 'p.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'girder_height': '1.0', 'girder_width': '0.3', 'cantilever_width': '0.5',
        'inner_slab_width': '2.35', 'spans': '2', 'length': '30', 'distribution': '2@15M', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1500, 950)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    panel.set_workspace_mode('draw')
    panel.show()
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    sd = panel.section_diagram
    sd.show_tab(TAB_SECTION)
    sd.show_abut_cb.setChecked(False)
    sd.set_annotations([
        DefectAnnotation(id='s1', view=VIEW_SECTION, span_index=1, x=2.0, y=0.0, width=1.5, height=0.5, target_no='No.2'),
    ])
    pump(30)
    c = sd.bridge_canvas
    ov = c.overlay
    ov.edit_requested.disconnect()          # 不開真正的對話框（exec 會卡住測試）
    got = []
    ov.edit_requested.connect(got.append)
    ov.set_enabled(True)
    c.repaint()
    crect = ov._callout_rects[0][0]
    pt = crect.center().toPoint()
    QTest.mouseClick(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
    pump(10)
    assert got == []                         # 點一下不開
    QTest.mouseDClick(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
    pump(10)
    assert got == ['s1'] and ov.selected_ids() == ['s1']

    got.clear()
    ann = sd.annotations()[0]
    dx0 = ann.leader_dx
    QTest.mousePress(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
    QTest.mouseMove(c, pt + QPoint(60, 0))
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt + QPoint(60, 0))
    pump(10)
    assert got == [] and next(a for a in ov._items if a.id == 's1').leader_dx != dx0
    panel.deleteLater()


def test_v223001_left_callout_dragged_right_flips_side_and_rail_connects(tmp_path):
    """v2.23.001：左側引線說明被拖到缺失右方時，放開即改為右側引線（文字留在原處），底托線不再穿過整段文字；DXF 同理。"""
    import ezdxf
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from bridgerepair.core.annotations import VIEW_SECTION, DefectAnnotation
    from bridgerepair.core.cad.callouts import _place_callout_left, _place_callout_right

    msp = ezdxf.new().modelspace()
    _place_callout_left(msp, 'No.4', [(1.0, 5.0)], 5.0, t_top=8.0, rail_y=7.5, tw=6.0, ldx=15.0, ldy=0.0, k=1.0,
                        th=0.3, tx=20.0, gap=0.15, bounds=None, seal=None)
    ln = [e for e in msp if e.dxftype() == 'LINE'][0]
    xs = sorted((ln.dxf.start.x, ln.dxf.end.x))
    assert xs[0] == 1.0 and xs[1] < 1.0 - 6.0 - 2.0 + 15.0          # 由缺失接到文字左側，不穿過文字
    msp2 = ezdxf.new().modelspace()
    _place_callout_right(msp2, 'No.4', [(10.0, 5.0)], 5.0, t_top=8.0, rail_y=7.5, tw=3.0, ldx=-15.0, ldy=0.0, k=1.0,
                         th=0.3, tx=12.0, gap=0.15, bounds=None, seal=None)
    ln2 = [e for e in msp2 if e.dxftype() == 'LINE'][0]
    assert sorted((ln2.dxf.start.x, ln2.dxf.end.x)) == [12.0 - 15.0 + 3.0 + 0.15, 10.0]

    QApplication.instance() or QApplication([])
    lst = tmp_path / 'p.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'girder_height': '1.0', 'girder_width': '0.3', 'cantilever_width': '0.5',
        'inner_slab_width': '2.35', 'spans': '2', 'length': '30', 'distribution': '2@15M', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1500, 950)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    panel.set_workspace_mode('draw')
    panel.show()
    from bridgerepair.ui.diagram_tabs import TAB_SECTION
    sd = panel.section_diagram
    sd.show_tab(TAB_SECTION)
    sd.show_abut_cb.setChecked(False)
    sd.set_annotations([DefectAnnotation(id='s1', view=VIEW_SECTION, span_index=1, x=1.0, y=0.0, width=0.6,
                                         height=0.4, target_no='No.4', leader_side='left')])
    pump(30)
    c = sd.bridge_canvas
    ov = c.overlay
    ov.edit_requested.disconnect()
    ov.set_enabled(True)
    c.repaint()
    tf = ov.transform()
    cx = tf.to_px(1.3, 0.2).x()
    r0 = ov._callout_rects[0][0]
    assert r0.right() < cx
    start = r0.center().toPoint()
    dest = QPoint(int(tf.to_px(tf.max_x_m, 0).x()) + 120, start.y())
    QTest.mousePress(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(c, start + QPoint(10, 0))
    QTest.mouseMove(c, dest)
    pump(5)
    c.repaint()
    assert ov._callout_rects[0][0].right() > cx      # 拖放中：左側說明已越過缺失
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dest)
    pump(10)
    c.repaint()
    a = next(x for x in ov._items if x.id == 's1')
    assert a.leader_side == 'right'
    tf2 = ov.transform()
    after = ov._callout_rects[0][0].left()
    # 拖放時文字仍壓在圖上（左側偏移上限）→ 換邊後歸到右側預設說明欄，不再壓圖
    assert after > tf2.to_px(tf2.max_x_m, 0).x() and a.leader_dx == 0.0
    panel.deleteLater()


def test_v224000_ctrl_d_copies_selected_photos_to_other_pic(tmp_path):
    """v2.24.000：自行拍攝照片選取後按 Ctrl+D 直接複製到本橋 05.otherPic（不跳對話框；05.otherPic 內不動作）。"""
    import time
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtTest import QTest
    from bridgerepair.ui import photo_viewer as _pv

    folder = tmp_path / '橋梁照片'
    folder.mkdir()
    for name in ('DSCN0001.JPG', 'DSCN0002.JPG'):
        img = QImage(32, 24, QImage.Format.Format_RGB32)
        img.fill(QColor('#93c5fd'))
        img.save(str(folder / name))
    other = tmp_path / '05.otherPic'
    explorer = _pv.ShortcutPhotoExplorer()
    explorer.set_root(folder)
    explorer.set_bridge_context(copy_target=other, bridge_label='測試橋', has_shortcut=False)
    explorer.show()
    deadline = time.time() + 4.0
    while len(explorer.files) < 2 and time.time() < deadline:
        APP.processEvents()
        time.sleep(0.02)
    if explorer.files and explorer.files[0].parent != folder:
        explorer._navigate_stack([('照片', folder)], record_history=False)
        deadline = time.time() + 4.0
        while not (len(explorer.files) == 2 and explorer.files[0].parent == folder) and time.time() < deadline:
            APP.processEvents()
            time.sleep(0.02)
    assert [p.parent for p in explorer.files] == [folder, folder]

    def _no_dialog(*_a, **_k):
        raise AssertionError('複製不應再跳對話框')

    orig = _pv.QMessageBox.information
    _pv.QMessageBox.information = _no_dialog
    try:
        explorer.list.setFocus()
        explorer.list.selectAll()
        QTest.keyClick(explorer.list, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
        pump(20)
        assert sorted(p.name for p in other.iterdir()) == ['DSCN0001.JPG', 'DSCN0002.JPG']
        QTest.keyClick(explorer.list, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)   # 同名不覆蓋、不出錯
        pump(20)
    finally:
        _pv.QMessageBox.information = orig
    assert 'Ctrl+D' in explorer.copy_button.toolTip()
    explorer.deleteLater()


def test_v225_method_preset_dialog_and_note_dialog_menu(tmp_path):
    """v2.25.000：編輯預設工法（一行一個、第一行預設、恢復內建、只存與內建不同者）；備註視窗選單即時更新；設定檔可存回。"""
    from bridgerepair.core.annotations import (
        REPAIR_TYPE_CRACK, REPAIR_TYPE_REBAR, DefectAnnotation, builtin_method_options, set_user_method_options,
    )
    from bridgerepair.ui.annotation_note_dialog import AnnotationNoteDialog
    from bridgerepair.ui.repair_type_dialog import RepairTypeDialog
    from bridgerepair.ui.settings import Settings

    try:
        dlg = RepairTypeDialog(REPAIR_TYPE_CRACK)
        assert dlg.name_edit.text() == '混凝土裂縫' and dlg.meth_edit.toPlainText() == '裂縫寬度大於0.3mm修補'
        dlg.meth_edit.setPlainText('環氧樹脂灌注修補\n\n裂縫寬度大於0.3mm修補\n')
        dlg.select_type(REPAIR_TYPE_REBAR)
        dlg.meth_edit.setPlainText('暫改')
        dlg.reset_current()                                    # 恢復內建
        assert tuple(dlg.meth_edit.toPlainText().split('\n')) == builtin_method_options(REPAIR_TYPE_REBAR)
        types, dets, out = dlg.result_options()
        assert (types, dets) == ([], {}) and out == {REPAIR_TYPE_CRACK: ['環氧樹脂灌注修補', '裂縫寬度大於0.3mm修補']}
        set_user_method_options(out)

        note = AnnotationNoteDialog(DefectAnnotation(id='c1', repair_type=REPAIR_TYPE_CRACK, width=1.0, height=0.3))
        items = [note.meth_preset_box.itemText(i) for i in range(note.meth_preset_box.count())]
        assert items[1:] == ['環氧樹脂灌注修補', '裂縫寬度大於0.3mm修補']
        assert note.meth_edit.placeholderText() == '環氧樹脂灌注修補'
        assert note.meth_edit_presets_btn.isVisibleTo(note)

        st = Settings(method_options=out)
        st.save(tmp_path / 's.json')
        assert Settings.load(tmp_path / 's.json').method_options == out
        note.deleteLater()
        dlg.deleteLater()
    finally:
        set_user_method_options({})


def test_v226_side_girder_code_span_labels_layout_list_and_compact_header(tmp_path):
    """v2.26.000：側視圖主梁範圍自動判讀 1G1／1Gn（依視圖方向）、多跨切換器標示 A1→P1…、
    出圖排版 ② 點整列即可勾選且移除 ④、收合基本資料時隱藏建檔按鈕列（匯出 ZWCAD 移到第 1 排）。"""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from bridgerepair.core.annotations import VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT

    QApplication.instance() or QApplication([])
    lst = tmp_path / 'p.xlsx'
    repair_list.create_workbook(lst, [('斗六待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'full_width': '11.9', 'width_min': '10.8', 'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土',
        'girder_count': '5', 'girder_height': '1.0', 'girder_width': '0.3', 'cantilever_width': '0.5',
        'inner_slab_width': '2.35', 'spans': '3', 'length': '45', 'distribution': '3@15M', 'railing': '0.85',
    })
    bridges, sheets = repair_list.read_workbook(lst)
    panel = OverviewPanel()
    panel.resize(1500, 950)
    panel.set_workbook(bridges, sheets, has_file=True)
    panel.show_bridge_detail(bridges[0], None)
    panel.show()
    pump(30)
    sd = panel.section_diagram

    # 1. 多跨切換器：第 1 跨 A1→P1、第 2 跨 P1→P2、第 3 跨 P2→A2
    labels = [sd.span_box.itemText(i) for i in range(sd.span_box.count())]
    assert any('第 1 跨 A1→P1' in t for t in labels)
    assert any('第 2 跨 P1→P2' in t for t in labels)
    assert any('第 3 跨 P2→A2' in t for t in labels)

    # 2. 側視圖：主梁高度範圍內＝最外側主梁（左 G1、右 G5），橋面板／護欄範圍＝S2-L、S2-L護欄；指定主梁時用該主梁
    sd.span_box.setCurrentIndex(sd.span_box.findData(2))
    pump(10)
    left, right = sd.side_canvas, sd.side_canvas_right
    assert left._side == 'left' and right._side == 'right'
    assert left.detect_component(2.0, 0.2, 1.0, 0.4) == '2G1'
    assert right.detect_component(2.0, 0.2, 1.0, 0.4) == '2G5'
    assert left.detect_component(2.0, 1.1, 1.0, 0.4) == 'S2-L護欄' and left.detect_component(2.0, 1.1, 1.0, 0.4, '2G3') == ''
    assert left.detect_component(2.0, 0.2, 1.0, 0.4, '2G3') == '2G3'
    from bridgerepair.ui.diagram_tabs import TAB_SIDE
    sd.show_tab(TAB_SIDE)
    pump(10)
    sd._sync_overlays()
    assert left.overlay.component_detector(2.0, 0.2, 1.0, 0.4) == '2G1'
    ann = sd.add_rebar_annotation(view=VIEW_SIDE_LEFT)
    assert ann.component_code == '2G1' and ann.location_code().startswith('2G1-')
    ann_r = sd.add_rebar_annotation(view=VIEW_SIDE_RIGHT)
    assert ann_r.component_code == '2G5'

    # 3. 出圖排版：② 點整列切換勾選、④ 確認區塊不顯示、圖頁清單不再標示確認狀態
    sd.show_tab(5)
    pump(10)
    comp = sd.layout_composer
    assert comp.confirm_btn.isHidden() and comp.confirm_lbl.isHidden()
    assert '確認' not in comp.page_list.item(0).text()
    lw = comp.drawing_list
    row = next(i for i in range(lw.count()) if lw.item(i).data(Qt.ItemDataRole.UserRole))
    it = lw.item(row)
    key = it.data(Qt.ItemDataRole.UserRole)
    before = it.checkState()
    rect = lw.visualItemRect(it)
    QTest.mouseClick(lw.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     rect.center() + QPoint(40, 0))
    pump(10)
    it2 = next(lw.item(i) for i in range(lw.count()) if lw.item(i).data(Qt.ItemDataRole.UserRole) == key)
    assert it2.checkState() != before

    # 4. 收合基本資料：第 2 排隱藏（v3.30 攤平更多選單並移除重複的匯出 ZWCAD／開啟資料夾按鈕）；展開後恢復
    panel.set_form_visible(False)
    pump(5)
    assert panel.save_btn.isHidden() and panel.location_btn.isHidden() and not panel.diagram_toggle_btn.isHidden()
    assert panel.export_zwcad_btn.isHidden() and panel.more_btn.isHidden()
    assert not panel.save_btn.isVisible()
    panel.set_form_visible(False)          # 重複呼叫不重複搬移
    panel.set_form_visible(True)
    pump(5)
    assert not panel.location_btn.isHidden()
    assert panel.save_btn.isVisible() and panel.import_cad_btn.isVisible() and panel.revert_btn.isVisible()
    panel.deleteLater()


def test_v330_option_a_basic_preview_railing_details_and_cad_notes_wrap(tmp_path):
    """v3.30：總表選單圖示對齊、基本資料獨立精簡預覽、移除儲存當前、全橋裁切局部斷面與護欄篩選、CAD通則不斷句。"""
    import ezdxf
    from bridgerepair.core.cad.primitives import _setup_doc, _wrap_cjk_text
    from bridgerepair.core.cad.view_details import _draw_local_detail
    from bridgerepair.core.local_detail import railing_detail_metrics
    from bridgerepair.core.local_detail import build_local_detail, rail_segments
    from bridgerepair.core.section import (
        RAILING_OPEN_2PIPE, RAILING_OPEN_3PIPE, RAILING_OPEN_OLD, compute_section_model,
    )
    from bridgerepair.ui import icons
    from bridgerepair.ui.basic_preview import BasicPreviewWidget

    QApplication.instance() or QApplication([])
    # 1. 總表選單圖示對齊（↻ 與 📌 均轉為 Lucide 線條圖示）
    assert icons.split_emoji('↻ 重新載入總表')[0] == 'refresh-cw'
    assert icons.split_emoji('📌 設定本橋維修資料夾…')[0] == 'map-pin'

    # 2. 基本資料獨立精簡預覽（6 分頁：橫斷面／橋跨平面／橋台立面、側視／橋墩立面、側視）與「看橋台圖」直達
    panel = OverviewPanel()
    assert isinstance(panel.basic_preview, BasicPreviewWidget)
    assert panel.basic_preview.tabs.count() == 7
    assert panel.form_toggle_btn.isHidden() and panel.folder_btn.isHidden() and panel.more_btn.isHidden()
    panel.set_workspace_mode('basic')
    assert panel._diagram_stack.currentWidget() is panel.basic_preview
    panel._open_abut_diagram_tab()
    assert panel.basic_preview.tabs.currentIndex() == BasicPreviewWidget.TAB_ABUT
    panel.set_workspace_mode('draw')
    assert panel._diagram_stack.currentWidget() is panel.section_diagram

    # 3. 繪圖工作區：預設顯示橋台、隱藏「💾 儲存當前」
    sd = panel.section_diagram
    assert sd.show_abut_cb.isChecked()
    assert sd._make_save_btn().isHidden()

    # 4. 護欄局部斷面：僅「舊式穿透式護欄」隱藏；雙管(55cm)／三管(75cm)顯示並正確扣除底座高與底座寬
    sec_3p = compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '9.0', 'width_min': '8.2',
        'railing_type': RAILING_OPEN_3PIPE, 'railing': '1.25',
        'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25',
    })
    m3 = railing_detail_metrics(sec_3p)
    assert m3['pipe_count'] == 3 and abs(m3['pipe_h'] - 0.75) < 1e-6
    assert abs(m3['conc_h'] - 0.50) < 1e-6 and abs(m3['base_w'] - 0.40) < 1e-6
    sd.set_model(sec_3p)
    assert not sd._local_detail_chks['detail_nj_typeb'].isHidden()

    sec_2p = compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '9.0', 'width_min': '8.2',
        'railing_type': RAILING_OPEN_2PIPE, 'railing': '1.10',
        'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25',
    })
    m2 = railing_detail_metrics(sec_2p)
    assert m2['pipe_count'] == 2 and abs(m2['pipe_h'] - 0.55) < 1e-6 and abs(m2['conc_h'] - 0.55) < 1e-6
    sd.set_model(sec_2p)
    assert not sd._local_detail_chks['detail_nj_typeb'].isHidden()

    sec_old = compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '8.2', 'width_min': '7.6',
        'railing_type': RAILING_OPEN_OLD, 'railing': '0.90',
        'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25',
    })
    sd.set_model(sec_old)
    assert sd._local_detail_chks['detail_nj_typeb'].isHidden()

    # 5. CAD 局部斷面輸出紅色 HATCH 填充（color=1, ANSI31）
    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    msp = doc.modelspace()
    d3 = build_local_detail('detail_nj_typeb', sec_3p, rail_selected=[rail_segments(sec_3p)[0].id])
    _draw_local_detail(msp, d3, 0.0, 0.0, k=1.0, box_w=8.0, box_h=8.6)
    hatches = list(msp.query('HATCH'))
    assert hatches and all(h.dxf.color == 1 for h in hatches)

    # 6. CJK 斷行保護避頭點與英數單位不斷詞
    wrapped = _wrap_cjk_text('修補高度平均30cm，依實作數量結算。', 0.4, 3.6)
    for ln in wrapped.split('\n'):
        assert not ln.startswith(('，', '。'))
    assert '30cm' in wrapped
    panel.deleteLater()


def test_v340_h_beam_steel_box_concrete_box_diaphragm_edit_and_steel_wording():
    """v3.40：1080P欄寬、單梁詳圖與橫隔梁斜板、數字清空重打、局部斷面真梁型、鋼結構除銹塗裝、H型鋼/鋼箱/混凝土箱。"""
    import ezdxf
    from PySide6.QtGui import QImage, QPainter
    from bridgerepair.core.cad.primitives import _setup_doc
    from bridgerepair.core.cad.view_details import _draw_local_detail
    from bridgerepair.core.cad.view_section import _draw_one_girder_dxf
    from bridgerepair.core.local_detail import build_local_detail
    from bridgerepair.core.section import compute_section_model, KIND_CONCRETE_BOX, KIND_PCI, KIND_STEEL_BOX, KIND_STEEL_I
    from bridgerepair.core.girder_specs import match_h_beam_spec, match_steel_box_spec
    from bridgerepair.ui.diaphragm_editor import DiaphragmEditor

    QApplication.instance() or QApplication([])
    # 1. H 型鋼 CNS／錦德公稱對應與非公稱推估＋手動覆寫
    sp500 = match_h_beam_spec(0.50)
    assert sp500['nominal'] is True and sp500['H'] == 500 and sp500['B'] == 200 and sp500['t1'] == 10.0 and sp500['t2'] == 16.0
    sp550 = match_h_beam_spec(0.55)
    assert sp550['nominal'] is False and 10.0 <= sp550['t1'] <= 11.0 and 16.0 <= sp550['t2'] <= 17.0
    sp_ov = match_h_beam_spec(0.55, manual_text='H=550 B=220 t1=12 t2=20')
    assert sp_ov['B'] == 220 and sp_ov['t1'] == 12.0 and sp_ov['t2'] == 20.0

    # 2. 鋼箱型梁壁厚 t 預設採同梁高 H 型鋼之 t2（H=800 → t2=26mm）
    sb800 = match_steel_box_spec(0.80, 0.60)
    assert sb800['H'] == 800 and sb800['B'] == 600 and sb800['t'] == 26.0

    # 3. 鋼結構 H 型鋼／鋼箱型梁／混凝土箱型梁分類與繪圖
    sec_h = compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '8.0', 'width_min': '7.4',
        'girder_type': 'I型梁', 'girder_material': '鋼結構', 'girder_count': '4', 'girder_height': '0.50', 'deck': '0.20',
    })
    assert sec_h.kind == KIND_STEEL_I and sec_h.is_steel and abs(sec_h.girder_width - 0.20) < 1e-6

    sec_sb = compute_section_model({
        'spans': '1', 'length': '25', 'full_width': '9.0', 'width_min': '8.2',
        'girder_type': '箱型梁', 'girder_material': '鋼結構', 'girder_count': '2', 'girder_height': '0.80', 'girder_width': '0.60', 'deck': '0.22',
    })
    assert sec_sb.kind == KIND_STEEL_BOX and sec_sb.is_steel and sec_sb.steel_spec['t'] == 26.0

    sec_cb = compute_section_model({
        'spans': '1', 'length': '35', 'full_width': '11.3', 'width_min': '10.2',
        'girder_type': '箱型梁', 'girder_material': '預力混凝土', 'girder_height': '2.8', 'deck': '0.25',
    })
    assert sec_cb.kind == KIND_CONCRETE_BOX and not sec_cb.is_steel and sec_cb.box_spec is not None

    # 4. 鋼結構局部斷面不含「修補」字樣，改用除銹塗裝；PCI 局部斷面依真實 PCI 輪廓繪製
    panel = OverviewPanel()
    assert panel.scroll.minimumWidth() >= 460
    assert hasattr(panel.basic_preview, 'girder_detail') and hasattr(panel.basic_preview, 'show_diaph_cb')
    sd = panel.section_diagram
    sd.set_model(sec_h)
    assert '除銹塗裝' in sd._local_detail_chks['detail_girder_sides'].text()
    assert '修補' not in sd._local_detail_chks['detail_girder_sides'].text()

    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    msp = doc.modelspace()
    _draw_local_detail(msp, build_local_detail('detail_girder_sides', sec_h), 0.0, 0.0, k=1.0, box_w=8.0, box_h=8.6)
    mtexts = [e.text for e in msp.query('MTEXT')]
    assert any('塗裝剝落' in t and '修補' not in t for t in mtexts)
    _draw_one_girder_dxf(msp, sec_sb.kind, 10.0, 0.0, 0.6, 0.8, 0.0, None, steel_spec=sec_sb.steel_spec)
    _draw_one_girder_dxf(msp, sec_cb.kind, 20.0, 0.0, 5.0, 2.8, 0.0, None, box_spec=sec_cb.box_spec)

    # 5. 基本資料橫斷面顯示橫隔梁（含 T 梁斜板高）與單梁詳圖繪製不報錯
    sec_t = compute_section_model({
        'spans': '1', 'length': '15', 'full_width': '8.5', 'width_min': '7.7',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '3',
        'girder_height': '1.0', 'girder_width': '0.4', 't_haunch_height': '0.15', 'deck': '0.22',
    })
    panel.basic_preview.set_model(sec_t)
    panel.basic_preview.show_diaph_cb.setChecked(True)
    assert panel.basic_preview.sec_canvas.diaphragms_shown()
    for cv in (panel.basic_preview.sec_canvas, panel.basic_preview.girder_detail):
        img = QImage(600, 320, QImage.Format.Format_ARGB32)
        p = QPainter(img)
        cv.render_to(p, img.rect())
        p.end()

    # 6. 橫隔梁高度輸入框可先清空再輸入 0.4，不會被強制跳回 0.6
    de = DiaphragmEditor()
    de.set_context_and_spec(sec_t, '')
    de.height_edit.setText('')
    assert de.height_edit.text() == ''
    de.height_edit.setText('0.')
    assert de.height_edit.text() == '0.'
    de.height_edit.setText('0.4')
    assert abs(de.current_spec()['height_m'] - 0.4) < 1e-6
    panel.deleteLater()


def test_v350_box_culvert_double_row_pier_and_persistence(tmp_path):
    """v3.50：箱涵構造配對／四方體上下截角／端牆與中隔板、多柱式雙排柱、製圖區讀檔回填與舊標註保護。"""
    from PySide6.QtGui import QImage, QPainter
    from bridgefill.site import pages as bf_pages
    from bridgerepair.core.annotations import VIEW_SECTION, DefectAnnotation
    from bridgerepair.core.pier import PIER_MULTI_COL, compute_pier_model
    from bridgerepair.core.section import KIND_BOX_CULVERT, compute_section_model
    from bridgerepair.core.sheet_layout import SheetLayoutPlan
    from bridgerepair.core.layout_catalog import drawing_catalog, place_drawing
    from bridgerepair.ui.pier_canvas import PierElevationCanvas
    from bridgerepair.ui.pier_editor import PierEditor

    QApplication.instance() or QApplication([])
    # 1. autofill 箱涵網頁欄位與頂板／底板解析
    assert '箱涵名稱' in bf_pages.box_labels('橋梁名稱')
    assert bf_pages.unbox_label('箱涵總長圖') == '橋梁總長'
    html_slab = '<table id="main"><tr><th>底板編號</th><th>底板厚度(公分)</th></tr><tr><td>B1</td><td>35</td></tr></table>'
    assert bf_pages.parse_slabs(html_slab) == [('B1', 35)]

    # 2. 箱涵模型與基本資料動態標籤（面板厚→頂板厚；多跨顯示中隔板厚、單跨隱藏中隔板厚）
    culv2 = compute_section_model({
        'spans': '2', 'length': '8.0', 'full_width': '9.5', 'width_min': '8.8',
        'girder_type': '箱涵', 'deck': '0.35', 'bottom_slab': '0.40',
        'headwall_thickness': '0.35', 'midwall_thickness': '0.30', 'height_now': '2.2',
    })
    assert culv2.kind == KIND_BOX_CULVERT and culv2.girder_count == 0 and culv2.culvert_spans == 2
    assert abs(culv2.bottom_slab_thickness - 0.40) < 1e-6 and abs(culv2.headwall_thickness - 0.35) < 1e-6
    assert abs(culv2.midwall_thickness - 0.30) < 1e-6 and abs(culv2.culvert_clear_h - 2.2) < 1e-6

    panel = OverviewPanel()
    panel.basic_preview.set_model(culv2)
    for cv in (panel.basic_preview.sec_canvas, panel.basic_preview.girder_detail):
        img = QImage(640, 360, QImage.Format.Format_ARGB32)
        p = QPainter(img)
        cv.render_to(p, img.rect())
        p.end()

    # 3. 多柱式橋墩雙排柱（col_rows=2, row_spacing_m）
    sec_t = compute_section_model({
        'spans': '2', 'length': '30', 'full_width': '10.0', 'width_min': '9.2',
        'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '1.0', 'girder_width': '0.4', 'deck': '0.22',
    })
    pe = PierEditor()
    pe.set_context_and_spec(sec_t, '', span_count=2)
    pe.type_box.setCurrentText(PIER_MULTI_COL)
    assert not pe.double_row_cb.isHidden()
    pe.double_row_cb.setChecked(True)
    pe.row_sp_edit.setText('2.4')
    pe.row_sp_edit.editingFinished.emit()
    pm = compute_pier_model(sec_t, pe.current_spec(), span_count=2)
    assert pm.col_rows == 2 and abs(pm.row_spacing_m - 2.4) < 1e-6 and '雙排柱' in pm.note
    pc = PierElevationCanvas()
    pc.set_models(sec_t, pm)
    img_p = QImage(640, 360, QImage.Format.Format_ARGB32)
    qp = QPainter(img_p)
    pc.render_to(qp, img_p.rect())
    qp.end()

    # 4. 舊橋未分組橫斷面標註不誤藏 ＋ 局部斷面讀檔完整回填彎折長度／位置
    sd = panel.section_diagram
    sd.set_annotations([DefectAnnotation(id='old1', view=VIEW_SECTION, x=1.0, y=0.0, width=0.5, height=0.3)])
    sd.apply_diagram_state({})
    assert not sd.show_abut_cb.isChecked()
    sd.set_model(sec_t)
    sd.set_sheet_layout_context(bridge_name='測試橋', full_width_m=10.0, span_length_m=15.0)
    saved_plan = SheetLayoutPlan.from_dict(sd.sheet_layout().to_dict())
    saved_plan.detail_h_girder_cm = 35
    saved_plan.detail_h_slab_cm = 15
    place_drawing(saved_plan, next(i for i in drawing_catalog(1, local_details={'detail_girder_sides': ''}) if i.kind == 'local_detail'), 0)
    saved_plan.detail_positions = {'detail_girder_sides': 'outer'}      # v4.50 以前的代碼
    saved_plan = SheetLayoutPlan.from_dict(saved_plan.to_dict())
    sd.set_sheet_layout_context(bridge_name='測試橋', full_width_m=10.0, span_length_m=15.0, saved_plan=saved_plan)
    assert sd._local_detail_chks['detail_girder_sides'].isChecked()
    assert sd._local_bend_spins['detail_girder_sides'].value() == 35 and sd._local_bend_spins['detail_slab_sides'].value() == 15
    assert sd._local_pos_boxes['detail_girder_sides'].currentData() == 'front'

    # 5. v3.50.001：修改梁寬與懸臂板寬時即時重算梁間板寬與梁間距（無需先清空）
    lst = tmp_path / 'recalc.xlsx'
    repair_list.create_workbook(lst, [('北港待維修橋梁總表', ['測試橋'])])
    b0 = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b0, {
        'spans': '1', 'length': '15', 'full_width': '8.5', 'width_min': '7.7',
        'girder_type': 'T型梁', 'girder_material': '鋼筋混凝土', 'girder_count': '3',
        'girder_height': '1.0', 'girder_width': '0.5', 'cantilever_width': '1.0', 'deck': '0.25',
    })
    bs, shs = repair_list.read_workbook(lst)
    panel.set_workbook(bs, shs, has_file=True)
    panel.show_bridge_detail(bs[0], None)
    # 初始：8.5 - 2*1.0 - 3*0.5 = 5.0 → inner=2.5, spacing=3.0
    panel._by_key['cantilever_width'].setText('1.0')
    assert panel._text_of_key('inner_slab_width') == '2.5' and panel._text_of_key('girder_spacing') == '3'
    # 不清空直接修改梁寬 0.5 → 0.7：8.5 - 2*1.0 - 3*0.7 = 4.4 → inner=2.2, spacing=2.9
    panel._by_key['girder_width'].setText('0.7')
    assert panel._text_of_key('inner_slab_width') == '2.2' and panel._text_of_key('girder_spacing') == '2.9'
    # 不清空直接修改懸臂板寬 1.0 → 1.2：8.5 - 2*1.2 - 3*0.7 = 4.0 → inner=2.0, spacing=2.7
    panel._by_key['cantilever_width'].setText('1.2')
    assert panel._text_of_key('inner_slab_width') == '2' and panel._text_of_key('girder_spacing') == '2.7'
    panel.deleteLater()


def test_v360_rearrange_photos_and_adjacent_photo_swap():
    """v3.60：出圖排版「📐 重排照片」消除重疊不動非照片區塊 ＋ 照片上下左右相鄰互換。"""
    from bridgerepair.core.sheet_layout import BLOCK_LOCATION, BLOCK_PHOTO, LayoutBlock, SheetLayoutPlan
    from bridgerepair.core.layout_arrange import rearrange_page_photos, swap_adjacent_photo
    from bridgerepair.ui.sheet_layout_canvas import SheetLayoutComposer

    QApplication.instance() or QApplication([])
    plan = SheetLayoutPlan(scale=100)
    loc = LayoutBlock(id='location', kind=BLOCK_LOCATION, label='位置圖', page=0, x=1.2, y=35.0, width=22.0, height=18.0)
    # 故意讓 6 張照片重疊在同一個座標 (30, 40)
    photos = [
        LayoutBlock(id=f'photo_{i + 1}', kind=BLOCK_PHOTO, label=f'照片{i + 1}', page=0,
                    x=30.0, y=40.0, width=10.0, height=8.0, photo_filename=f'p{i + 1}.jpg')
        for i in range(6)
    ]
    plan.blocks = [loc] + photos

    # 1. rearrange_page_photos：消除所有重疊、保留位置圖不動
    assert rearrange_page_photos(plan, 0)
    assert (loc.x, loc.y) == (1.2, 35.0)
    coords = [(round(p.x, 2), round(p.y, 2)) for p in photos]
    assert len(set(coords)) == 6  # 6 張照片皆有獨立不重疊格位

    # 2. swap_adjacent_photo：右換、左換、下換、上換
    p1_xy_0 = (photos[0].x, photos[0].y)
    p2_xy_0 = (photos[1].x, photos[1].y)
    swapped_r = swap_adjacent_photo(plan, 'photo_1', 'right')
    assert swapped_r == 'photo_2'
    assert (photos[0].x, photos[0].y) == p2_xy_0 and (photos[1].x, photos[1].y) == p1_xy_0
    assert swap_adjacent_photo(plan, 'photo_1', 'left') == 'photo_2'
    assert (photos[0].x, photos[0].y) == p1_xy_0
    # 最左上方照片往左或往上無鄰居 → 回傳 None
    assert swap_adjacent_photo(plan, 'photo_1', 'left') is None
    assert swap_adjacent_photo(plan, 'photo_1', 'up') is None
    # 往下與第二列相鄰照片互換
    swapped_d = swap_adjacent_photo(plan, 'photo_1', 'down')
    assert swapped_d is not None and swapped_d != 'photo_1'
    assert swap_adjacent_photo(plan, 'photo_1', 'up') == swapped_d

    # 3. SheetLayoutComposer UI：重排照片按鈕與選取照片時顯示四方向互換鈕
    comp = SheetLayoutComposer()
    comp.set_bridge_context(
        bridge_name='測試橋', full_width_m=8.5, span_length_m=15.0,
        photos=[{'file': f'p{i + 1}.jpg', 'caption': f'照片{i + 1}'} for i in range(6)],
        saved_plan=plan,
    )
    assert hasattr(comp, 'rearrange_photos_btn') and set(comp._photo_swap_btns.keys()) == {'left', 'right', 'up', 'down'}
    comp._on_canvas_block_selected('photo_1')
    assert not comp.photo_swap_lbl.isHidden()
    assert comp.swap_selected_photo('right') is True
    comp.deleteLater()


def test_v380_hidden_page_does_not_widen_window():
    """v3.80：堆疊只依目前頁計算最小寬度；基本資料軌不再被隱藏的繪圖工作頁撐寬而超出螢幕。"""
    panel = OverviewPanel()
    stack = panel._diagram_stack
    panel.set_workspace_mode('basic')
    assert stack.minimumSizeHint().width() == panel.basic_preview.minimumSizeHint().width()
    assert stack.minimumSizeHint().width() < panel.section_diagram.minimumSizeHint().width()
    panel.set_workspace_mode('draw')
    assert stack.minimumSizeHint().width() == panel.section_diagram.minimumSizeHint().width()
    panel.deleteLater()


def test_v380_repair_root_dialog_per_sheet(tmp_path):
    from bridgerepair.ui.repair_root_dialog import RepairRootDialog

    a, b = tmp_path / 'A', tmp_path / 'B'
    a.mkdir()
    b.mkdir()
    dlg = RepairRootDialog([('115年', '斗六'), ('115年', '北港')], str(a),
                           {'115年/北港': str(b), '114年/北港': 'X:/舊'})
    assert dlg.sheet_edits['115年/斗六'].text() == '' and dlg.sheet_edits['115年/北港'].text() == str(b)
    dlg.sheet_edits['115年/斗六'].setText(f'"{b}"')
    dlg.sheet_edits['115年/北港'].clear()
    assert dlg.result_roots() == (str(a), {'114年/北港': 'X:/舊', '115年/斗六': str(b)})   # 其他總表保留
    dlg.sheet_edits['115年/斗六'].setText(str(tmp_path / '沒有'))
    dlg.accept()
    assert dlg.result() == 0 and '沒有' in dlg.warn_lbl.text()                            # 資料夾不存在不儲存
    dlg.deleteLater()


def test_v390_dual_screen_shows_span_grouped_positions():
    from types import SimpleNamespace
    from bridgerepair.ui.dual_screen_dock import DualScreenComparePhotosWindow

    prior, latest = scans()
    win = DualScreenComparePhotosWindow()
    values = {'new3': '1.S1主梁混凝土剝落', 'spans': '1', 'height_prior': 'P01=1.65\nP02=4.05', 'height_now': ''}
    win.set_bridge_summary('四湖N40', '北港', values, SimpleNamespace(prior=prior, latest=latest))
    assert '【S1（A1、S1、A2）】\n主梁\n混凝土剝落鋼筋外露\n' in win.u3_box.toPlainText()
    assert 'S1主梁' not in win.u3_box.toPlainText() and 'A1-R' in win.u2_box.toPlainText()
    assert '前期：P01=1.65、P02=4.05 m\n本期：未記錄 m' in win.history_box.toPlainText()
    win.set_bridge_summary('四湖N40', '北港', values, None)          # 尚未建檔：沿用總表條列
    assert '1.S1主梁混凝土剝落' in win.u3_box.toPlainText()
    win.close()
    win.deleteLater()


def test_v420_culvert_hides_girder_fields_and_manual_haunch(tmp_path):
    """v4.20：箱涵隱藏主梁型式／材質、橫隔梁與橋台設計；連接角斜度依手動輸入的斜板寬、高繪製。"""
    import ezdxf
    from bridgerepair.core import repair_list, section, summary
    from bridgerepair.core import section_outline
    from bridgerepair.core.cad.primitives import _setup_doc
    from bridgerepair.core.cad.view_section import _draw_cross_section
    from bridgerepair.core.workspace import BridgeData
    from bridgerepair.ui.overview_form import _ABUT_GROUP, _DIAPHRAGM_GROUP
    from bridgerepair.ui.diagram_tabs import TAB_ABUT

    QApplication.instance() or QApplication([])
    vals = {'name': '測試箱涵', 'spans': '1', 'length': '5', 'full_width': '10', 'structure_type': '矩形箱涵', 'girder_type': '',
            'girder_material': '鋼筋混凝土', 'deck': '0.4', 'height_now': '2.5'}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試箱涵', '1', '', vals, True, heads,
                                {i + 1: v for i, v in enumerate(vals.values())})
    panel = OverviewPanel()
    panel.show_bridge_detail(row, BridgeData(tmp_path))
    haunch = ('culvert_haunch_width', 'culvert_haunch_height')

    def state():
        tabs = panel.section_diagram.diagram_tabs
        return ([not panel._by_key[k].isHidden() for k in ('girder_type', 'girder_material')]
                + [not panel._group_boxes[t].isHidden() for t in (_DIAPHRAGM_GROUP, _ABUT_GROUP)]
                + [tabs.isTabVisible(TAB_ABUT), panel.basic_preview.tabs.isTabVisible(2) or panel.basic_preview.tabs.isTabVisible(3)])

    assert state() == [False] * 6 and all(not panel._by_key[k].isHidden() for k in (*haunch, *(k.replace('haunch_', 'haunch_bottom_') for k in haunch)))
    panel.set_workspace_mode('draw')
    assert state() == [False] * 6
    panel.set_workspace_mode('basic')
    assert [panel._text_of_key(k) for k in haunch] == ['', ''] and not panel._collect_edits()      # 不自動填值

    # 改回其他橋型即恢復；只靠主梁型式填箱涵時保留該欄
    panel._by_key['structure_type'].setText('梁式橋')
    assert state() == [True] * 6 and all(panel._by_key[k].isHidden() for k in haunch)
    panel._by_key['girder_type'].setText('箱涵')
    assert state() == [True] + [False] * 5
    panel._by_key['girder_type'].setText('')
    panel._by_key['structure_type'].setText('矩形箱涵')
    assert state() == [False] * 6 and panel._text_of_key('girder_material') == '鋼筋混凝土'

    # 手動輸入：四角同尺寸，畫面模型、cad.json、DXF 一致
    panel._by_key[haunch[0]].setText('0.6')
    panel._by_key[haunch[1]].setText('0.2')
    assert panel._collect_edits() == {haunch[0]: '0.6', haunch[1]: '0.2'}
    geo = section.culvert_geometry(panel._section_model)
    assert [geo[f'haunch_{k}'] for k in ('top_w', 'top_h', 'bottom_w', 'bottom_h')] == [0.6, 0.2, 0.6, 0.2]
    cad = summary.cad_data('1', {}, None, excel_values=panel.current_form_values())
    assert cad['dimensions'][haunch[0]] == '0.6'
    assert cad['cad_geometry']['section_model']['culvert']['haunch_top_h'] == 0.2
    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    _draw_cross_section(doc.modelspace(), panel._section_model, 0.0, 0.0, [], scale=100, k=1.0)
    cell = next(e for e in doc.modelspace().query('LWPOLYLINE') if len(e) == 8)
    pts = [p[:2] for p in cell.get_points()]
    slopes = [(abs(a[0] - b[0]), abs(a[1] - b[1])) for a, b in zip(pts, pts[1:] + pts[:1])]
    assert sum(abs(dx - 0.6) < 1e-6 and abs(dy - 0.2) < 1e-6 for dx, dy in slopes) == 4
    panel.deleteLater()

    def poly(**kw):
        m = section.compute_section_model({**vals, **kw})
        g = section.culvert_geometry(m)
        return g, section_outline.culvert_cell_polygon(g, 0)
    g, p = poly(culvert_haunch_width='0.3')
    assert g['haunch_top_h'] == 0.3 and len(p) == 8                                  # 只填一項＝45°
    assert len(poly(culvert_haunch_width='0', culvert_haunch_height='0')[1]) == 4    # 0＝無斜板
    g, p = poly(culvert_haunch_width='99', culvert_haunch_height='0.2')
    assert abs(g['haunch_top_w'] - g['cell_width'] / 2) < 1e-9 and len(p) == 6       # 不超過半孔
    assert poly()[0]['haunch_top_h'] == 0.25                                         # 空白＝原示意截角

    # v4.30：上、下分別輸入；單側 0＝該側無斜板；只填下斜板時上斜板同尺寸
    keys = ('top_w', 'top_h', 'bottom_w', 'bottom_h')
    bot = ('culvert_haunch_bottom_width', 'culvert_haunch_bottom_height')
    g, p = poly(**dict(zip(haunch + bot, ('0.6', '0.2', '0.3', '0.4'))))
    assert [g[f'haunch_{k}'] for k in keys] == [0.6, 0.2, 0.3, 0.4] and len(p) == 8
    g, p = poly(**dict(zip(haunch + bot, ('0.6', '0.2', '0', '0'))))
    assert [g[f'haunch_{k}'] for k in keys] == [0.6, 0.2, 0.0, 0.0] and len(p) == 6
    assert [poly(**{bot[0]: '0.3', bot[1]: '0.4'})[0][f'haunch_{k}'] for k in keys] == [0.3, 0.4, 0.3, 0.4]
    assert repair_list.column_map(['橋梁名稱', '箱涵斜板寬(m)', '箱涵下斜板寬(m)']).keys() >= {haunch[0], bot[0]}   # v4.20 舊欄名

    # 舊總表存檔自動補欄並讀回
    lst = tmp_path / 'l.xlsx'
    repair_list.create_workbook(lst, [('待維修', ['測試箱涵'])])
    b = repair_list.read_list(lst)[0]
    repair_list.save_manual_edits(lst, b, {haunch[0]: '0.6', haunch[1]: '0.2', bot[0]: '0.3', bot[1]: '0.4'})
    got = repair_list.read_list(lst)[0].values
    assert [float(got[k]) for k in haunch + bot] == [0.6, 0.2, 0.3, 0.4]


def test_v410_culvert_detected_from_structure_type(tmp_path):
    """v4.10：網站箱涵「主梁型式」空白、「結構型式＝矩形箱涵」；舊總表沒有新欄也要啟用箱涵欄位、斷面與 DXF。"""
    import ezdxf
    from bridgefill.site.scan import deck_thickness, is_read_only_ajax
    from bridgerepair.core import repair_list, section, summary
    from bridgerepair.core.cad.primitives import _setup_doc
    from bridgerepair.core.cad.view_section import _draw_cross_section
    from bridgerepair.core.workspace import BridgeData

    QApplication.instance() or QApplication([])
    # 舊建檔 JSON：cad 摘要缺編號／GPS（箱涵頁欄名不同），由 site_fields 補回
    site = {'values': {'height_below': '2.75', 'site_fields': {
        '箱涵名稱': '測試箱涵', '箱涵編號': '17-009BOX', '箱涵孔數': '1', '箱涵頭GPS緯度': '23.5', '結構型式': '矩形箱涵'},
        'cad': {'結構型式': '矩形箱涵', '主梁型式': '', '橋梁編號': '', '總橋孔數': ''}}, 'structures': []}
    lv = summary.list_values('1', site, None)
    assert (lv['code'], lv['lat'], lv['spans'], lv['structure_type']) == ('17-009BOX', '23.5', '1', '矩形箱涵')
    assert summary.superstructure_kind({'結構型式': '矩形箱涵'}) == '箱涵'
    assert summary.superstructure_kind({'主梁型式': '箱型梁', '結構型式': '梁式橋'}) == '梁橋'

    # 判斷：主梁型式有填時以主梁型式為準
    assert section.classify_section_kind('', structure_type='矩形箱涵') == section.KIND_BOX_CULVERT
    assert section.classify_section_kind('T型梁', structure_type='梁式橋、矩形箱涵') == section.KIND_T_GIRDER

    # 表單：總表沒有結構型式／底板厚／端牆厚欄
    vals = {'name': '測試箱涵', 'spans': '1', 'length': '11.7', 'full_width': '12.5', 'width_min': '11.6',
            'girder_type': '', 'girder_count': '0', 'girder_height': '0', 'railing': '0.8', 'deck': '0.6'}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試箱涵', '1', '', vals, True, heads,
                                {i + 1: v for i, v in enumerate(vals.values())})
    panel = OverviewPanel()
    panel.show_bridge_detail(row, BridgeData(tmp_path, basic={'basic': site}))
    m = panel._section_model
    assert m.is_culvert and m.is_slab_like and m.culvert_clear_h == 2.75
    assert panel._text_of_key('structure_type') == '矩形箱涵' and not panel._collect_edits()
    shown = {k: lbl.text() for k, lbl, _e in panel._section_short_pairs if not lbl.isHidden()}
    assert shown['deck'] == '頂板厚(m)' and {'bottom_slab', 'headwall_thickness'} <= set(shown)
    assert not {'girder_count', 'girder_height', 'midwall_thickness'} & set(shown)
    panel._by_key['bottom_slab'].setText('0.55')
    assert panel._collect_edits() == {'bottom_slab': '0.55'} and panel._section_model.bottom_slab_thickness == 0.55

    # cad.json 與 DXF
    cad = summary.cad_data('1', site, None, excel_values=panel.current_form_values())
    assert cad['superstructure'] == '箱涵' and cad['dimensions']['bottom_slab'] == '0.55'
    assert cad['cad_geometry']['section_model']['culvert']['bottom_slab'] == 0.55
    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    three = section.compute_section_model({'structure_type': '矩形箱涵', 'spans': '3', 'distribution': '3@5',
                                           'full_width': '10', 'deck': '0.4', 'height_now': '2.5'})
    _draw_cross_section(doc.modelspace(), three, 0.0, 0.0, [], scale=100, k=1.0)
    assert sum(len(e) == 8 for e in doc.modelspace().query('LWPOLYLINE')) == 3      # 三孔八角形內緣
    panel.deleteLater()

    # 網站：頂板／底板厚度讀取
    assert is_read_only_ajax('basic/bottom_slab/list/span_id,5/extended_id,7/member_action,/')
    assert not is_read_only_ajax('basic/bottom_slab/delete/span_id,5/')
    link = "javascript:load('basic/{0}/list/span_id,5/extended_id,7/member_action,/')"
    spans = ('<table><tr><th>橋孔編號</th><th>跨距(M)</th><th>細部內容</th></tr><tr><td>S001</td><td>11.7</td><td>'
             f'<a href="{link.format("top_slab")}">頂板(1)</a><a href="{link.format("bottom_slab")}">底板(1)</a></td></tr></table>')
    slab = '<table id="main"><tr><th>{0}編號</th><th>{0}厚度(公分)</th></tr><tr><td>1</td><td>{1}</td></tr></table>'

    def call(_page, action, _ready):
        return spans if '/span/list' in action else slab.format('頂板', 60) if 'top_slab' in action else slab.format('底板', 55)

    got = deck_thickness('1', lambda _u: '<a href="/basic/member/list/extended_id,7/">x</a>', call)
    assert (got['value'], got['bottom'], got['problems']) == ('0.60', '0.55', [])


def test_v43001_plan_supports_follow_dimension_scale(monkeypatch):
    """v4.30.001：平面圖縮小時，背牆與橋座投影須與左側尺寸線同比例（不得有最小像素造成錯位）。"""
    from bridgerepair.core.abutment import compute_abutment_model
    from bridgerepair.core.diaphragm import compute_deck_plan_model
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.deck_plan_canvas import DeckPlanCanvas

    QApplication.instance() or QApplication([])
    sec = compute_section_model({'girder_type': 'T型梁', 'length': '20.2', 'full_width': '9.7', 'deck': '0.25', 'girder_count': '5',
                                 'girder_height': '1', 'girder_width': '0.42', 'cantilever_width': '0.5'})
    plan = compute_deck_plan_model(sec, '', span_index=1, span_count=1, span_lengths=[20.2],
                                   abut_backwall_m=0.3, abut_seat_m=0.4)
    canvas = DeckPlanCanvas()
    canvas.set_abutment(compute_abutment_model(sec, ''))
    canvas.set_model(plan)
    seen = []
    orig = DeckPlanCanvas._plan_draw_span_dims
    monkeypatch.setattr(DeckPlanCanvas, '_plan_draw_span_dims',
                        lambda self, p, rect, st: (seen.append(st), orig(self, p, rect, st))[1])
    for size in ((460, 560), (480, 1000), (1400, 2400)):
        seen.clear()
        canvas.resize(*size)
        canvas.grab()
        st = seen[-1]
        got = sorted(round(v, 3) for a, b, _t in st.side_dims for v in (a, b))
        want = sorted(round(st.wy(y), 3) for y in (0.0, 0.3, 0.3, 0.7, 19.5, 19.9, 19.9, 20.2))
        assert got == want, size
    canvas.deleteLater()


def test_v43002_basic_preview_pier_tab(tmp_path):
    """v4.30.002：基本資料頁「看橋墩圖」切到預覽的橋墩立面圖，資料與繪圖工作一致；單跨隱藏。"""
    from bridgerepair.core import repair_list
    from bridgerepair.core.workspace import BridgeData
    from bridgerepair.ui.diagram_tabs import TAB_PIER

    QApplication.instance() or QApplication([])
    vals = {'name': '測試橋', 'spans': '3', 'length': '45', 'distribution': '3@15', 'full_width': '9.7', 'girder_type': 'T型梁',
            'girder_count': '5', 'girder_height': '1', 'girder_width': '0.42', 'deck': '0.25', 'height_now': '4'}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試橋', '1', '', vals, True, heads,
                                {i + 1: v for i, v in enumerate(vals.values())})
    panel = OverviewPanel()
    panel.show_bridge_detail(row, BridgeData(tmp_path))
    bp, sd = panel.basic_preview, panel.section_diagram
    assert bp.tabs.isTabVisible(bp.TAB_PIER) and bp.tabs.currentIndex() == bp.TAB_SECTION
    panel._pier_editor.view_btn.click()
    assert bp.tabs.currentIndex() == bp.TAB_PIER
    assert bp.pier_canvas._pier is sd.pier_canvas._pier

    # 修改橋墩設計：切到橋墩圖並更新
    bp.show_tab(bp.TAB_SECTION)
    box = panel._pier_editor.type_box
    old = bp.pier_canvas._pier.pier_type
    box.setCurrentIndex((box.currentIndex() + 1) % box.count())
    assert bp.tabs.currentIndex() == bp.TAB_PIER and bp.pier_canvas._pier.pier_type != old
    bp.grab()

    # 繪圖工作模式仍切換製圖區
    panel.set_workspace_mode('draw')
    panel._pier_editor.view_btn.click()
    assert sd.diagram_tabs.currentIndex() == TAB_PIER
    panel.set_workspace_mode('basic')

    # 改為單跨：分頁隱藏並回到橫斷面
    for key, val in (('distribution', ''), ('spans', '1'), ('length', '15')):
        panel._set_text_of_key(key, val)
    panel._refresh_section_view()
    assert not bp.tabs.isTabVisible(bp.TAB_PIER) and bp.tabs.currentIndex() == bp.TAB_SECTION
    panel.deleteLater()


def test_v440_pile_bent_double_row_and_split_cap(tmp_path):
    """v4.40：樁排架式雙排樁、上／下帽梁（長邊同、短邊不同）、橋墩側視圖；舊資料不受影響。"""
    import ezdxf
    import pytest
    from bridgerepair.core.cad.view_side import _draw_side_pier_dxf
    from bridgerepair.core.pier import (
        PIER_PILE_BENT, PIER_SINGLE_COL, compute_pier_model, format_pier_spec, pier_side_half,
    )
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.ui.pier_canvas import PierElevationCanvas
    from bridgerepair.ui.pier_editor import PierEditor
    from bridgerepair.ui.pier_side_canvas import PierSideCanvas

    QApplication.instance() or QApplication([])
    sec = compute_section_model({'spans': '3', 'length': '45', 'full_width': '9.7', 'girder_type': 'T型梁', 'girder_count': '5',
                                 'girder_height': '1', 'girder_width': '0.42', 'deck': '0.25'})
    # 舊資料（沒有新欄位）：單一帽梁、單排，數值不變
    old = compute_pier_model(sec, {'pier_type': PIER_PILE_BENT, 'cap_height_m': 0.7, 'cap_short_m': 1.2}, span_count=3)
    assert not old.cap_split and old.col_rows == 1 and old.cap_height_m == 0.7 and old.side_caps() == [(0.6, 0.7)]

    pe = PierEditor()
    pe.set_context_and_spec(sec, '', span_count=3)
    pe.type_box.setCurrentText(PIER_PILE_BENT)
    assert not pe.double_row_cb.isHidden() and '樁' in pe.double_row_cb.text() and not pe.split_cb.isHidden()
    pe.double_row_cb.setChecked(True)
    pe.split_cb.setChecked(True)
    for ed, v in ((pe.cap_short_edit, '1.0'), (pe.cap_h_edit, '0.6'), (pe.low_short_edit, '2.4'), (pe.low_h_edit, '0.9'),
                  (pe.row_sp_edit, '1.5')):
        assert not ed.isHidden()
        ed.setText(v)
        ed.editingFinished.emit()
    raw = format_pier_spec(pe.current_spec())
    pm = compute_pier_model(sec, raw, span_count=3)
    assert pm.col_rows == 2 and '雙排樁' in pm.note and not pm.warnings
    assert pm.cap_height_m == 1.5 and pm.side_caps() == [(0.5, pytest.approx(0.6)), (1.2, 0.9)]
    assert pm.cap_short_m == 1.0 and pier_side_half(pm) == 1.2          # 平面圖仍採上帽梁
    assert [round(a, 3) for s in pm.side_shafts() for a in s] == [-1.05, -0.45, 0.45, 1.05]
    # 重新載入後設定保留
    pe2 = PierEditor()
    pe2.set_context_and_spec(sec, raw, span_count=3)
    assert pe2.double_row_cb.isChecked() and pe2.split_cb.isChecked() and pe2.low_short_edit.text() == '2.4'
    # 雙排外緣超出帽梁要提示；下帽梁留空時自動包住兩排
    assert any('超出下帽梁' in t for t in compute_pier_model(sec, {**pe.current_spec(), 'lower_cap_short_m': 1.8}, span_count=3).warnings)
    assert compute_pier_model(sec, {**pe.current_spec(), 'lower_cap_short_m': ''}, span_count=3).lower_cap_short_m == 2.4
    # 單柱式不適用
    one = compute_pier_model(sec, {**pe.current_spec(), 'pier_type': PIER_SINGLE_COL}, span_count=3)
    assert not one.cap_split and one.col_rows == 1

    # 立面／側視畫布可繪；DXF 側視為上、下帽梁兩個矩形＋兩支樁四條線
    for cv in (PierElevationCanvas(), PierSideCanvas()):
        cv.set_models(sec, pm)
        for w, h in ((1200, 800), (420, 340)):
            cv.resize(w, h)
            cv.grab()
    msp = ezdxf.new().modelspace()
    _draw_side_pier_dxf(msp, 0.0, 10.0, 0.0, cap_half=0.5, bear_h=0.15, cap_h=pm.cap_height_m, ground_depth=8.0, at_left=True,
                        k=1.0, label='P1', pier=pm)
    widths = sorted(round(max(v[0] for v in e.get_points()) - min(v[0] for v in e.get_points()), 3)
                    for e in msp.query('LWPOLYLINE') if e.dxf.layer == '2')
    assert widths == [1.0, 2.4]
    assert sorted({round(e.dxf.start.x, 2) for e in msp.query('LINE')}) == [-1.05, -0.45, 0.45, 1.05]


def test_v440002_annotation_edge_magnetic_snap_and_alt_bypass():
    """v4.40.002：拖曳／縮放缺失標註自動吸附主梁與橫隔梁邊緣，按住 Alt（step=0.01）暫停吸附。"""
    from PySide6.QtCore import QPointF
    from bridgerepair.core import annotations as A, diaphragm as D, section as S
    from bridgerepair.ui.annotation_overlay import InteractiveAnnotationOverlay
    from bridgerepair.ui.overlay_paint import WorldTransform
    from bridgerepair.ui.deck_plan_canvas import DeckPlanCanvas

    QApplication.instance() or QApplication([])
    ev = {
        'spans': '1', 'length': '15', 'full_width': '8.5', 'net_width': '7.5',
        'girder_type': 'T型梁', 'girder_count': '3', 'girder_height': '0.9',
        'girder_width': '0.4', 'cantilever_width': '1.0', 'inner_slab_width': '2.65',
        'deck': '0.3', 'railing': '1.0',
    }
    sec = S.compute_section_model(ev)
    pm = D.compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[15.0])
    g1 = pm.girders[0]
    mid_d = next(d for d in pm.diaphragms if not d.is_end)

    c = DeckPlanCanvas()
    c.set_model(pm)
    ov = c.overlay
    ov.set_enabled(True)
    tf = WorldTransform(50.0, 650.0, 40.0, 40.0, 8.5, 15.0)
    ov.set_transform(tf)
    ann = A.DefectAnnotation(id='a1', view=A.VIEW_PLAN, span_index=1, x=2.0, y=5.0, width=0.5, height=0.4)
    ov.set_context([ann], span_index=1, selected_id='a1', plan_model=pm)

    # 1. 移動靠近 1G1 左緣（偏差 0.08m ≈ 3.2px < 10px）→ 自動吸附到 g1.x_left 與中隔梁下緣
    ov._drag_ann = ann
    ov._drag_mode = 'move'
    ov._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
    ov._drag_start_world = (2.0, 5.0)
    d_bot = round(mid_d.y_center_m - mid_d.thickness_m / 2.0, 3)
    target_px = tf.to_px(g1.x_left + 0.08, d_bot - 0.07)
    ov._apply_drag(target_px, step=0.05)
    assert abs(ann.x - round(g1.x_left, 2)) < 1e-6
    assert abs(ann.y - round(d_bot, 2)) < 1e-6
    assert ov._active_snap_guides[0] is not None and ov._active_snap_guides[1] is not None

    # 2. 縮放右緣靠近 1G1 右緣 → 自動卡死梁寬 g1.width
    ov._drag_mode = 'r'
    ov._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
    ov._drag_start_world = (ann.x + ann.width, ann.y)
    ov._apply_drag(tf.to_px(g1.x_right + 0.06, ann.y), step=0.05)
    assert abs(ann.width - round(g1.width, 2)) < 1e-6

    # 3. 按住 Alt（step=0.01）暫停磁吸，可自由精調至非邊緣位置
    ov._drag_mode = 'move'
    ov._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
    ov._drag_start_world = (ann.x, ann.y)
    ov._apply_drag(tf.to_px(g1.x_left + 0.07, ann.y), step=0.01)
    assert abs(ann.x - round(g1.x_left + 0.07, 2)) < 1e-6
    assert ov._active_snap_guides == (None, None)


def test_v440003_outer_side_view_only_shows_g1_and_gn():
    """v4.40.003：梁橋全橋外側側視圖（左＝G1、右＝Gn）不顯示中間主梁（G2、G3…）的 90° 轉折；指定單根主梁時照常顯示。"""
    from bridgerepair.core import annotations as A, diaphragm as D, section as S
    from bridgerepair.core import annotation_wraps

    ev = {
        'spans': '1', 'length': '20', 'full_width': '9.0', 'net_width': '8.0',
        'girder_type': 'I型梁', 'girder_material': '預力混凝土',
        'girder_count': '5', 'girder_height': '1.15', 'deck': '0.15', 'railing': '0.8',
    }
    sec = S.compute_section_model(ev)
    pm = D.compute_deck_plan_model(sec, None, span_index=1, span_count=1, span_lengths=[20.0])
    g1, g2, g5 = pm.girders[0], pm.girders[1], pm.girders[-1]

    a_g1 = A.DefectAnnotation(id='a1', view=A.VIEW_PLAN, span_index=1, component_code=g1.code,
                              x=g1.x_left, y=9.5, width=g1.width, height=1.5, wrap_left_m=0.18, wrap_right_m=0.18)
    a_g2 = A.DefectAnnotation(id='a2', view=A.VIEW_PLAN, span_index=1, component_code=g2.code,
                              x=g2.x_left, y=9.5, width=g2.width, height=1.0, wrap_left_m=0.18, wrap_right_m=0.18)
    a_g5 = A.DefectAnnotation(id='a5', view=A.VIEW_PLAN, span_index=1, component_code=g5.code,
                              x=g5.x_left, y=12.0, width=g5.width, height=1.0, wrap_left_m=0.18, wrap_right_m=0.18)

    # 全橋外側左側視圖：只看 1G1，不混入 1G2 與 1G5
    l_outer = annotation_wraps.side_wrap_strips([a_g1, a_g2, a_g5], 'left', 1, full_width_m=9.0, girder_height_m=1.15,
                                 cantilever_m=sec.cantilever_width, span_length_m=20.0, plan_model=pm)
    assert [s[0].id for s in l_outer] == ['a1']

    # 全橋外側右側視圖：只看 1G5，不混入 1G2 與 1G1
    r_outer = annotation_wraps.side_wrap_strips([a_g1, a_g2, a_g5], 'right', 1, full_width_m=9.0, girder_height_m=1.15,
                                 cantilever_m=sec.cantilever_width, span_length_m=20.0, plan_model=pm)
    assert [s[0].id for s in r_outer] == ['a5']

    # 指定主梁 1G2（主梁兩側視圖）：左／右側皆正確顯示 1G2
    g2_l = annotation_wraps.side_wrap_strips([a_g1, a_g2, a_g5], 'left', 1, full_width_m=9.0, girder_height_m=1.15,
                              cantilever_m=sec.cantilever_width, span_length_m=20.0, girder_code=g2.code, plan_model=pm)
    g2_r = annotation_wraps.side_wrap_strips([a_g1, a_g2, a_g5], 'right', 1, full_width_m=9.0, girder_height_m=1.15,
                              cantilever_m=sec.cantilever_width, span_length_m=20.0, girder_code=g2.code, plan_model=pm)
    assert [s[0].id for s in g2_l] == ['a2'] and [s[0].id for s in g2_r] == ['a2']


def test_v440005_side_views_sync_and_span_box(tmp_path):
    """v4.40.005：開啟即還原跨別並同步彎折；主梁兩側視圖即時同步、跨別選單不消失；側視圖標示可視主梁編號。"""
    from bridgerepair.core import repair_list
    from bridgerepair.core.annotations import VIEW_PLAN, DefectAnnotation
    from bridgerepair.core.workspace import BridgeData
    from bridgerepair.ui.diagram_tabs import TAB_GIRDER_SIDE, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

    QApplication.instance() or QApplication([])
    vals = {'name': '測試橋', 'spans': '3', 'length': '48', 'distribution': '2@15M+1@18M', 'full_width': '9.7', 'girder_type': 'T型梁',
            'girder_count': '4', 'girder_height': '1', 'girder_width': '0.42', 'girder_spacing': '2.4', 'deck': '0.25', 'height_now': '4'}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試橋', '1', '', vals, True, heads,
                                {i + 1: v for i, v in enumerate(vals.values())})

    def ann(i, span, girder, y=2.0):
        return DefectAnnotation(id=i, target_no=i, view=VIEW_PLAN, span_index=span, component_code=f'{span}{girder}', x=1.0, y=y, width=0.42,
                                height=3.0, wrap_left_m=0.3, wrap_right_m=0.2)

    def ids(canvas):
        return [s[5] for s in canvas._wrap_strips]

    def opened(span):
        data = BridgeData(tmp_path)
        data.annotations = [ann('a1', 1, 'G1'), ann('b1', 2, 'G1'), ann('b2', 2, 'G2'), ann('c1', 3, 'G1'),
                            ann('a4', 1, 'G4'), ann('b4', 2, 'G4')]
        data.diagram_state = {'span_selection': span}
        panel = OverviewPanel()
        panel.show_bridge_detail(row, data)
        return panel, panel.section_diagram

    # 1. 開啟時還原第 2 跨：不必重選跨別，圖面模型、主梁編號與彎折都是第 2 跨
    panel, sd = opened(2)
    sd.show_tab(TAB_PLAN)
    sd.show_tab(TAB_SIDE)
    assert sd.current_span_index() == 2 and sd.side_canvas._plan.span_index == 2
    assert ids(sd.side_canvas) == ['b1'] and ids(sd.side_canvas_right) == ['b4']      # 全橋外側只顯示最外側主梁
    assert sd.side_canvas.visible_girder_label() == '2G1-L' and sd.side_canvas_right.visible_girder_label() == '2G4-R'
    # 2. 主梁兩側視圖：同步跨別、標註變更即時更新、換跨保留同一支主梁且選單不消失
    sd.show_tab(TAB_GIRDER_SIDE)
    assert ids(sd.girder_left_canvas) == ['b1'] and not sd.span_box.isHidden()
    sd._annotations.append(ann('b3', 2, 'G2', y=8.0))
    sd.annotations_changed.emit(list(sd._annotations))
    sd.girder_only_box.setCurrentIndex(sd.girder_only_box.findData('2G2'))
    assert ids(sd.girder_left_canvas) == ids(sd.girder_right_canvas) == ['b2', 'b3']
    sd._annotations[-1].wrap_right_m = 0.0
    sd.annotations_changed.emit(list(sd._annotations))
    assert ids(sd.girder_right_canvas) == ['b2']
    for span in (3, 1, 2):
        sd.span_box.setCurrentIndex(sd.span_box.findData(span))
        assert not sd.span_box.isHidden() and sd.girder_only_box.currentData() == f'{span}G2'
        assert sd.girder_left_canvas.visible_girder_label() == f'{span}G2-L'
    assert ids(sd.girder_left_canvas) == ['b2', 'b3']
    # 3. 橋跨側視圖指定主梁（自動左右並覽）只顯示該主梁彎折
    sd.show_tab(TAB_SIDE)
    sd.side_girder_box.setCurrentIndex(sd.side_girder_box.findData('2G1'))
    assert ids(sd.side_canvas) == ids(sd.side_canvas_right) == ['b1']
    sd.grab()
    # 基本資料欄展開群組：跳到對應圖面（分頁重排後不可沿用舊編號）
    panel.set_workspace_mode('draw')
    for title, tab in (('橫隔梁', TAB_PLAN), ('橋墩與防落', TAB_PIER), ('斷面尺寸', TAB_SECTION)):
        full = next(t for t in panel._group_boxes if title in t)
        panel._group_boxes[full].toggled_collapse.emit(False)
        assert sd.diagram_tabs.currentIndex() == tab, title
    panel.deleteLater()

    # 4. 還原全橋：各跨彎折依累計里程顯示（左側自 A1、右側自 A2 起算）
    panel, sd = opened(0)
    sd.show_tab(TAB_SIDE)
    assert sd.span_box.currentData() == 0 and ids(sd.side_canvas) == ['a1', 'b1', 'c1'] and ids(sd.side_canvas_right) == ['a4', 'b4']
    assert [s[1] for s in sd.side_canvas._wrap_strips] == [2.0, 17.0, 32.0]
    assert [s[1] for s in sd.side_canvas_right._wrap_strips] == [43.0, 28.0]
    sd.show_tab(TAB_GIRDER_SIDE)
    assert ids(sd.girder_left_canvas) == ['a1', 'b1', 'c1'] and sd.girder_left_canvas.visible_girder_label() == 'G1-L'
    sd.grab()
    panel.deleteLater()


def test_v450_pier_elevation_switch_pier_and_face(tmp_path):
    """v4.50：橋墩立面圖切換橋墩與正／背面；左右對調、主梁跨號、各圖面獨立標註、出圖與狀態還原。"""
    import json

    import ezdxf
    from bridgerepair.core import repair_list, sheet_layout as sl
    from bridgerepair.core import layout_catalog
    from bridgerepair.core.flow import FLOW_L2R
    from bridgerepair.core.annotations import DefectAnnotation, ExtensionLine, VIEW_PIER, VIEW_PIER_BACK
    from bridgerepair.core.cad.view_supports import _draw_pier_elevation
    from bridgerepair.core.pier import pier_face_info
    from bridgerepair.core.workspace import BridgeData
    from bridgerepair.ui.diagram_tabs import TAB_PIER

    QApplication.instance() or QApplication([])
    assert pier_face_info(2, False, 4) == (2, 'P1', 'P2') and pier_face_info(2, True, 4) == (3, 'P3', 'P2')
    assert pier_face_info(1, False, 2) == (1, 'A1', 'P1') and pier_face_info(1, True, 2) == (2, 'A2', 'P1')

    pier_spec = {'pier_type': '多柱式', 'has_anti_fall': True, 'left_cant_af_enabled': True, 'left_cant_af_width_m': 0.2}
    vals = {'name': '測試橋', 'spans': '4', 'length': '60', 'distribution': '4@15', 'full_width': '9', 'net_width': '8',
            'girder_type': 'T型梁', 'girder_count': '4', 'girder_height': '1.0', 'deck': '0.25', 'pier_data': json.dumps(pier_spec)}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals) if k in repair_list.COLUMNS]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試橋', '1', '', vals, True, heads, {i: vals[k] for i, k, _t in heads})
    panel = OverviewPanel()
    panel.resize(1500, 900)
    panel.show_bridge_detail(row, BridgeData(tmp_path))
    panel.set_workspace_mode('draw')
    sd = panel.section_diagram
    sd.show_tab(TAB_PIER)
    assert sd.diagram_tabs.tabText(TAB_PIER).endswith('橋墩立面／側視圖')
    assert [sd.pier_no_box.itemText(i) for i in range(sd.pier_no_box.count())] == ['P1', 'P2', 'P3']

    def ann(i, view, n):
        return DefectAnnotation(id=i, view=view, span_index=n, x=1.0, y=1.0, width=1.0, height=0.5, target_no=i)

    anns = [ann('f1', VIEW_PIER, 1), ann('f2', VIEW_PIER, 2), ann('b2', VIEW_PIER_BACK, 2), ann('old4', VIEW_PIER, 4)]
    sd.set_annotations(anns)
    pc = sd.pier_canvas

    def shown():
        return [a.id for a in pc.overlay.visible_items()]

    # 正面 P2：S2 橋跨，G1 在左
    sd.pier_no_box.setCurrentIndex(1)
    assert sd.pier_face_box.itemText(0) == '正面 P1→P2（S2）' and sd.pier_face_box.itemText(1) == '背面 P3→P2（S3）'
    front = pc.drawn_girders()
    assert [g['label'] for g in front] == ['2G1', '2G2', '2G3', '2G4'] and shown() == ['f2']
    f_pier = pc.drawn_pier()
    assert next(b for b in f_pier.anti_fall_blocks if b.position == 'left_cant').center_x < 4.5
    # 背面 P2：S3 橋跨，G1 在右；懸臂端防落跟著 G1 側
    sd.pier_face_box.setCurrentIndex(1)
    back = pc.drawn_girders()
    assert [g['label'] for g in back] == ['3G4', '3G3', '3G2', '3G1'] and shown() == ['b2']
    assert abs(back[-1]['center_x_m'] - (9.0 - front[0]['center_x_m'])) < 1e-6
    b_pier = pc.drawn_pier()
    assert next(b for b in b_pier.anti_fall_blocks if b.position == 'right_cant').x_right > 7.5
    assert sorted(s.x_left for s in b_pier.shafts) == [s.x_left for s in b_pier.shafts]
    sd.grab()
    # 新增標註、延伸線落在目前圖面
    new = sd.add_rebar_annotation()
    assert (new.view, new.span_index) == (VIEW_PIER_BACK, 2)
    assert [a.id for a in sd._current_view_items()] == ['b2', new.id]
    ln = sd.add_extension_line(0, 0, 1, 1)
    assert (ln.view, ln.span_index) == (VIEW_PIER_BACK, 2) and pc.overlay.visible_extension_lines() == [ln]
    # 舊標註墩號超出墩數 → 顯示在最後一墩正面
    sd.pier_face_box.setCurrentIndex(0)
    assert pc.overlay.visible_extension_lines() == []
    sd.pier_no_box.setCurrentIndex(2)
    assert shown() == ['old4'] and anns[3].span_index == 4
    # 狀態保存與還原（含切到沒有紀錄的橋回到 P1 正面）；編輯橋墩後仍停留在同一圖面
    sd.pier_face_box.setCurrentIndex(1)
    st = sd.diagram_state()
    assert (st['pier_no'], st['pier_face']) == (3, 'back')
    panel._refresh_plan_and_pier_views()
    assert sd.current_pier_no() == 3 and sd.pier_is_back()
    sd.apply_diagram_state({})
    assert sd.current_pier_no() == 1 and not sd.pier_is_back() and pc.drawn_girders()[0]['label'] == '1G1'
    sd.apply_diagram_state(st)
    assert sd.current_pier_no() == 3 and pc.drawn_girders()[-1]['label'] == '4G1'

    # 出圖清單與 DXF
    cat = {it.key: it for it in layout_catalog.drawing_catalog(4)}
    assert cat['pier_p2'].title == 'P2橋墩立面（正面）' and cat['pier_back_p2'].title == 'P2橋墩立面（背面）'
    assert 'pier_back_p4' not in cat
    assert ('pier_back', 2, '帽梁') in layout_catalog.output_groups_of([DefectAnnotation(id='g', view=VIEW_PIER_BACK, span_index=2, output_group='帽梁')])
    exts = [ExtensionLine(id='x', view=VIEW_PIER_BACK, span_index=2, x1=0, y1=0, x2=1, y2=1)]
    for is_back, want, other in ((False, 'f2', 'b2'), (True, 'b2', 'f2')):
        msp = ezdxf.new().modelspace()
        _draw_pier_elevation(msp, sd._pier_model, 0.0, 0.0, anns, scale=100, k=1.0, pier_no=2, back=is_back,
                             flow_direction=FLOW_L2R, ext_lines=exts)
        txt = ' '.join(e.dxf.text if e.dxftype() == 'TEXT' else e.text for e in msp.query('TEXT MTEXT'))
        assert want in txt and other not in txt and ('背面' if is_back else '正面') in txt
        xs = sorted(round(min(p[0] for p in e.get_points()), 3) for e in msp.query('LWPOLYLINE') if e.dxf.layer == '3')
        pm = sd._pier_model.mirrored() if is_back else sd._pier_model
        assert set(round(b.x_left, 3) for b in pm.anti_fall_blocks) <= set(xs)
    panel.deleteLater()


def test_v450_abutment_a1_seen_from_a2_and_span_labels(tmp_path):
    """v4.50：A1 橋台立面圖由 A2 往 A1 看（G1 在右）、主梁編號加跨號；舊 A1 標註只移一次；DXF 一致。"""
    import json

    import ezdxf
    import pytest
    from bridgerepair.core import repair_list
    from bridgerepair.core.abutment import compute_abutment_model
    from bridgerepair.core.flow import FLOW_L2R, FLOW_R2L
    from bridgerepair.core.annotations import DefectAnnotation, VIEW_SECTION
    from bridgerepair.core.cad.view_section import _draw_cross_section
    from bridgerepair.core.diaphragm import end_diaphragm_tags
    from bridgerepair.core.widened_spec import build_default_widened_spec
    from bridgerepair.core.section import compute_section_model
    from bridgerepair.core.workspace import BridgeData
    from bridgerepair.ui.diagram_tabs import TAB_SECTION

    QApplication.instance() or QApplication([])
    vals = {'name': '測試橋', 'spans': '3', 'length': '45', 'full_width': '9', 'girder_type': 'T型梁', 'girder_count': '4',
            'girder_height': '1.0', 'girder_width': '0.4', 'girder_spacing': '2.4', 'deck': '0.25', 'height_now': '4'}
    heads = [(i + 1, k, repair_list.COLUMNS[k][0]) for i, k in enumerate(vals)]
    row = repair_list.BridgeRow('b', 's', 2, '1', '測試橋', '1', '', vals, True, heads, {i + 1: v for i, v in enumerate(vals.values())})

    def opened(anns, state):
        data = BridgeData(tmp_path)
        data.annotations, data.diagram_state = anns, state
        panel = OverviewPanel()
        panel.resize(1500, 900)
        panel.show_bridge_detail(row, data)
        panel.set_workspace_mode('draw')
        panel.section_diagram.show_tab(TAB_SECTION)
        panel.section_diagram.grab()
        return panel, panel.section_diagram

    old = {'show_abutment': True, 'section_groups_v222': True}
    a1 = DefectAnnotation(id='a1', view=VIEW_SECTION, output_group='A1', component_code='1G1', x=0.8, y=0.2, width=0.4, height=0.5, side='L')
    a2 = DefectAnnotation(id='a2', view=VIEW_SECTION, output_group='A2', component_code='3G1', x=0.8, y=0.2, width=0.4, height=0.5, side='L')
    panel, sd = opened([a1, a2], old)
    bc = sd.bridge_canvas
    # A1：G1 在右、編號 1Gx、水流左右對調；舊標註移到右側同一主梁，A2 標註不動
    assert [g[2] for g in bc._girders_world] == ['1G4', '1G3', '1G2', '1G1'] and bc.is_mirrored
    assert abs(a1.x - 7.8) < 1e-6 and a1.side == 'R' and a2.x == 0.8 and a2.side == 'L'
    g1 = bc._girders_world[-1]
    assert bc.detect_component(g1[0], 0.1, g1[1] - g1[0], 0.2) == '1G1'
    sd.set_flow_direction(FLOW_L2R)
    assert bc._view_flow() == FLOW_R2L
    # 端橫隔梁編號跟著對調，仍落在同一梁間
    raw = end_diaphragm_tags(sd._abut_end_plans[0], at_start=True)
    assert [t[2] for t in bc._view_tags()] == [t[2] for t in raw][::-1]
    # A2：維持 G1 在左，編號 3Gx
    sd.sec_abut_end_box.setCurrentIndex(1)
    sd.grab()
    assert [g[2] for g in bc._girders_world] == ['3G1', '3G2', '3G3', '3G4'] and bc._view_flow() == FLOW_L2R
    # 已轉換過的橋再開啟不會再移動
    st = sd.diagram_state()
    assert st['section_a1_from_a2'] is True
    panel.deleteLater()
    panel, sd = opened([a1, a2], st)
    assert abs(a1.x - 7.8) < 1e-6
    # 未顯示橋台：一般橫斷面方向不變，編號為目前橋跨
    sd.show_abut_cb.setChecked(False)
    sd.span_box.setCurrentIndex(sd.span_box.findData(2))
    sd.grab()
    assert [g[2] for g in sd.bridge_canvas._girders_world] == ['2G1', '2G2', '2G3', '2G4']

    # DXF 與畫布一致
    sec = sd._model
    abut = compute_abutment_model(sec, None, clearance_m=4.0)
    for lbl, span, want in (('A1', 1, ['1G4', '1G3', '1G2', '1G1']), ('A2', 3, ['3G1', '3G2', '3G3', '3G4'])):
        msp = ezdxf.new().modelspace()
        _draw_cross_section(msp, sec, 0.0, 0.0, [], scale=100, k=1.0, abut=abut, abut_label=lbl, diaphragm_h=0.8, span_no=span,
                            diaphragm_tags=raw)
        ts = sorted((e.get_placement()[1].x, e.dxf.text) for e in msp.query('TEXT') if e.dxf.text in want)
        assert [t for _x, t in ts] == want
        dx = {e.dxf.text: e.get_placement()[1].x for e in msp.query('TEXT')}
        first = raw[1][2]           # G1～G2 間的端橫隔梁
        assert (dx[first] > 4.5) == (lbl == 'A1')
    panel.deleteLater()

    # v4.50 前的 cad.json 還原標註時轉換一次；新 cad.json 不再轉換
    panel, sd = opened([], {})
    raw_ann = dict(a2.to_cad_dict(9.0), id='c1', output_group='A1')
    for flag, x in ((None, 7.8), (True, 0.8)):
        obj = {'defect_annotations': [dict(raw_ann)]}
        if flag:
            obj['section_a1_from_a2'] = True
        panel.apply_cad_json_dict(obj)
        assert abs(sd.annotations()[0].x - x) < 1e-6
    panel.deleteLater()

    # 擴建斷面：段落、懸臂、接縫與編號一起對調；對調兩次回到原位
    spec = build_default_widened_spec([3, 2], 12.0, {'girder_type': 'T型梁', 'girder_height': '1.0', 'deck': '0.25'}, joint_width=0.05)
    spec['segments'][0].update({'left_cantilever': '1.0', 'right_cantilever': '0.3'})
    wide = compute_section_model({'full_width': '12', 'deck': '0.25', 'widened_section': json.dumps(spec)})
    assert wide.is_widened
    m = wide.end_view(1, mirrored=True)
    assert [s.label for s in m.segments] == [s.label for s in wide.segments][::-1] and m.segments[0].x_offset == pytest.approx(0.0, abs=0.01)
    assert m.segments[0].left_cantilever == wide.segments[1].right_cantilever
    assert [g['label'] for g in m.flat_girders_cad()][-1] == '1G1'
    back = m.end_view(1, mirrored=True)
    assert [g['center_x_m'] for g in back.flat_girders_cad()] == pytest.approx([g['center_x_m'] for g in wide.flat_girders_cad()])
