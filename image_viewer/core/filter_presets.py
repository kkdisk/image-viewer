"""v2.9.0 濾鏡系統核心規格、768-byte LUT 建置與 Rust／NumPy 雙路徑管線。"""

from dataclasses import dataclass
import logging
from typing import Any, Dict, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageFilter

from image_viewer.core import image_ops

DEFAULT_STYLE_STRENGTH = 80
IDENTITY_CHANNEL_LUT = bytes(range(256))
IDENTITY_RGB_LUT = IDENTITY_CHANNEL_LUT * 3

_MIDTONE_ENHANCE_CURVE: Tuple[Tuple[int, int], ...] = (
    (0, 0),
    (64, 58),
    (128, 136),
    (192, 202),
    (255, 255),
)

QUICK_FIX_ITEMS: Tuple[Tuple[str, str], ...] = (
    ("auto_enhance", "自動增強"),
    ("auto_contrast", "自動對比"),
    ("auto_wb", "自動白平衡"),
    ("clarity", "清晰度"),
)

_CHUNK_ROWS = 512
_CLARITY_AMOUNT = 0.45


def build_curve_lut(points: Sequence[Tuple[int, int]]) -> bytes:
    """依控制點線性內插建置單通道 256 階 LUT（保證單調與夾持在 0..255）。"""
    if not points:
        return IDENTITY_CHANNEL_LUT
    sorted_pts = sorted(points, key=lambda p: p[0])
    xs = [p[0] for p in sorted_pts]
    ys = [p[1] for p in sorted_pts]
    grid = np.arange(256, dtype=np.float32)
    interp = np.interp(grid, np.asarray(xs, dtype=np.float32), np.asarray(ys, dtype=np.float32))
    return np.clip(np.rint(interp), 0, 255).astype(np.uint8).tobytes()


def compose_rgb_luts(*luts: bytes) -> bytes:
    """依序合成多組 768-byte RGB LUT：先套用第一個，再套用下一個。"""
    if not luts:
        return IDENTITY_RGB_LUT
    result = [np.arange(256, dtype=np.uint8) for _ in range(3)]
    for lut in luts:
        if len(lut) != 768:
            raise ValueError(f"RGB LUT 長度必須為 768 bytes，收到 {len(lut)}")
        arr = np.frombuffer(lut, dtype=np.uint8).reshape(3, 256)
        for ch in range(3):
            result[ch] = arr[ch, result[ch]]
    return b"".join(ch_arr.tobytes() for ch_arr in result)


def _merge_channel_luts(r_lut: bytes, g_lut: bytes, b_lut: bytes) -> bytes:
    return r_lut + g_lut + b_lut


@dataclass(frozen=True)
class StylePreset:
    """單一網美／膠片風格的完整數學參數與預建 768-byte LUT。"""

    preset_id: str
    label: str
    r_curve: Tuple[Tuple[int, int], ...]
    g_curve: Tuple[Tuple[int, int], ...]
    b_curve: Tuple[Tuple[int, int], ...]
    saturation: float
    shadow_tint: Tuple[float, float, float]
    highlight_tint: Tuple[float, float, float]
    lut_bytes: bytes


def _make_style_preset(
    preset_id: str,
    label: str,
    *,
    saturation: float,
    shadow_tint: Tuple[float, float, float],
    highlight_tint: Tuple[float, float, float],
    rgb_curve: Optional[Tuple[Tuple[int, int], ...]] = None,
    r_curve: Optional[Tuple[Tuple[int, int], ...]] = None,
    g_curve: Optional[Tuple[Tuple[int, int], ...]] = None,
    b_curve: Optional[Tuple[Tuple[int, int], ...]] = None,
) -> StylePreset:
    rc = r_curve or rgb_curve or ((0, 0), (255, 255))
    gc = g_curve or rgb_curve or ((0, 0), (255, 255))
    bc = b_curve or rgb_curve or ((0, 0), (255, 255))
    lut = _merge_channel_luts(build_curve_lut(rc), build_curve_lut(gc), build_curve_lut(bc))
    return StylePreset(
        preset_id=preset_id,
        label=label,
        r_curve=rc,
        g_curve=gc,
        b_curve=bc,
        saturation=saturation,
        shadow_tint=shadow_tint,
        highlight_tint=highlight_tint,
        lut_bytes=lut,
    )


