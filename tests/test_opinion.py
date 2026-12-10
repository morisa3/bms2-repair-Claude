"""第 7 步檢測員意見：建議文字、合併、排除、標準文字（護岸與基礎合併一段）、淨高。"""
import unittest

from bridgefill.core.matching import Defect, Pair
from bridgefill.core.opinion import (TEMPLATES, absorb, apply_choices, blanks, choices, compose, compress, generate,
                                     heights, locations, unresolved)
from bridgefill.core.review import Review

_count = [0]


def make(component, remark, deru='2222', location='', prior_remark=None, kind='其他損傷'):
    _count[0] += 1
    fields = {'deterioration': kind, 'd_location': location, 'remark': remark, 'amount': '1', 'unit': '處',
              'd': deru[0], 'e': deru[1], 'r': deru[2], 'u': deru[3]}
    current = Defect('本期', (component, str(_count[0])), component, '', deru, kind, fields,
                     method_id=str(9000 + _count[0]))
    prior = None
    if prior_remark:
        prior = Defect('前期', (component, str(_count[0])), component, '', deru, kind,
                       dict(fields, remark=prior_remark), der_id=str(500 + _count[0]))
    return Pair('沿用' if prior else '新增', prior, current, confidence='高')


def texts(pairs, **header):
    return [(i.text, i.checked) for i in generate(pairs, Review().sync(pairs), header, {})]


