//! Themed window icon, plus Windows shortcuts that launch this executable.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Mutex;

use tauri::Manager;

const ICON_SIZE: u32 = 256;

static THEME_ICON_GEN: AtomicU64 = AtomicU64::new(0);
static SHORTCUT_LOCK: Mutex<()> = Mutex::new(());

fn next_generation() -> u64 {
    THEME_ICON_GEN.fetch_add(1, Ordering::SeqCst) + 1
}

fn is_current(generation: u64) -> bool {
    THEME_ICON_GEN.load(Ordering::SeqCst) == generation
}

fn theme_icon_name(theme_id: &str) -> Result<String, String> {
    match theme_id {
        "sage" | "obsidian" | "aurora" | "amethyst" | "parchment" | "harbor" | "cinder" => {
            Ok(format!("prometheus-theme-{theme_id}.ico"))
        }
        _ => Err("unknown theme".into()),
    }
}

fn decode_base64(input: &str) -> Result<Vec<u8>, String> {
    fn val(byte: u8) -> Result<u8, String> {
        match byte {
            b'A'..=b'Z' => Ok(byte - b'A'),
            b'a'..=b'z' => Ok(byte - b'a' + 26),
            b'0'..=b'9' => Ok(byte - b'0' + 52),
            b'+' => Ok(62),
            b'/' => Ok(63),
            _ => Err("bad base64".into()),
        }
    }

    let bytes = input.as_bytes();
    if bytes.is_empty() || bytes.len() % 4 != 0 {
        return Err("bad base64".into());
    }
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3);
    let mut saw_pad = false;
    for chunk in bytes.chunks(4) {
        if saw_pad || chunk[0] == b'=' || chunk[1] == b'=' {
            return Err("bad base64".into());
        }
        if chunk[2] == b'=' && chunk[3] != b'=' {
            return Err("bad base64".into());
        }
        let pad = usize::from(chunk[2] == b'=') + usize::from(chunk[3] == b'=');
        if pad > 0 {
            saw_pad = true;
        }
        let a = val(chunk[0])?;
        let b = val(chunk[1])?;
        let c = if chunk[2] == b'=' { 0 } else { val(chunk[2])? };
        let d = if chunk[3] == b'=' { 0 } else { val(chunk[3])? };
        out.push((a << 2) | (b >> 4));
        if pad < 2 {
            out.push((b << 4) | (c >> 2));
        }
        if pad < 1 {
            out.push((c << 6) | d);
        }
    }
    Ok(out)
}

fn decode_theme_rgba(encoded: &str, size: u32) -> Result<Vec<u8>, String> {
    if size != ICON_SIZE {
        return Err("icon size must be 256".into());
    }
    if encoded.len() > 349_528 {
        return Err("icon payload is too large".into());
    }
    let rgba = decode_base64(encoded)?;
    if rgba.len() != (ICON_SIZE as usize) * (ICON_SIZE as usize) * 4 {
        return Err("icon pixel count does not match".into());
    }
    Ok(rgba)
}

fn downscale(src: &[u8], src_n: usize, dst_n: usize) -> Vec<u8> {
    let mut dst = vec![0u8; dst_n * dst_n * 4];
    for y in 0..dst_n {
        for x in 0..dst_n {
            let x0 = x * src_n / dst_n;
            let x1 = ((x + 1) * src_n / dst_n).max(x0 + 1);
            let y0 = y * src_n / dst_n;
            let y1 = ((y + 1) * src_n / dst_n).max(y0 + 1);
            let mut acc = [0u64; 4];
            let mut count = 0u64;
            for yy in y0..y1 {
                for xx in x0..x1 {
                    let i = (yy * src_n + xx) * 4;
                    let alpha = src[i + 3] as u64;
                    acc[0] += src[i] as u64 * alpha;
                    acc[1] += src[i + 1] as u64 * alpha;
                    acc[2] += src[i + 2] as u64 * alpha;
                    acc[3] += alpha;
                    count += 1;
                }
            }
            let o = (y * dst_n + x) * 4;
            if acc[3] == 0 {
                continue;
            }
            dst[o] = (acc[0] / acc[3]) as u8;
            dst[o + 1] = (acc[1] / acc[3]) as u8;
            dst[o + 2] = (acc[2] / acc[3]) as u8;
            dst[o + 3] = (acc[3] / count) as u8;
        }
    }
    dst
}