STYLE_PRESETS: Tuple[StylePreset, ...] = (
    _make_style_preset(
        "japanese_air",
        "日系空氣",
        rgb_curve=((0, 18), (64, 78), (128, 142), (192, 204), (255, 250)),
        saturation=0.84,
        shadow_tint=(-4.0, 2.0, 10.0),
        highlight_tint=(4.0, 4.0, 6.0),
    ),
    _make_style_preset(
        "fuji_film",
        "富士膠片",
        r_curve=((0, 8), (64, 62), (128, 130), (192, 198), (255, 248)),
        g_curve=((0, 10), (64, 68), (128, 136), (192, 202), (255, 252)),
        b_curve=((0, 14), (64, 66), (128, 126), (192, 190), (255, 242)),
        saturation=1.06,
        shadow_tint=(-6.0, 8.0, 4.0),
        highlight_tint=(6.0, 4.0, -4.0),
    ),
    _make_style_preset(
        "creamy_cool",
        "奶油冷白",
        rgb_curve=((0, 16), (64, 80), (128, 146), (192, 208), (255, 252)),
        saturation=0.82,
        shadow_tint=(2.0, 4.0, 8.0),
        highlight_tint=(8.0, 4.0, 6.0),
    ),
    _make_style_preset(
        "warm_vintage",
        "暖陽底片",
        r_curve=((0, 14), (64, 74), (128, 140), (192, 206), (255, 252)),
        g_curve=((0, 10), (64, 66), (128, 130), (192, 194), (255, 244)),
        b_curve=((0, 6), (64, 52), (128, 110), (192, 174), (255, 228)),
        saturation=0.94,
        shadow_tint=(8.0, 2.0, -6.0),
        highlight_tint=(12.0, 6.0, -10.0),
    ),
    _make_style_preset(
        "cinematic_teal_orange",
        "電影青橙",
        rgb_curve=((0, 6), (64, 54), (128, 128), (192, 202), (255, 248)),
        saturation=1.10,
        shadow_tint=(-14.0, 4.0, 14.0),
        highlight_tint=(16.0, 6.0, -12.0),
    ),
    _make_style_preset(
        "chic_bw",
        "高冷黑白",
        rgb_curve=((0, 4), (64, 50), (128, 128), (192, 208), (255, 252)),
        saturation=0.0,
        shadow_tint=(-2.0, 0.0, 4.0),
        highlight_tint=(2.0, 2.0, 2.0),
    ),
)

STYLE_PRESET_MAP: Dict[str, StylePreset] = {preset.preset_id: preset for preset in STYLE_PRESETS}


@dataclass(frozen=True)
class AdjustmentParams:
    """整合白平衡、細緻調整、快速修復與熱門風格的非破壞式參數快照。"""

    temp: int = 0
    tint: int = 0
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    auto_enhance: bool = False
    auto_contrast: bool = False
    auto_wb: bool = False
    clarity: bool = False
    style_id: Optional[str] = None
    style_strength: int = DEFAULT_STYLE_STRENGTH

    @classmethod
    def coerce(cls, parameters: Any) -> "AdjustmentParams":
        """將舊版 5-tuple 或新版 AdjustmentParams 統一轉換為 AdjustmentParams。"""
        if isinstance(parameters, cls):
            return parameters
        if isinstance(parameters, (tuple, list)) and len(parameters) == 5:
            temp, tint, brightness, contrast, saturation = parameters
            return cls(
                temp=int(temp),
                tint=int(tint),
                brightness=float(brightness),
                contrast=float(contrast),
                saturation=float(saturation),
            )
        raise ValueError("調整參數必須為 AdjustmentParams 或長度 5 的數值序列")

    def is_neutral(self) -> bool:
        """判斷目前參數是否不會對影像產生任何視覺變化。"""
        has_quick_fix = self.auto_enhance or self.auto_contrast or self.auto_wb or self.clarity
        has_style = self.style_id is not None and self.style_strength > 0
        has_wb = self.temp != 0 or self.tint != 0
        has_fine_tune = (
            abs(self.brightness - 1.0) >= 1e-9
            or abs(self.contrast - 1.0) >= 1e-9
            or abs(self.saturation - 1.0) >= 1e-9
        )
        return not (has_quick_fix or has_style or has_wb or has_fine_tune)


