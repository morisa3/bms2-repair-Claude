"""維修設計助手畫面測試（offscreen；不連網站）。"""
import json
import shutil
from unittest import mock

import pytest

pytest.importorskip('PySide6.QtWebEngineWidgets')

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402,F401  必須在 QApplication 之前匯入
from PySide6.QtWidgets import QApplication  # noqa: E402

from repair.samples import basic, lnk_bytes, make_list, scans  # noqa: E402

APP = QApplication.instance() or QApplication([])

FAKE_BASIC = """<html><body><form id="gis_form" action="gis/gis.html"><input id="gis_id" value="1"></form>
<script>function toGis(t){ var f=document.getElementById('gis_form'); f.submit(); }</script></body></html>"""
# 假的 GIS 頁：google.maps 最小替身；地圖中心畫一個紅點（橋梁圖標位置），其餘綠色
FAKE_GIS = """<html><head><style>#map-canvas{background:#0a0}</style></head><body style="margin:0">
<div id="map-canvas" style="width:300px;height:200px">
<div id="dot" style="position:absolute;width:10px;height:10px;background:#f00"></div></div><script>
var bms_center=[['測試橋',23.65,120.25]];
var google={maps:{LatLng:function(a,b){this.a=a;this.b=b;},event:{trigger:function(){},
  addListenerOnce:function(m,e,cb){setTimeout(cb,50);}}}};
var map={zoom:8,setOptions:function(){},setZoom:function(z){this.zoom=z;},getCenter:function(){},
  setCenter:function(){var d=document.getElementById('dot');d.style.left=(innerWidth/2-5)+'px';d.style.top=(innerHeight/2-5)+'px';}};
</script></body></html>"""


