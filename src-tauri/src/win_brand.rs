//! Brand the dev interpreter so Task Manager shows it as Prometheus.
//!
//! The Processes tab labels a row from the executable icon and the
//! `FileDescription` version string, then nests that process under the window
//! that started it. The desktop shell is already named Prometheus. The API
//! process is CPython, whose own description is "Python", so a copy living
//! next to that interpreter carries the flame icon and a Prometheus description.

use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

const BRAND_VERSION: &str = "1";
const RT_ICON: u16 = 3;
const RT_GROUP_ICON: u16 = 14;
const RT_VERSION: u16 = 16;
const LANG_EN_US: u16 = 0x0409;

#[link(name = "kernel32")]
extern "system" {
    fn LoadLibraryExW(name: *const u16, file: isize, flags: u32) -> isize;
    fn FreeLibrary(module: isize) -> i32;
    fn EnumResourceNamesW(
        module: isize,
        type_: *const u16,
        enum_func: extern "system" fn(isize, *const u16, *const u16, isize) -> i32,
        param: isize,
    ) -> i32;
    fn EnumResourceLanguagesW(
        module: isize,
        type_: *const u16,
        name: *const u16,
        enum_func: extern "system" fn(isize, *const u16, *const u16, u16, isize) -> i32,
        param: isize,
    ) -> i32;
    fn BeginUpdateResourceW(file: *const u16, delete_existing: i32) -> isize;
    fn UpdateResourceW(
        handle: isize,
        type_: *const u16,
        name: *const u16,
        language: u16,
        data: *const u8,
        size: u32,
    ) -> i32;
    fn EndUpdateResourceW(handle: isize, discard: i32) -> i32;
}

struct Found {
    kind: u16,
    name: ResName,
    lang: u16,
}

enum ResName {
    Id(u16),
    Text(Vec<u16>),
}

fn make_int(id: u16) -> *const u16 {
    id as usize as *const u16
}

fn wide_path(path: &Path) -> Vec<u16> {
    use std::os::windows::ffi::OsStrExt;
    path.as_os_str().encode_wide().chain(std::iter::once(0)).collect()
}

fn copy_name(name: *const u16) -> ResName {
    let value = name as usize;
    if value <= 0xFFFF {
        return ResName::Id(value as u16);
    }
    let mut text = Vec::new();
    unsafe {
        let mut cursor = name;
        for _ in 0..512 {
            let unit = *cursor;
            text.push(unit);
            if unit == 0 {
                break;
            }
            cursor = cursor.add(1);
        }
    }
    if text.last().copied() != Some(0) {
        text.push(0);
    }
    ResName::Text(text)
}

extern "system" fn on_name(module: isize, ty: *const u16, name: *const u16, param: isize) -> i32 {
    unsafe {
        EnumResourceLanguagesW(module, ty, name, on_lang, param);
    }
    1
}

extern "system" fn on_lang(
    _module: isize,
    ty: *const u16,
    name: *const u16,
    lang: u16,
    param: isize,
) -> i32 {
    let kind = ty as usize;
    if kind > 0xFFFF {
        return 1;
    }
    let found = unsafe { &mut *(param as *mut Vec<Found>) };
    found.push(Found {
        kind: kind as u16,
        name: copy_name(name),
        lang,
    });
    1
}

fn enum_resources(path: &Path) -> io::Result<Vec<Found>> {
    let wide = wide_path(path);
    unsafe {
        let module = LoadLibraryExW(wide.as_ptr(), 0, 0x22);
        if module == 0 {
            return Err(io::Error::last_os_error());
        }
        let mut found = Vec::new();
        for kind in [RT_ICON, RT_GROUP_ICON, RT_VERSION] {
            EnumResourceNamesW(
                module,
                make_int(kind),
                on_name,
                &mut found as *mut Vec<Found> as isize,
            );
        }
        FreeLibrary(module);
        Ok(found)
    }
}

fn name_ptr<'a>(name: &'a ResName, buf: &'a mut Vec<u16>) -> *const u16 {
    match name {
        ResName::Id(id) => make_int(*id),
        ResName::Text(text) => {
            buf.clear();
            buf.extend_from_slice(text);
            if buf.last().copied() != Some(0) {
                buf.push(0);
            }
            buf.as_ptr()
        }
    }
}