def resolve_quick_fix_mutex(current: Dict[str, bool], toggled_key: str, checked: bool) -> Dict[str, bool]:
    """套用快速修復互斥規則：自動增強與單獨之自動對比／自動白平衡互斥。"""
    updated = {
        "auto_enhance": bool(current.get("auto_enhance", False)),
        "auto_contrast": bool(current.get("auto_contrast", False)),
        "auto_wb": bool(current.get("auto_wb", False)),
        "clarity": bool(current.get("clarity", False)),
    }
    if toggled_key not in updated:
        return updated
    updated[toggled_key] = bool(checked)
    if checked and toggled_key == "auto_enhance":
        updated["auto_contrast"] = False
        updated["auto_wb"] = False
    elif checked and toggled_key in ("auto_contrast", "auto_wb"):
        updated["auto_enhance"] = False
    return updated


def _percentile_bounds_from_hist(hist: Sequence[int], low_pct: float, high_pct: float) -> Tuple[int, int]:
    total = int(sum(hist))
    if total <= 0:
        return 0, 255
    low_target = total * low_pct
    high_target = total * high_pct
    cdf = 0
    lo, hi = 0, 255
    found_lo = False
    for idx, count in enumerate(hist):
        cdf += count
        if not found_lo and cdf > low_target:
            lo = idx
            found_lo = True
        if cdf >= high_target:
            hi = idx
            break
    return lo, hi


def _build_contrast_lut_from_hists(
    channel_hists: Sequence[Sequence[int]],
    luma_hist: Sequence[int],
    low_pct: float,
    high_pct: float,
) -> bytes:
    l_lo, l_hi = _percentile_bounds_from_hist(luma_hist, low_pct, high_pct)
    luts = []
    grid = np.arange(256, dtype=np.float32)
    for ch_hist in channel_hists:
        c_lo, c_hi = _percentile_bounds_from_hist(ch_hist, low_pct, high_pct)
        lo = 0.8 * l_lo + 0.2 * c_lo
        hi = 0.8 * l_hi + 0.2 * c_hi
        if hi - lo < 16.0:
            luts.append(IDENTITY_CHANNEL_LUT)
            continue
        scaled = (grid - lo) * (255.0 / (hi - lo))
        luts.append(np.clip(np.rint(scaled), 0, 255).astype(np.uint8).tobytes())
    return b"".join(luts)


def _rgb_and_luma_histograms(image: Image.Image) -> Tuple[Tuple[list[int], list[int], list[int]], list[int]]:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    try:
        rgb_hist = rgb.histogram()
        luma_hist = rgb.convert("L").histogram()
        return (rgb_hist[0:256], rgb_hist[256:512], rgb_hist[512:768]), luma_hist
    finally:
        if rgb is not image:
            rgb.close()


def compute_auto_contrast_lut(
    image: Image.Image,
    low_pct: float = 0.005,
    high_pct: float = 0.995,
) -> bytes:
    """依全解析度原圖直方圖建置 768-byte 自動對比 LUT（含低對比區間保護）。"""
    ch_hists, luma_hist = _rgb_and_luma_histograms(image)
    return _build_contrast_lut_from_hists(ch_hists, luma_hist, low_pct, high_pct)