def pump(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture
def profile(tmp_path):
    from bridgefill.ui.browser import make_profile
    return make_profile(tmp_path / 'profile')


def test_gis_capture_centers_and_crops(tmp_path, profile):
    from bridgerepair.ui.gis_capture import GisCaptureDialog
    (tmp_path / 'basic.html').write_text(FAKE_BASIC, encoding='utf-8')
    (tmp_path / 'gis').mkdir()
    (tmp_path / 'gis' / 'gis.html').write_text(FAKE_GIS, encoding='utf-8')
    dest = tmp_path / 'loc' / '位置圖.png'
    url = (tmp_path / 'basic.html').as_uri().replace('basic.html', 'basic.html?{id}')
    dialog = GisCaptureDialog(profile, '31132', dest, width=200, height=150, zoom=16, offset=0, margin=(40, 30),
                              settle_ms=1500, timeout_ms=15000, urls=(url,))   # 與正式預設相同：太短時慢速主機會截到空白
    import bridgerepair.ui.gis_capture as module
    saved = dialog.capture(auto=True)
    assert saved == dest and dest.is_file()
    image = QImage(str(dest))
    assert (image.width(), image.height()) == (200, 150)
    center = QColor(image.pixel(100, 75))
    corner = QColor(image.pixel(5, 5))
    assert center.red() > 200 and center.green() < 80           # 橋梁圖標在正中央
    assert corner.green() > 120 and corner.red() < 80
    meta = json.loads(dest.with_suffix('.json').read_text(encoding='utf-8'))
    assert meta['zoom'] == 16 and meta['name'] == '測試橋'
    assert module.BASIC_VIEW.startswith('https://bms2.iot.gov.tw/bms3/basic/inventory/view/')


def test_main_window_offline(tmp_path, profile):
    from bridgerepair.core import folders, photos, workspace
    from bridgerepair.ui.main_window import RepairWindow, name_variants
    from bridgerepair.ui.settings import Settings
    assert name_variants('蔦松橋(-2)') == ['蔦松橋(-2)', '蔦松橋']
    assert name_variants('三和橋-631') == ['三和橋-631', '三和橋']
    lst = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(lst)
    own = tmp_path / 'own'
    own.mkdir()
    for i, color in enumerate(('red', 'blue')):
        img = QImage(64, 48, QImage.Format.Format_RGB32)
        img.fill(QColor(color))
        img.save(str(own / f'IMG_{i}.jpg'))
    links = tmp_path / 'links' / '北港'
    links.mkdir(parents=True)
    (links / '02. 19-053 四湖N40 1150119 0219.lnk').write_bytes(lnk_bytes(str(own)))
    root = tmp_path / 'work'
    folder = folders.ensure(folders.bridge_folder(root, '雲林縣政府', lst.stem, '北港待維修橋梁總表', 2, '四湖N40'))
    prior, latest = scans()
    workspace.save_meta(folder, inventory_id='31132', county='雲林縣政府')
    workspace.save_basic(folder, '31132', latest['header'], basic())
    workspace.save_scan(folder, '最新期', latest)
    workspace.save_scan(folder, '前一期', prior)
    items = photos.plan(latest, '最新期')
    for item in items:
        path = folder / folders.PHOTOS / item.file
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(own / 'IMG_0.jpg', path)
    photos.write_index(folder / folders.PHOTOS, items)
    settings = Settings(list_path=str(lst), work_root=str(root), shortcut_root=str(tmp_path / 'links'),
                        splitter=[98, 1406])  # 模擬舊設定把網站壓得過窄
    settings.save = lambda *a, **k: None
    window = RepairWindow(settings, profile=profile, start_url=None)
    try:
        from bridgerepair.ui.main_window import MIN_SITE_WIDTH
        window.show()
        pump(80)
        assert window.site.minimumWidth() >= MIN_SITE_WIDTH
        assert window.splitter.sizes()[0] >= MIN_SITE_WIDTH
        assert len(window.bridges) == 3
        # 確認「基本資料／位置圖」分頁已移除，只保留總覽、比對、照片、預算書 4 個主分頁
        tab_titles = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        assert len(tab_titles) == 4
        assert all('基本資料' not in t for t in tab_titles)

        target = window.bridges[1]
        window.select_bridge(target)
        pump(300)
        assert window.data is not None and window.data.inventory_id == '31132'
        assert window.overview_panel.bridge_list.item(1).text() == '四湖N40'
        assert '本機照片 3 張' in window.compare.info_label.text()

        # v11.30 獨立視窗：任一滑軌可移出（主視窗隱藏該滑軌），切橋同步、篩選保留；收回後恢復
        cv, rail, panel = window.compare, window.rail_btns, window.overview_panel
        window.switch_workspace_track('compare')
        cv.search_edit.setText('主梁')
        window.detach_btn.click()
        win = window._second_win
        assert win.isVisible() and cv.isVisible() and cv.window() is win and rail['compare'].isHidden() and window.detach_btn.isChecked()
        assert window._active_track == 'draw' and window.tabs.currentWidget() is panel and '四湖N40' in win.windowTitle()
        window.detach_track('photos')
        bar = win.tabs.tabBar()
        assert window.own_explorer.window() is win and win.tabs.count() == 2 and bar.isVisible() and rail['photos'].isHidden()
        win.back_btn.click()                                # 收回目前這一頁
        assert win.isVisible() and win.tabs.count() == 1 and not bar.isVisible() and not rail['photos'].isHidden() and rail['compare'].isHidden()
        window.select_bridge(window.bridges[0])
        assert window.bridges[0].name in win.windowTitle() and '尚未建檔' in cv.info_label.text()
        window.select_bridge(target)
        pump(100)
        assert '本機照片 3 張' in cv.info_label.text()
        window.switch_workspace_track('compare')            # 已移出：帶到最前，主視窗不變
        assert window._active_track == 'draw' and cv.window() is win
        win.close()
        assert not window._detached and window._second_win is None and cv.window() is window and cv.search_edit.text() == '主梁'
        assert not any(b.isHidden() for b in rail.values()) and not window.detach_btn.isChecked()
        cv.search_edit.clear()
        # 基本資料、繪圖工作任意順序移出與收回，主視窗至少留一個滑軌
        dia = panel.section_diagram
        for order in (('draw', 'basic'), ('basic', 'draw')):
            for back in (('draw', 'basic'), ('basic', 'draw')):
                for k in order:
                    assert window.detach_track(k)
                assert dia.window() is panel.window() is window._second_win and window._active_track == 'compare'
                for k in back:
                    window.reattach_track(k)
                    window.switch_workspace_track(k)
                    assert (dia if k == 'draw' else panel).isVisible() and (dia if k == 'draw' else panel).window() is window
                assert panel._diagram_stack.indexOf(dia) >= 0 and window.tabs.count() == 4 and window._second_win is None
        window.detach_track('basic')
        window.switch_workspace_track('draw')
        assert window.tabs.currentWidget() is dia and dia.isVisible() and dia.diagram_tabs.isTabVisible(0)
        for k in ('compare', 'photos', 'budget'):
            assert window.detach_track(k)
        assert not window.detach_track('draw') and window._active_track == 'draw' and window._second_win.tabs.count() == 4
        menu = window.detach_btn.menu()
        window._fill_detach_menu(menu)
        assert [a.isChecked() for a in menu.actions()[:5]] == [True, False, True, True, True]
        window.reattach_all()
        assert window.tabs.count() == 4 and panel._diagram_stack.indexOf(dia) >= 0 and window.own_explorer.window() is window
        window.switch_workspace_track('basic')

        # 檔案總管模式：初始停留在捷徑根資料夾（顯示「北港」資料夾，不直接進最底層照片）
        assert any(e.name == '北港' and e.kind == 'folder' for e in window.own_explorer.entries)
        window.jump_to_current_shortcut()
        pump(300)
        assert len(window.own_explorer.files) == 2

        # v6.10 DXF 需重新匯出提醒：切換檢視不提醒，改標註才提醒，重新匯出後消失
        panel, sd = window.overview_panel, window.overview_panel.section_diagram
        mark = lambda: (pump(900), panel.bridge_list.item(1).text())[1]
        window.switch_workspace_track('draw')
        assert mark() == '四湖N40' and window.dxf_btn.isHidden()
        window._run_zwcad_export(scale=100, open_folder=False)
        assert mark() == '四湖N40'
        sd.show_abut_cb.setChecked(not sd.show_abut_cb.isChecked())
        window.save_bridge_diagram_state()
        window._run_zwcad_export(scale=100, open_folder=False)
        sd.show_abut_cb.setChecked(not sd.show_abut_cb.isChecked())
        window.save_bridge_diagram_state()
        assert mark() == '四湖N40' and window.dxf_btn.isHidden()
        window.show_bridge()                                # 重新載入本橋也不誤報
        assert mark() == '四湖N40'
        sd.add_rebar_annotation()
        assert mark() == '⚠ 四湖N40' and not window.dxf_btn.isHidden() and '標註' in window.dxf_btn.toolTip()
        assert 'DXF 需重新匯出 1 座' in panel.sheet_summary.text()
        window._run_zwcad_export(scale=100, open_folder=False)
        assert mark() == '四湖N40' and window.dxf_btn.isHidden()
        window.switch_workspace_track('basic')

        # v6.10 切換橋梁途中（畫面仍是前一座橋的排版）觸發的存檔不可寫入新的橋
        layout_file = window.folder_of(window.current) / '01.brigdeFEdata' / 'sheet_layout.json'
        window.save_bridge_sheet_layout(sd.sheet_layout())
        before, show_detail = layout_file.read_bytes(), panel.show_bridge_detail
        from bridgerepair.core import sheet_layout
        from bridgerepair.core import layout_catalog
        other = layout_catalog.build_default_layout(full_width_m=5, span_length_m=9, span_count=1, scale=50)

        def _show(*args):
            panel.sheet_layout_changed.emit(other)
            show_detail(*args)
        panel.show_bridge_detail = _show
        window.show_bridge()
        panel.show_bridge_detail = show_detail
        assert layout_file.read_bytes() == before and not window._loading_bridge

        # v6.20 還原先前版本：刪除全部標註後還原，畫面、存檔與 cad.json 一起回復
        from bridgerepair.core import history, workspace as ws
        from bridgerepair.ui import cad_export_actions as cea_mod
        from bridgerepair.ui.history_dialog import HistoryDialog
        folder = window.folder_of(window.current)
        kept = [a.id for a in sd.annotations()]
        assert kept
        history._sessions.clear()
        window.save_bridge_annotations([])
        sd.set_annotations([])
        with mock.patch.object(HistoryDialog, 'exec', lambda dlg: dlg.ok_btn.isEnabled()):
            with mock.patch.object(panel, '_confirm_discard_if_dirty', return_value=False):
                sd.history_btn.click()                  # 表單有未儲存修改且選擇取消：不還原
            assert sd.annotations() == []
            with mock.patch.object(panel, '_confirm_discard_if_dirty', return_value=True):
                sd.history_btn.click()
        assert [a.id for a in sd.annotations()] == kept == [a.id for a in ws.load_annotations(folder)]
        assert history.versions(folder)[0].annotation_count == 0        # 還原前的內容也留著

        # v7.20 匯出前檢查：標註所在圖面沒有插入時先詢問，選「返回修改」就不匯出
        from bridgerepair.ui.export_check_dialog import ExportCheckDialog
        plan, asked = sd.sheet_layout(), []
        with mock.patch.object(window, '_run_zwcad_export') as run:
            with mock.patch.object(ExportCheckDialog, 'exec', lambda dlg: asked.append(dlg.tree.topLevelItem(0).text(0)) or False):
                window.export_zwcad_with_layout(plan)
            assert asked and asked[0].startswith('沒有出圖的缺失') and not run.called
            with mock.patch.object(ExportCheckDialog, 'exec', return_value=True):
                window.export_zwcad_with_layout(plan)
            assert run.called

        # v11.30 封面與目錄排版預覽：帶入本工作表的橋，圖號與頁數取自排版與上次匯出；可微調並匯出
        from bridgerepair.ui.diagram_tabs import TAB_COVER
        window.switch_workspace_track('draw')
        sd.show_tab(TAB_COVER)
        cover = sd.cover_composer
        row = next(r for r in cover.data.rows if r.values['name'] == '四湖N40')
        assert row.checked and row.pages == plan.page_count and row.exported_no == row.sheet_no
        assert cover.data.state.titles['agency'] == '雲林縣政府' and '115年度' in cover.data.state.titles['project']
        assert [r for r in cover.data.rows if not r.checked]                  # 尚未建檔的橋預設不列入
        assert cover.page_list.count() == 7 and cover.canvas.scene is not None and not cover.page_image(400).isNull()
        with mock.patch.object(panel, '_confirm_discard_if_dirty', return_value=True), mock.patch.object(cea_mod.QDesktopServices, 'openUrl') as opened:
            cover.export_btn.click()
        assert opened.called and (cover.data.out_dir / '封面與圖目錄.dxf').is_file()
        sd.show_tab(0)

        # v6.30 批次匯出：沿用上次圖框欄位、失敗不中斷、結束後回到原本的橋
        from bridgerepair.core import dxf_status
        from bridgerepair.ui import cad_export_actions as cea
        here = window.current
        other_bridge = next(b for b in window.bridges if window.folder_of(b) is None)
        window._run_zwcad_export(scale=100, layout_plan=sd.sheet_layout(), sheet_no=7, open_folder=False)
        comp = sd.layout_composer                                               # v7.40 剛匯出的圖頁內容與預覽一致，改動後才提醒
        comp.refresh_cad_preview()
        assert comp._exported and [c.digest for c in comp._checks] == comp._exported and comp.page_state(0) != 'changed'
        blk = sd.sheet_layout().blocks_on_page(0)[0]
        blk.x += 0.5
        comp.refresh_cad_preview()
        assert comp._checks[0].digest != comp._exported[0]
        blk.x -= 0.5
        with mock.patch.object(panel, '_confirm_discard_if_dirty', return_value=True):
            rows = window.export_bridges([other_bridge, here])
        assert [r.state for r in rows][0] == cea.FAIL and rows[1].state in (cea.OK, cea.WARN)
        assert window.current.key == here.key and not window.busy
        assert dxf_status.last_export(folder)['options']['sheet_no'] == 7
        dxf = next(rows[1].export_dir.glob('*.dxf'))
        dxf.chmod(0o444)
        rows = window.export_bridges([here])
        dxf.chmod(0o666)
        assert rows[0].state == cea.FAIL and '被占用' in rows[0].notes[0]
        cea.BatchResultDialog(rows, window).close()
        dlg = cea.BatchExportDialog([(here, dxf_status.DxfStatus(True, '標註已變更'), ''), (other_bridge, None, '')], set(), '測試')
        assert dlg.chosen() == [here] and '1' in dlg.ok_btn.text()
        dlg._check_by(lambda st, at: False)
        assert not dlg.ok_btn.isEnabled()
        panel.set_dxf_status({here.key: dxf_status.DxfStatus(True, '標註已變更'), other_bridge.key: None})
        panel._filter_pills['export'].click()
        assert [b.key for b in panel._visible_bridges] == [here.key]
        panel._filter_pills['export'].click()
        assert len(panel._visible_bridges) > 1

        # 編輯總表欄位並回存
        window.save_row_edits(target, {'girder_height': '1.35'})
        assert mark() == '⚠ 四湖N40' and '橋梁尺寸' in window.dxf_btn.toolTip()
        window.rewrite_list_row()
        from openpyxl import load_workbook
        ws = load_workbook(lst)['北港待維修橋梁總表']
        assert ws.cell(3, 2).value == 31132 and ws.cell(3, 20).value == 1.35 and ws.cell(3, 30).value == '2025-06-09'

        # 維修資料夾：設定後入圖照片目標改到維修資料夾 05.otherPic，匯出資料夾改到 {維修資料夾}\cad_export
        from PySide6.QtWidgets import QFileDialog
        repair = tmp_path / '維修資料夾' / '四湖N40'
        (repair / folders.OTHER).mkdir(parents=True)
        orig = QFileDialog.getExistingDirectory
        QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: str(repair))
        try:
            window.set_repair_folder()
        finally:
            QFileDialog.getExistingDirectory = orig
        pump(200)
        assert window.data.repair_folder == repair
        assert window.own_explorer._copy_target == repair / folders.OTHER
        assert window.data.cad_export_dir() == repair / 'cad_export'
        window.clear_repair_folder()
        pump(200)
        assert window.data.repair_folder is None and window.own_explorer._copy_target == folder / folders.OTHER

        window.select_bridge(window.bridges[0])
        assert window.data is None and '尚未建檔' in window.overview_panel.detail_meta.text()
    finally:
        window.close()