fn update_resources(path: &Path, edits: impl FnOnce(isize) -> io::Result<()>) -> io::Result<()> {
    let wide = wide_path(path);
    unsafe {
        let handle = BeginUpdateResourceW(wide.as_ptr(), 0);
        if handle == 0 {
            return Err(io::Error::last_os_error());
        }
        let edited = edits(handle);
        let discard = if edited.is_ok() { 0 } else { 1 };
        let ended = EndUpdateResourceW(handle, discard);
        edited?;
        if ended == 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

struct IcoImage {
    header: [u8; 12],
    bytes: Vec<u8>,
}

fn parse_ico(data: &[u8]) -> io::Result<Vec<IcoImage>> {
    if data.len() < 6 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "icon is too small"));
    }
    let reserved = u16::from_le_bytes([data[0], data[1]]);
    let kind = u16::from_le_bytes([data[2], data[3]]);
    let count = u16::from_le_bytes([data[4], data[5]]) as usize;
    if reserved != 0 || kind != 1 || count == 0 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "icon header is not an ico"));
    }
    let table = 6 + count * 16;
    if data.len() < table {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "icon directory is truncated"));
    }
    let mut images = Vec::with_capacity(count);
    for index in 0..count {
        let entry = &data[6 + index * 16..6 + (index + 1) * 16];
        let size = u32::from_le_bytes(entry[8..12].try_into().unwrap()) as usize;
        let offset = u32::from_le_bytes(entry[12..16].try_into().unwrap()) as usize;
        let end = offset.checked_add(size).ok_or_else(|| {
            io::Error::new(io::ErrorKind::InvalidData, "icon image size overflows")
        })?;
        if end > data.len() || size == 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "icon image is out of range"));
        }
        let mut header = [0u8; 12];
        header.copy_from_slice(&entry[..12]);
        images.push(IcoImage {
            header,
            bytes: data[offset..end].to_vec(),
        });
    }
    Ok(images)
}

fn group_icon(images: &[IcoImage]) -> Vec<u8> {
    let mut out = Vec::with_capacity(6 + images.len() * 14);
    out.extend_from_slice(&0u16.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&(images.len() as u16).to_le_bytes());
    for (index, image) in images.iter().enumerate() {
        out.extend_from_slice(&image.header);
        out.extend_from_slice(&((index as u16) + 1).to_le_bytes());
    }
    out
}

fn push_u16(buf: &mut Vec<u8>, value: u16) {
    buf.extend_from_slice(&value.to_le_bytes());
}

fn push_u32(buf: &mut Vec<u8>, value: u32) {
    buf.extend_from_slice(&value.to_le_bytes());
}

fn push_utf16(buf: &mut Vec<u8>, text: &str) {
    for unit in text.encode_utf16() {
        push_u16(buf, unit);
    }
    push_u16(buf, 0);
}

fn string_entry(key: &str, value: &str) -> Vec<u8> {
    let mut body = Vec::new();
    push_utf16(&mut body, key);
    // Header is 6 bytes, so pad until the value starts on a 32-bit boundary.
    while (6 + body.len()) % 4 != 0 {
        body.push(0);
    }
    let mut value_bytes = Vec::new();
    push_utf16(&mut value_bytes, value);
    let words = (value_bytes.len() / 2) as u16;
    body.extend_from_slice(&value_bytes);
    let mut out = Vec::new();
    push_u16(&mut out, (6 + body.len()) as u16);
    push_u16(&mut out, words);
    push_u16(&mut out, 1);
    out.extend_from_slice(&body);
    out
}

fn container(key: &str, children: &[Vec<u8>]) -> Vec<u8> {
    let mut body = Vec::new();
    push_utf16(&mut body, key);
    while (6 + body.len()) % 4 != 0 {
        body.push(0);
    }
    for child in children {
        while (6 + body.len()) % 4 != 0 {
            body.push(0);
        }
        body.extend_from_slice(child);
    }
    block_from_body(0, 1, &body)
}

fn block_from_body(value_len: u16, kind: u16, body: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(6 + body.len());
    push_u16(&mut out, (6 + body.len()) as u16);
    push_u16(&mut out, value_len);
    push_u16(&mut out, kind);
    out.extend_from_slice(body);
    out
}

fn fixed_file_info() -> Vec<u8> {
    let mut body = Vec::with_capacity(52);
    push_u32(&mut body, 0xFEEF04BD);
    push_u32(&mut body, 0x0001_0000);
    push_u32(&mut body, 0x0000_0001); // 0.1
    push_u32(&mut body, 0x0003_0000); // 3.0
    push_u32(&mut body, 0x0000_0001);
    push_u32(&mut body, 0x0003_0000);
    push_u32(&mut body, 0x3F);
    push_u32(&mut body, 0);
    push_u32(&mut body, 0x0004_0004);
    push_u32(&mut body, 1);
    push_u32(&mut body, 0);
    push_u32(&mut body, 0);
    push_u32(&mut body, 0);
    body
}

