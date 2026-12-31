"""v6.20：標註與出圖排版的自動備份與還原。"""
import json
from datetime import datetime, timedelta

import pytest

from bridgerepair.core import folders, history, workspace
from bridgerepair.core import sheet_layout as sl
from bridgerepair.core import layout_catalog
from bridgerepair.core.annotations import DefectAnnotation, load_annotations


class Clock:
    now = 1000.0

    def monotonic(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(history, 'time', c)
    history._sessions.clear()
    return c


@pytest.fixture
def folder(tmp_path):
    return folders.ensure(tmp_path / '01.測試橋')


def _ann(n, x=1.0):
    return DefectAnnotation(id=f'a{n}', view='plan', x=x, y=1.0, width=1.0, height=1.0, target_no=f'No.{n}')


def _save(folder, *items, **state):
    workspace.save_bridge_annotations(folder, list(items), diagram_state=state)


def _plan():
    return layout_catalog.build_default_layout(full_width_m=9, span_length_m=20, span_count=1, scale=100)


def _counts(folder):
    return [v.annotation_count for v in history.versions(folder)]


def test_drag_keeps_one_version_per_interval(folder, clock):
    _save(folder, _ann(1))
    assert _counts(folder) == []                                # 原本沒有內容，不必備份
    for i in range(50):
        _save(folder, _ann(1, x=2 + i))
    assert len(history.versions(folder)) == 1
    assert history.versions(folder)[0].data[history.ANN]['items'][0]['x'] == 1.0
    clock.now += history.INTERVAL + 1
    _save(folder, _ann(1, x=99))
    assert [v.data[history.ANN]['items'][0]['x'] for v in history.versions(folder)] == [51.0, 1.0]


def test_view_state_only_is_not_backed_up(folder, clock):
    _save(folder, _ann(1))
    _save(folder, _ann(1), span_selection=2, plan_layer='upper')
    assert _counts(folder) == []


def test_delete_is_backed_up_immediately(folder, clock):
    _save(folder, _ann(1))
    _save(folder, _ann(1), _ann(2))                             # 開始修改：留下只有 1 筆的版本
    clock.now += history.MAJOR_GAP + 1
    _save(folder, _ann(1), _ann(2), _ann(3))
    _save(folder)                                               # 間隔內全部刪除，刪除前的 3 筆要留著
    assert _counts(folder) == [3, 1]


def test_auto_arrange_is_backed_up_immediately(folder, clock):
    plan = _plan()
    workspace.save_bridge_sheet_layout(folder, plan)
    plan.blocks[0].x += 1
    workspace.save_bridge_sheet_layout(folder, plan)
    clock.now += history.MAJOR_GAP + 1
    plan.blocks[0].x += 1
    workspace.save_bridge_sheet_layout(folder, plan)
    kept = plan.blocks[0].x
    for b in plan.blocks:
        b.x += 5
    workspace.save_bridge_sheet_layout(folder, plan)
    newest = history.versions(folder)[0].data[history.LAYOUT]
    assert newest['blocks'][0]['x'] == pytest.approx(kept) and len(history.versions(folder)) == 2


def test_old_versions_are_thinned_by_day(folder, monkeypatch):
    base = datetime(2026, 1, 20, 8, 0)

    class Fake(datetime):
        t = base

        @classmethod
        def now(cls, tz=None):
            return cls.t
    monkeypatch.setattr(history, 'datetime', Fake)
    n = 0
    for day in range(12):
        for hour in range(5):
            n += 1
            Fake.t = base + timedelta(days=day, hours=hour)
            history.keep(folder, {history.ANN: {'items': [_ann(1, x=n).to_cad_dict()]}})
    found = history.versions(folder)
    assert len(found) == history.KEEP_LATEST + history.KEEP_DAYS
    assert found[0].saved_at == Fake.t
    older = [v.saved_at for v in found[history.KEEP_LATEST:]]
    assert len({t.date() for t in older}) == len(older)


def test_restore_can_be_undone_and_parts_are_independent(folder, clock):
    plan = _plan()
    workspace.save_bridge_sheet_layout(folder, plan)
    _save(folder, _ann(1), _ann(2))
    clock.now += history.INTERVAL + 1
    _save(folder)
    plan.scale = 50
    workspace.save_bridge_sheet_layout(folder, plan)
    good = history.versions(folder)[0]
    diff = history.differences(history.read_current(folder), good.data)
    assert [s[:4] for s in diff[history.ANN]] == ['＋ 加回', '＋ 加回'] and diff[history.LAYOUT]
    assert history.restore(folder, good, [history.ANN]) == [history.ANN]
    assert [a.id for a in load_annotations(folder)] == ['a1', 'a2']
    assert workspace.load_sheet_layout(folder).scale == 50      # 未勾選的排版不動
    before = history.versions(folder)[0]
    assert before.annotation_count == 0
    history.restore(folder, before)
    assert load_annotations(folder) == []


def test_backup_failure_does_not_block_saving(folder, clock, monkeypatch):
    _save(folder, _ann(1))
    monkeypatch.setattr(history, 'keep', lambda *a: (_ for _ in ()).throw(OSError('磁碟已滿')))
    _save(folder, _ann(1), _ann(2))
    assert len(load_annotations(folder)) == 2


def test_damaged_backup_is_skipped(folder, clock):
    _save(folder, _ann(1))
    _save(folder, _ann(1), _ann(2))
    (folder / folders.BASIC / history.HISTORY_DIR / '20990101_000000_0.json').write_text('{壞掉', encoding='utf-8')
    assert _counts(folder) == [1]


def test_old_format_is_not_a_change(folder):
    new = _ann(1).to_cad_dict()
    old = {k: v for k, v in new.items() if k not in ('leader_h', 'leader_ok', 'location_auto')}
    a, b = ({history.ANN: {'items': [x]}} for x in (json.loads(json.dumps(new)), old))
    assert not history.differences(a, b)[history.ANN]
