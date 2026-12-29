"""v9.50：估算工期。"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest  # noqa: E402

from bridgerepair.core.budget import duration as du  # noqa: E402
from bridgerepair.core.budget import model as m  # noqa: E402

RC, UH = '混凝土剝落(鋼筋裸露)修補', 'UHPC混凝土剝落(鋼筋裸露)修補'


@pytest.mark.parametrize('vendor,access,normal,uhpc,days', [
    ('北港', 'CTR膠筏船', 0, 50, 13), ('北港', 'CTR膠筏船', 50, 0, 9), ('北港', 'CTR膠筏船', 25, 25, 11), ('北港', '橋檢車', 138, 0, 20), ('北港', '橋檢車', 50, 0, 8),
    ('斗六', '施工架', 50, 0, 18), ('斗六', '橋檢車', 57.6, 0, 24), ('斗六', '橋檢車', .5, 0, 3), ('斗六', '橋檢車', 0, 0, 0)])
def test_repair_days(vendor, access, normal, uhpc, days):
    assert du.estimate(du.Work(access, normal, uhpc), vendor, du.DEFAULTS[vendor]).repair == days


def test_total_and_notes():
    e = du.estimate(du.Work('施工架', 50, 0, 12, 1.5, 3), '斗六', du.DEFAULTS['斗六'])
    assert (e.repair, e.barrier, e.total, e.calendar) == (18, 10, 29.5, 37) and len(e.notes) == 1 and '護欄' in e.notes[0]
    assert '暫估' in du.estimate(du.Work('工作船', 5), '斗六', du.DEFAULTS['斗六']).notes[0]
    assert '2*工期' in du.estimate(du.Work('CTR膠筏船', 5), '北港', du.DEFAULTS['北港']).notes[0]


def test_work_from_rows():
    b = m.BridgeBudget(days=2, direct=[m.Row(RC, '2*5', '1', 'S1橋護欄'), m.Row('混凝土表面處理，水泥粉光處理', '10'), m.Row(RC, '4', '2', 'G1主梁'), m.Row(UH, '3*2'), m.Row('金屬橋欄杆，鋼管(三管)', '15.4', '3', '橋護欄')],
                       assumed=[m.Row('施工輔助設施，施工架，鋼管(含裝拆)，租用', '30')])
    w = du.work_of(b, '北港')
    assert (w.normal, w.uhpc, w.railing, w.barrier, w.access) == (4, 6, 10, 15.4, '施工架')
    b.work = {'access': '橋檢車', 'barrier': '壞', 'other': 2}
    w = du.work_of(b, '北港')
    assert (w.access, w.barrier, w.other) == ('橋檢車', 15.4, 2)
    only = du.work_of(m.BridgeBudget(direct=[m.Row(RC, '8', '1', '橋護欄')]), '北港')
    assert (only.normal, only.railing) == (8, 0)


def test_rates_keep_defaults_for_bad_values_and_round_trip(tmp_path):
    p = m.Project(title='115年度斗六等橋梁維修工程', work_rates={'斗六': {'施工架': {'rate': 5, 'setup': 0, 'least': 'x'}, '工作船': 3, 'uhpc': 0, 'barrier': 2}})
    assert du.vendor_of(p) == '斗六'
    m.save_project(tmp_path, p)
    r = du.rates_of(m.load_project(tmp_path), '斗六')
    assert r['施工架'] == {'setup': 0, 'rate': 5, 'least': 3} and r['工作船'] == du.DEFAULTS['斗六']['工作船'] and (r['uhpc'], r['barrier']) == (70, 2)
    assert m.Project.from_dict({}).work_rates == {} and m.BridgeBudget.from_dict({'work': 3}).work == {}


def test_dialog(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    from bridgerepair.ui import budget_panel as bp
    from bridgerepair.ui.duration_dialog import DurationDialog
    p, b = m.Project(title='北港'), m.BridgeBudget(direct=[m.Row(UH, '50', '1', '主梁')])
    dlg = DurationDialog('甲橋', b, p)
    assert dlg.estimate.total == 13 and '13 個工作天' in dlg.result.text()
    dlg.rate_spins['uhpc'].setValue(100)
    assert dlg.estimate.total == 9 and p.work_rates == {}               # 按下帶入前不動原資料
    dlg.vendor_box.setCurrentText('斗六')
    assert dlg.rate_spins['uhpc'].value() == 70
    dlg.vendor_box.setCurrentText('北港')
    dlg.other.setValue(1.5)
    dlg.accept()
    assert p.vendor == '北港' and p.work_rates == {'北港': {'uhpc': 100}} and b.work['other'] == 1.5 and dlg.estimate.total == 10.5
    dlg.reset_rates()
    assert dlg.estimate.total == 14.5
    folder = tmp_path / '01.甲橋'
    m.save_bridge(folder, m.BridgeBudget(direct=[m.Row(RC, '32')], assumed=[m.Row('旗手', '工期')]))
    panel = bp.BudgetPanel(m.Project(title='北港'), [bp.BudgetBridge('k', '甲橋', folder)], tmp_path, tmp_path)
    monkeypatch.setattr(bp.DurationDialog, 'exec', lambda self: self.accept() or 1)
    panel.estimate_btn.click()
    assert panel.days_spin.value() == panel.budget.days == 7 and panel.save() and m.load_bridge(folder).work.get('access') is None and panel.access_box.currentText() == 'CTR膠筏船'
