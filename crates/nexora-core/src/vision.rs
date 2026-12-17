use serde::{Deserialize, Serialize};

#[cfg(not(target_os = "windows"))]
use crate::NexoraError;
use crate::Result;

/// Captured screen region metadata and PNG-encoded bytes.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScreenFrame {
    pub width: u32,
    pub height: u32,
    pub png_base64: String,
}

/// Cross-platform UI accessibility tree node.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiElement {
    pub role: String,
    pub name: String,
    pub bounds: Option<[i32; 4]>,
    pub children: Vec<UiElement>,
}

/// Cross-platform screen capture provider.
pub trait ScreenCapture: Send + Sync {
    fn capture_primary(&self) -> Result<ScreenFrame>;
}

/// Cross-platform OS accessibility / UI tree inspector.
pub trait UiTree: Send + Sync {
    fn inspect_focused_window(&self) -> Result<UiElement>;
}

/// Default OS-aware Desktop Vision & UI Automation adapter.
#[derive(Debug, Default, Clone, Copy)]
pub struct OsDesktopVision;

impl ScreenCapture for OsDesktopVision {
    fn capture_primary(&self) -> Result<ScreenFrame> {
        #[cfg(target_os = "windows")]
        {
            win32_vision::capture_primary_screen()
        }
        #[cfg(target_os = "macos")]
        {
            unix_vision::capture_macos()
        }
        #[cfg(target_os = "linux")]
        {
            unix_vision::capture_linux()
        }
    }
}

impl UiTree for OsDesktopVision {
    fn inspect_focused_window(&self) -> Result<UiElement> {
        #[cfg(target_os = "windows")]
        {
            win32_vision::inspect_foreground_window()
        }
        #[cfg(target_os = "macos")]
        {
            Err(NexoraError::PermissionDenied {
                os_setting: "macOS Accessibility (TCC)".into(),
                instructions: "Grant Accessibility permission in System Settings -> Privacy & Security -> Accessibility.".into(),
            })
        }
        #[cfg(target_os = "linux")]
        {
            Err(NexoraError::PermissionDenied {
                os_setting: "Linux AT-SPI2".into(),
                instructions: "Ensure AT-SPI2 accessibility bus is enabled in your desktop session.".into(),
            })
        }
    }
}

#[cfg(target_os = "windows")]
mod win32_vision {
    use core::ffi::c_void;

    use super::{ScreenFrame, UiElement, base64_encode, encode_rgba_png};
    use crate::{NexoraError, Result};

    type Hwnd = *mut c_void;
    type Hdc = *mut c_void;
    type Hbitmap = *mut c_void;
    type Hgdiobj = *mut c_void;

    const SM_CXSCREEN: i32 = 0;
    const SM_CYSCREEN: i32 = 1;
    const SRCCOPY: u32 = 0x00CC_0020;
    const DIB_RGB_COLORS: u32 = 0;

    #[repr(C)]
    #[derive(Default)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct BitmapInfoHeader {
        bi_size: u32,
        bi_width: i32,
        bi_height: i32,
        bi_planes: u16,
        bi_bit_count: u16,
        bi_compression: u32,
        bi_size_image: u32,
        bi_x_pels_per_meter: i32,
        bi_y_pels_per_meter: i32,
        bi_clr_used: u32,
        bi_clr_important: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct BitmapInfo {
        bmi_header: BitmapInfoHeader,
        bmi_colors: [u32; 1],
    }

    #[link(name = "user32")]
    unsafe extern "system" {
        fn GetSystemMetrics(n_index: i32) -> i32;
        fn GetDC(h_wnd: Hwnd) -> Hdc;
        fn ReleaseDC(h_wnd: Hwnd, h_dc: Hdc) -> i32;
        fn GetForegroundWindow() -> Hwnd;
        fn GetWindowTextW(h_wnd: Hwnd, lp_string: *mut u16, n_max_count: i32) -> i32;
        fn GetWindowRect(h_wnd: Hwnd, lp_rect: *mut Rect) -> i32;
    }

    #[link(name = "gdi32")]
    unsafe extern "system" {
        fn CreateCompatibleDC(hdc: Hdc) -> Hdc;
        fn DeleteDC(hdc: Hdc) -> i32;
        fn CreateCompatibleBitmap(hdc: Hdc, cx: i32, cy: i32) -> Hbitmap;
        fn SelectObject(hdc: Hdc, h: Hgdiobj) -> Hgdiobj;
        fn DeleteObject(ho: Hgdiobj) -> i32;
        fn BitBlt(
            hdc: Hdc,
            x: i32,
            y: i32,
            cx: i32,
            cy: i32,
            hdc_src: Hdc,
            x1: i32,
            y1: i32,
            rop: u32,
        ) -> i32;
        fn GetDIBits(
            hdc: Hdc,
            hbm: Hbitmap,
            start: u32,
            c_lines: u32,
            lpv_bits: *mut c_void,
            lpbmi: *mut BitmapInfo,
            usage: u32,
        ) -> i32;
    }