class FakeScan:
    def __init__(self, data):
        self.data = data

    def to_dict(self):
        return self.data


def test_build_one_end_to_end(tmp_path, profile, monkeypatch):
    """建立總表整段流程（網站讀取以假資料替換）：查橋 → 掃描兩期 → 基本資料 → 照片 → 位置圖 → 存檔 → 寫回總表。"""
    from bridgefill.site.pages import BridgeMatch, InspectionRecord
    import bridgerepair.ui.main_window as mw
    import bridgerepair.ui.site_build_actions as sba
    from bridgerepair.ui.settings import Settings
    prior, latest = scans()
    rec = lambda date, iid: InspectionRecord(iid, '31132', date, '某檢測公司', '', f'https://bms2.iot.gov.tw/x/{iid}', '',  # noqa: E731
                                             '四湖N40', '19-053', '雲林縣四湖鄉公所', '雲林縣四湖鄉', '四湖')
    history = [rec('2025-06-09', '901'), rec('2023-05-01', '900')]
    searched = []
    monkeypatch.setattr(sba, 'parse_history', lambda html: history)
    monkeypatch.setattr(sba, 'group_bridges', lambda records: [BridgeMatch('31132', '四湖N40', '雲林縣四湖鄉公所', '雲林縣', history)])
    monkeypatch.setattr(sba, 'scan_record', lambda record, fetch, **o: FakeScan(latest if record.inspect_id == '901' else prior))
    monkeypatch.setattr(sba, 'scan_basic', lambda *a, **k: basic())
    monkeypatch.setattr(sba, 'deck_thickness', lambda *a, **k: {'value': '0.25', 'spans': {'S1': '0.25'}})
    monkeypatch.setattr(sba, 'parse_repairs', lambda html: [])
    messages = []
    for kind in ('information', 'warning'):
        monkeypatch.setattr(mw.QMessageBox, kind, staticmethod(lambda *a, **k: messages.append(a[1:3])))

    def fake_capture(profile_, inventory, dest, **options):
        img = QImage(options['width'], options['height'], QImage.Format.Format_RGB32)
        img.fill(QColor('green'))
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(dest))
        return dest
    monkeypatch.setattr(sba, 'capture_location', fake_capture)
    lst = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(lst)
    settings = Settings(list_path=str(lst), work_root=str(tmp_path / 'work'))
    settings.save = lambda *a, **k: None
    window = mw.RepairWindow(settings, profile=profile, start_url=None)
    monkeypatch.setattr(mw, 'BACKUP_DIR', tmp_path / 'backup')
    monkeypatch.setattr(sba, 'BACKUP_DIR', tmp_path / 'backup')
    window.fetcher.get = lambda url: ''
    window.fetcher.search = lambda name: searched.append(name) or ''
    window.fetcher.pause = lambda ms: None

    def download(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b'jpg')
        return dest
    window.fetcher.download_file = download
    try:
        bridge = window.bridges[1]
        window.build_bridges([bridge])
        assert searched == ['四湖N40']
        folder = tmp_path / 'work' / '雲林縣政府' / lst.stem / '北港待維修橋梁總表' / '02.四湖N40'
        assert (folder / 'bridge.json').is_file()
        assert (folder / '01.brigdeFEdata' / '基本資料.json').is_file()
        assert (folder / '02.brigdedata' / '最新期_2025-06-09.json').is_file()
        assert (folder / '02.brigdedata' / '前一期_2023-05-01.json').is_file()
        assert (folder / '04.location' / '位置圖.png').is_file()
        # 預設建表時不一次下載全部照片，改在步驟 4 針對繪圖橋梁按需下載
        window.download_photos_for([window.bridges[1]])
        pics = sorted(p.name for p in (folder / '03.brigdePic').rglob('*.jpg'))
        assert len(pics) == 4
        cad = json.loads((folder / '01.brigdeFEdata' / 'cad.json').read_text(encoding='utf-8'))
        assert cad['location_image'].endswith('位置圖.png') and cad['repair_targets'][0]['photos']
        from openpyxl import load_workbook
        ws = load_workbook(lst)['北港待維修橋梁總表']
        assert ws.cell(3, 2).value == 31132 and ws.cell(3, 19).value == 0.25 and ws.cell(3, 31).value == '2023-05-01'
        assert list((tmp_path / 'backup' / 'repair_list').iterdir())
        assert ws.cell(3, 1).fill.fgColor.rgb.endswith('92D050')            # 序號綠色＝已建檔
        assert window.bridges[1].done and window.bridges[1].inventory_id == '31132'

        # 再建一次：已建檔的兩期沿用，不重新掃描（同填報助手）
        scanned = []
        monkeypatch.setattr(sba, 'scan_record', lambda record, fetch, **o: scanned.append(record) or FakeScan(latest))
        window.build_bridges([window.bridges[1]])
        assert scanned == []
        window.build_bridges([window.bridges[1]], rescan=True)              # 重新掃描：不沿用
        assert len(scanned) == 2

        # 批次：沒有 ID、網站查到兩座同名橋 → 批次結束後手動配對；掃描不完整 → 不寫總表、序號黃色
        twins = [BridgeMatch('1001', '過港橋', '雲林縣', '雲林縣北港鎮', history),
                 BridgeMatch('1002', '過港橋', '嘉義縣', '嘉義縣東石鄉', history)]
        monkeypatch.setattr(sba, 'group_bridges', lambda records: twins)
        asked = []
        monkeypatch.setattr(window, 'ask_choice', lambda wanted, bridges, reason='': asked.append((wanted, reason)) or bridges[1])
        broken = {'header': {'橋梁名稱': '過港橋'}, 'rows': []}           # 缺檢測日期
        monkeypatch.setattr(sba, 'scan_record', lambda record, fetch, **o: FakeScan(broken))
        window.build_bridges([window.bridges[0], window.bridges[2]], confirm=False)
        # 過港橋在北港工作表：依工作表鄉鎮（北港）自動分流，不用手動配對；但掃描不完整 → 失敗
        ws = load_workbook(lst)['北港待維修橋梁總表']
        assert ws.cell(2, 2).value is None and ws.cell(2, 1).fill.fgColor.rgb.endswith('FFFF00')
        # 鹿窟三號橋（斗六）：兩座都不在斗六 → 待配對，批次結束後手動配對
        assert asked and asked[0][0] == '鹿窟三號橋'
    finally:
        window.close()