def compute_auto_wb_gains(image: Image.Image) -> Tuple[float, float, float]:
    """排除 1%–99% 極端亮度像素後，計算平衡後之 R/G/B 通道增益（夾持在 0.70..1.40）。"""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    try:
        luma_hist = rgb.convert("L").histogram()
        lo, hi = _percentile_bounds_from_hist(luma_hist, 0.01, 0.99)
        if hi <= lo:
            return (1.0, 1.0, 1.0)
        arr = np.asarray(rgb, dtype=np.uint8)
        sum_rgb = np.zeros(3, dtype=np.float64)
        count = 0
        for y0 in range(0, arr.shape[0], _CHUNK_ROWS):
            block = arr[y0:y0 + _CHUNK_ROWS].astype(np.float32)
            luma = 0.299 * block[:, :, 0] + 0.587 * block[:, :, 1] + 0.114 * block[:, :, 2]
            mask = (luma >= lo) & (luma <= hi)
            if np.any(mask):
                valid = block[mask]
                sum_rgb += valid.sum(axis=0, dtype=np.float64)
                count += int(valid.shape[0])
        if count == 0:
            return (1.0, 1.0, 1.0)
        means = sum_rgb / float(count)
        if np.any(means < 1.0):
            return (1.0, 1.0, 1.0)
        avg = float(means.mean())
        gains = np.clip(avg / means, 0.70, 1.40)
        return (float(gains[0]), float(gains[1]), float(gains[2]))
    finally:
        if rgb is not image:
            rgb.close()


def build_gain_lut(gains: Tuple[float, float, float]) -> bytes:
    """依 R/G/B 通道乘數建置 768-byte LUT。"""
    grid = np.arange(256, dtype=np.float32)
    return b"".join(
        np.clip(np.rint(grid * float(gain)), 0, 255).astype(np.uint8).tobytes()
        for gain in gains
    )


