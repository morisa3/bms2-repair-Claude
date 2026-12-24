"""v6.90：缺失樣態與維修工法存於獨立檔案，舊設定自動移轉，可匯出／匯入。"""
from __future__ import annotations

import json

import pytest

from .test_v680 import PEEL, _dialog, _forget

from bridgerepair.core import annotations as an
from bridgerepair.core import repair_type_store as store


@pytest.fixture(autouse=True)
def clean():
    _forget()
    yield
    _forget()


def _load(st):
    from bridgerepair.ui.repair_type_dialog import load_repair_options
    return load_repair_options(st)


def test_old_settings_move_to_own_file_once(tmp_path, monkeypatch):
    from bridgerepair.ui.settings import Settings
    path = tmp_path / 's.json'
    real = Settings.save
    monkeypatch.setattr(Settings, 'save', lambda self, p=path: real(self, p))
    st = Settings(repair_types=[PEEL], method_options={'塗裝剝落': ['重新塗裝'], an.REPAIR_TYPE_CRACK: ['灌注']})
    st.save()
    assert _load(st) == ''
    assert store.read_options(store.OPTIONS_FILE) == ([PEEL], {}, {'塗裝剝落': ['重新塗裝'], an.REPAIR_TYPE_CRACK: ['灌注']})
    kept = Settings.load(path)
    assert (kept.repair_types, kept.deterioration_options, kept.method_options) == ([], {}, {})
    _forget()
    assert _load(Settings(method_options={an.REPAIR_TYPE_CRACK: ['舊']})) == ''          # 已有獨立檔案：以它為準
    assert an.default_method(an.REPAIR_TYPE_CRACK) == '灌注' and an.default_method('塗裝剝落') == '重新塗裝'


def test_nothing_to_move_creates_no_file():
    from bridgerepair.ui.settings import Settings
    assert _load(Settings()) == '' and not store.OPTIONS_FILE.exists()


def test_broken_file_is_reported_and_kept():
    from bridgerepair.ui.repair_type_dialog import save_repair_options
    from bridgerepair.ui.settings import Settings
    store.OPTIONS_FILE.write_text('{壞', encoding='utf-8')
    assert '無法讀取' in _load(Settings())
    assert store.OPTIONS_FILE.read_text(encoding='utf-8') == '{壞'
    save_repair_options([PEEL], {}, {})
    assert store.read_options(store.OPTIONS_FILE)[0] == [PEEL]
    assert store.OPTIONS_FILE.with_name('repair_types.損壞.json').read_text(encoding='utf-8') == '{壞'


def test_export_then_import_merges(tmp_path):
    an.set_user_repair_options([PEEL], {'塗裝剝落': ['鋼構塗裝剝落']}, {'塗裝剝落': ['重新塗裝'], an.REPAIR_TYPE_CRACK: ['灌注']})
    f = tmp_path / 'x.json'
    store.write_options(f, *_dialog().result_options())
    _forget()
    an.set_user_repair_options([{'key': 'K1', 'name': '塗裝剝落', 'unit': 'm'}, {'key': '支承鏽蝕', 'name': '支承鏽蝕', 'unit': '處'}],
                               {an.REPAIR_TYPE_VEG: ['雜草']}, {})
    d = _dialog()
    assert d.import_file(f) == (0, 2)                               # 同名的自訂樣態與裂縫工法更新
    types, dets, meths = d.result_options()
    assert types == [{'key': 'K1', 'name': '塗裝剝落', 'unit': 'm2'}, {'key': '支承鏽蝕', 'name': '支承鏽蝕', 'unit': '處'}]
    assert dets == {an.REPAIR_TYPE_VEG: ['雜草'], 'K1': ['鋼構塗裝剝落']} and meths == {'K1': ['重新塗裝'], an.REPAIR_TYPE_CRACK: ['灌注']}
    assert not store.OPTIONS_FILE.exists()                          # 按儲存前不寫入
    _forget()
    assert _dialog().import_file(f) == (1, 1)


@pytest.mark.parametrize('text', ['[]', '{"a": 1}', '壞', '{"repair_types": [], "method_options": []}'])
def test_import_rejects_other_files(tmp_path, text):
    f = tmp_path / 'x.json'
    f.write_text(text, encoding='utf-8')
    d = _dialog()
    before = d.result_options()
    with pytest.raises(ValueError):
        d.import_file(f)
    assert d.result_options() == before


def test_file_is_plain_json():
    store.save_options([PEEL], {}, {})
    assert json.loads(store.OPTIONS_FILE.read_text(encoding='utf-8'))['repair_types'] == [PEEL]