def test_disambiguate_rules():
    from bridgefill.site.pages import BridgeMatch, InspectionRecord
    from bridgerepair.core.matching_bridge import disambiguate, township_of
    assert township_of('斗六待維修橋梁總表') == '斗六' and township_of('雲林縣北港鎮(115)') == '北港'
    rec = lambda date: InspectionRecord('1', '1', date, '', '', 'u', '', 'x', '', '', '', '')  # noqa: E731
    a = BridgeMatch('1', '中興橋', '雲林縣', '雲林縣斗六市', [rec('2025-01-01')])
    b = BridgeMatch('2', '中興橋(已拆除)', '雲林縣', '雲林縣斗六市', [rec('2019-01-01')])
    c = BridgeMatch('3', '中興橋', '雲林縣', '雲林縣北港鎮', [rec('2025-01-01')])
    assert disambiguate([a, b], '中興橋').bridge is a                          # 排除已拆除
    assert disambiguate([a, c], '中興橋', township='北港待維修橋梁總表').bridge is c   # 依工作表鄉鎮
    assert disambiguate([a, c], '中興橋').ambiguous                            # 分不出來：人工確認
    assert disambiguate([b], '中興橋(已拆除)').ambiguous


def test_remembered_login_is_filled(tmp_path, profile):
    """記住帳號密碼：網站開到登入頁時自動填入預設帳號（不按登入、紀錄不含密碼）；以記憶體代替 Windows 認證管理員。"""
    from bridgefill.ui import credentials
    from bridgerepair.ui.main_window import RepairWindow
    from bridgerepair.ui.settings import Settings
    page = tmp_path / 'bms3' / 'public' / 'public' / 'login' / 'index.html'
    page.parent.mkdir(parents=True)
    page.write_text('<html><body><form method="post" action="."><input id="user" name="user">'
                    '<input id="password" name="password" type="password"><input type="submit" value="確定登入">'
                    '</form></body></html>', encoding='utf-8')
    credentials.use(credentials.MemoryVault())
    settings = Settings(work_root=str(tmp_path / 'work'))
    settings.save = lambda *a, **k: None
    window = RepairWindow(settings, profile=profile, start_url=None)
    try:
        assert credentials.save('inspector', 'p@ss', '雲林') == '雲林'
        window.site.open(page.as_uri())
        values = []
        for _ in range(40):
            pump(100)
            window.site.page().runJavaScript(
                "[document.getElementById('user')?.value, document.getElementById('password')?.value].join('|')",
                0, values.append)
            pump(50)
            if values and values[-1] == 'inspector|p@ss':
                break
        assert values[-1] == 'inspector|p@ss'
        assert '/public/public/login/' in window.site.url().toString()      # 沒有代按登入
        credentials.save('other', 'x', '嘉義')
        window.fill_account_menu()
        names = [a.text() for a in window.account_menu.actions()]
        assert any(n.startswith('雲林（inspector）') for n in names) and names[-2:] == ['記住帳號密碼…', '只登出網站'] and sum('上次使用' in n for n in names) == 1
        window.set_busy(True)
        with mock.patch('bridgerepair.ui.site_build_actions.QMessageBox.information'):
            assert not window.switch_account('嘉義')                       # 作業中不切換
        window.set_busy(False)
        assert window.switch_account('嘉義')                               # 已在登入頁：直接填入
        pump(300)
        window.site.page().runJavaScript("document.getElementById('user').value", 0, values.append)
        pump(200)
        assert values[-1] == 'other' and credentials.default_label() == '嘉義'
        # 登入後切換：先登出，停在別頁時帶到登入頁一次，再填入選的帳號
        inside = tmp_path / 'inside.html'
        inside.write_text('<html><body>已登入</body></html>', encoding='utf-8')
        window.site.open(inside.as_uri())
        pump(400)
        went, leave = [], window.site.leave_to
        window.site.leave_to = lambda url: (went.append(url), leave((page if url.endswith('login/') else tmp_path / 'inside2.html').as_uri()))
        (tmp_path / 'inside2.html').write_text('<html><body>已登出</body></html>', encoding='utf-8')
        assert window.switch_account('雲林')
        for _ in range(40):
            pump(100)
            window.site.page().runJavaScript("document.getElementById('user')?.value", 0, values.append)
            pump(50)
            if values[-1] == 'inspector':
                break
        assert values[-1] == 'inspector' and [u.rsplit('/', 2)[1] for u in went] == ['logout', 'login'] and not window._account_target
        assert 'p@ss' not in window.log_box.toPlainText()
    finally:
        window.close()
        credentials.use(None)