fn translation_entry() -> Vec<u8> {
    let mut body = Vec::new();
    push_utf16(&mut body, "Translation");
    while (6 + body.len()) % 4 != 0 {
        body.push(0);
    }
    push_u16(&mut body, LANG_EN_US);
    push_u16(&mut body, 1200);
    block_from_body(4, 0, &body)
}

fn version_resource() -> Vec<u8> {
    let strings = [
        string_entry("CompanyName", "Prometheus"),
        string_entry("FileDescription", "Prometheus"),
        string_entry("FileVersion", "0.1.3.0"),
        string_entry("InternalName", "Prometheus"),
        string_entry("OriginalFilename", "Prometheus.exe"),
        string_entry("ProductName", "Prometheus"),
        string_entry("ProductVersion", "0.1.3.0"),
    ];
    let table = container("040904B0", &strings);
    let info = container("StringFileInfo", &[table]);
    let vars = container("VarFileInfo", &[translation_entry()]);
    let mut body = Vec::new();
    push_utf16(&mut body, "VS_VERSION_INFO");
    while (6 + body.len()) % 4 != 0 {
        body.push(0);
    }
    body.extend_from_slice(&fixed_file_info());
    for child in [info, vars] {
        while (6 + body.len()) % 4 != 0 {
            body.push(0);
        }
        body.extend_from_slice(&child);
    }
    block_from_body(52, 0, &body)
}

fn brand_exe(path: &Path) -> io::Result<()> {
    let images = parse_ico(include_bytes!("../icons/icon.ico"))?;
    let group = group_icon(&images);
    let version = version_resource();
    let existing = enum_resources(path)?;
    if !existing.is_empty() {
        update_resources(path, |handle| {
            let mut name_buf = Vec::new();
            for item in &existing {
                let name = name_ptr(&item.name, &mut name_buf);
                let deleted = unsafe {
                    UpdateResourceW(handle, make_int(item.kind), name, item.lang, std::ptr::null(), 0)
                };
                if deleted == 0 {
                    return Err(io::Error::last_os_error());
                }
            }
            Ok(())
        })?;
    }
    update_resources(path, |handle| {
        for (index, image) in images.iter().enumerate() {
            let added = unsafe {
                UpdateResourceW(
                    handle,
                    make_int(RT_ICON),
                    make_int((index as u16) + 1),
                    LANG_EN_US,
                    image.bytes.as_ptr(),
                    image.bytes.len() as u32,
                )
            };
            if added == 0 {
                return Err(io::Error::last_os_error());
            }
        }
        let group_added = unsafe {
            UpdateResourceW(
                handle,
                make_int(RT_GROUP_ICON),
                make_int(1),
                LANG_EN_US,
                group.as_ptr(),
                group.len() as u32,
            )
        };
        if group_added == 0 {
            return Err(io::Error::last_os_error());
        }
        let version_added = unsafe {
            UpdateResourceW(
                handle,
                make_int(RT_VERSION),
                make_int(1),
                LANG_EN_US,
                version.as_ptr(),
                version.len() as u32,
            )
        };
        if version_added == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    })
}

fn mtime_secs(meta: &fs::Metadata) -> io::Result<u64> {
    meta.modified()
        .ok()
        .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
        .map(|time| time.as_secs())
        .ok_or_else(|| io::Error::other("python timestamp is unavailable"))
}

pub fn cached_host(stamp_path: &Path) -> Option<PathBuf> {
    let text = fs::read_to_string(stamp_path).ok()?;
    let mut lines = text.lines();
    if lines.next()?.trim() != BRAND_VERSION {
        return None;
    }
    let source = PathBuf::from(lines.next()?.trim());
    let dest = PathBuf::from(lines.next()?.trim());
    let len: u64 = lines.next()?.trim().parse().ok()?;
    let mtime: u64 = lines.next()?.trim().parse().ok()?;
    if !dest.is_file() {
        return None;
    }
    let meta = fs::metadata(&source).ok()?;
    if meta.len() != len || mtime_secs(&meta).ok()? != mtime {
        return None;
    }
    Some(dest)
}

fn write_stamp(stamp_path: &Path, source: &Path, dest: &Path) -> io::Result<()> {
    if let Some(parent) = stamp_path.parent() {
        fs::create_dir_all(parent)?;
    }
    let meta = fs::metadata(source)?;
    let body = format!(
        "{BRAND_VERSION}\n{}\n{}\n{}\n{}\n",
        source.display(),
        dest.display(),
        meta.len(),
        mtime_secs(&meta)?
    );
    fs::write(stamp_path, body)
}

