use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::image_ops::validate_image_buffer;

const LUT_LEN: usize = 768;
const MAX_PIPELINE_PIXELS: u64 = 178_956_970;

struct PipelineConfig<'a> {
    quick_lut: &'a [u8],
    quick_sat: f32,
    style_lut: &'a [u8],
    style_sat: f32,
    shadow_tint: (f32, f32, f32),
    highlight_tint: (f32, f32, f32),
    strength: f32,
    r_mult: f32,
    g_mult: f32,
    b_mult: f32,
    apply_wb: bool,
    brightness: f32,
    contrast: f32,
    saturation: f32,
}

fn validate_lut(lut: &[u8], name: &str) -> Result<(), String> {
    if lut.len() != LUT_LEN {
        return Err(format!("{} 長度必須為 {} bytes，收到: {}", name, LUT_LEN, lut.len()));
    }
    Ok(())
}

fn validate_pixel_limit(width: u32, height: u32) -> Result<(), String> {
    let pixels = (width as u64)
        .checked_mul(height as u64)
        .ok_or_else(|| "影像尺寸計算發生整數溢位".to_string())?;
    if pixels > MAX_PIPELINE_PIXELS {
        return Err(format!(
            "影像像素數超過安全限制 ({} > {})",
            pixels, MAX_PIPELINE_PIXELS
        ));
    }
    Ok(())
}

fn wb_multipliers(temp: i32, tint: i32) -> (f32, f32, f32) {
    let temp_factor = temp as f32 / 100.0;
    let tint_factor = tint as f32 / 100.0;
    let (r_temp, b_temp) = if temp_factor > 0.0 {
        (1.0 + temp_factor * 0.8, 1.0 - temp_factor * 0.5)
    } else {
        (1.0 + temp_factor * 0.5, 1.0 - temp_factor * 0.8)
    };
    let g_mult = 1.0 + tint_factor * 0.6;
    let rb_tint = 1.0 - tint_factor * 0.1;
    (r_temp * rb_tint, g_mult, b_temp * rb_tint)
}

