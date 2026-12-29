"""v11.20：職業安全衛生器材附在其中一座橋的維修一覽表下方。"""
from __future__ import annotations

import pytest

from bridgerepair.core import dxf_status, folders
from bridgerepair.core.budget import drawing
from bridgerepair.core.budget import model as m

from .test_v1000 import BOARDS, REPAIR, bridge, project


def _project(n=5, at='01.甲橋'):
    p = project('北港')
    p.safety.assumed = [m.Row(BOARDS[i % len(BOARDS)], str(i + 1)) for i in range(n)]
    p.safety_at = at
    return p


def _texts(doc, plan, page):
    ox, oy = plan.model_origin_of_page(page)
    return {e.dxf.text: e for e in doc.modelspace().query('TEXT') if ox <= e.dxf.insert.x <= ox + plan.sheet_width_m and oy <= e.dxf.insert.y <= oy + plan.sheet_height_m}


def test_only_the_chosen_bridge_carries_it(tmp_path):
    p, b = _project(), bridge(REPAIR)
    for name in ('01.甲橋', '02.乙橋'):
        folders.ensure(tmp_path / name)
        m.save_bridge(tmp_path / name, b)
    m.save_project(tmp_path, p)
    one, two = (drawing.table_for_folder(tmp_path / n, n) for n in ('01.甲橋', '02.乙橋'))
    assert [ln.cells[0:4:3] for ln in one.safety[:-1]] == [['', n] for n in BOARDS] and one.safety[-1].cells[1] == '1,500'
    assert one.safety_title == '第一次派工職業安全衛生器材' and not two.safety
    assert one.lines[-1].cells == two.lines[-1].cells                                # 不計入該橋合計
    p.safety.assumed = []
    plain = drawing.list_table('02.乙橋', b, p, '02.乙橋')
    assert plain.digest() == two.digest() != one.digest()
    for f in ('01.甲橋', '02.乙橋'):
        dxf_status.record_export(tmp_path / f, tmp_path / 'a.dxf', [])
    p = _project(4)
    m.save_project(tmp_path, p)                                                      # 器材改了：只有附的那座要重出
    assert dxf_status.check(tmp_path / '01.甲橋').list_only and dxf_status.check(tmp_path / '02.乙橋') is None


@pytest.mark.parametrize('lines,n,pages,own', [(1, 5, 1, False), (22, 5, 2, True), (1, 70, 4, True)])
def test_layout_below_notes_or_next_page(lines, n, pages, own):
    p = _project(n)
    b = bridge(*[m.Row(REPAIR.item, '1', str(i)) for i in range(lines)])
    t = drawing.list_table('甲橋', b, p, '01.甲橋')
    doc, plan, nums = drawing.preview_doc(t, 1, 1)
    if n < 10:
        assert len(nums) == pages
    assert drawing.table_page_count(plan, t) == len(nums)
    k = plan.k
    first = next(q for q in nums if f'{t.safety_title}：' in _texts(doc, plan, q))
    page = _texts(doc, plan, first)
    title = page[f'{t.safety_title}：'].dxf.insert.y
    if own:
        assert not any('維修一覽表' in s for s in page)
    else:
        note = min(e.dxf.insert.y for s, e in page.items() if '可完成' in s or '工期' in s)
        assert title < note - 0.6 * k
    for q in nums:                                                                   # 都在標題欄之上，且每列都有畫
        oy = plan.model_origin_of_page(q)[1]
        ys = [e.dxf.start.y for e in doc.modelspace().query('LINE') if oy <= e.dxf.start.y <= oy + plan.sheet_height_m]
        assert min(ys) >= oy + plan.title_bar_h_m
    got = [e.dxf.text for e in doc.modelspace().query('TEXT') if e.dxf.text in BOARDS or any(e.dxf.text.startswith(x[:12]) for x in BOARDS)]
    assert len(got) >= n


def test_old_file_and_round_trip():
    p = _project()
    raw = p.to_dict()
    assert m.Project.from_dict(raw).safety_at == '01.甲橋'
    raw.pop('safety_at'), raw.pop('safety_to')
    q = m.Project.from_dict(raw)
    assert (q.safety_to, q.safety_at) == ('auto', '')


def test_panel_picks_a_bridge(tmp_path):
    from PySide6.QtWidgets import QApplication

    from bridgerepair.ui import budget_panel as bp
    app = QApplication.instance() or QApplication([])
    bs = []
    for i, n in enumerate('甲乙丙', 1):
        f = tmp_path / f'0{i}.{n}橋'
        folders.ensure(f)
        if i > 1:
            m.save_bridge(f, bridge(REPAIR))
        bs.append(bp.BudgetBridge(n, f'{n}橋', f))
    panel = bp.BudgetPanel(_project(at=''), bs, tmp_path, tmp_path)
    panel._keep = app
    p, box = panel.project, panel.safety_box
    assert p.safety_at == '02.乙橋' and box.currentText() == '自動（乙橋）' and panel.dirty()          # 甲橋沒有工項
    assert panel.attached_table('乙', '乙橋').safety and not panel.attached_table('丙', '丙橋').safety
    hits = []
    panel.edited.connect(lambda: hits.append(1))
    box.setCurrentIndex(box.findData('03.丙橋'))
    panel._on_safety_box()
    assert p.safety_at == '03.丙橋' and hits and '不會出現在圖說' not in panel.warn_lbl.text()
    assert panel.save() and drawing.table_for_folder(bs[2].folder, '丙橋').safety and not drawing.table_for_folder(bs[1].folder, '乙橋').safety
    box.setCurrentIndex(box.findData('01.甲橋'))
    panel._on_safety_box()
    assert '不會出現在圖說' in panel.warn_lbl.text()
    box.setCurrentIndex(box.findData(''))
    panel._on_safety_box()
    assert p.safety_at == '' and '不會出現在圖說' not in panel.warn_lbl.text()
    box.setCurrentIndex(0)
    panel._on_safety_box()
    assert p.safety_at == '02.乙橋'
    panel.select('乙')
    panel.draw_chk.setChecked(False)                                                 # 取消附圖：自動改附下一座
    assert p.safety_at == '03.丙橋' and box.currentText() == '自動（丙橋）'
    panel.draw_chk.setChecked(True)
    assert p.safety_at == '03.丙橋'                                                   # 已選定的不再跳回
    hits.clear()
    panel.safety_table.add_blank()
    panel.safety_table.changed.emit()
    assert hits