def test_emoji_buttons_become_line_icons():
    """按鈕／選單／分頁開頭的表情符號換成線條圖示，文字保留；選單動作不得被刪除。"""
    from PySide6.QtWidgets import QMenu, QPushButton, QTabWidget, QToolButton, QVBoxLayout, QWidget

    from bridgerepair.ui import icons

    assert icons.split_emoji('📂 開啟') == ('folder-open', '開啟')
    assert icons.split_emoji('✏️ 缺失標註') == ('pencil', '缺失標註')
    assert icons.split_emoji('✓ 套用') == (None, '✓ 套用')
    assert set(icons.EMOJI_ICONS.values()) <= set(icons.SVGS)

    root = QWidget()
    lay = QVBoxLayout(root)
    btn = QPushButton('🚀 匯出')
    tool = QToolButton()
    tool.setText('📁 總表')
    menu = QMenu(tool)
    act = menu.addAction('🔄 重填', lambda: None)
    tool.setMenu(menu)
    tabs = QTabWidget()
    tabs.addTab(QWidget(), '📊 比對')
    for w in (btn, tool, tabs):
        lay.addWidget(w)
    icons.iconize_tree(root)

    assert btn.text() == '匯出' and not btn.icon().isNull()
    assert tool.text() == '總表' and tool.toolButtonStyle() != tool.toolButtonStyle().ToolButtonIconOnly
    assert act.text() == '重填' and not act.icon().isNull()
    assert tabs.tabText(0) == '比對' and not tabs.tabIcon(0).isNull()
    act.setEnabled(False)  # 物件仍存在

    btn.setText('📜 紀錄 (3)')  # 之後再以表情符號 setText 也會在重繪前轉換
    root.show()
    pump(100)
    assert btn.text() == '紀錄 (3)'
    root.close()