#[inline]
fn eval_pre_contrast(pixel: &[u8], cfg: &PipelineConfig<'_>) -> (f32, f32, f32) {
    let mut r = cfg.quick_lut[pixel[0] as usize] as f32;
    let mut g = cfg.quick_lut[256 + pixel[1] as usize] as f32;
    let mut b = cfg.quick_lut[512 + pixel[2] as usize] as f32;

    if (cfg.quick_sat - 1.0).abs() >= 1e-4 {
        let lq = 0.299 * r + 0.587 * g + 0.114 * b;
        r = lq + cfg.quick_sat * (r - lq);
        g = lq + cfg.quick_sat * (g - lq);
        b = lq + cfg.quick_sat * (b - lq);
    }

    if cfg.strength > 1e-4 {
        let (r0, g0, b0) = (r, g, b);
        let ir = r0.round().clamp(0.0, 255.0) as usize;
        let ig = g0.round().clamp(0.0, 255.0) as usize;
        let ib = b0.round().clamp(0.0, 255.0) as usize;

        let r1 = cfg.style_lut[ir] as f32;
        let g1 = cfg.style_lut[256 + ig] as f32;
        let b1 = cfg.style_lut[512 + ib] as f32;

        let l1 = 0.299 * r1 + 0.587 * g1 + 0.114 * b1;
        let r2 = l1 + cfg.style_sat * (r1 - l1);
        let g2 = l1 + cfg.style_sat * (g1 - l1);
        let b2 = l1 + cfg.style_sat * (b1 - l1);

        let l_norm = (l1 / 255.0).clamp(0.0, 1.0);
        let sw = (1.0 - l_norm) * (1.0 - l_norm);
        let hw = l_norm * l_norm;
        let r3 = r2 + sw * cfg.shadow_tint.0 + hw * cfg.highlight_tint.0;
        let g3 = g2 + sw * cfg.shadow_tint.1 + hw * cfg.highlight_tint.1;
        let b3 = b2 + sw * cfg.shadow_tint.2 + hw * cfg.highlight_tint.2;

        r = (r0 + (r3 - r0) * cfg.strength).clamp(0.0, 255.0);
        g = (g0 + (g3 - g0) * cfg.strength).clamp(0.0, 255.0);
        b = (b0 + (b3 - b0) * cfg.strength).clamp(0.0, 255.0);
    }

    if cfg.apply_wb {
        r = (r * cfg.r_mult).clamp(0.0, 255.0);
        g = (g * cfg.g_mult).clamp(0.0, 255.0);
        b = (b * cfg.b_mult).clamp(0.0, 255.0);
    }

    if (cfg.brightness - 1.0).abs() >= 1e-4 {
        r *= cfg.brightness;
        g *= cfg.brightness;
        b *= cfg.brightness;
    }

    (r, g, b)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn apply_color_pipeline_inner(
    mut result: Vec<u8>,
    width: u32,
    height: u32,
    channels: usize,
    quick_lut: &[u8],
    quick_sat: f32,
    style_lut: &[u8],
    style_sat: f32,
    shadow_tint: (f32, f32, f32),
    highlight_tint: (f32, f32, f32),
    strength: f32,
    temp: i32,
    tint: i32,
    brightness: f32,
    contrast: f32,
    saturation: f32,
) -> Result<Vec<u8>, String> {
    validate_lut(quick_lut, "quick_lut")?;
    validate_lut(style_lut, "style_lut")?;
    validate_pixel_limit(width, height)?;
    if validate_image_buffer(&result, width, height, channels)? {
        return Ok(Vec::new());
    }

    let (r_mult, g_mult, b_mult) = wb_multipliers(temp, tint);
    let cfg = PipelineConfig {
        quick_lut,
        quick_sat,
        style_lut,
        style_sat,
        shadow_tint,
        highlight_tint,
        strength,
        r_mult,
        g_mult,
        b_mult,
        apply_wb: temp != 0 || tint != 0,
        brightness,
        contrast,
        saturation,
    };

    let need_contrast = (cfg.contrast - 1.0).abs() >= 1e-4;
    let need_sat = (cfg.saturation - 1.0).abs() >= 1e-4;

    let mut mean_l_val = 127.5_f32;
    if need_contrast {
        let total_l: f64 = result
            .par_chunks_exact(channels)
            .map(|pixel| {
                let (r, g, b) = eval_pre_contrast(pixel, &cfg);
                0.299 * (r as f64) + 0.587 * (g as f64) + 0.114 * (b as f64)
            })
            .sum();
        mean_l_val = (total_l / (width as f64 * height as f64)) as f32;
    }

    result.par_chunks_exact_mut(channels).for_each(|pixel| {
        let (mut r, mut g, mut b) = eval_pre_contrast(pixel, &cfg);

        if need_contrast {
            r = mean_l_val + (r - mean_l_val) * cfg.contrast;
            g = mean_l_val + (g - mean_l_val) * cfg.contrast;
            b = mean_l_val + (b - mean_l_val) * cfg.contrast;
        }

        if need_sat {
            let lf = 0.299 * r + 0.587 * g + 0.114 * b;
            r = lf + cfg.saturation * (r - lf);
            g = lf + cfg.saturation * (g - lf);
            b = lf + cfg.saturation * (b - lf);
        }

        pixel[0] = r.round().clamp(0.0, 255.0) as u8;
        pixel[1] = g.round().clamp(0.0, 255.0) as u8;
        pixel[2] = b.round().clamp(0.0, 255.0) as u8;
    });

    Ok(result)
}

pub(crate) fn apply_clarity_detail_inner(
    mut result: Vec<u8>,
    blur_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    amount: f32,
) -> Result<Vec<u8>, String> {
    validate_pixel_limit(width, height)?;
    let is_empty = validate_image_buffer(&result, width, height, channels)?;
    if blur_bytes.len() != result.len() {
        return Err(format!(
            "模糊緩衝區長度不符: 預期 {} bytes，實際 {} bytes",
            result.len(),
            blur_bytes.len()
        ));
    }
    if is_empty {
        return Ok(Vec::new());
    }

    let inv_255 = 1.0_f32 / 255.0_f32;
    result
        .par_chunks_exact_mut(channels)
        .zip(blur_bytes.par_chunks_exact(channels))
        .for_each(|(orig, blur)| {
            let r0 = orig[0] as f32;
            let g0 = orig[1] as f32;
            let b0 = orig[2] as f32;
            let luma = 0.299 * r0 + 0.587 * g0 + 0.114 * b0;
            let norm_l = luma * inv_255;
            let weight = 4.0 * norm_l * (1.0 - norm_l);
            let scale = weight * amount;

            let r = r0 + (r0 - blur[0] as f32) * scale;
            let g = g0 + (g0 - blur[1] as f32) * scale;
            let b = b0 + (b0 - blur[2] as f32) * scale;

            orig[0] = r.round().clamp(0.0, 255.0) as u8;
            orig[1] = g.round().clamp(0.0, 255.0) as u8;
            orig[2] = b.round().clamp(0.0, 255.0) as u8;
        });

    Ok(result)
}

/// 單 pass 平行色彩融合管線：快速修復 LUT → 風格（LUT→飽和→分離色調→混合）→ 白平衡 → 細緻調整。
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn apply_color_pipeline(
    py: Python<'_>,
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    quick_lut: &[u8],
    quick_sat: f32,
    style_lut: &[u8],
    style_sat: f32,
    shadow_tint: (f32, f32, f32),
    highlight_tint: (f32, f32, f32),
    strength: f32,
    temp: i32,
    tint: i32,
    brightness: f32,
    contrast: f32,
    saturation: f32,
) -> PyResult<Vec<u8>> {
    let owned = image_bytes.to_vec();
    let owned_quick_lut = quick_lut.to_vec();
    let owned_style_lut = style_lut.to_vec();
    py.detach(move || {
        apply_color_pipeline_inner(
            owned,
            width,
            height,
            channels,
            &owned_quick_lut,
            quick_sat,
            &owned_style_lut,
            style_sat,
            shadow_tint,
            highlight_tint,
            strength,
            temp,
            tint,
            brightness,
            contrast,
            saturation,
        )
    })
    .map_err(PyValueError::new_err)
}

/// 清晰度細節疊加（輸入全圖與 PIL 模糊圖，依中間調遮罩增強細節並保留 Alpha）。
#[pyfunction]
pub fn apply_clarity_detail(
    py: Python<'_>,
    orig_bytes: &[u8],
    blur_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    amount: f32,
) -> PyResult<Vec<u8>> {
    let owned_orig = orig_bytes.to_vec();
    let owned_blur = blur_bytes.to_vec();
    py.detach(move || {
        apply_clarity_detail_inner(owned_orig, &owned_blur, width, height, channels, amount)
    })
    .map_err(PyValueError::new_err)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn identity_lut() -> Vec<u8> {
        let channel: Vec<u8> = (0..=255).collect();
        [channel.clone(), channel.clone(), channel].concat()
    }

    #[test]
    fn test_pipeline_identity_and_alpha_preserved() {
        let lut = identity_lut();
        let pixels = vec![100, 120, 140, 42, 30, 40, 50, 199];
        let out = apply_color_pipeline_inner(
            pixels.clone(),
            2,
            1,
            4,
            &lut,
            1.0,
            &lut,
            1.0,
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0),
            0.0,
            0,
            0,
            1.0,
            1.0,
            1.0,
        )
        .unwrap();
        assert_eq!(out, pixels);
    }

    #[test]
    fn test_chic_bw_preserves_split_tone_at_zero_saturation() {
        let lut = identity_lut();
        // sat=0 後才加上暗部偏藍 (-2, 0, +4) 與亮部偏暖 (+2, +2, +2)
        let dark_pixel = vec![40, 40, 40, 77];
        let out = apply_color_pipeline_inner(
            dark_pixel,
            1,
            1,
            4,
            &lut,
            1.0,
            &lut,
            0.0,
            (-2.0, 0.0, 4.0),
            (2.0, 2.0, 2.0),
            1.0,
            0,
            0,
            1.0,
            1.0,
            1.0,
        )
        .unwrap();
        assert!(out[2] > out[0]);
        assert_eq!(out[3], 77);
    }

    #[test]
    fn test_pipeline_two_pass_contrast_and_validation() {
        let lut = identity_lut();
        let pixels = vec![80, 80, 80, 10, 160, 160, 160, 20];
        let out = apply_color_pipeline_inner(
            pixels,
            2,
            1,
            4,
            &lut,
            1.0,
            &lut,
            1.0,
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0),
            0.0,
            0,
            0,
            1.0,
            1.5,
            1.0,
        )
        .unwrap();
        // mean=120 -> 80 變 60，160 變 180
        assert_eq!(out, vec![60, 60, 60, 10, 180, 180, 180, 20]);

        assert!(apply_color_pipeline_inner(
            vec![0, 0, 0, 0],
            1,
            1,
            4,
            &[0; 10],
            1.0,
            &lut,
            1.0,
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 0.0),
            0.0,
            0,
            0,
            1.0,
            1.0,
            1.0,
        )
        .is_err());
    }

    #[test]
    fn test_clarity_detail_midtone_and_alpha() {
        let orig = vec![140, 140, 140, 88];
        let blur = vec![120, 120, 120, 12];
        let out = apply_clarity_detail_inner(orig, &blur, 1, 1, 4, 0.45).unwrap();
        assert!(out[0] > 140);
        assert_eq!(out[3], 88);
    }
}
