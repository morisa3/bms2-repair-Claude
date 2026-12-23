"""標註、排版與製圖狀態的保存，以及 ZWCAD／AutoCAD 素材包匯出（由 main_window.py 拆出）。"""
from __future__ import annotations


from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox, QSpinBox, QVBoxLayout,
)

from bridgefill.ui import theme

from ..core import folders, workspace
from .wheel_guard import WheelSafeCombo, install_wheel_guard
from .site_build_actions import name_variants  # noqa: F401


class CadExportActionsMixin:
    """RepairWindow 的保存與 CAD 匯出功能；目前橋梁、工作資料夾與總覽面板由 RepairWindow 提供。"""

    # ================================================================ 離線：重新整理資料
    def save_bridge_annotations(self, items: list):
        """即時將缺失位置標註（鋼筋外露修補 m²）寫入 01.brigdeFEdata\\annotations.json 並同步更新 cad.json。"""
        if self.current is None:
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        ref_w = float(self.overview_panel._section_model.full_width or 0.0)
        flow_dir = self.overview_panel.section_diagram.flow_direction()
        flow_dir_up = self.overview_panel.section_diagram.flow_direction_upper()
        flow_dir_lo = self.overview_panel.section_diagram.flow_direction_lower()
        flow_off = self.overview_panel.section_diagram.flow_offset_rel()
        ext_lines = self.overview_panel.section_diagram.extension_lines()
        dstate = self.overview_panel.section_diagram.diagram_state()
        workspace.save_bridge_annotations(
            folder, items, ref_width_m=ref_w,
            flow_direction=flow_dir,
            flow_direction_upper=flow_dir_up,
            flow_direction_lower=flow_dir_lo,
            flow_offset_rel=flow_off,
            extension_lines=ext_lines, diagram_state=dstate,
        )
        if self.data is not None:
            self.data.annotations = list(items)
            self.data.flow_direction = flow_dir
            self.data.flow_direction_upper = flow_dir_up
            self.data.flow_direction_lower = flow_dir_lo
            self.data.flow_offset_rel = flow_off
            self.data.diagram_state = dict(dstate)
            self.data.extension_lines = list(ext_lines)
            merged_vals = dict(self.current.values)
            for k, v in self.overview_panel.current_form_values().items():
                if v:
                    merged_vals[k] = v
            workspace.save_cad(
                self.data,
                f'{self.current.sheet}/{self.current.label}',
                excel_values=merged_vals,
                defect_annotations=items,
            )

    def regenerate_cad(self):
        if not self.data or not self.current:
            QMessageBox.information(self, 'cad.json', '這座橋尚未建檔。')
            return
        merged_vals = dict(self.current.values)
        for k, v in self.overview_panel.current_form_values().items():
            if v:
                merged_vals[k] = v
        anns = self.overview_panel.section_diagram.annotations()
        path = workspace.save_cad(self.data, f'{self.current.sheet}/{self.current.label}',
                                  excel_values=merged_vals, defect_annotations=anns)
        self.log(f'已更新 {path}')
        theme.show_toast(self, '✓ 已更新 cad.json', kind='info')

    def save_bridge_sheet_layout(self, plan):
        """即時將出圖排版配置寫入 01.brigdeFEdata\\sheet_layout.json。"""
        if self.current is None or plan is None:
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        workspace.save_bridge_sheet_layout(folder, plan)
        if self.data is not None:
            self.data.sheet_layout = plan

    def save_bridge_diagram_state(self):
        """手動儲存本橋目前的製圖區按鈕狀態（橫向90°、圖層、跨號、護欄等）、標註、水流與排版設定。"""
        if self.current is None:
            return
        anns = self.overview_panel.section_diagram.annotations()
        self.save_bridge_annotations(anns)
        plan = self.overview_panel.section_diagram.sheet_layout()
        if plan is not None:
            self.save_bridge_sheet_layout(plan)
        self.log(f'{self.current.label}：已儲存目前製圖區狀態、標註與排版設定')
        theme.show_toast(self, f'✓ 已儲存「{self.current.name}」目前製圖區設定與標註', kind='success', ms=2500)

    def _run_zwcad_export(
        self,
        *,
        scale: int,
        include_location: bool = True,
        include_photos: bool = True,
        open_folder: bool = True,
        layout_plan=None,
        sheet_no: int | None = None,
    ):
        if self.current is None:
            return
        from ..core import cad_export

        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            QMessageBox.warning(self, '匯出 ZWCAD', '無法建立本橋工作資料夾。')
            return
        merged_vals = dict(self.current.values)
        for k, v in self.overview_panel.current_form_values().items():
            if v:
                merged_vals[k] = v
        anns = self.overview_panel.section_diagram.annotations()
        flow_dir = self.overview_panel.section_diagram.flow_direction()
        flow_dir_up = self.overview_panel.section_diagram.flow_direction_upper()
        flow_dir_lo = self.overview_panel.section_diagram.flow_direction_lower()
        flow_off = self.overview_panel.section_diagram.flow_offset_rel()
        ext_lines = self.overview_panel.section_diagram.extension_lines()
        # 有設定維修資料夾時匯出到 {維修資料夾}\cad_export（DXF 圖片連結隨成果一起保存）
        export_dir = (self.data.cad_export_dir() if self.data is not None
                      else folder / folders.BASIC / cad_export.EXPORT_SUBDIR)
        try:
            res = cad_export.export_zwcad_package(
                self.data,
                self.current.name,
                merged_vals,
                export_dir=export_dir,
                scale=scale,
                annotations=anns,
                flow_direction=flow_dir,
                flow_direction_upper=flow_dir_up,
                flow_direction_lower=flow_dir_lo,
                flow_offset_rel=flow_off,
                flow_plans=self.overview_panel.section_diagram.plan_flows(),
                extension_lines=ext_lines,
                include_location=include_location,
                include_photos=include_photos,
                layout_plan=layout_plan,
                sheet_no=sheet_no,
            )
        except Exception as err:
            QMessageBox.warning(self, '匯出 ZWCAD 失敗', str(err))
            return
        for name, issues in (res.photo_issues or {}).items():
            self.log(f'⚠ 照片 {name}：{"、".join(issues)}（出圖副本已自動修正；可在 05.otherPic 按「📐 統一出圖格式」修正原檔）')

        self.log(
            f'{self.current.label}：已匯出 ZWCAD 素材包（1:{res.scale}，{res.page_count} 頁，圖框欄位 S-{res.sheet_no}，'
            f'標註 {res.annotation_count} 處、照片 {res.photo_count} 張）→ {res.export_dir}'
        )
        theme.show_toast(
            self,
            f'✓ 已匯出 ZWCAD（1:{res.scale}・{res.page_count} 頁・標註 {res.annotation_count} 處・照片 {res.photo_count} 張）',
            kind='success',
            ms=3500,
        )
        if open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(res.export_dir)))

    def export_zwcad_with_layout(self, plan):
        """從「出圖排版預覽」一鍵依所見圖框與座標匯出 ZWCAD / AutoCAD .dxf 與 .scr。"""
        if self.current is None or plan is None:
            return
        self.save_bridge_sheet_layout(plan)
        self._run_zwcad_export(scale=int(plan.scale or 100), layout_plan=plan, open_folder=True)

    def export_zwcad_dialog(self):
        """開啟 ZWCAD 標準版匯出設定對話框（選比例 1:50/1:100/1:200），匯出 .dxf 與 .scr 腳本。"""
        if self.current is None:
            return

        cur_plan = self.overview_panel.section_diagram.sheet_layout()
        dlg = QDialog(self)
        dlg.setWindowTitle(f'匯出 ZWCAD 標準版／AutoCAD 素材包 — {self.current.name}')
        dlg.resize(470, 270)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        tip = QLabel(
            '將依貴公司標準圖框（79.4×55.4m @ 1:100）與圖層（1/2/3/4/TEXT/DIM/0）匯出\n'
            '1:1 向量 .dxf（已含照片與位置圖、標楷體）與插入標準圖框 dwg 用的 .scr 腳本。'
        )
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#475569;')
        lay.addWidget(tip)

        form = QFormLayout()
        scale_box = WheelSafeCombo()
        scale_box.addItem('1 : 50（小橋／細節強調）', 50)
        scale_box.addItem('1 : 100（最常用標準比例）', 100)
        scale_box.addItem('1 : 200（大跨／長橋）', 200)
        sc_idx = scale_box.findData(cur_plan.scale if cur_plan else 100)
        scale_box.setCurrentIndex(sc_idx if sc_idx >= 0 else 1)
        form.addRow('文字與圖框比例：', scale_box)

        from ..core import cad_export as _cx
        sheet_box = QSpinBox()
        sheet_box.setRange(1, 99)
        sheet_box.setPrefix('S-')
        cur_folder = self.data.folder if self.data is not None else None
        sheet_box.setValue(_cx.default_sheet_no(cur_folder))
        sheet_box.setToolTip('插入標準圖框 dwg 時放在第幾欄（S-1、S-2…；預設依橋梁資料夾編號）。同一欄往下自動接 S-na、S-nb…')
        form.addRow('標準圖框欄位：', sheet_box)

        chk_loc = QCheckBox('包含位置圖框、GPS 座標與指北針（位置圖.png 直接放進 DXF）')
        chk_loc.setChecked(True)
        chk_photos = QCheckBox('包含 05.otherPic 照片與底線標題（照片直接放進 DXF，依框等比置中）')
        chk_photos.setChecked(True)
        chk_open = QCheckBox('匯出完成後自動開啟 cad_export 資料夾')
        chk_open.setChecked(True)
        for chk in (chk_loc, chk_photos, chk_open):
            form.addRow('', chk)
        lay.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('🚀 立即匯出')
        theme.primary(btns.button(QDialogButtonBox.StandardButton.Ok))
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        install_wheel_guard(dlg)

        if not dlg.exec():
            return

        chosen_scale = int(scale_box.currentData() or 100)
        use_plan = cur_plan if (cur_plan is not None and cur_plan.blocks) else None
        if use_plan is not None and use_plan.scale != chosen_scale:      # 換比例也只出已勾選的圖面
            use_plan = self.overview_panel.section_diagram.layout_composer.plan_at_scale(chosen_scale)
        self._run_zwcad_export(
            scale=chosen_scale,
            include_location=chk_loc.isChecked(),
            include_photos=chk_photos.isChecked(),
            open_folder=chk_open.isChecked(),
            layout_plan=use_plan,
            sheet_no=int(sheet_box.value()),
        )