class OpinionTests(unittest.TestCase):
    def test_suggestion_by_u_traffic_and_main_component(self):
        result = dict(texts([make('橋台', 'A1-下游 混凝土剝落鋼筋外露。(1處)', '3223'),
                             make('橋面板', 'S1-L 混凝土剝落鋼筋外露。(1處)', '3222'),
                             make('主梁', '1G1-0,13 混凝土剝落鋼筋外露。(1處)', '3322'),
                             make('橋台', 'A2 混凝土剝落鋼筋外露。(1處)', '3222')]))
        self.assertIn('A1橋台混凝土剝落鋼筋外露，建議一年內派工修復。', result)
        self.assertIn('S1橋面板、S1主梁混凝土剝落鋼筋外露，建議三年內派工修復。', result)   # 橋面、主構件 E3
        self.assertIn('A2橋台混凝土剝落鋼筋外露，建議持續追蹤。', result)

    def test_merge_compress_exclude_and_minor(self):
        result = texts([make('主梁', f'{n}G1-1 混凝土裂縫。(1處)', location=f'{n}G1') for n in (1, 2, 3)]
                       + [make('伸縮縫', 'A1 漏水。(9m)'), make('橋台基礎', 'A1 混凝土剝落。(1處)'),
                          make('橋台', 'A1 混凝土剝落。(1處)', '2222'), make('橋墩', 'P1 滲水及白華(1處)'),
                          make('橋墩', 'P2 滲水白華(1處)'), make('橋面板', 'S1 混凝土剝落。(1處)', '2221')])
        lines = dict(result)
        self.assertIn('S1~S3主梁混凝土裂縫，建議持續追蹤。', lines)
        self.assertFalse([t for t in lines if '漏水' in t and '伸縮縫' in t])               # 伸縮縫漏水不寫
        self.assertIn('P1、P2橋墩滲水白華，建議持續追蹤。', lines)
        self.assertFalse(lines['A1橋台混凝土剝落，建議持續追蹤。'])                       # 小面積 U2 預設不勾
        self.assertFalse([t for t in lines if t.startswith('S1橋面板')])                  # U1 不寫

    def test_river_and_foundation_share_one_suggestion(self):
        pairs = [make('河道', '上游 左岸護岸掏空。(10m)', '3323'),
                 make('橋墩基礎', 'P1 橋墩基礎裸露。(2m*3m*0.8m)', '3323', prior_remark='P1 橋墩基礎裸露。(2m*3m*0.5m)'),
                 make('橋台基礎', 'A1 橋台基礎掏空。(1處)', '3323'),
                 make('主梁', 'S1G1 混凝土裂縫。(1處)')]
        items = generate(pairs, Review().sync(pairs), {}, {})
        water = [i.text for i in items if i.checked and ('基礎' in i.text or '護岸' in i.text)]
        self.assertIn('合併', next(i.note for i in items if i.text == water[0]))
        self.assertEqual(len([i for i in items if i.kind == 'standard']), 5)          # 2、3 合併
        self.assertEqual(len(water), 1)
        text = water[0]
        self.assertTrue(text.startswith('本橋護岸發生掏空情形，位於上游左岸約【＿m】處；P1、A1基礎發生裸露、掏空情形'))
        self.assertIn('本期裸露深度為P1=0.8m、【A1本期深度】', text)
        self.assertIn('前期裸露深度為P1=0.5m', text)
        self.assertIn('P1有刷深之情況', text)
        self.assertEqual(text.count('建議'), 1)
        self.assertTrue(text.endswith('辦理詳細檢測／定期觀測河床變化】。'))
        self.assertFalse([i for i in items if i.kind == 'defect' and ('裸露' in i.text or '掏空' in i.text)])

    def test_choices_and_compose(self):
        pairs = [make('橋護欄', 'S1-L,R 護欄高度不足。(45m)*2')]
        items = generate(pairs, Review().sync(pairs), {'道路等級': '鄉道'}, {})
        text = compose(items, '橋下淨高：H=3m')
        self.assertTrue(text.startswith('1. 本橋道路等級屬鄉道，且現況【有／無】人行道，橋護欄高度不足110cm'))
        self.assertFalse([t for t in text.splitlines() if '護欄高度不足。' in t])   # 已由標準文字敘明
        options = choices(text)
        self.assertEqual(options['【加高／重作】'], ['加高', '重作'])
        done = apply_choices(text, {'【有／無】': '無', '【加高／重作】': '加高'})
        self.assertIn('現況無人行道', done)
        self.assertEqual(unresolved(done), [])
        self.assertTrue(done.endswith('橋下淨高：H=3m'))

    def test_six_standard_texts_always_listed(self):
        pairs = [make('主梁', 'S1G1 混凝土裂縫。(1處)')]
        items = generate(pairs, Review().sync(pairs), {}, {})
        standard = [i for i in items if i.kind == 'standard']
        self.assertEqual([i.text for i in standard], list(TEMPLATES))
        self.assertFalse(any(i.checked for i in standard))
        self.assertTrue(all('未偵測到' in i.note for i in standard))
        joint = generate([make('伸縮縫', 'A1 伸縮縫高低差。(1處)', '3333')], Review(), {}, {})[3]
        self.assertTrue(joint.checked)
        self.assertTrue(joint.text.startswith('本橋A1伸縮縫具高低落差'))

    def test_joint_locations_detected_or_offered(self):
        def joint(pairs, **header):
            return generate(pairs, Review().sync(pairs), header, {})[3].text
        self.assertTrue(joint([make('伸縮縫', 'A2 伸縮縫間隙異常。(1處)', '3333'), make('伸縮縫', 'A1 漏水。(9m)')])
                        .startswith('本橋A2伸縮縫間距過大'))                     # 有狀況的那一道
        self.assertTrue(joint([make('伸縮縫', 'P1 漏水。(9m)', '2221')]).startswith('本橋P1伸縮縫【'))   # 有缺失的伸縮縫
        self.assertTrue(joint([make('主梁', 'S1G1 裂縫。(1處)')], 總橋孔數='3')
                        .startswith('本橋【A1／A2／P1／P2】伸縮縫'))               # 依橋孔數給選項

    def test_other_uses_facility_category(self):
        pair = make('其他', 'S1-L,R 植生積土。(16m*0.2m)', '2122')
        pair.current.context = {'設施類別': '鋪面', '設施編號': '08'}
        lines = [t for t, _ in texts([pair])]
        self.assertIn('S1鋪面植生積土，建議三年內派工修復。', lines)
        self.assertEqual(pair.display, '其他（鋪面）')

    def test_blanks_fill_and_brackets_disappear(self):
        text = TEMPLATES[1]
        self.assertEqual(blanks(text), ['【＿m】'])
        done = apply_choices(text, {'【＿m】': '15m', '【護岸／護床工】': '護岸'})
        self.assertIn('本橋護岸發生', done)
        self.assertIn('約15m處', done)

    def test_manual_edits_survive_toggling(self):
        pairs = [make('主梁', 'S1G1 混凝土裂縫。(1處)'), make('橋台', 'A1 混凝土剝落鋼筋外露。(1處)')]
        items = generate(pairs, Review().sync(pairs), {}, {})
        text = compose(items, '梁下淨高：H=3m')
        lines = text.splitlines()
        lines[0] = '1. 手改的第一條'
        rest = absorb(items, '\n'.join(lines + ['3. 新增的一條']))
        self.assertEqual(rest, '梁下淨高：H=3m')
        defects = [i for i in items if i.checked]
        self.assertEqual(defects[0].custom, '手改的第一條')
        self.assertEqual(defects[-1].kind, 'manual')
        defects[1].checked = False                                        # 取消勾選：同步刪除，手改保留
        again = compose(items, rest)
        self.assertEqual(again, '1. 手改的第一條\n2. 新增的一條\n梁下淨高：H=3m')

    def test_heights_keep_current_then_prior(self):
        line = heights({'檢測員意見': 'P1=3.35', '總橋孔數': '3'}, {'檢測員意見': '橋下淨高：P1=3.85m、P2=5.15m'}, True)
        self.assertEqual(line, '梁下淨高：P1=3.35m、P2=5.15m')
        self.assertEqual(heights({'總橋孔數': '1'}, {}, False), '橋下淨高：H=【m】')

    def test_locations(self):
        pair = make('主梁', '1G1-0,13,26 混凝土剝落。(1處)')
        self.assertEqual(locations(Review().sync([pair]) and type('E', (), {'fields': pair.current.fields,
                                                                             'remark': pair.current.remark})()),
                         ['S1'])
        self.assertEqual(compress(['S1', 'S2', 'S3', 'P1', 'P3']), 'S1~S3、P1、P3')


