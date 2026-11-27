use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

/// 驗證影像緩衝區與通道參數，確保不會發生越界存取或除以零。
fn validate_image_buffer(
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
) -> Result<bool, String> {
    if channels < 3 {
        return Err(format!("channels 必須至少為 3，收到: {}", channels));
    }
    if width == 0 || height == 0 {
        if image_bytes.is_empty() {
            return Ok(true);
        }
        return Err("影像寬度或高度為 0 時，位元組緩衝區必須為空".to_string());
    }
    let expected_len = (width as usize)
        .checked_mul(height as usize)
        .and_then(|pixels| pixels.checked_mul(channels))
        .ok_or_else(|| "影像尺寸計算發生整數溢位".to_string())?;
    if image_bytes.len() != expected_len {
        return Err(format!(
            "影像位元組長度不符: 預期 {} bytes，實際 {} bytes",
            expected_len,
            image_bytes.len()
        ));
    }
    Ok(false)
}

/// 純 Rust 白平衡實作，供 PyO3 與單元測試共用。
pub(crate) fn apply_white_balance_inner(
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    temp: i32,
    tint: i32,
) -> Result<Vec<u8>, String> {
    if validate_image_buffer(image_bytes, width, height, channels)? {
        return Ok(Vec::new());
    }

    let mut result = image_bytes.to_vec();

    let temp_factor = temp as f32 / 100.0;
    let tint_factor = tint as f32 / 100.0;

    let (r_temp_mult, b_temp_mult) = if temp_factor > 0.0 {
        (1.0 + temp_factor * 0.8, 1.0 - temp_factor * 0.5)
    } else {
        (1.0 + temp_factor * 0.5, 1.0 - temp_factor * 0.8)
    };

    let g_tint_mult = 1.0 + tint_factor * 0.6;
    let rb_tint_mult = 1.0 - tint_factor * 0.1;

    let r_mult = r_temp_mult * rb_tint_mult;
    let g_mult = g_tint_mult;
    let b_mult = b_temp_mult * rb_tint_mult;

    // 平行處理每個像素
    result.par_chunks_exact_mut(channels).for_each(|pixel| {
        let r = (pixel[0] as f32 * r_mult).clamp(0.0, 255.0) as u8;
        let g = (pixel[1] as f32 * g_mult).clamp(0.0, 255.0) as u8;
        let b = (pixel[2] as f32 * b_mult).clamp(0.0, 255.0) as u8;

        pixel[0] = r;
        pixel[1] = g;
        pixel[2] = b;
    });

    Ok(result)
}

/// 純 Rust 細部調整實作 (亮度、對比、飽和度)，供 PyO3 與單元測試共用。
pub(crate) fn apply_fine_tune_inner(
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    brightness: f32,
    contrast: f32,
    saturation: f32,
) -> Result<Vec<u8>, String> {
    if validate_image_buffer(image_bytes, width, height, channels)? {
        return Ok(Vec::new());
    }

    let mut result = image_bytes.to_vec();

    // 如果所有因子都接近 1.0，直接回傳
    if (brightness - 1.0).abs() < 1e-4
        && (contrast - 1.0).abs() < 1e-4
        && (saturation - 1.0).abs() < 1e-4
    {
        return Ok(result);
    }

    // 計算平均亮度 (L) 作為對比度的基準點
    // 使用 BT.601 權重：L = 0.299*R + 0.587*G + 0.114*B
    let mut mean_l_val = 127.5; // 預設值，若對比度要調整才去精算
    if (contrast - 1.0).abs() >= 1e-4 {
        let total_l: f64 = image_bytes
            .par_chunks_exact(channels)
            .map(|p| {
                let r = p[0] as f64 * brightness as f64;
                let g = p[1] as f64 * brightness as f64;
                let b = p[2] as f64 * brightness as f64;
                0.299 * r + 0.587 * g + 0.114 * b
            })
            .sum();
        mean_l_val = (total_l / (width as f64 * height as f64)) as f32;
    }

    // 平行處理每個像素
    result.par_chunks_exact_mut(channels).for_each(|pixel| {
        let mut r = pixel[0] as f32;
        let mut g = pixel[1] as f32;
        let mut b = pixel[2] as f32;

        // 1. 亮度 (Brightness)
        if (brightness - 1.0).abs() >= 1e-4 {
            r *= brightness;
            g *= brightness;
            b *= brightness;
        }

        // 2. 對比度 (Contrast)
        if (contrast - 1.0).abs() >= 1e-4 {
            r = mean_l_val + (r - mean_l_val) * contrast;
            g = mean_l_val + (g - mean_l_val) * contrast;
            b = mean_l_val + (b - mean_l_val) * contrast;
        }

        // 3. 飽和度 (Saturation)
        if (saturation - 1.0).abs() >= 1e-4 {
            let l = 0.299 * r + 0.587 * g + 0.114 * b;
            r = l + (r - l) * saturation;
            g = l + (g - l) * saturation;
            b = l + (b - l) * saturation;
        }

        // 夾持並轉回 u8
        pixel[0] = r.clamp(0.0, 255.0) as u8;
        pixel[1] = g.clamp(0.0, 255.0) as u8;
        pixel[2] = b.clamp(0.0, 255.0) as u8;
    });

    Ok(result)
}