def test_own_photos_multi_roots_period_and_sync(tmp_path):
    """自行拍攝照片：多個捷徑資料夾、本期／前期標示、同步鎖定本橋（切橋自動開本橋資料夾）。"""
    from bridgerepair.ui.photo_viewer import ShortcutPhotoExplorer

    now, prior = tmp_path / '本期照片', tmp_path / '前期照片'
    for root, tag in ((now, '1150119'), (prior, '1140105')):
        for name in ('四湖N40', '過港橋'):
            d = root / '北港' / f'02. {name} {tag}'
            d.mkdir(parents=True)
            img = QImage(64, 48, QImage.Format.Format_RGB32)
            img.fill(QColor('#7a8f6a'))
            img.save(str(d / 'IMG_1.jpg'))
    ex = ShortcutPhotoExplorer()
    ex.resize(1200, 700)
    ex.show()
    pump(50)
    ex.set_roots([str(prior), str(now)], periods={str(now): '本期', str(prior): '前期'})
    assert ex.pick_root_btn.text().endswith('（2）…')

    ex.set_bridge('四湖N40', '', '', '北港待維修橋梁總表')
    pump(300)
    pins = ex.pinned_matches()
    assert [m.period for m in pins] == ['本期', '前期']
    assert ex.tree.topLevelItem(0).text(0).startswith('📌 本期：')
    assert ex._current_path == pins[0].path                               # 同步：自動開本期
    assert '本期照片' in ex.path_label.text() and '找到 本期 1、前期 1' in ex.bridge_label.text()

    ex._on_tree_clicked(ex.tree.topLevelItem(1), 0)                     # 點前期釘選
    pump(200)
    assert ex._current_path == pins[1].path and '前期照片' in ex.path_label.text()
    assert ex.up_btn.isEnabled()                                          # 可回到前期根資料夾

    ex.set_bridge('過港橋', '', '', '北港待維修橋梁總表')                # 切橋：跟著跳
    pump(300)
    assert '過港橋' in str(ex._current_path) and '1150119' in str(ex._current_path)

    ex.set_sync(False)                                                    # 不同步：只更新釘選，不換資料夾
    stay = ex._current_path
    ex.set_bridge('四湖N40', '', '', '北港待維修橋梁總表')
    pump(300)
    assert ex._current_path == stay and ex.tree.topLevelItem(0).text(0).startswith('📌 本期：')
    ex.close()


def test_v400_logout_site(tmp_path, profile, monkeypatch):
    """登出網站：作業中與取消時不登出；確認後開登出頁，頁面不再是已登入畫面才回報已登出；逾時提醒。"""
    from bridgerepair.ui import site_build_actions as actions
    from bridgerepair.ui.main_window import RepairWindow
    from bridgerepair.ui.settings import Settings
    login = tmp_path / 'login.html'
    login.write_text('<html><body><form action="/login/"><input type="password"></form></body></html>', encoding='utf-8')
    inside = tmp_path / 'inside.html'
    inside.write_text('<html><body><div id="menu"><ul><li><a>檢測</a></li></ul></div></body></html>', encoding='utf-8')
    settings = Settings(work_root=str(tmp_path / 'work'), site_visible=False, browser_visible=False)
    settings.save = lambda *a, **k: None
    window = RepairWindow(settings, profile=profile, start_url=None)
    box = actions.QMessageBox
    logs, answer = [], [box.StandardButton.No]
    monkeypatch.setattr(box, 'question', staticmethod(lambda *a, **k: answer[0]))
    monkeypatch.setattr(box, 'information', staticmethod(lambda *a, **k: None))
    window.log = logs.append
    opened, leave = [], window.site.leave_to
    target = [login]
    window.site.leave_to = lambda url: (opened.append(url), leave(target[0].as_uri()))
    try:
        assert window.logout_site() is False and not opened
        answer[0] = box.StandardButton.Yes
        window.set_busy(True)
        assert not window.buttons['logout'].isEnabled() and window.logout_site() is False and not opened
        window.set_busy(False)
        assert window.logout_site() is True
        assert opened == ['https://bms2.iot.gov.tw/bms3/public/public/logout/']
        assert settings.site_visible and settings.browser_visible        # 切回連網並顯示登入頁
        for _ in range(60):
            pump(50)
            if not window._logout_pending:
                break
        assert any(t.startswith('已登出') for t in logs)
        logs.clear()
        target[0] = inside                                               # 仍是已登入畫面：不可回報已登出
        monkeypatch.setattr(actions, 'LOGOUT_WAIT_MS', 1500)
        window.logout_site()
        pump(2000)
        assert not any(t.startswith('已登出') for t in logs) and any('無法確認' in t for t in logs)
    finally:
        window.close()


FAKE_GOOGLE = ("data:text/html,<body style='margin:0;background:rgb(0,170,0)'><div class='gm-style'><canvas width=10 height=10></canvas></div>"
               "<div style='position:fixed;left:calc(50%25 - 5px);top:calc(50%25 - 5px);width:10px;height:10px;"
               "background:rgb(255,0,0)' title='{lat},{lng},{zoom},{kind}'></div></body>")


def test_parse_gps_text():
    from bridgerepair.core.geo import parse_degree, taiwan_lat_lon
    assert taiwan_lat_lon('23.65', 120.25) == (23.65, 120.25)
    assert taiwan_lat_lon('120.25', '23.65') == (23.65, 120.25)          # 兩欄填反
    assert taiwan_lat_lon('N 23°39\'00"', 'E 120°15\'00"') == (23.65, 120.25)
    assert taiwan_lat_lon('', '120.2') is None and taiwan_lat_lon('0', '0') is None
    assert taiwan_lat_lon('2617000', '170000') is None and parse_degree('未知') is None


