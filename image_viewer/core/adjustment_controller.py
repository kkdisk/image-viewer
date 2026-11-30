"""調整預覽與正式編輯分離，僅在套用成功時建立歷史。"""

import threading
from typing import Dict, Optional, Tuple

from PIL import Image, ImageChops
from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QMessageBox, QProgressDialog

from image_viewer.core.effect_controller import EffectController
from image_viewer.core.filter_presets import (
    AdjustmentParams,
    apply_adjustment_pipeline,
    apply_clarity,
    compute_quick_fix_stage,
)


class AdjustmentController(QObject):
    changed = pyqtSignal()
    completed = pyqtSignal(bool)
    error_occurred = pyqtSignal(str)

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.worker = EffectController(self)
        self.worker.result_ready.connect(self._result)
        self.worker.error_occurred.connect(self._error)
        self.worker.busy_changed.connect(self._idle)
        self.active = False
        self.pending = None
        self.applying = False
        self.ready = False
        self.version = -1
        self._in_flight_parameters = None
        self._rendered_parameters = None
        self._cache_lock = threading.Lock()
        self._cache_version = -1
        self._clarity_cache: Optional[Image.Image] = None
        self._quick_fix_cache: Dict[Tuple[bool, bool, bool], Tuple[bytes, float]] = {}

    def _reset_stage_cache(self, version: int = -1) -> None:
        """安全關閉並清空 Stage A 自動統計與清晰度快取。"""
        with self._cache_lock:
            if self._clarity_cache is not None:
                try:
                    self._clarity_cache.close()
                except Exception:
                    pass
                self._clarity_cache = None
            self._quick_fix_cache.clear()
            self._cache_version = version

    def preview(self, parameters):
        if self.model.image is None or self.applying:
            return
        coerced = AdjustmentParams.coerce(parameters)
        if self._cache_version != self.model.document_version:
            self._reset_stage_cache(self.model.document_version)
        self.active = True
        self.ready = False
        self.version = self.model.document_version
        self.pending = coerced
        self._rendered_parameters = None
        self.worker.invalidate()
        self._start_pending()
        self.changed.emit()

    def _get_or_compute_quick_fix(
        self,
        image: Image.Image,
        params: AdjustmentParams,
        expected_version: int,
    ) -> Tuple[bytes, float]:
        quick_key = (params.auto_enhance, params.auto_contrast, params.auto_wb)
        with self._cache_lock:
            if self._cache_version == expected_version and quick_key in self._quick_fix_cache:
                return self._quick_fix_cache[quick_key]
        computed = compute_quick_fix_stage(image, params)
        with self._cache_lock:
            if self._cache_version == expected_version:
                self._quick_fix_cache[quick_key] = computed
        return computed

    def _get_or_compute_clarity(
        self,
        image: Image.Image,
        expected_version: int,
    ) -> Image.Image:
        with self._cache_lock:
            if self._cache_version == expected_version and self._clarity_cache is not None:
                return self._clarity_cache.copy()
        computed = apply_clarity(image)
        with self._cache_lock:
            if self._cache_version == expected_version and self._clarity_cache is None:
                self._clarity_cache = computed.copy()
        return computed

    def _render_adjustment(
        self,
        image: Image.Image,
        params: AdjustmentParams,
        expected_version: int,
    ) -> Image.Image:
        quick_lut, quick_sat = self._get_or_compute_quick_fix(image, params, expected_version)
        clarity_img = self._get_or_compute_clarity(image, expected_version) if params.clarity else None
        try:
            result = apply_adjustment_pipeline(
                image,
                params,
                quick_lut=quick_lut,
                quick_sat=quick_sat,
                clarity_image=clarity_img,
            )
            if image.mode == "RGBA" and result.mode == "RGBA":
                result.putalpha(image.getchannel("A"))
            result.info.update(image.info)
            return result
        finally:
            if clarity_img is not None:
                clarity_img.close()

    def _start_pending(self):
        if self.worker.is_busy or self.pending is None:
            return
        params = AdjustmentParams.coerce(self.pending)
        self._in_flight_parameters = params
        self.pending = None
        expected_version = self.version
        source = self.model.image.copy()
        if not self.worker.start(source, lambda img: self._render_adjustment(img, params, expected_version)):
            source.close()

    def _result(self, image):
        if not self.active or self.version != self.model.document_version:
            image.close()
            return
        self._rendered_parameters = self._in_flight_parameters
        self.model.set_preview(image)
        self.ready = True

    def _idle(self, busy):
        if not busy:
            self._start_pending()
            if self.applying and not self.worker.is_busy:
                self._commit()
        self.changed.emit()

    def apply(self):
        if not self.active:
            self.completed.emit(True)
            return
        self.applying = True
        self.changed.emit()
        if not self.worker.is_busy:
            self._commit()

    def _commit(self):
        try:
            self._commit_ready()
        except Exception as error:
            self.applying = False
            self.error_occurred.emit(str(error))
            self.changed.emit()
            self.completed.emit(False)

    @staticmethod
    def _is_neutral_parameters(parameters) -> bool:
        if not parameters:
            return False
        try:
            return AdjustmentParams.coerce(parameters).is_neutral()
        except (TypeError, ValueError):
            return False

    def _commit_ready(self):
        success = False
        if self.ready and self.version == self.model.document_version and self.model.preview_image is not None:
            if self._is_neutral_parameters(self._rendered_parameters):
                equal = True
            elif (
                self.model.image.mode == self.model.preview_image.mode
                and self.model.image.size == self.model.preview_image.size
            ):
                difference = ImageChops.difference(self.model.image, self.model.preview_image)
                try:
                    extrema = difference.getextrema()
                    equal = (
                        all(high == 0 for low, high in extrema)
                        if isinstance(extrema[0], tuple)
                        else extrema[1] == 0
                    )
                finally:
                    difference.close()
            else:
                equal = False
            if equal:
                success = True
            else:
                committed = self.model.preview_image.copy()
                if self.model.push_undo():
                    self.model.set_image(committed)
                    success = True
                else:
                    committed.close()
        self.applying = False
        if success:
            self.active = False
            self._rendered_parameters = None
            self.model.set_preview(None)
            self._reset_stage_cache(self.model.document_version)
        self.changed.emit()
        self.completed.emit(success)

    def _error(self, message):
        self.ready = False
        self.error_occurred.emit(message)

    def cancel(self):
        self.worker.invalidate()
        self.pending = None
        self._in_flight_parameters = None
        self._rendered_parameters = None
        self.active = False
        self.ready = False
        was_applying = self.applying
        self.applying = False
        self._reset_stage_cache()
        self.model.set_preview(None)
        self.changed.emit()
        if was_applying:
            self.completed.emit(False)

    def shutdown(self, timeout_ms: int = 1000):
        self.cancel()
        stopped = self.worker.stop(timeout_ms)
        self._reset_stage_cache()
        return stopped

    def resolve_pending(
        self,
        parent,
        status_bar,
        *,
        busy_effect: bool = False,
        pending_load: bool = False,
    ) -> bool:
        """解決未決調整：詢問使用者套用、放棄或取消；套用時顯示同步進度對話框。"""
        if busy_effect or pending_load:
            status_bar.showMessage("正在處理圖片，請稍候。", 2000)
            return False
        if not self.active:
            return True
        buttons = (
            QMessageBox.StandardButton.Apply
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        answer = QMessageBox.question(
            parent,
            "待處理的調整",
            "要套用目前調整嗎？選擇放棄會取消預覽。",
            buttons,
            QMessageBox.StandardButton.Apply,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Discard:
            self.cancel()
            return True
        return self._apply_with_progress_dialog(parent)

    def _apply_with_progress_dialog(self, parent) -> bool:
        dialog = QProgressDialog("正在套用調整…", "取消", 0, 0, parent)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        results: list[bool] = []

        def finished(success: bool) -> None:
            results.append(success)
            dialog.accept()

        self.completed.connect(finished)
        dialog.canceled.connect(self.cancel)
        try:
            self.apply()
            if not results:
                dialog.exec()
            return bool(results and results[-1])
        finally:
            self.completed.disconnect(finished)
            dialog.deleteLater()