if __name__ == '__main__':
    unittest.main()


class AbsorbDeleteTests(unittest.TestCase):
    def test_deleting_a_line_unchecks_that_item_and_renumbers(self):
        from bridgefill.core.opinion import numbering_ok
        pairs = [make('主梁', 'S1G1 混凝土裂縫。(1處)'), make('橋台', 'A1 混凝土剝落鋼筋外露。(1處)'),
                 make('橋面板', 'S2 滲水白華。(1處)')]
        items = generate(pairs, Review().sync(pairs), {}, {})
        text = compose(items, '梁下淨高：H=3m')
        lines = text.splitlines()
        self.assertEqual(len(lines), 4)
        first = [i for i in items if i.checked]
        kept = lines[:1] + lines[2:]                       # 在意見框刪掉第 2 條
        self.assertFalse(numbering_ok('\n'.join(kept)))
        absorb(items, '\n'.join(kept))
        checked = [i for i in items if i.checked]
        self.assertEqual(len(checked), len(first) - 1)
        self.assertNotIn(first[1], checked)                # 取消勾選的是刪掉的那一條，不是最後一條
        again = compose(items, '梁下淨高：H=3m')
        self.assertTrue(numbering_ok(again))
        self.assertEqual(len(again.splitlines()), len(lines) - 1)