def test_google_capture_by_coordinates(tmp_path, profile):
    from bridgerepair.ui.gis_capture import GisError
    from bridgerepair.ui.google_capture import GoogleMapCaptureDialog
    dest = tmp_path / 'loc' / '位置圖.png'
    opts = dict(width=200, height=150, zoom=17, offset=0, margin=(40, 30), settle_ms=300)
    dialog = GoogleMapCaptureDialog(profile, 23.65, 120.25, dest, kind='k', url=FAKE_GOOGLE, timeout_ms=15000, **opts)
    assert dialog.capture(auto=True) == dest
    image = QImage(str(dest))
    center, corner = QColor(image.pixel(100, 75)), QColor(image.pixel(5, 5))
    assert (image.width(), image.height()) == (200, 150)
    assert center.red() > 200 and center.green() < 80 and corner.green() > 120 and corner.red() < 80
    meta = json.loads(dest.with_suffix('.json').read_text(encoding='utf-8'))
    assert (meta['lat'], meta['lng'], meta['zoom'], meta['source'], meta['map_type']) == (23.65, 120.25, 17, 'google', 'k')
    # 地圖沒有載入（斷線等）：報錯而且不存檔
    bad = tmp_path / 'bad.png'
    with pytest.raises(GisError):
        GoogleMapCaptureDialog(profile, 23.65, 120.25, bad, url='data:text/html,offline', timeout_ms=1500, **opts).capture()
    assert not bad.exists()