def _histograms_after_lut(image: Image.Image, lut: bytes) -> Tuple[Tuple[list[int], list[int], list[int]], list[int]]:
    """取得套用 768-byte LUT 後之真實通道與亮度直方圖。

    亮度直方圖無法由三個通道邊際直方圖加權相加得到（例如純紅＋純藍圖的亮度
    只集中在兩個值），因此對 LUT 後影像重新計算 L 直方圖。結果由 Stage A 快取。
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    try:
        mapped = rgb.point(list(lut))
        try:
            return _rgb_and_luma_histograms(mapped)
        finally:
            mapped.close()
    finally:
        if rgb is not image:
            rgb.close()


def compute_auto_enhance_lut(image: Image.Image) -> bytes:
    """依固定 4 步順序合成自動增強 768-byte LUT：65% 白平衡 → 重映射對比 → 微提亮曲線。"""
    raw_gains = compute_auto_wb_gains(image)
    weighted_gains = (
        1.0 + 0.65 * (raw_gains[0] - 1.0),
        1.0 + 0.65 * (raw_gains[1] - 1.0),
        1.0 + 0.65 * (raw_gains[2] - 1.0),
    )
    lut_wb = build_gain_lut(weighted_gains)
    remapped_ch, remapped_luma = _histograms_after_lut(image, lut_wb)
    lut_ac = _build_contrast_lut_from_hists(remapped_ch, remapped_luma, 0.01, 0.99)
    curve = build_curve_lut(_MIDTONE_ENHANCE_CURVE)
    lut_mid = curve * 3
    return compose_rgb_luts(lut_wb, lut_ac, lut_mid)


def compute_quick_fix_stage(image: Image.Image, params: AdjustmentParams) -> Tuple[bytes, float]:
    """計算快速修復階段之合成 768-byte LUT 與 quick_sat 增益。"""
    if params.auto_enhance:
        return compute_auto_enhance_lut(image), 1.10
    if params.auto_wb and params.auto_contrast:
        lut_wb = build_gain_lut(compute_auto_wb_gains(image))
        remapped_ch, remapped_luma = _histograms_after_lut(image, lut_wb)
        lut_ac = _build_contrast_lut_from_hists(remapped_ch, remapped_luma, 0.005, 0.995)
        return compose_rgb_luts(lut_wb, lut_ac), 1.0
    if params.auto_wb:
        return build_gain_lut(compute_auto_wb_gains(image)), 1.0
    if params.auto_contrast:
        return compute_auto_contrast_lut(image), 1.0
    return IDENTITY_RGB_LUT, 1.0


def compute_clarity_radius(width: int, height: int) -> float:
    """依影像短邊等比例計算清晰度高斯模糊半徑。"""
    short_side = min(max(1, int(width)), max(1, int(height)))
    return max(1.5, min(12.0, short_side * 0.008))


def apply_clarity_detail_python(
    orig_bytes: bytes,
    blur_bytes: bytes,
    width: int,
    height: int,
    channels: int = 4,
    amount: float = _CLARITY_AMOUNT,
) -> bytes:
    """以每 512 列分塊實作清晰度中間調細節疊加（與 Rust 版公式一致，保留 Alpha）。"""
    if width <= 0 or height <= 0:
        return b""
    orig = np.frombuffer(orig_bytes, dtype=np.uint8).reshape(height, width, channels)
    blur = np.frombuffer(blur_bytes, dtype=np.uint8).reshape(height, width, channels)
    out = np.empty_like(orig)
    if channels > 3:
        out[:, :, 3:] = orig[:, :, 3:]
    amt = np.float32(amount)
    inv_255 = np.float32(1.0 / 255.0)
    for y0 in range(0, height, _CHUNK_ROWS):
        y1 = min(height, y0 + _CHUNK_ROWS)
        o_rgb = orig[y0:y1, :, :3].astype(np.float32)
        b_rgb = blur[y0:y1, :, :3].astype(np.float32)
        luma = np.float32(0.299) * o_rgb[:, :, 0] + np.float32(0.587) * o_rgb[:, :, 1] + np.float32(0.114) * o_rgb[:, :, 2]
        norm_l = luma * inv_255
        weight = (np.float32(4.0) * norm_l * (np.float32(1.0) - norm_l))[:, :, None]
        blended = o_rgb + (o_rgb - b_rgb) * weight * amt
        out[y0:y1, :, :3] = np.clip(np.rint(blended), 0.0, 255.0).astype(np.uint8)
    return out.tobytes()


def apply_clarity(image: Image.Image, *, force_python: bool = False) -> Image.Image:
    """對影像套用依短邊縮放半徑與中間調遮罩之清晰度增強（保留原圖模式與 Alpha）。"""
    rgba = image.convert("RGBA")
    blurred = None
    try:
        radius = compute_clarity_radius(rgba.width, rgba.height)
        blurred = rgba.filter(ImageFilter.GaussianBlur(radius=radius))
        orig_bytes = rgba.tobytes()
        blur_bytes = blurred.tobytes()
        rust_fn = None if (force_python or not image_ops.HAS_RUST_EXT) else getattr(
            image_ops.image_viewer_rs, "apply_clarity_detail", None
        )
        if rust_fn is not None:
            try:
                out_bytes = bytes(rust_fn(orig_bytes, blur_bytes, rgba.width, rgba.height, 4, _CLARITY_AMOUNT))
            except Exception as exc:
                logging.warning(f"Rust 清晰度加速失敗，退回 NumPy 實作: {exc}")
                out_bytes = apply_clarity_detail_python(
                    orig_bytes, blur_bytes, rgba.width, rgba.height, 4, _CLARITY_AMOUNT
                )
        else:
            out_bytes = apply_clarity_detail_python(
                orig_bytes, blur_bytes, rgba.width, rgba.height, 4, _CLARITY_AMOUNT
            )
        out_rgba = Image.frombytes("RGBA", rgba.size, out_bytes)
        if image.mode == "RGBA":
            out_rgba.info.update(image.info)
            return out_rgba
        try:
            converted = out_rgba.convert(image.mode)
            converted.info.update(image.info)
            return converted
        finally:
            out_rgba.close()
    finally:
        if blurred is not None:
            blurred.close()
        rgba.close()


def _wb_multipliers(temp: int, tint: int) -> Tuple[np.float32, np.float32, np.float32]:
    temp_factor = np.float32(temp / 100.0)
    tint_factor = np.float32(tint / 100.0)
    if temp_factor > 0:
        r_temp = np.float32(1.0) + temp_factor * np.float32(0.8)
        b_temp = np.float32(1.0) - temp_factor * np.float32(0.5)
    else:
        r_temp = np.float32(1.0) + temp_factor * np.float32(0.5)
        b_temp = np.float32(1.0) - temp_factor * np.float32(0.8)
    g_mult = np.float32(1.0) + tint_factor * np.float32(0.6)
    rb_tint = np.float32(1.0) - tint_factor * np.float32(0.1)
    return np.float32(r_temp * rb_tint), np.float32(g_mult), np.float32(b_temp * rb_tint)


def _eval_pre_contrast_block(
    block: np.ndarray,
    quick_lut_arr: np.ndarray,
    quick_sat: np.float32,
    style_lut_arr: np.ndarray,
    style_sat: np.float32,
    shadow_tint: Tuple[float, float, float],
    highlight_tint: Tuple[float, float, float],
    strength: float,
    temp: int,
    tint: int,
    brightness: np.float32,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    r = quick_lut_arr[0, block[:, :, 0]].astype(np.float32)
    g = quick_lut_arr[1, block[:, :, 1]].astype(np.float32)
    b = quick_lut_arr[2, block[:, :, 2]].astype(np.float32)

    if abs(float(quick_sat) - 1.0) >= 1e-4:
        lq = np.float32(0.299) * r + np.float32(0.587) * g + np.float32(0.114) * b
        r = lq + quick_sat * (r - lq)
        g = lq + quick_sat * (g - lq)
        b = lq + quick_sat * (b - lq)

    if strength > 1e-4:
        r0, g0, b0 = r, g, b
        ir = np.clip(np.rint(r0), 0, 255).astype(np.uint8)
        ig = np.clip(np.rint(g0), 0, 255).astype(np.uint8)
        ib = np.clip(np.rint(b0), 0, 255).astype(np.uint8)
        r1 = style_lut_arr[0, ir].astype(np.float32)
        g1 = style_lut_arr[1, ig].astype(np.float32)
        b1 = style_lut_arr[2, ib].astype(np.float32)

        l1 = np.float32(0.299) * r1 + np.float32(0.587) * g1 + np.float32(0.114) * b1
        r2 = l1 + style_sat * (r1 - l1)
        g2 = l1 + style_sat * (g1 - l1)
        b2 = l1 + style_sat * (b1 - l1)

        l_norm = np.clip(l1 * np.float32(1.0 / 255.0), np.float32(0.0), np.float32(1.0))
        sw = (np.float32(1.0) - l_norm) ** 2
        hw = l_norm ** 2
        r3 = r2 + sw * np.float32(shadow_tint[0]) + hw * np.float32(highlight_tint[0])
        g3 = g2 + sw * np.float32(shadow_tint[1]) + hw * np.float32(highlight_tint[1])
        b3 = b2 + sw * np.float32(shadow_tint[2]) + hw * np.float32(highlight_tint[2])

        alpha = np.float32(strength)
        r = np.clip(r0 + (r3 - r0) * alpha, np.float32(0.0), np.float32(255.0))
        g = np.clip(g0 + (g3 - g0) * alpha, np.float32(0.0), np.float32(255.0))
        b = np.clip(b0 + (b3 - b0) * alpha, np.float32(0.0), np.float32(255.0))

    if temp != 0 or tint != 0:
        r_mult, g_mult, b_mult = _wb_multipliers(temp, tint)
        r = np.clip(r * r_mult, np.float32(0.0), np.float32(255.0))
        g = np.clip(g * g_mult, np.float32(0.0), np.float32(255.0))
        b = np.clip(b * b_mult, np.float32(0.0), np.float32(255.0))

    if abs(float(brightness) - 1.0) >= 1e-4:
        r = r * brightness
        g = g * brightness
        b = b * brightness

    return r, g, b


def apply_color_pipeline_python(
    image_bytes: bytes,
    width: int,
    height: int,
    channels: int,
    quick_lut: bytes,
    quick_sat: float,
    style_lut: bytes,
    style_sat: float,
    shadow_tint: Tuple[float, float, float],
    highlight_tint: Tuple[float, float, float],
    strength: float,
    temp: int,
    tint: int,
    brightness: float,
    contrast: float,
    saturation: float,
) -> bytes:
    """與 Rust `apply_color_pipeline` 逐行對齊的 NumPy 分塊融合實作。"""
    if len(quick_lut) != 768 or len(style_lut) != 768:
        raise ValueError("LUT 長度必須為 768 bytes")
    if width <= 0 or height <= 0:
        return b""

    src = np.frombuffer(image_bytes, dtype=np.uint8).reshape(height, width, channels)
    out = np.empty_like(src)
    if channels > 3:
        out[:, :, 3:] = src[:, :, 3:]

    quick_arr = np.frombuffer(quick_lut, dtype=np.uint8).reshape(3, 256)
    style_arr = np.frombuffer(style_lut, dtype=np.uint8).reshape(3, 256)
    q_sat = np.float32(quick_sat)
    s_sat = np.float32(style_sat)
    b_fac = np.float32(brightness)
    c_fac = np.float32(contrast)
    f_sat = np.float32(saturation)

    mean_l_val = np.float32(127.5)
    need_contrast = abs(contrast - 1.0) >= 1e-4
    need_sat = abs(saturation - 1.0) >= 1e-4

    if need_contrast:
        total_l = 0.0
        for y0 in range(0, height, _CHUNK_ROWS):
            y1 = min(height, y0 + _CHUNK_ROWS)
            r, g, b = _eval_pre_contrast_block(
                src[y0:y1], quick_arr, q_sat, style_arr, s_sat,
                shadow_tint, highlight_tint, strength, temp, tint, b_fac,
            )
            luma_sum = (0.299 * r.astype(np.float64) + 0.587 * g.astype(np.float64) + 0.114 * b.astype(np.float64)).sum()
            total_l += float(luma_sum)
        mean_l_val = np.float32(total_l / float(width * height))

    for y0 in range(0, height, _CHUNK_ROWS):
        y1 = min(height, y0 + _CHUNK_ROWS)
        r, g, b = _eval_pre_contrast_block(
            src[y0:y1], quick_arr, q_sat, style_arr, s_sat,
            shadow_tint, highlight_tint, strength, temp, tint, b_fac,
        )
        if need_contrast:
            r = mean_l_val + (r - mean_l_val) * c_fac
            g = mean_l_val + (g - mean_l_val) * c_fac
            b = mean_l_val + (b - mean_l_val) * c_fac
        if need_sat:
            lf = np.float32(0.299) * r + np.float32(0.587) * g + np.float32(0.114) * b
            r = lf + f_sat * (r - lf)
            g = lf + f_sat * (g - lf)
            b = lf + f_sat * (b - lf)
        out[y0:y1, :, 0] = np.clip(np.rint(r), 0.0, 255.0).astype(np.uint8)
        out[y0:y1, :, 1] = np.clip(np.rint(g), 0.0, 255.0).astype(np.uint8)
        out[y0:y1, :, 2] = np.clip(np.rint(b), 0.0, 255.0).astype(np.uint8)

    return out.tobytes()


def apply_color_pipeline(
    image: Image.Image,
    *,
    quick_lut: bytes = IDENTITY_RGB_LUT,
    quick_sat: float = 1.0,
    style_lut: bytes = IDENTITY_RGB_LUT,
    style_sat: float = 1.0,
    shadow_tint: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    highlight_tint: Tuple[float, float, float] = (0.0, 0.0, 0.0),
    strength: float = 0.0,
    temp: int = 0,
    tint: int = 0,
    brightness: float = 1.0,
    contrast: float = 1.0,
    saturation: float = 1.0,
    force_python: bool = False,
) -> Image.Image:
    """呼叫 Rust 融合管線（不可用時自動平滑降級至 NumPy 等價實作）。"""
    rgba = image.convert("RGBA")
    try:
        raw_bytes = rgba.tobytes()
        rust_fn = None if (force_python or not image_ops.HAS_RUST_EXT) else getattr(
            image_ops.image_viewer_rs, "apply_color_pipeline", None
        )
        args = (
            raw_bytes,
            rgba.width,
            rgba.height,
            4,
            quick_lut,
            float(quick_sat),
            style_lut,
            float(style_sat),
            tuple(float(v) for v in shadow_tint),
            tuple(float(v) for v in highlight_tint),
            float(strength),
            int(temp),
            int(tint),
            float(brightness),
            float(contrast),
            float(saturation),
        )
        if rust_fn is not None:
            try:
                out_bytes = bytes(rust_fn(*args))
            except Exception as exc:
                logging.warning(f"Rust 融合調色管線失敗，退回 NumPy 實作: {exc}")
                out_bytes = apply_color_pipeline_python(*args)
        else:
            out_bytes = apply_color_pipeline_python(*args)

        out_rgba = Image.frombytes("RGBA", rgba.size, out_bytes)
        if image.mode == "RGBA":
            out_rgba.info.update(image.info)
            return out_rgba
        try:
            converted = out_rgba.convert(image.mode)
            converted.info.update(image.info)
            return converted
        finally:
            out_rgba.close()
    finally:
        rgba.close()


def apply_adjustment_pipeline(
    base_image: Image.Image,
    params: AdjustmentParams,
    *,
    quick_lut: Optional[bytes] = None,
    quick_sat: Optional[float] = None,
    clarity_image: Optional[Image.Image] = None,
    force_python: bool = False,
) -> Image.Image:
    """依固定順序套用完整濾鏡與微調管線：清晰度 → 快速修復 → 風格 → 白平衡 → 細緻調整。"""
    if quick_lut is None or quick_sat is None:
        quick_lut, quick_sat = compute_quick_fix_stage(base_image, params)

    stage_input = clarity_image if (params.clarity and clarity_image is not None) else (
        apply_clarity(base_image, force_python=force_python) if params.clarity else base_image
    )
    close_stage_input = params.clarity and clarity_image is None

    try:
        preset = STYLE_PRESET_MAP.get(params.style_id or "")
        if preset is not None and params.style_strength > 0:
            style_lut = preset.lut_bytes
            style_sat = preset.saturation
            shadow_tint = preset.shadow_tint
            highlight_tint = preset.highlight_tint
            strength = max(0.0, min(1.0, params.style_strength / 100.0))
        else:
            style_lut = IDENTITY_RGB_LUT
            style_sat = 1.0
            shadow_tint = (0.0, 0.0, 0.0)
            highlight_tint = (0.0, 0.0, 0.0)
            strength = 0.0

        return apply_color_pipeline(
            stage_input,
            quick_lut=quick_lut,
            quick_sat=quick_sat,
            style_lut=style_lut,
            style_sat=style_sat,
            shadow_tint=shadow_tint,
            highlight_tint=highlight_tint,
            strength=strength,
            temp=params.temp,
            tint=params.tint,
            brightness=params.brightness,
            contrast=params.contrast,
            saturation=params.saturation,
            force_python=force_python,
        )
    finally:
        if close_stage_input and stage_input is not base_image:
            stage_input.close()


def render_style_thumbnail(
    sample_rgb: Image.Image,
    preset_id: str,
    strength: int = DEFAULT_STYLE_STRENGTH,
    *,
    force_python: bool = True,
) -> Image.Image:
    """為主執行緒縮圖預覽卡渲染單一風格預覽（僅套用該風格，不疊加滑桿與快速修復）。"""
    preset = STYLE_PRESET_MAP[preset_id]
    return apply_color_pipeline(
        sample_rgb,
        style_lut=preset.lut_bytes,
        style_sat=preset.saturation,
        shadow_tint=preset.shadow_tint,
        highlight_tint=preset.highlight_tint,
        strength=max(0.0, min(1.0, strength / 100.0)),
        force_python=force_python,
    )