class PlannedValuesTests(unittest.TestCase):
    def test_opinion_uses_values_to_be_filled(self):
        """本期網站備註空白（現場只填 DERU、類型）：意見用工作區將填寫的值，不必先送出、重掃。"""
        pair = make('橋台', '', prior_remark='A1 混凝土剝落鋼筋外露 (1處)')
        site_only = [i.text for i in generate([pair], Review().sync([pair]), {}, {}) if i.kind == 'defect']
        self.assertFalse(any('A1' in t for t in site_only))
        planned = lambda p: {'remark': 'A1 混凝土剝落鋼筋外露。(1處)', 'd_location': 'A1'}   # noqa: E731
        texts = [i.text for i in generate([pair], Review().sync([pair]), {}, {}, planned) if i.kind == 'defect']
        self.assertTrue(any(t.startswith('A1橋台混凝土剝落鋼筋外露') for t in texts), texts)


class CompactOpinionTests(unittest.TestCase):
    """v4.0 檢測員意見精簡版：U=2 且 E<3 省略位置、跨構件合併；U=2 且 E≧3（伸縮縫漏水除外）獨立人工判斷。"""

    def test_compact_merges_across_components_without_locations(self):
        from bridgefill.core.opinion import STYLE_COMPACT, choice_label
        pairs = [
            make('橫隔梁', '1D1-1 混凝土剝落鋼筋外露。(1處)', '3222'),
            make('橋面板', 'S1-L 混凝土剝落鋼筋外露。(1處)', '3222'),
            make('主梁', 'S1G1 混凝土剝落鋼筋外露。(1處)', '3222'),
            make('主梁', 'S1G2 混凝土裂縫。(1m)', '2222'),
            make('主梁', 'S3G1 混凝土裂縫。(1m)', '2222'),
            make('伸縮縫', 'A1 漏水。(9m)', '3422'),                        # E=4 但屬伸縮縫漏水，不計入
            make('橋台', 'A1 混凝土剝落鋼筋外露。(10m*2m)', '3322'),          # E=3 獨立出來人工判斷
            make('橋墩', 'P2 混凝土裂縫。(5m)', '3422'),                     # E=4 獨立出來人工判斷
        ]
        items = generate(pairs, Review().sync(pairs), {}, {}, style=STYLE_COMPACT)
        defect_texts = [i.text for i in items if i.kind == 'defect']
        review_e = [i for i in items if i.kind == 'review_e']

        self.assertIn('橫隔梁、橋面板、主梁混凝土剝落鋼筋外露，建議持續追蹤。', defect_texts)
        self.assertIn('主梁混凝土裂縫，建議持續追蹤。', defect_texts)
        self.assertFalse(any('漏水' in i.text and '伸縮縫' in i.text for i in items if i.kind != 'standard'))
        self.assertEqual(len(review_e), 2)
        self.assertTrue(all(i.checked for i in review_e))
        self.assertIn('E≧3', review_e[0].note)
        self.assertIn('A1', review_e[0].note)

        # 兩個 E≧3 條目各有獨立的待選項目，選一個不會影響另一個
        draft = compose(items, '梁下淨高：H=3m')
        opts = choices(draft)
        self.assertEqual(len(opts), 2)
        keys = list(opts)
        self.assertEqual(choice_label(keys[0]), '橋台混凝土剝落鋼筋外露')
        self.assertEqual(opts[keys[0]], ['持續追蹤', '三年內派工修復', '一年內派工修復'])
        done = apply_choices(draft, {keys[0]: '三年內派工修復', keys[1]: '持續追蹤'})
        self.assertIn('橋台混凝土剝落鋼筋外露，建議三年內派工修復。', done)
        self.assertIn('橋墩混凝土裂縫，建議持續追蹤。', done)
        self.assertEqual(unresolved(done), [])


