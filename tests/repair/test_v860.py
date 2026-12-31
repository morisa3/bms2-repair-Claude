"""v8.60：每張標準圖框 dwg 的座數，S-7 回到第 1 欄。"""
from __future__ import annotations

import re

import pytest

from bridgerepair.core import cad_export, sheet_layout as sl
from bridgerepair.core import layout_catalog

from .test_v480 import BRIDGE


def test_slots():
    slot, at = cad_export.frame_slot, cad_export.frame_insert_point
    assert [slot(n, 6) for n in (1, 6, 7, 12, 13)] == [(1, 1), (1, 6), (2, 1), (2, 6), (3, 1)]
    assert at(7, 6) == at(1) and at(12, 6) == at(6) and at(7) == at(7, 0) != at(1)
    assert cad_export.frame_slot_text(8, 6) == '第 2 張圖（S-7～S-12）的第 2 欄' and cad_export.frame_slot_text(8) == '第 8 欄'


def test_script_uses_first_column_and_keeps_the_number(tmp_path):
    lay = layout_catalog.build_default_layout(full_width_m=9, span_length_m=20)
    lay.page_count = 2

    def run(no, per):
        res = cad_export.export_zwcad_package(None, '橋', BRIDGE, export_dir=tmp_path / f'{no}_{per}', layout_plan=lay, sheet_no=no, sheets_per_dwg=per)
        text = res.template_scr_path.read_bytes().decode('cp950')
        return res, text, re.findall(r'ssget "_C" (\(list [^)]*\) \(list [^)]*\))', text)
    r7, t7, clear7 = run(7, 6)
    _r1, _t1, clear1 = run(1, 6)
    _r, t_old, clear_old = run(7, 0)
    x, y = cad_export.frame_insert_point(1)
    assert f'{x:.4f},{y:.4f}' in t7.split() and f'{x:.4f},{y:.4f}' not in t_old.split()
    assert clear7 == clear1 != clear_old and len(clear7) == 4       # 圖名、圖號的清除位置跟著回到第 1 欄
    import ezdxf
    texts = {e.dxf.text for e in ezdxf.readfile(r7.dxf_path).modelspace().query('TEXT')}
    assert {'S-7', 'S-7a'} <= texts and 'S-1' not in texts
    assert '第 2 張圖（S-7～S-12）的第 1 欄' in r7.readme_path.read_text(encoding='utf-8')


def test_dialog_shows_slot_and_saves_setting(monkeypatch):
    pytest.importorskip('PySide6.QtWidgets')
    from types import SimpleNamespace

    from PySide6.QtWidgets import QApplication, QDialog, QLabel, QSpinBox, QWidget

    from bridgerepair.ui.cad_export_actions import CadExportActionsMixin
    from bridgerepair.ui.settings import Settings
    QApplication.instance() or QApplication([])
    saved, ran = [], []
    monkeypatch.setattr(Settings, 'save', lambda self, *a, **k: saved.append(self.sheets_per_dwg))

    class Win(CadExportActionsMixin, QWidget):
        current, data, settings = SimpleNamespace(name='橋'), None, Settings()
        overview_panel = SimpleNamespace(section_diagram=SimpleNamespace(sheet_layout=lambda: None))

        def _run_zwcad_export(self, **kw):
            ran.append(kw['sheet_no'])

    def run(dlg):
        no, per = dlg.findChildren(QSpinBox)
        slot = next(w for w in dlg.findChildren(QLabel) if '會插入' in w.text())
        assert per.value() == 6
        no.setValue(7)
        assert slot.text() == 'S-7 會插入第 2 張圖（S-7～S-12）的第 1 欄'
        per.setValue(0)
        assert slot.text() == 'S-7 會插入第 7 欄'
        return 1
    monkeypatch.setattr(QDialog, 'exec', run)
    Win().export_zwcad_dialog()
    assert saved == [0] and ran == [7]