fn mask_stride(size: usize) -> usize {
    (size + 31) / 32 * 4
}

fn dib_image(rgba: &[u8], size: usize) -> Vec<u8> {
    let xor_size = size * size * 4;
    let mask_row = mask_stride(size);
    let mask_size = mask_row * size;
    let mut out = Vec::with_capacity(40 + xor_size + mask_size);
    out.extend_from_slice(&40u32.to_le_bytes());
    out.extend_from_slice(&(size as i32).to_le_bytes());
    out.extend_from_slice(&((size as i32) * 2).to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&32u16.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&(xor_size as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    for y in (0..size).rev() {
        for x in 0..size {
            let i = (y * size + x) * 4;
            out.push(rgba[i + 2]);
            out.push(rgba[i + 1]);
            out.push(rgba[i]);
            out.push(rgba[i + 3]);
        }
    }
    out.extend(std::iter::repeat(0).take(mask_size));
    out
}

fn icon_dim(size: u32) -> u8 {
    if size >= 256 { 0 } else { size as u8 }
}

fn pack_ico(images: &[(u32, Vec<u8>)]) -> Vec<u8> {
    let count = images.len() as u16;
    let mut offset = 6 + 16 * images.len();
    let mut out = Vec::new();
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&count.to_le_bytes());
    for (size, image) in images {
        out.push(icon_dim(*size));
        out.push(icon_dim(*size));
        out.push(0);
        out.push(0);
        out.extend_from_slice(&1u16.to_le_bytes());
        out.extend_from_slice(&32u16.to_le_bytes());
        out.extend_from_slice(&(image.len() as u32).to_le_bytes());
        out.extend_from_slice(&(offset as u32).to_le_bytes());
        offset += image.len();
    }
    for (_, image) in images {
        out.extend_from_slice(image);
    }
    out
}

#[cfg(test)]
fn square_ico(rgba: &[u8], size: u32) -> Vec<u8> {
    pack_ico(&[(size, dib_image(rgba, size as usize))])
}

fn theme_ico(rgba: &[u8]) -> Result<Vec<u8>, String> {
    let full = (ICON_SIZE as usize) * (ICON_SIZE as usize) * 4;
    if rgba.len() != full {
        return Err("icon must be 256".into());
    }
    let sizes = [256u32, 48, 32, 16];
    let mut images = Vec::with_capacity(sizes.len());
    for size in sizes {
        let pixels = if size == ICON_SIZE {
            rgba.to_vec()
        } else {
            downscale(rgba, ICON_SIZE as usize, size as usize)
        };
        images.push((size, dib_image(&pixels, size as usize)));
    }
    Ok(pack_ico(&images))
}

fn icon_dir() -> PathBuf {
    let root = if cfg!(debug_assertions) {
        crate::repo_root().join("user_data")
    } else {
        crate::packaged_data_dir()
    };
    root.join("theme-icons")
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, bytes).map_err(|err| err.to_string())?;
    match std::fs::rename(&tmp, path) {
        Ok(()) => Ok(()),
        Err(_) => {
            let _ = std::fs::remove_file(path);
            std::fs::rename(&tmp, path).map_err(|err| err.to_string())
        }
    }
}

#[cfg(windows)]
fn publish_windows_icon(theme_id: &str, rgba: &[u8], generation: u64) -> Result<(), String> {
    let _guard = SHORTCUT_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    if !is_current(generation) {
        return Ok(());
    }
    let dir = icon_dir();
    std::fs::create_dir_all(&dir).map_err(|err| err.to_string())?;
    let ico_path = dir.join(theme_icon_name(theme_id)?);
    write_atomic(&ico_path, &theme_ico(rgba)?)?;
    let script = dir.join("apply-theme-icon.ps1");
    std::fs::write(&script, include_str!("../windows/theme-icon.ps1"))
        .map_err(|err| err.to_string())?;
    if !is_current(generation) {
        return Ok(());
    }
    let exe = std::env::current_exe().map_err(|err| err.to_string())?;
    run_shortcut_script(&script, &ico_path, &exe)
}