    pub fn capture_primary_screen() -> Result<ScreenFrame> {
        let width = unsafe { GetSystemMetrics(SM_CXSCREEN) };
        let height = unsafe { GetSystemMetrics(SM_CYSCREEN) };
        if width <= 0 || height <= 0 {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Windows Desktop Capture".into(),
                instructions: "No active interactive display session available.".into(),
            });
        }

        let screen_dc = unsafe { GetDC(core::ptr::null_mut()) };
        if screen_dc.is_null() {
            return Err(NexoraError::Io(std::io::Error::last_os_error()));
        }

        let mem_dc = unsafe { CreateCompatibleDC(screen_dc) };
        let bmp = unsafe { CreateCompatibleBitmap(screen_dc, width, height) };
        if mem_dc.is_null() || bmp.is_null() {
            if !bmp.is_null() {
                unsafe { DeleteObject(bmp) };
            }
            if !mem_dc.is_null() {
                unsafe { DeleteDC(mem_dc) };
            }
            unsafe { ReleaseDC(core::ptr::null_mut(), screen_dc) };
            return Err(NexoraError::Io(std::io::Error::last_os_error()));
        }

        let prev = unsafe { SelectObject(mem_dc, bmp) };
        let blt_ok = unsafe { BitBlt(mem_dc, 0, 0, width, height, screen_dc, 0, 0, SRCCOPY) };

        let mut bmi = BitmapInfo::default();
        bmi.bmi_header.bi_size = size_of::<BitmapInfoHeader>() as u32;
        bmi.bmi_header.bi_width = width;
        bmi.bmi_header.bi_height = -height; // Top-down DIB
        bmi.bmi_header.bi_planes = 1;
        bmi.bmi_header.bi_bit_count = 32;

        let mut bgra = vec![0u8; (width as usize) * (height as usize) * 4];
        let lines = unsafe {
            GetDIBits(
                mem_dc,
                bmp,
                0,
                height as u32,
                bgra.as_mut_ptr().cast(),
                &raw mut bmi,
                DIB_RGB_COLORS,
            )
        };

        unsafe {
            SelectObject(mem_dc, prev);
            DeleteObject(bmp);
            DeleteDC(mem_dc);
            ReleaseDC(core::ptr::null_mut(), screen_dc);
        }

        if blt_ok == 0 || lines == 0 {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Windows Desktop Capture".into(),
                instructions: "GDI BitBlt/GetDIBits failed (desktop may be locked or headless).".into(),
            });
        }

        // Convert BGRA -> RGBA in place.
        for px in bgra.as_chunks_mut::<4>().0 {
            px.swap(0, 2);
            px[3] = 255;
        }

        let png = encode_rgba_png(width as u32, height as u32, &bgra);
        Ok(ScreenFrame {
            width: width as u32,
            height: height as u32,
            png_base64: base64_encode(&png),
        })
    }

    pub fn inspect_foreground_window() -> Result<UiElement> {
        let hwnd = unsafe { GetForegroundWindow() };
        if hwnd.is_null() {
            return Err(NexoraError::PermissionDenied {
                os_setting: "Windows UI Automation".into(),
                instructions: "No foreground window is currently active.".into(),
            });
        }

        let mut buf = [0u16; 512];
        let len = unsafe { GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32) };
        let title = if len > 0 {
            String::from_utf16_lossy(&buf[..len as usize])
        } else {
            String::from("Untitled Window")
        };

        let mut rect = Rect::default();
        let has_rect = unsafe { GetWindowRect(hwnd, &raw mut rect) } != 0;

        Ok(UiElement {
            role: "Window".to_string(),
            name: title,
            bounds: has_rect.then_some([
                rect.left,
                rect.top,
                rect.right - rect.left,
                rect.bottom - rect.top,
            ]),
            children: Vec::new(),
        })
    }
}

#[cfg(any(target_os = "macos", target_os = "linux"))]
mod unix_vision {
    use super::{ScreenFrame, base64_encode};
    #[cfg(not(target_os = "windows"))]
use crate::NexoraError;
use crate::Result;

    #[cfg(target_os = "macos")]
    pub fn capture_macos() -> Result<ScreenFrame> {
        let tmp = std::env::temp_dir().join(format!("nexora_cap_{}.png", std::process::id()));
        let status = std::process::Command::new("screencapture")
            .args(["-x", "-t", "png"])
            .arg(&tmp)
            .status();
        if let Ok(s) = status
            && s.success()
            && let Ok(bytes) = std::fs::read(&tmp)
        {
            let _ = std::fs::remove_file(&tmp);
            return Ok(ScreenFrame {
                width: 0,
                height: 0,
                png_base64: base64_encode(&bytes),
            });
        }
        let _ = std::fs::remove_file(&tmp);
        Err(NexoraError::PermissionDenied {
            os_setting: "macOS Screen Recording (TCC)".into(),
            instructions: "Grant Screen Recording permission in System Settings -> Privacy & Security -> Screen Recording.".into(),
        })
    }

