"""v10.70：出圖排版列出維修一覽表圖頁，頁碼隨圖頁增減順延。"""
from __future__ import annotations

from types import SimpleNamespace

from bridgerepair.core import dxf_status, folders
from bridgerepair.core.budget import drawing
from bridgerepair.core.budget import model as m

from .test_v720 import diagram  # noqa: F401
from .test_v1000 import REPAIR, bridge, project


def _setup(c, tmp_path):
    f = tmp_path / '北港' / '01.甲橋'
    folders.ensure(f)
    m.save_project(f.parent, project('北港'))
    m.save_bridge(f, bridge(REPAIR))
    c._cad_source = {**c._cad_source, 'data': SimpleNamespace(folder=f)}
    c.refresh_cad_preview = lambda: []                  # 只測圖頁清單，不需重畫實圖
    c.refresh_list_pages()
    return f


def _rows(c):
    return [c.page_list.item(i).text() for i in range(c.page_list.count())]


def test_list_page_follows_drawings(diagram, tmp_path):  # noqa: F811
    c = diagram.layout_composer
    f = _setup(c, tmp_path)
    before = c.plan().to_dict()
    assert len(_rows(c)) == 2 and _rows(c)[0].startswith('S-1　') and _rows(c)[1] == 'S-1a　維修一覽表'
    c.page_list.setCurrentRow(1)
    assert c.canvas_zoom.isHidden() and not c.list_zoom.isHidden() and c.inspector.isHidden() and not c.remove_page_btn.isEnabled() and not c.arrange_btn.isEnabled()
    assert '自動產生' in c.status_lbl.text() and c.plan().to_dict() == before and c.plan().page_count == 1        # 不寫入排版檔
    c.list_view.resize(900, 640)
    assert not c.list_view.grab().isNull() and c.list_view._scene is not None
    c.add_page()                                                                    # 新增 S-1a：一覽表順延為 S-1b
    assert [t[:4] for t in _rows(c)] == ['S-1　', 'S-1a', 'S-1b'] and '一覽表' in _rows(c)[2] and c._page == 1 and c.page_list.currentRow() == 1
    assert not c.canvas_zoom.isHidden() and c.list_zoom.isHidden() and c.remove_page_btn.isEnabled()
    c.page_list.setCurrentRow(2)
    c.undo()                                                                        # 檢視中圖頁減少：頁碼與畫面一起更新
    assert _rows(c)[1] == 'S-1a　維修一覽表' and c.page_list.currentRow() == 1 and c._list_at == 0
    c.focus_issue(0, {})
    assert c._list_at == -1 and c.page_list.currentRow() == 0 and c.drawing_list.isEnabled()
    c.page_list.setCurrentRow(1)
    b = m.load_bridge(f)
    b.in_drawing = False
    m.save_bridge(f, b)
    c.refresh_list_pages()
    assert len(_rows(c)) == 1 and c._list_at == -1 and not c.canvas_zoom.isHidden()


def test_changed_list_is_not_a_drawing_problem(diagram, tmp_path):  # noqa: F811
    c = diagram.layout_composer
    f = _setup(c, tmp_path)
    assert not c._list_changed                                                      # 從未匯出：不提醒
    dxf_status.record_export(f, tmp_path / 'a.dxf', [])
    c.refresh_page_lights()
    assert _rows(c)[1] == 'S-1a　維修一覽表' and dxf_status.check(f) is None
    b = m.load_bridge(f)
    b.days = 9
    m.save_bridge(f, b)
    c.refresh_list_pages()
    st = dxf_status.check(f)
    assert st.stale and st.list_only and '圖面沒有變更' in st.reason and '需重新匯出' in _rows(c)[1]
    c.page_list.setCurrentRow(1)
    assert '圖面沒有問題' in c.status_lbl.text()
    dxf_status.record_export(f, tmp_path / 'a.dxf', [])
    c.refresh_page_lights()
    assert '需重新匯出' not in _rows(c)[1] and '圖面沒有問題' not in c.status_lbl.text()


def test_live_budget_and_bad_source(diagram, tmp_path):  # noqa: F811
    from bridgerepair.ui import budget_panel as bp
    c = diagram.layout_composer
    f = _setup(c, tmp_path)
    panel = bp.BudgetPanel(project('北港'), [bp.BudgetBridge('k', '甲橋', f)], f.parent, tmp_path)
    hits = []
    panel.edited.connect(lambda: hits.append(1))
    c.list_source = lambda: panel.attached_table('k', '甲橋')                       # 副螢幕未存檔的修改也看得到
    panel.days_spin.setValue(11)
    c.refresh_list_pages()
    assert hits and any('11' in x for ln in c._list_table.lines for x in ln.cells) and c._list_table.digest() != drawing.table_for_folder(f, '甲橋').digest()
    panel.draw_chk.setChecked(False)
    c.refresh_list_pages()
    assert len(_rows(c)) == 1 and panel.attached_table('沒有', 'x') is None
    c.list_source = lambda: 1 / 0
    c.refresh_list_pages()
    assert len(_rows(c)) == 1