/// Copy `python.exe` beside itself as `Prometheus.exe` and give that copy the app icon.
///
/// The copy has to stay in the interpreter directory so Windows can load `python314.dll`
/// and Python can find `Lib` and `pyvenv.cfg`.
pub fn branded_python(source: &Path, stamp_path: &Path) -> io::Result<PathBuf> {
    if let Some(dest) = cached_host(stamp_path) {
        return Ok(dest);
    }
    let dir = source.parent().ok_or_else(|| io::Error::other("python has no directory"))?;
    let dest = dir.join("Prometheus.exe");
    if source == dest.as_path() {
        return Err(io::Error::other("refusing to rewrite python.exe"));
    }
    let temp = dir.join("Prometheus.exe.new");
    fs::copy(source, &temp)?;
    if let Err(err) = brand_exe(&temp) {
        let _ = fs::remove_file(&temp);
        return Err(err);
    }
    if let Err(err) = fs::rename(&temp, &dest) {
        let _ = fs::remove_file(&temp);
        if dest.is_file() {
            return Ok(dest);
        }
        return Err(err);
    }
    eprintln!("[prometheus] API host {}", dest.display());
    if let Err(err) = write_stamp(stamp_path, source, &dest) {
        eprintln!("[prometheus] could not remember the branded host: {err}");
    }
    Ok(dest)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn icon_file_has_images() {
        let images = parse_ico(include_bytes!("../icons/icon.ico")).unwrap();
        assert!(images.len() >= 4);
        assert!(images.iter().all(|image| !image.bytes.is_empty()));
    }

    #[test]
    fn brands_a_python_copy() {
        let python = CommandPython::locate();
        if python.is_none() {
            return;
        }
        let python = python.unwrap();
        let dir = std::env::temp_dir().join(format!("prometheus-brand-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let dest = dir.join("Prometheus.exe");
        fs::copy(&python, &dest).unwrap();
        brand_exe(&dest).unwrap();

        let description = file_description(&dest);
        assert_eq!(description, "Prometheus", "FileDescription was {description:?}");
        let bytes = fs::read(&dest).unwrap();
        let needle: Vec<u8> = "Prometheus"
            .encode_utf16()
            .flat_map(|unit| unit.to_le_bytes())
            .collect();
        assert!(bytes.windows(needle.len()).any(|window| window == needle));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn branded_python_still_runs() {
        let Some(python) = CommandPython::locate() else {
            return;
        };
        let Some(home) = python.parent() else {
            return;
        };
        let dir = std::env::temp_dir().join(format!("prometheus-brand-run-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let dest = dir.join("Prometheus.exe");
        fs::copy(&python, &dest).unwrap();
        for entry in fs::read_dir(home).unwrap().flatten() {
            let name = entry.file_name();
            let lower = name.to_string_lossy().to_ascii_lowercase();
            if lower.ends_with(".dll")
                && (lower.starts_with("python") || lower.starts_with("vcruntime"))
            {
                fs::copy(entry.path(), dir.join(name)).unwrap();
            }
        }
        brand_exe(&dest).unwrap();
        let output = std::process::Command::new(&dest)
            .args(["-c", "import sys; print(sys.version.split()[0])"])
            .env("PYTHONHOME", home)
            .output()
            .expect("branded python");
        assert!(
            output.status.success(),
            "stdout={}\nstderr={}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        let version = String::from_utf8_lossy(&output.stdout);
        assert!(version.trim().starts_with("3."), "{version}");
        let _ = fs::remove_dir_all(&dir);
    }

    fn file_description(path: &Path) -> String {
        let script = format!(
            "(Get-Item -LiteralPath '{}').VersionInfo.FileDescription",
            path.display().to_string().replace('\'', "''")
        );
        let output = std::process::Command::new("powershell")
            .args(["-NoProfile", "-Command", &script])
            .output()
            .expect("powershell");
        String::from_utf8_lossy(&output.stdout).trim().to_string()
    }

    struct CommandPython;

    impl CommandPython {
        fn locate() -> Option<PathBuf> {
            let output = std::process::Command::new("python")
                .args(["-c", "import sys; print(sys.executable)"])
                .output()
                .ok()?;
            if !output.status.success() {
                return None;
            }
            let text = String::from_utf8_lossy(&output.stdout);
            let path = PathBuf::from(text.lines().rev().find(|line| !line.trim().is_empty())?.trim());
            path.is_file().then_some(path)
        }
    }
}