#[cfg(windows)]
fn run_shortcut_script(script: &Path, ico: &Path, exe: &Path) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let output = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-Sta",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
        ])
        .arg(script)
        .env("PROMETHEUS_THEME_ICO", ico)
        .env("PROMETHEUS_THEME_TARGET", exe)
        .creation_flags(CREATE_NO_WINDOW)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|err| err.to_string())?;
    let err = String::from_utf8_lossy(&output.stderr);
    if !err.trim().is_empty() {
        eprintln!("[prometheus] theme shortcut icon: {}", err.trim());
    }
    if !output.status.success() {
        return Err(format!("shortcut update exited {}", output.status));
    }
    let out = String::from_utf8_lossy(&output.stdout);
    if !out.trim().is_empty() {
        eprintln!("[prometheus] theme icon shortcuts:\n{}", out.trim());
    }
    Ok(())
}

#[tauri::command]
pub async fn set_theme_icon(
    app: tauri::AppHandle,
    theme_id: String,
    rgba_base64: String,
    size: u32,
) -> Result<(), String> {
    theme_icon_name(&theme_id)?;
    let generation = next_generation();
    let rgba = decode_theme_rgba(&rgba_base64, size)?;
    if !is_current(generation) {
        return Ok(());
    }
    let icon_result = if let Some(window) = app.get_webview_window("main") {
        window.set_icon(tauri::image::Image::new_owned(rgba.clone(), size, size))
    } else {
        Ok(())
    };
    #[cfg(windows)]
    {
        let theme_for_shortcuts = theme_id;
        let pixels = rgba;
        tauri::async_runtime::spawn_blocking(move || {
            if let Err(err) = publish_windows_icon(&theme_for_shortcuts, &pixels, generation) {
                eprintln!("[prometheus] theme shortcut icon: {err}");
            }
        });
    }
    #[cfg(not(windows))]
    {
        let _ = (theme_id, rgba);
    }
    icon_result.map_err(|err| err.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_decodes_standard_strings() {
        assert_eq!(decode_base64("aGVsbG8=").unwrap(), b"hello");
        assert_eq!(decode_base64("AQI=").unwrap(), [1, 2]);
        assert_eq!(decode_base64("YQ==").unwrap(), b"a");
        assert!(decode_base64("YQ=A").is_err());
        assert!(decode_base64("abc").is_err());
    }

    #[test]
    fn theme_names_stay_inside_the_icon_folder() {
        assert_eq!(theme_icon_name("aurora").unwrap(), "prometheus-theme-aurora.ico");
        assert!(theme_icon_name("../x").is_err());
        assert!(theme_icon_name("sage.ico").is_err());
    }

    #[test]
    fn one_pixel_icon_stores_bgra_and_a_mask() {
        let ico = square_ico(&[255, 0, 0, 255], 1);
        assert_eq!(&ico[0..6], &[0, 0, 1, 0, 1, 0]);
        assert_eq!(ico[6], 1);
        assert_eq!(ico[7], 1);
        let offset = u32::from_le_bytes(ico[18..22].try_into().unwrap()) as usize;
        assert_eq!(offset, 22);
        let xor = &ico[offset + 40..offset + 44];
        assert_eq!(xor, &[0, 0, 255, 255]);
        assert_eq!(&ico[offset + 44..offset + 48], &[0, 0, 0, 0]);
    }

    #[test]
    fn bottom_row_is_stored_first() {
        let rgba = [
            255, 0, 0, 255, // top-left red
            0, 255, 0, 255, // top-right green
            0, 0, 255, 255, // bottom-left blue
            255, 255, 255, 255, // bottom-right white
        ];
        let ico = square_ico(&rgba, 2);
        let offset = u32::from_le_bytes(ico[18..22].try_into().unwrap()) as usize;
        let xor = &ico[offset + 40..offset + 40 + 16];
        assert_eq!(&xor[0..4], &[255, 0, 0, 255]); // blue, BGRA
        assert_eq!(&xor[4..8], &[255, 255, 255, 255]);
    }

    #[test]
    fn downscale_averages_opaque_red() {
        let src = [255u8, 0, 0, 255].repeat(4);
        assert_eq!(downscale(&src, 2, 1), vec![255, 0, 0, 255]);
    }

    #[test]
    fn theme_ico_lists_four_sizes() {
        let rgba = [255u8, 0, 0, 255].repeat(256 * 256);
        let ico = theme_ico(&rgba).unwrap();
        assert_eq!(&ico[0..6], &[0, 0, 1, 0, 4, 0]);
        assert_eq!(ico[6], 0);
        assert_eq!(ico[6 + 16], 48);
        assert_eq!(ico[6 + 32], 32);
        assert_eq!(ico[6 + 48], 16);
        assert!(ico.len() > 256 * 256 * 4);
    }
}