    #[cfg(target_os = "linux")]
    pub fn capture_linux() -> Result<ScreenFrame> {
        let tmp = std::env::temp_dir().join(format!("nexora_cap_{}.png", std::process::id()));
        for (bin, args) in [("grim", vec![]), ("scrot", vec!["-o"])] {
            let mut cmd = std::process::Command::new(bin);
            cmd.args(&args).arg(&tmp);
            if let Ok(s) = cmd.status()
                && s.success()
                && let Ok(bytes) = std::fs::read(&tmp)
            {
                let _ = std::fs::remove_file(&tmp);
                return Ok(ScreenFrame {
                    width: 0,
                    height: 0,
                    png_base64: base64_encode(&bytes),
                });
            }
        }
        let _ = std::fs::remove_file(&tmp);
        Err(NexoraError::PermissionDenied {
            os_setting: "Linux Screen Capture (X11/Wayland Portal)".into(),
            instructions: "Install `grim` (Wayland) or `scrot` (X11), or approve the xdg-desktop-portal ScreenCast prompt.".into(),
        })
    }
}

/// Encode raw RGBA pixels as an uncompressed valid PNG (zero external dependencies).
#[cfg_attr(not(target_os = "windows"), allow(dead_code))]
fn encode_rgba_png(width: u32, height: u32, rgba: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(rgba.len() + 128);
    out.extend_from_slice(b"\x89PNG\r\n\x1a\n");

    let mut ihdr = Vec::with_capacity(13);
    ihdr.extend_from_slice(&width.to_be_bytes());
    ihdr.extend_from_slice(&height.to_be_bytes());
    ihdr.extend_from_slice(&[8, 6, 0, 0, 0]); // 8-bit RGBA
    write_png_chunk(&mut out, b"IHDR", &ihdr);

    let row_len = (width as usize) * 4 + 1;
    let mut raw = Vec::with_capacity(row_len * (height as usize));
    for y in 0..(height as usize) {
        raw.push(0); // Filter type 0 (None)
        let start = y * (width as usize) * 4;
        raw.extend_from_slice(&rgba[start..start + (width as usize) * 4]);
    }

    // Wrap raw scanlines in uncompressed zlib stored blocks.
    let mut zlib = Vec::with_capacity(raw.len() + 64);
    zlib.extend_from_slice(&[0x78, 0x01]);
    let mut offset = 0;
    while offset < raw.len() {
        let chunk_len = (raw.len() - offset).min(65535);
        let is_final = u8::from(offset + chunk_len == raw.len());
        zlib.push(is_final);
        let len16 = chunk_len as u16;
        zlib.extend_from_slice(&len16.to_le_bytes());
        zlib.extend_from_slice(&(!len16).to_le_bytes());
        zlib.extend_from_slice(&raw[offset..offset + chunk_len]);
        offset += chunk_len;
    }
    zlib.extend_from_slice(&adler32(&raw).to_be_bytes());

    write_png_chunk(&mut out, b"IDAT", &zlib);
    write_png_chunk(&mut out, b"IEND", &[]);
    out
}

fn write_png_chunk(out: &mut Vec<u8>, kind: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    out.extend_from_slice(kind);
    out.extend_from_slice(data);
    let mut crc_buf = Vec::with_capacity(4 + data.len());
    crc_buf.extend_from_slice(kind);
    crc_buf.extend_from_slice(data);
    out.extend_from_slice(&crc32(&crc_buf).to_be_bytes());
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for &b in data {
        crc ^= u32::from(b);
        for _ in 0..8 {
            let mask = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
        }
    }
    !crc
}

fn adler32(data: &[u8]) -> u32 {
    let mut a: u32 = 1;
    let mut b: u32 = 0;
    for &byte in data {
        a = (a + u32::from(byte)) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}

fn base64_encode(input: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(input.len().div_ceil(3) * 4);
    for chunk in input.chunks(3) {
        let b0 = u32::from(chunk[0]);
        let b1 = if chunk.len() > 1 { u32::from(chunk[1]) } else { 0 };
        let b2 = if chunk.len() > 2 { u32::from(chunk[2]) } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((triple >> 18) & 0x3f) as usize] as char);
        out.push(TABLE[((triple >> 12) & 0x3f) as usize] as char);
        out.push(if chunk.len() > 1 { TABLE[((triple >> 6) & 0x3f) as usize] as char } else { '=' });
        out.push(if chunk.len() > 2 { TABLE[(triple & 0x3f) as usize] as char } else { '=' });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encodes_valid_png_header_and_base64() {
        let png = encode_rgba_png(2, 2, &[255; 16]);
        assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
        assert!(!base64_encode(&png).is_empty());
    }
}
