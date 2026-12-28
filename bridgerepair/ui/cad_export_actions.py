"""標註、排版與製圖狀態的保存，以及 ZWCAD／AutoCAD 素材包匯出（由 main_window.py 拆出）。"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QMessageBox, QProgressDialog, QSpinBox,
    QVBoxLayout,
)

from bridgefill.ui import theme

from ..core import folders, workspace
from ..core.layout_owner import find_foreign, owner_key
from ..core.sheet_layout import load_sheet_layout
from .batch_export_dialog import FAIL, OK, WARN, BatchExportDialog, BatchResultDialog, BatchRow
from .batch_export_dialog import summary as batch_summary
from .wheel_guard import WheelSafeCombo, install_wheel_guard
from .site_build_actions import name_variants  # noqa: F401


class CadExportActionsMixin:
    """RepairWindow 的保存與 CAD 匯出功能；目前橋梁、工作資料夾與總覽面板由 RepairWindow 提供。"""

    # ================================================================ 離線：重新整理資料
    def save_bridge_annotations(self, items: list):
        """即時將缺失位置標註（鋼筋外露修補 m²）寫入 01.brigdeFEdata\\annotations.json 並同步更新 cad.json。"""
        if self.current is None or self._loading_bridge:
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
        self.schedule_dxf_check()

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
        self.schedule_dxf_check()
        theme.show_toast(self, '✓ 已更新 cad.json', kind='info')

    def save_bridge_sheet_layout(self, plan):
        """即時將出圖排版配置寫入 01.brigdeFEdata\\sheet_layout.json。"""
        if self.current is None or plan is None or self._loading_bridge:
            return
        composer = self.overview_panel.section_diagram.layout_composer
        if plan is composer.plan() and composer.owner() not in ('', owner_key(self.current.sheet, self.current.name)):
            self.log(f'⚠ 未存檔：畫面上的排版屬於「{composer.owner()}」，不是目前的「{self.current.name}」')
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        workspace.save_bridge_sheet_layout(folder, plan)
        if self.data is not None:
            self.data.sheet_layout = plan
        self.schedule_dxf_check()

    def _backup_layout(self) -> bool:
        """清除混入內容或重設排版前，把目前的標註與排版留成一份舊版；備份不成就不動。"""
        from ..core import history
        if self.current is None or self.data is None:
            return False
        try:
            history.keep(self.data.folder, history.read_current(self.data.folder))
        except OSError as err:
            QMessageBox.warning(self, '出圖排版', f'無法備份目前的排版，未做任何變更：{err}')
            return False
        return True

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

    def restore_history_dialog(self):
        """還原標註／出圖排版的先前版本（修改前自動備份，見 core/history.py）。"""
        from ..core import history
        from .history_dialog import HistoryDialog
        panel = self.overview_panel
        folder = self.data.folder if self.data is not None else self.folder_of(self.current) if self.current else None
        if folder is None:
            QMessageBox.information(self, '還原先前版本', '這座橋尚未建檔，沒有可還原的版本。')
            return
        dlg = HistoryDialog(folder, self.current.name, panel.section_diagram.window())
        if not dlg.exec():
            return
        # 還原後會重新載入本橋：表單有未儲存的修改時先詢問
        if not panel._confirm_discard_if_dirty():
            return
        version, parts = dlg.version(), dlg.parts()
        try:
            done = history.restore(folder, version, parts)
        except OSError as err:
            QMessageBox.warning(self, '還原先前版本', f'無法還原：{err}')
            self.show_bridge()
            return
        self.show_bridge()
        self.save_bridge_annotations(panel.section_diagram.annotations())      # 同步 cad.json 的標註
        names = '、'.join({history.ANN: '標註', history.LAYOUT: '出圖排版'}[p] for p in done)
        self.log(f'{self.current.label}：已還原 {version.saved_at:%Y-%m-%d %H:%M:%S} 的{names}')
        theme.show_toast(self, f'✓ 已還原{names}（還原前的內容也已備份）', kind='success')

    # ------------------------------------------------------------ DXF 需重新匯出提醒
    def schedule_dxf_check(self, all_bridges: bool = False):
        """稍後在背景檢查 DXF 是否需重新匯出（連續編輯只檢查一次；預設只查目前橋梁）。"""
        self._dxf_check_all = self._dxf_check_all or all_bridges
        self._dxf_timer.start()

    def _start_dxf_check(self):
        if self._dxf_checking:                  # 上一次還沒完成（網路磁碟較慢）：稍後再查
            self._dxf_timer.start()
            return
        targets = list(self.bridges) if self._dxf_check_all else [self.current] if self.current else []
        self._dxf_check_all = False
        jobs = [(b.key, self.folder_of(b)) for b in targets]
        owners = {b.key: owner_key(b.sheet, b.name) for b in self.bridges} if len(targets) > 1 else {}
        if not jobs:
            return
        self._dxf_checking = True
        threading.Thread(target=self._run_dxf_check, args=(jobs, owners), daemon=True).start()

    def _run_dxf_check(self, jobs: list, owners: dict):
        from ..core import dxf_status
        out, foreign = {}, []
        for key, folder in jobs:
            try:
                out[key] = dxf_status.check(folder)
            except Exception:  # noqa: BLE001  單座橋資料異常不影響其他橋
                out[key] = None
            try:
                if owners and folder is not None and (plan := load_sheet_layout(folder)) is not None:
                    spans = dxf_status.saved_span_count(folder)
                    if find_foreign(plan, owners[key], owners.values(), spans) is not None:
                        foreign.append(owners[key].split('｜')[-1])
            except Exception:  # noqa: BLE001
                pass
        try:
            self.dxf_status_ready.emit(out)
            if owners:
                self.foreign_layouts_ready.emit(foreign)
        except RuntimeError:                    # 檢查途中視窗已關閉
            pass

    def _on_foreign_layouts(self, names: list):
        if names and names != self._foreign_names:
            self.log(f'⚠ {len(names)} 座橋的出圖排版可能混入別座橋的內容，請到該橋的「出圖排版預覽」處理：{"、".join(names)}')
        self._foreign_names = names

    def _on_dxf_status(self, status: dict):
        self._dxf_checking = False
        self.overview_panel.set_dxf_status(status)
        self._sync_dxf_button()

    def _sync_dxf_button(self):
        st = self.overview_panel.dxf_status_of(self.current)
        self.dxf_btn.setVisible(st is not None)
        if st is not None:
            self.dxf_btn.setText('⚠ DXF 需重新匯出' if st.stale else 'DXF 待確認')
            self.dxf_btn.setToolTip(f'{st.reason}\n點一下開啟匯出視窗')

    def _clean_stale_images(self):
        """CAD 占用而刪不掉的舊照片：每分鐘再試一次，關閉圖檔後自動清除。"""
        from ..core.cad.package import remove_files
        left = remove_files(self._stale_images)
        if self._stale_images and not left:
            self.log('cad_export 的舊照片已清除完成')
        self._stale_images = left
        if left:
            self._stale_timer.start()

    def _track_stale_images(self, paths: list):
        if not hasattr(self, '_stale_timer'):
            self._stale_images: list = []
            self._stale_timer = QTimer(self)
            self._stale_timer.setSingleShot(True)
            self._stale_timer.setInterval(60_000)
            self._stale_timer.timeout.connect(self._clean_stale_images)
        self._stale_images = list(dict.fromkeys([*self._stale_images, *paths]))
        if paths:
            self.log(f'⚠ {len(paths)} 張舊照片被占用（圖檔可能在 CAD 開啟中），關閉後會自動清除')
            self._stale_timer.start()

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
        """匯出目前橋梁並顯示結果。"""
        if self.current is None:
            return
        try:
            res = self._export_current(scale=scale, include_location=include_location, include_photos=include_photos,
                                       layout_plan=layout_plan, sheet_no=sheet_no)
        except Exception as err:
            QMessageBox.warning(self, '匯出 ZWCAD 失敗', str(err))
            return
        busy = f'\n{len(res.stale_images)} 張舊照片被 CAD 占用，關閉圖檔後自動清除' if res.stale_images else ''
        theme.show_toast(
            self,
            f'✓ 已匯出 ZWCAD（1:{res.scale}・{res.page_count} 頁・標註 {res.annotation_count} 處・照片 {res.photo_count} 張）{busy}',
            kind='success',
            ms=6000 if busy else 3500,
        )
        if open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(res.export_dir)))

    def _confirm_export(self, *, scale: int, layout_plan, include_location: bool = True, include_photos: bool = True) -> bool:
        """匯出前檢查：有混入別座橋的內容、漏畫的缺失、超框、跨圖面重疊或未儲存的基本資料時列出，由使用者決定是否繼續。"""
        from ..core import cad_export
        from .export_check_dialog import ExportCheckDialog, build_report
        sd = self.overview_panel.section_diagram
        vals = {**self.current.values, **{k: v for k, v in self.overview_panel.current_form_values().items() if v}}
        anns = sd.annotations()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            doc, active = cad_export.build_preview_dxf_doc(
                self.data, self.current.name, vals, scale=scale, annotations=anns,
                flow_direction=sd.flow_direction(), flow_direction_upper=sd.flow_direction_upper(),
                flow_direction_lower=sd.flow_direction_lower(), flow_offset_rel=sd.flow_offset_rel(), flow_plans=sd.plan_flows(),
                extension_lines=sd.extension_lines(), include_location=include_location, include_photos=include_photos, layout_plan=layout_plan)
            report = build_report(anns, layout_plan, doc, active, unsaved=bool(self.overview_panel._dirty),
                                  ref_width_of=sd._ref_width_for_view)
            report.photos = sd.layout_composer.unsure_photos() if include_photos else []
            foreign = sd.layout_composer.foreign() if layout_plan is not None else None
            report.foreign = foreign.text() if foreign is not None else ''
        except Exception as err:  # noqa: BLE001  檢查失敗不擋匯出，由正式匯出回報真正的錯誤
            self.log(f'⚠ 匯出前檢查未完成：{err}')
            return True
        finally:
            QApplication.restoreOverrideCursor()
        if not report.needs_confirm:
            return True
        dlg = ExportCheckDialog(report, self)
        ok = bool(dlg.exec())
        if not ok and dlg.jump is not None:
            sd.show_layout_issue(*dlg.jump)
        return ok

    def _fix_export_photos(self, layout_plan) -> list[Path]:
        """出圖前直接修正 05.otherPic 內要入圖、格式會影響 CAD 貼圖的照片（不備份）；原始現場照片與位置圖不動。"""
        from ..core import cad_photos, dxf_status
        from .photo_viewer import _cache_remove_path
        if self.data is None:
            return []
        root = Path(self.data.other_photos)
        fixed, _failed = cad_photos.fix_before_export(p for p in dxf_status.used_images(self.data, layout_plan) if Path(p).parent == root)
        for p in fixed:
            _cache_remove_path(str(p))
        if fixed:
            self.log(f'已自動修正 {len(fixed)} 張入圖照片的格式（解析度資訊／方向）')
        return fixed

    def _export_current(self, *, scale: int, include_location: bool = True, include_photos: bool = True,
                        layout_plan=None, sheet_no: int | None = None):
        """匯出目前橋梁並記錄（單座與批次共用），失敗時拋出例外。"""
        from ..core import cad_export, dxf_status

        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            raise OSError('無法建立本橋工作資料夾。')
        fixed = self._fix_export_photos(layout_plan) if include_photos else []
        merged_vals = dict(self.current.values)
        for k, v in self.overview_panel.current_form_values().items():
            if v:
                merged_vals[k] = v
        anns = self.overview_panel.section_diagram.annotations()
        self.save_bridge_annotations(anns)      # 存檔內容與本次匯出一致，之後才能判斷圖面是否改過
        flow_dir = self.overview_panel.section_diagram.flow_direction()
        flow_dir_up = self.overview_panel.section_diagram.flow_direction_upper()
        flow_dir_lo = self.overview_panel.section_diagram.flow_direction_lower()
        flow_off = self.overview_panel.section_diagram.flow_offset_rel()
        ext_lines = self.overview_panel.section_diagram.extension_lines()
        # 有設定維修資料夾時匯出到 {維修資料夾}\cad_export（DXF 圖片連結隨成果一起保存）
        export_dir = (self.data.cad_export_dir() if self.data is not None
                      else folder / folders.BASIC / cad_export.EXPORT_SUBDIR)
        from ..core.budget.drawing import table_for_folder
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
            sheets_per_dwg=self.settings.sheets_per_dwg,
            list_table=table_for_folder(folder, self.current.name),
        )
        cur_plan = self.overview_panel.section_diagram.sheet_layout()
        try:
            dxf_status.record_export(folder, res.dxf_path, dxf_status.used_images(self.data, layout_plan), {
                'scale': scale,
                'layout_scale': cur_plan.scale if cur_plan is not None else None,
                'include_location': include_location,
                'include_photos': include_photos,
                'sheet_no': sheet_no if sheet_no != cad_export.default_sheet_no(folder) else None,   # 只記手動改過的欄位
            }, [c.digest for c in res.page_checks])
        except OSError as err:
            self.log(f'⚠ 無法記錄本次匯出內容，DXF 更新提醒可能不準：{err}')
        composer = self.overview_panel.section_diagram.layout_composer
        composer.refresh_page_lights()
        if fixed:
            composer._schedule_cad_preview()        # 照片檔已改寫，重新比對圖頁內容
        self.schedule_dxf_check()
        for name, issues in (res.photo_issues or {}).items():
            self.log(f'⚠ 照片 {name}：{"、".join(issues)}（DXF 使用的副本已修正，不影響出圖）')

        self.log(
            f'{self.current.label}：已匯出 ZWCAD 素材包（1:{res.scale}，{res.page_count} 頁，圖號 S-{res.sheet_no}，插入{cad_export.frame_slot_text(res.sheet_no, self.settings.sheets_per_dwg)}，'
            f'標註 {res.annotation_count} 處、照片 {res.photo_count} 張）→ {res.export_dir}'
        )
        self._track_stale_images(res.stale_images)
        return res

    # ------------------------------------------------------------ 封面與圖目錄
    def cover_sheet_dialog(self):
        """依目前工作表的橋梁產生 A-0 封面與 A-1 圖目錄。"""
        from ..core import cover_sheet as cs
        from .cover_sheet_dialog import CoverSheetDialog
        panel = self.overview_panel
        if not panel._confirm_discard_if_dirty():       # 表單有未儲存的修改：先存回總表，封面才會是最新內容
            return
        bridges = panel.sheet_bridges()
        found = [(b, self.folder_of(b)) for b in bridges]
        first = next(((b, f) for b, f in found if f is not None), None)
        if first is None:
            QMessageBox.information(self, '封面與圖目錄', '目前工作表沒有已建檔的橋梁。')
            return
        sheet_dir = first[1].parent
        year = re.match(r'\s*(\d{3})年', first[0].book)
        rows = [cs.build_row(b, f) for b, f in found]
        state = cs.load_state(sheet_dir, cs.default_titles(agency=next((p.name for p in first[1].parents if p.name.endswith('政府')), ''),
                                                           year=year[1] if year else ''))
        cs.apply_state(rows, state)
        picked = {f'{b.sheet}/{b.label}' for b in panel.selected_bridges()}
        if len(picked) > 1:
            for r in rows:
                r.checked = r.key in picked
        repair = workspace.repair_root_for(first[0].book, first[0].sheet)
        out = (Path(repair) if repair and Path(repair).is_dir() else sheet_dir) / cs.OUT_DIR
        dlg = CoverSheetDialog(rows, state, sheet_dir, out, panel.sheet_title(), self)
        if dlg.exec() and dlg.exported is not None:
            self.log(f'已匯出封面與圖目錄（{len(dlg.chosen())} 座橋）→ {dlg.exported}')
            theme.show_toast(self, '✓ 已匯出封面與圖目錄', kind='success')

    # ------------------------------------------------------------ 預算書編制
    def budget_dialog(self):
        """目前工作表的契約單價、各橋工項、派工金額與 Excel 匯出。"""
        from ..core.budget import model
        from .budget_dialog import BudgetDialog, BudgetBridge
        panel = self.overview_panel
        if not panel._confirm_discard_if_dirty():
            return
        found = [(b, self.folder_of(b)) for b in panel.sheet_bridges()]
        ready = [BudgetBridge(f'{b.sheet}/{b.label}', b.name, f, str(b.values.get('township') or '')) for b, f in found if f is not None]
        if not ready:
            QMessageBox.information(self, '預算書編制', '目前工作表沒有已建檔的橋梁，請先建檔。')
            return
        dirs = {b.folder.parent for b in ready}
        if len(dirs) > 1:
            QMessageBox.information(self, '預算書編制', '契約單價依工作表分開設定，請先在清單上方選擇單一工作表。')
            return
        sheet_dir = ready[0].folder.parent
        first = next(b for b, f in found if f is not None)
        repair = workspace.repair_root_for(first.book, first.sheet)
        out = (Path(repair) if repair and Path(repair).is_dir() else sheet_dir) / '預算書'
        try:
            project = model.load_project(sheet_dir)
        except (OSError, ValueError, TypeError, KeyError) as err:
            QMessageBox.warning(self, '預算書編制', f'無法讀取「{sheet_dir / model.PROJECT_FILE}」，為避免蓋掉原資料，先不開啟。\n{err}')
            return
        dlg = BudgetDialog(project, ready, sheet_dir, out, panel.sheet_title(), current=f'{self.current.sheet}/{self.current.label}' if self.current else '', parent=self)
        dlg.exec()
        for text in dlg.messages:
            self.log(text)
        self.schedule_dxf_check(all_bridges=True)

    # ------------------------------------------------------------ 批次重新匯出
    def batch_export_dialog(self):
        """挑選目前工作表的橋梁，依各橋存好的標註與排版一次重新匯出。"""
        from ..core import dxf_status
        panel = self.overview_panel
        if self.busy:
            QMessageBox.information(self, '批次匯出 DXF', '目前有作業進行中，完成後再匯出。')
            return
        entries = []
        for b in panel.sheet_bridges():
            folder = self.folder_of(b)
            if folder is not None:
                entries.append((b, panel.dxf_status_of(b), str(dxf_status.last_export(folder).get('exported_at') or '')))
        if not entries:
            QMessageBox.information(self, '批次匯出 DXF', '目前工作表沒有已建檔的橋梁。')
            return
        dlg = BatchExportDialog(entries, {b.key for b in panel.selected_bridges()}, panel.sheet_title(), self)
        if dlg.exec() and dlg.chosen() and panel._confirm_discard_if_dirty():
            rows = self.export_bridges(dlg.chosen())
            BatchResultDialog(rows, self).exec()

    def export_bridges(self, bridges: list) -> list[BatchRow]:
        """逐座載入並匯出；與單座匯出走同一段程式，圖面內容相同。一座失敗不影響其他橋。"""
        keys, back = [b.key for b in bridges], self.current.key if self.current else None
        rows = []
        bar = QProgressDialog('準備匯出…', '停止', 0, len(keys), self)
        bar.setWindowTitle('批次匯出 DXF')
        bar.setWindowModality(Qt.WindowModality.ApplicationModal)
        bar.setMinimumDuration(0)
        bar.setAutoClose(False)
        bar.setAutoReset(False)
        bar.setMinimumWidth(380)
        self.set_busy(True)
        try:
            for n, key in enumerate(keys):
                bridge = next((b for b in self.bridges if b.key == key), bridges[n])
                row = BatchRow(bridge)
                rows.append(row)
                bar.setLabelText(f'{n + 1}／{len(keys)}　{bridge.label}')
                bar.setValue(n)
                QApplication.processEvents()
                if bar.wasCanceled():
                    row.notes.append('已停止')
                    continue
                try:
                    self._export_one(bridge, row)
                except PermissionError as err:
                    row.state = FAIL
                    row.notes = [f'檔案被占用或沒有寫入權限，請在 CAD 關閉後再匯出：{err.filename or err}']
                except Exception as err:  # noqa: BLE001  單座失敗列入結果，繼續下一座
                    row.state = FAIL
                    row.notes = [str(err) or type(err).__name__]
            bar.setValue(len(keys))
        finally:
            self.set_busy(False)
            bar.close()
            bar.deleteLater()
            origin = next((b for b in self.bridges if b.key == back), None)
            if origin is not None:
                self.select_bridge(origin)
            self.schedule_dxf_check(all_bridges=True)
        self.log(batch_summary(rows) + ''.join(f'；{r.bridge.label}：{"、".join(r.notes)}' for r in rows if r.state == FAIL))
        return rows

    def _export_one(self, bridge, row: BatchRow):
        from ..core import dxf_status
        self.select_bridge(bridge)
        QApplication.processEvents()            # 舊格式升級等載入後才寫回的存檔先完成
        if self.current is None or self.current.key != bridge.key or self.data is None:
            raise OSError('無法載入這座橋的資料。')
        diagram = self.overview_panel.section_diagram
        plan = diagram.sheet_layout()
        opt = dxf_status.last_export(self.data.folder).get('options') or {}
        scale = int(plan.scale or 100) if plan is not None else 100
        if plan is not None:
            self.save_bridge_sheet_layout(plan)
            if opt.get('scale') and opt.get('layout_scale') == plan.scale and opt['scale'] != plan.scale:
                scale = int(opt['scale'])       # 上次在匯出視窗另選比例，且排版比例之後沒有再改
                plan = diagram.layout_composer.plan_at_scale(scale)
        res = self._export_current(
            scale=scale, layout_plan=plan, sheet_no=opt.get('sheet_no'),
            include_location=opt.get('include_location', True), include_photos=opt.get('include_photos', True),
        )
        row.export_dir = res.export_dir
        row.notes.append(f'1:{res.scale}，{res.page_count} 頁，標註 {res.annotation_count} 處，照片 {res.photo_count} 張')
        from ..core.export_check import missing_annotations
        from ..core.sheet_layout import page_code
        lost = missing_annotations(diagram.annotations())
        warnings = [f'{len(lost)} 處缺失沒有出現在圖面：{"、".join(dict.fromkeys(a.target_no or "未編號" for a, _w in lost))}'] if lost else []
        warnings += [f'{page_code(p, res.sheet_no)} {i["text"].removeprefix("CAD實測：")}' for p, c in enumerate(res.page_checks) for i in c.issues()]
        if (foreign := diagram.layout_composer.foreign()) is not None:
            warnings.insert(0, f'可能混入別座橋的內容：{foreign.text()}')
        if res.stale_images:
            warnings.append(f'{len(res.stale_images)} 張舊照片被 CAD 占用，關閉圖檔後自動清除')
        row.notes += [f'⚠ {w}' for w in warnings]
        row.state = WARN if warnings else OK

    def export_zwcad_with_layout(self, plan):
        """從「出圖排版預覽」一鍵依所見圖框與座標匯出 ZWCAD / AutoCAD .dxf 與 .scr。"""
        if self.current is None or plan is None:
            return
        self.save_bridge_sheet_layout(plan)
        if not self._confirm_export(scale=int(plan.scale or 100), layout_plan=plan):
            return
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
        sheet_box.setToolTip('圖號（S-1、S-2…；預設依橋梁資料夾編號），也決定插入標準圖框 dwg 的欄位。同一欄往下自動接 S-na、S-nb…')
        form.addRow('圖號（標準圖框欄位）：', sheet_box)
        per_box = QSpinBox()
        per_box.setRange(0, 50)
        per_box.setSuffix(' 座')
        per_box.setSpecialValueText('不分張（一直往右排）')
        per_box.setValue(self.settings.sheets_per_dwg)
        per_box.setToolTip('一張標準圖框 dwg 放幾座橋；例如 6 座時，S-7 放在第 2 張圖的第 1 欄。所有橋梁與批次匯出共用')
        form.addRow('每張 dwg 放：', per_box)
        slot_lbl = QLabel()
        slot_lbl.setStyleSheet('color:#1d4ed8;')

        def show_slot(*_):
            slot_lbl.setText(f'S-{sheet_box.value()} 會插入{_cx.frame_slot_text(sheet_box.value(), per_box.value())}')
        sheet_box.valueChanged.connect(show_slot)
        per_box.valueChanged.connect(show_slot)
        show_slot()
        form.addRow('', slot_lbl)

        chk_loc = QCheckBox('包含位置圖框、GPS 座標與指北針（位置圖.png 直接放進 DXF）')
        chk_loc.setChecked(True)
        chk_photos = QCheckBox('包含 05.otherPic 照片與底線標題（照片直接放進 DXF，依框等比置中）')
        chk_photos.setChecked(True)
        chk_open = QCheckBox('匯出完成後自動開啟 cad_export 資料夾')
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

        if per_box.value() != self.settings.sheets_per_dwg:
            self.settings.sheets_per_dwg = per_box.value()
            self.settings.save()
        chosen_scale = int(scale_box.currentData() or 100)
        use_plan = cur_plan if (cur_plan is not None and cur_plan.blocks) else None
        if use_plan is not None:
            self.save_bridge_sheet_layout(use_plan)
        if use_plan is not None and use_plan.scale != chosen_scale:      # 換比例也只出已勾選的圖面
            use_plan = self.overview_panel.section_diagram.layout_composer.plan_at_scale(chosen_scale)
        if use_plan is not None and not self._confirm_export(scale=chosen_scale, layout_plan=use_plan, include_location=chk_loc.isChecked(),
                                                             include_photos=chk_photos.isChecked()):
            return
        self._run_zwcad_export(
            scale=chosen_scale,
            include_location=chk_loc.isChecked(),
            include_photos=chk_photos.isChecked(),
            open_folder=chk_open.isChecked(),
            layout_plan=use_plan,
            sheet_no=int(sheet_box.value()),
        )
