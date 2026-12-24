"""v6.60.001：平面圖直式／橫式切換後立即存檔，重開本橋時套用（上構與下構各自獨立）。"""
import pytest

from .test_v480 import sd  # noqa: F401

from bridgerepair.core import workspace
from bridgerepair.core.annotations import load_annotations_extras


@pytest.mark.parametrize('layer,key,other', [('upper', 'upper@3', 'lower'), ('lower', 'lower@3', 'upper')])
def test_direction_is_saved_without_editing_annotations(sd, tmp_path, layer, key, other):  # noqa: F811
    from bridgerepair.ui.section_diagram import TAB_PLAN

    def show(name):
        sd.plan_layer_box.setCurrentIndex(sd.plan_layer_box.findData(name))
    sd.set_annotations([], diagram_state={})
    sd.show_tab(TAB_PLAN)
    sd.span_box.setCurrentIndex(sd.span_box.findData(3))
    show(layer)
    sd.annotations_changed.connect(lambda items: workspace.save_bridge_annotations(tmp_path, items, diagram_state=sd.diagram_state()))
    sd.plan_rot_box.setCurrentIndex(sd.plan_rot_box.findData(270))
    state = load_annotations_extras(tmp_path)['diagram_state']
    assert state['plan_rotations'] == {key: 270}
    sd.set_annotations([], diagram_state={})                              # 換到沒有設定的橋：不殘留
    show(layer)
    assert sd.plan_canvas.rotation() == 0 and sd._plan_last_h == {}
    sd.set_annotations([], diagram_state=state)                           # 換回來
    sd.span_box.setCurrentIndex(sd.span_box.findData(3))
    show(layer)
    assert sd.plan_canvas.rotation() == 270 and sd._plan_rotation_of(key) == 270
    show(other)
    assert sd.plan_canvas.rotation() == 0
    show(layer)
    sd.plan_dir_btn.click()
    state = load_annotations_extras(tmp_path)['diagram_state']
    assert state['plan_rotations'][key] == 0
    sd.set_annotations([], diagram_state=state)
    show(layer)
    sd.plan_dir_btn.click()                                               # 重開後切回橫式仍是 270°
    assert sd.plan_canvas.rotation() == 270