def test_capture_source_choice(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import bridgerepair.ui.site_build_actions as sba
    from bridgerepair.ui.gis_capture import GisError
    from bridgerepair.ui.settings import Settings
    calls, logs = [], []

    def system(*a, **k):
        calls.append('system')
        raise GisError('登入逾時')
    monkeypatch.setattr(sba, 'capture_location', system)
    monkeypatch.setattr(sba, 'capture_google_map', lambda p, lat, lng, dest, **k: calls.append((lat, lng, k['kind'])) or dest)
    cls = next(c for c in vars(sba).values() if isinstance(c, type) and 'capture_google' in vars(c))
    me = SimpleNamespace(settings=Settings(gis_map_type='k'), profile=None, log=logs.append)
    me.bridge_lat_lon = lambda b, f: cls.bridge_lat_lon(me, b, f)
    me.capture_location = lambda *a, **k: cls.capture_location(me, *a, **k)
    monkeypatch.setattr(sba, 'QMessageBox', None)
    bridge = SimpleNamespace(label='測試橋', values={'lat': '23.65', 'lon': '120.25'})
    assert me.capture_location(bridge, tmp_path, '1', source='fallback') and calls == ['system', (23.65, 120.25, 'k')]
    calls.clear()
    with pytest.raises(GisError):
        me.capture_location(bridge, tmp_path, '1')                       # 預設只用系統 GIS
    assert calls == ['system']
    bridge.values = {}
    with pytest.raises(GisError, match='GPS'):
        me.capture_location(bridge, tmp_path, '1', source='google')


def test_budget_track_page(tmp_path, profile, monkeypatch):
    from bridgerepair.core import folders, workspace
    from bridgerepair.core.budget import model as m
    from bridgerepair.ui.main_window import RepairWindow
    from bridgerepair.ui.settings import Settings
    lst = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(lst)
    settings = Settings(list_path=str(lst), work_root=str(tmp_path / 'work'))
    settings.save = lambda *a, **k: None
    window = RepairWindow(settings, profile=profile, start_url=None)
    try:
        for b in window.bridges:
            f = window.folder_of(b, create=True)
            workspace.save_meta(f, inventory_id='1', county=folders.DEFAULT_COUNTY)
            workspace.save_basic(f, '1', {}, basic())
        window.reload_list(quiet=True)
        window.show()
        sheet = window.bridges[-1].sheet
        same = [b for b in window.bridges if b.sheet == sheet]
        window.select_bridge(same[0])
        window.rail_btns['budget'].click()
        page = window.budget_page
        assert window.tabs.currentWidget() is window._budget_dock and page.isVisible() and window.rail_btns['budget'].isChecked()
        assert page.sheet == sheet and page.current_row().key == same[0].key
        window.step_bridge(-1)
        at = page.current_row()
        assert window.bridges[window.bridge_box.currentIndex()].key == at.key       # 上方選橋器跟著預算書目前的橋
        page.panel.days_spin.setValue(5)
        window.reload_list(quiet=True)                      # 重新載入總表：先儲存，停在同一座橋
        assert page.current_row().key == at.key and page.panel.budget.days == 5
        page.panel.days_spin.setValue(6)
        monkeypatch.setattr(page.panel, 'save', lambda: False)
        window.switch_workspace_track('draw')               # 存檔失敗留在原頁
        assert window._active_track == 'budget' and window.rail_btns['budget'].isChecked()
        monkeypatch.undo()
        window.switch_workspace_track('draw')
        assert window._active_track == 'draw' and window.current.key == at.key and m.load_bridge(window.folder_of(at)).days == 6
        window.switch_workspace_track('budget')
        assert window._active_track == 'budget'
        page.panel.days_spin.setValue(7)
        here, other = window.bridge_box.currentIndex(), next(i for i, b in enumerate(window.bridges) if b.sheet != sheet)
        monkeypatch.setattr(page.panel, 'save', lambda: False)
        window.bridge_box.setCurrentIndex(other)            # 從上方換到另一張工作表：存檔失敗不換
        assert page.sheet == sheet and window.bridge_box.currentIndex() == here
        monkeypatch.undo()
        window.bridge_box.setCurrentIndex(other)
        assert page.sheet == window.bridges[other].sheet and page.current_row().key == window.bridges[other].key and m.load_bridge(window.folder_of(at)).days == 7
        window.bridge_box.setCurrentIndex(here)
        assert page.current_row().key == at.key
        page.panel.days_spin.setValue(8)
    finally:
        window.close()
    assert m.load_bridge(window.folder_of(at)).days == 8


def test_budget_detached(tmp_path, profile, monkeypatch):
    """v10.10 預算書編制移到獨立視窗：換橋、標註修改兩邊同步；匯出、收回與關閉時存檔。"""
    from bridgerepair.core import annotations as an
    from bridgerepair.core import folders, workspace
    from bridgerepair.core.budget import model as m
    from bridgerepair.core.budget.contract import Contract, Item
    from bridgerepair.ui.main_window import RepairWindow
    from bridgerepair.ui.settings import Settings
    lst = tmp_path / '115年待維修橋梁總表.xlsx'
    make_list(lst)
    settings = Settings(list_path=str(lst), work_root=str(tmp_path / 'work'))
    settings.save = lambda *a, **k: None
    window = RepairWindow(settings, profile=profile, start_url=None)
    try:
        c = Contract('北港', 'X', groups=[['一', '工程']], items=[Item('壹.一.1', '混凝土剝落(鋼筋裸露)修補', 'M2', 100, '一'), Item('壹.一.2', '旗手', '工', 100, '一')])
        for b in window.bridges:
            f = window.folder_of(b, create=True)
            workspace.save_meta(f, inventory_id='1', county=folders.DEFAULT_COUNTY)
            workspace.save_basic(f, '1', {}, basic())
            m.save_project(f.parent, m.Project(contract=c))
        window.reload_list(quiet=True)
        window.show()
        sheet = window.bridges[-1].sheet
        same, other = [b for b in window.bridges if b.sheet == sheet], next(b for b in window.bridges if b.sheet != sheet)
        window.select_bridge(same[0])
        window.switch_workspace_track('budget')
        page = window.budget_page
        window.detach_btn.click()
        win = window._second_win
        assert window.is_detached('budget') and page.window() is win and page.isVisible()
        assert window._active_track == 'draw' and window.rail_btns['budget'].isHidden() and '預算書編制' in win.windowTitle()
        assert page.current_row().key == window.current.key == same[0].key
        # 標註在主視窗新增後，獨立視窗的維修工項跟著出現
        window.save_bridge_annotations([an.DefectAnnotation(id='1', view='plan', x=0, y=0, width=2, height=1.5, repair_type=an.REPAIR_TYPE_REBAR, target_no='No.1', component_code='S1')])
        assert window._budget_timer.isActive()
        window._sync_budget()
        assert page.panel.direct_table.rowCount() == 1 and page.panel.budget.direct[0].expr == '2*1.5' and page.panel.budget.assumed[0].item == '旗手'
        # 出圖排版的一覽表圖頁：含獨立視窗未存檔的修改，圖頁編號接在圖面之後
        comp = window.overview_panel.section_diagram.layout_composer
        assert window._list_timer.isActive()
        comp.refresh_list_pages()
        assert comp._list_table.name == window.current.name and comp._list_pages == 1
        assert '維修一覽表' in comp.page_list.item(comp.page_list.count() - 1).text() and comp.page_list.count() == comp.plan().page_count + 1
        # 換橋：兩個方向
        if len(same) > 1:
            window.select_bridge(same[1])
            assert page.current_row().key == same[1].key
            assert comp._list_table is None and comp.page_list.count() == comp.plan().page_count       # 另一座橋沒有工項，不列一覽表
            page.panel.bridge_table.setCurrentCell(0, 1)
            assert comp._list_table is not None and comp._list_table.name == window.current.name
            assert window.current.key == page.current_row().key == page._rows[page.panel.bridges[0].key].key
        page.panel.days_spin.setValue(4)
        at = window.current
        window.select_bridge(other)                         # 另一張工作表：先存檔再換
        assert page.sheet == other.sheet and page.current_row().key == other.key and m.load_bridge(window.folder_of(at)).days == 4
        page.sheet_box.setCurrentText(sheet)
        page._pick_sheet()
        assert window.current.sheet == sheet and window.current.key == page.current_row().key
        window.switch_workspace_track('budget')             # 已拆出：帶到最前，主視窗不變
        assert window._active_track == 'draw'
        # 與其他滑軌共用視窗
        window.detach_track('compare')
        window.detach_track('photos')
        assert win.tabs.count() == 3
        window.reattach_track('compare')
        window.reattach_track('photos')
        assert win.tabs.count() == 1 and window.is_detached('budget')
        window.reload_list(quiet=True)
        assert window.is_detached('budget') and page.current_row().key == window.current.key
        page.panel.days_spin.setValue(9)
        win.close()                                         # 關閉獨立視窗＝存檔並收回
        at = window.current
        assert not window.is_detached('budget') and window._second_win is None and page.window() is window and m.load_bridge(window.folder_of(at)).days == 9
        assert not window.rail_btns['budget'].isHidden() and window._active_track == 'draw'
        ask = []                                            # 表單有未儲存的修改時先詢問；取消就不拆出
        monkeypatch.setattr(window.overview_panel, '_confirm_discard_if_dirty', lambda: bool(ask))
        window.detach_track('budget')
        assert not window.is_detached('budget') and window._active_track == 'draw'
        ask.append(1)
        window.detach_track('budget')                              # 從其他頁直接拆出
        assert window.is_detached('budget') and page.panel.budget.days == 9
        page.panel.days_spin.setValue(10)
        monkeypatch.setattr(page.panel, 'save', lambda: False)
        window.reattach_track('budget')                            # 沒存成功：留在預算書頁，內容還在
        assert window._active_track == 'budget' and page.isVisible() and page.panel.budget.days == 10
        monkeypatch.undo()
        window.overview_panel._set_dirty(False)
        window.switch_workspace_track('draw')
        window.detach_track('budget')
        first, asked = window.current, []                   # 在獨立視窗換橋但取消離開：退回原本的橋
        monkeypatch.setattr(window.overview_panel, '_confirm_discard_if_dirty', lambda: bool(asked.append(1)))
        page.step(1)
        assert window.current.key == page.current_row().key == first.key and (asked or len(same) == 1)
        page.panel.days_spin.setValue(11)
    finally:
        window.close()
    assert m.load_bridge(window.folder_of(at)).days == 11 and window._second_win is None