class UnitBlankAndSteppedChoiceTests(unittest.TestCase):
    """v6.4.001：【＿m】填純數字自動保留單位 m，以及【…】待填區有段式捲動與單／雙欄自適應。"""

    def test_unit_blank_keeps_trailing_m_without_duplication(self):
        from bridgefill.core.opinion import TEMPLATES, blank_unit, format_blank_value

        self.assertEqual(blank_unit('【＿m】'), 'm')
        self.assertEqual(blank_unit('【周邊劣化情形描述】'), '')
        self.assertEqual(format_blank_value('【＿m】', '15'), '15m')
        self.assertEqual(format_blank_value('【＿m】', '15.5'), '15.5m')
        self.assertEqual(format_blank_value('【＿m】', '15m'), '15m')
        self.assertEqual(format_blank_value('【＿m】', '15M'), '15M')
        self.assertEqual(format_blank_value('【＿m】', '15公尺'), '15公尺')

        done = apply_choices(TEMPLATES[1], {'【＿m】': '20', '【護岸／護床工】': '護床工'})
        self.assertIn('本橋護床工發生', done)
        self.assertIn('約20m處', done)
        self.assertNotIn('20mm', done)

    def test_stepped_choice_scroll_and_responsive_columns(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QToolButton, QVBoxLayout, QWidget
        from bridgefill.core.opinion import OpinionItem, TEMPLATES
        from bridgefill.ui.opinion_mixin import OpinionMixin
        from bridgefill.ui.window_layout_mixin import _SteppedChoiceScrollArea

        app = QApplication.instance() or QApplication([])

        class _Host(OpinionMixin, QWidget):
            def __init__(self):
                super().__init__()
                self.pairs = []
                self.current_header = {'總橋孔數': '3'}
                self.opinion_items = [OpinionItem(TEMPLATES[1], 'standard', True)]
                self.opinion_values = {}
                self.height_line = ''
                self.opinion_loading = False
                lay = QVBoxLayout(self)
                self.choice_card = QFrame()
                cc = QVBoxLayout(self.choice_card)
                self.choice_heading = QLabel('')
                self.choice_toggle_btn = QToolButton()
                self.choice_toggle_btn.setCheckable(True)
                self.choice_toggle_btn.setChecked(True)
                cc.addWidget(self.choice_heading)
                self.choice_box = QWidget()
                self.choice_form = QGridLayout(self.choice_box)
                self.choice_form.setContentsMargins(4, 3, 4, 3)
                self.choice_form.setHorizontalSpacing(8)
                self.choice_form.setVerticalSpacing(6)
                self.choice_scroll = _SteppedChoiceScrollArea()
                self.choice_scroll.setWidget(self.choice_box)
                cc.addWidget(self.choice_scroll)
                self.opinion_edit = QPlainTextEdit()
                self.opinion_status = QLabel()
                lay.addWidget(self.choice_card)
                lay.addWidget(self.opinion_edit)

            def save_opinion(self):
                pass

        host = _Host()
        host.resize(460, 420)
        host.show()
        app.processEvents()
        host.recompose(panel=True)
        app.processEvents()

        # 窄螢幕自動採單欄，且【＿m】輸入 12 會即時輸出「約12m處」
        self.assertEqual(host._choice_cols, 1)
        self.assertIsInstance(host.opinion_inputs['【＿m】'], QLineEdit)
        host.opinion_inputs['【＿m】'].setText('12')
        self.assertIn('約12m處', host.opinion_edit.toPlainText())

        # 有段式捲動：滾輪向下 1 格精準前進一個 row_step（34px）
        sb = host.choice_scroll.verticalScrollBar()
        self.assertGreater(sb.maximum(), 0)
        self.assertEqual(sb.singleStep(), 34)
        ev = QWheelEvent(
            QPointF(10, 10), QPointF(10, 10),
            host.choice_scroll.rect().topLeft(),
            host.choice_scroll.rect().topLeft() - host.choice_scroll.rect().topLeft() + type(host.choice_scroll.rect().topLeft())(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        host.choice_scroll.wheelEvent(ev)
        self.assertEqual(sb.value(), 34)

        # 寬螢幕自動展開為雙欄
        host.resize(760, 420)
        app.processEvents()
        host.fill_choice_panel()
        self.assertEqual(host._choice_cols, 2)
        host.deleteLater()
