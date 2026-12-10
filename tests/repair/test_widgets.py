"""維修設計助手獨立元件畫面測試（不需 QtWebEngineWidgets，可在任何 Qt 環境執行）。"""
from __future__ import annotations

import shutil
import time

from PySide6.QtCore import QEventLoop, QTimer, QUrl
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
    pump(250)

    # 1. 根目錄應顯示「北港」資料夾，而不是直接顯示照片
    assert [e.name for e in explorer.entries] == ['北港']
    assert explorer.files == []

    # 2. 雙擊進入「北港」→ 顯示捷徑資料夾
    explorer._on_item_double_clicked(explorer.list.item(0))
    pump(250)
    assert len(explorer.entries) == 1 and explorer.entries[0].kind == 'shortcut'

    # 3. 雙擊進入捷徑 → 顯示「A1橋台」子資料夾（不扁平化遞迴）
    explorer._on_item_double_clicked(explorer.list.item(0))
    pump(250)
    assert [e.name for e in explorer.entries] == ['A1橋台']

    # 4. 雙擊進入「A1橋台」（64 張照片）→ 主執行緒瞬間完成、背景非同步載入縮圖與預覽
    t0 = time.perf_counter()
    explorer._on_item_double_clicked(explorer.list.item(0))
    assert (time.perf_counter() - t0) < 0.5  # 絕不阻塞 UI
    pump(400)
    assert len(explorer.files) == 64
    explorer.list.setCurrentRow(0)
    pump(250)
    assert explorer.preview._image is not None and not explorer.preview._image.isNull()
    explorer.go_up()
    pump(200)
    assert [e.name for e in explorer.entries] == ['A1橋台']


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

    # 3. T 型梁（馬西橋，全寬 8.5m）：隱藏預力I梁尺寸資料、顯示 T 梁斜板高；手動輸入與超寬阻擋儲存
    panel.show_bridge_detail(bridges[1], None)
    assert not panel._by_key['t_haunch_height'].isHidden()
    assert panel._by_key['pci_dimensions'].isHidden()
    assert panel._pci_row_widget.isHidden()
    panel._by_key['girder_height'].setText('1.2')
    panel._by_key['girder_width'].setText('0.5')
    panel._by_key['cantilever_width'].setText('2.0')
    panel._by_key['girder_spacing'].setText('3.5')  # 連動 inner_slab_width = 3.0 → 總寬 2*2 + 3*0.5 + 2*3 = 11.5 > 8.5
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

    # 4. 即時斷面製圖區可切換隱藏／顯示
    vis_events = []
    panel.diagram_visibility_changed.connect(vis_events.append)
    assert panel.is_diagram_visible() and panel.diagram_toggle_btn.text() == '隱藏斷面圖'
    panel.diagram_toggle_btn.click()
    assert not panel.is_diagram_visible() and panel.section_diagram.isHidden()
    assert panel.diagram_toggle_btn.text() == '顯示斷面圖' and vis_events == [False]
    panel.diagram_toggle_btn.click()
    assert panel.is_diagram_visible() and not panel.section_diagram.isHidden()
    assert panel.diagram_toggle_btn.text() == '隱藏斷面圖' and vis_events == [False, True]