/// 白平衡調整（釋放 Python GIL 以免阻塞 UI 執行緒）。
/// temp_factor = temp / 100.0, tint_factor = tint / 100.0
#[pyfunction]
pub fn apply_white_balance(
    py: Python<'_>,
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    temp: i32,
    tint: i32,
) -> PyResult<Vec<u8>> {
    let owned = image_bytes.to_vec();
    py.detach(move || apply_white_balance_inner(&owned, width, height, channels, temp, tint))
        .map_err(PyValueError::new_err)
}

/// 細部調整 (亮度、對比、飽和度，釋放 Python GIL 以免阻塞 UI 執行緒)。
/// brightness, contrast, saturation 為增強因子 (如 1.0 代表不變)
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn apply_fine_tune(
    py: Python<'_>,
    image_bytes: &[u8],
    width: u32,
    height: u32,
    channels: usize,
    brightness: f32,
    contrast: f32,
    saturation: f32,
) -> PyResult<Vec<u8>> {
    let owned = image_bytes.to_vec();
    py.detach(move || {
        apply_fine_tune_inner(
            &owned,
            width,
            height,
            channels,
            brightness,
            contrast,
            saturation,
        )
    })
    .map_err(PyValueError::new_err)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_white_balance_neutral_and_warm() {
        let pixels = vec![100, 120, 140, 200];
        let neutral = apply_white_balance_inner(&pixels, 1, 1, 4, 0, 0).unwrap();
        assert_eq!(neutral, pixels);

        let warm = apply_white_balance_inner(&pixels, 1, 1, 4, 50, 0).unwrap();
        assert!(warm[0] > pixels[0]);
        assert!(warm[2] < pixels[2]);
        assert_eq!(warm[3], 200);
    }

    #[test]
    fn test_fine_tune_identity_and_scaling() {
        let pixels = vec![100, 80, 60, 42, 50, 40, 30, 99];
        let identity = apply_fine_tune_inner(&pixels, 2, 1, 4, 1.0, 1.0, 1.0).unwrap();
        assert_eq!(identity, pixels);

        let brighter = apply_fine_tune_inner(&pixels, 2, 1, 4, 1.5, 1.0, 1.0).unwrap();
        assert_eq!(brighter, vec![150, 120, 90, 42, 75, 60, 45, 99]);

        let contrasted = apply_fine_tune_inner(&pixels, 2, 1, 4, 1.0, 1.5, 0.8).unwrap();
        assert_eq!(contrasted.len(), pixels.len());
        assert_eq!(contrasted[3], 42);
        assert_eq!(contrasted[7], 99);
    }

    #[test]
    fn test_validation_rejects_invalid_inputs() {
        assert!(apply_white_balance_inner(&[1, 2], 1, 1, 2, 0, 0).is_err());
        assert!(apply_fine_tune_inner(&[1, 2], 1, 1, 2, 1.0, 1.0, 1.0).is_err());
        assert!(apply_white_balance_inner(&[1, 2, 3], 2, 2, 3, 0, 0).is_err());
        assert!(apply_fine_tune_inner(&[1, 2, 3], 0, 0, 3, 1.0, 1.5, 1.0).is_err());
        assert_eq!(
            apply_fine_tune_inner(&[], 0, 0, 4, 1.0, 1.5, 1.0).unwrap(),
            Vec::<u8>::new()
        );
    }
}
