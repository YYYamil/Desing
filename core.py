#!/usr/bin/env python3
r"""
Núcleo de generación de llaveros para la versión web.

Contiene:
- Lectura de metadatos de fuentes TTF/OTF (sin dependencias externas).
- Resolución segura de fuentes dentro de fonts/.
- Construcción del comando OpenSCAD con escape correcto de strings.
- Generación de un STL en una ruta concreta.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
from pathlib import Path

FONT_EXTENSIONS = {".ttf", ".otf", ".ttc", ".otc"}


# --------------------------- OpenSCAD --------------------------- #

def find_openscad(explicit: str | None = None) -> str | None:
    """Devuelve la ruta al ejecutable de OpenSCAD o None."""
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
        return shutil.which(explicit)

    for name in ("openscad", "openscad.com", "openscad.exe"):
        found = shutil.which(name)
        if found:
            return found

    candidates = [
        # Linux / Debian
        Path("/usr/bin/openscad"),
        Path("/usr/local/bin/openscad"),
        Path("/snap/bin/openscad"),
        # Windows
        Path(r"C:\Program Files\OpenSCAD\openscad.com"),
        Path(r"C:\Program Files\OpenSCAD\openscad.exe"),
        Path(r"C:\Program Files (x86)\OpenSCAD\openscad.com"),
        Path(r"C:\Program Files (x86)\OpenSCAD\openscad.exe"),
        Path.home() / r"AppData\Local\Programs\OpenSCAD\openscad.com",
        Path.home() / r"AppData\Local\Programs\OpenSCAD\openscad.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def scad_quote(value: str) -> str:
    """Devuelve un string literal seguro para OpenSCAD."""
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return '"' + text + '"'


def build_command(
    openscad: str,
    scad: Path,
    output: Path,
    name: str,
    *,
    font: str | None = None,
    size: int | None = None,
    symbol: str | None = None,
    text_scale: float | None = None,
    spacing: float | None = None,
    separation_mm: float | None = None,
    base_height: float | None = None,
    name_height: float | None = None,
) -> list[str]:
    defs = [
        'modo="Individual"',
        f"nome={scad_quote(name)}",
    ]
    if font:
        defs.append(f"fonte={scad_quote(font)}")
    if size is not None:
        defs.append(f"tamanho_letras={float(size):g}")
    if text_scale is not None:
        defs.append(f"escala_texto={float(text_scale):g}")
    if spacing is not None:
        defs.append(f"espacamento={float(spacing):g}")
    if separation_mm is not None:
        defs.append(f"separacion_letras_mm={float(separation_mm):g}")
    if symbol:
        defs.append(f"simbolo={scad_quote(symbol)}")

    if base_height is not None:
        defs.append(f"espessura_base={float(base_height):g}")
    if name_height is not None:
        base_for_calc = float(base_height) if base_height is not None else 2.0
        text_extrusion = float(name_height) - base_for_calc
        if text_extrusion <= 0:
            raise ValueError("La altura del nombre debe ser mayor que la altura de la base.")
        defs.append(f"altura_letras={text_extrusion:g}")

    cmd = [openscad, "-o", str(output)]
    for d in defs:
        cmd.extend(["-D", d])
    cmd.append(str(scad))
    return cmd


def font_env_for_file(font_path: Path | None) -> dict[str, str]:
    """Entorno para que fontconfig/OpenSCAD vean la carpeta fonts/ del proyecto."""
    env = os.environ.copy()
    if font_path:
        fonts_folder = font_path.resolve().parent
        env["XDG_DATA_HOME"] = str(fonts_folder.parent)
    if os.name != "nt" and not env.get("DISPLAY"):
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


class FontRegistration:
    """Registro temporal de fuentes en Windows (best-effort). En Linux no hace nada."""

    def __init__(self) -> None:
        self._registered: list[str] = []

    def add(self, font_path: Path) -> bool:
        if os.name != "nt":
            return False
        path_str = str(font_path)
        if path_str in self._registered:
            return True
        try:
            import ctypes

            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            added = gdi32.AddFontResourceW(path_str)
            if added > 0:
                self._registered.append(path_str)
                try:
                    user32 = ctypes.WinDLL("user32", use_last_error=True)
                    user32.SendMessageTimeoutW(0xFFFF, 0x001D, 0, 0, 0x0002, 1000, None)
                except Exception:
                    pass
                return True
            return False
        except Exception:
            return False

    def remove_all(self) -> None:
        if os.name != "nt" or not self._registered:
            return
        try:
            import ctypes

            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            for path_str in self._registered:
                try:
                    gdi32.RemoveFontResourceW(path_str)
                except Exception:
                    pass
        finally:
            self._registered.clear()


def generate_to_path(
    openscad: str,
    scad: Path,
    output: Path,
    name: str,
    *,
    font: str | None = None,
    font_path: Path | None = None,
    size: int | None = None,
    symbol: str | None = None,
    text_scale: float | None = None,
    spacing: float | None = None,
    separation_mm: float | None = None,
    base_height: float | None = None,
    name_height: float | None = None,
    timeout: int = 300,
) -> tuple[bool, str, int]:
    """Genera un STL en `output`. Devuelve (ok, error, tamaño_bytes)."""
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        cmd = build_command(
            openscad,
            scad,
            output,
            name,
            font=font,
            size=size,
            symbol=symbol,
            text_scale=text_scale,
            spacing=spacing,
            separation_mm=separation_mm,
            base_height=base_height,
            name_height=name_height,
        )
    except ValueError as e:
        return False, str(e), 0

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=font_env_for_file(font_path),
        )
    except subprocess.TimeoutExpired:
        return False, f"OpenSCAD tardó más de {timeout}s", 0
    except OSError as e:
        return False, f"No se pudo ejecutar OpenSCAD: {e}", 0

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        tail = " | ".join(err.splitlines()[-3:]) if err else f"código {proc.returncode}"
        try:
            if output.exists():
                output.unlink()
        except OSError:
            pass
        return False, f"OpenSCAD falló: {tail}", 0

    if not output.exists() or output.stat().st_size == 0:
        try:
            if output.exists():
                output.unlink()
        except OSError:
            pass
        return False, "No se generó el STL", 0

    return True, "", output.stat().st_size


# --------------------------- fuentes --------------------------- #

def _decode_name_record(data: bytes, platform_id: int) -> str:
    if platform_id in (0, 3):
        try:
            return data.decode("utf-16-be")
        except Exception:
            return data.decode("utf-8", "ignore")
    return data.decode("latin-1", "ignore")


def read_font_metadata(font_path: Path) -> dict[str, str]:
    """Lee familia/estilo/nombre de un TTF/OTF usando solo la librería estándar."""
    try:
        data = font_path.read_bytes()
    except OSError:
        return {}

    if len(data) < 12:
        return {}

    sfnt = data[:4]
    if sfnt not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf"):
        return {}
    if sfnt == b"ttcf":
        try:
            num_fonts = struct.unpack_from(">I", data, 8)[0]
            if num_fonts < 1:
                return {}
            first_offset = struct.unpack_from(">I", data, 12)[0]
            data = data[first_offset:]
            sfnt = data[:4]
        except Exception:
            return {}

    try:
        num_tables = struct.unpack_from(">H", data, 4)[0]
    except Exception:
        return {}

    name_offset = name_length = None
    off = 12
    for i in range(num_tables):
        rec_off = off + i * 16
        if rec_off + 16 > len(data):
            break
        tag, _check, tbl_off, tbl_len = struct.unpack_from(">4sIII", data, rec_off)
        if tag == b"name":
            name_offset, name_length = tbl_off, tbl_len
            break

    if name_offset is None or name_offset + 6 > len(data):
        return {}

    try:
        _fmt, count, string_offset = struct.unpack_from(">HHH", data, name_offset)
    except Exception:
        return {}

    best: dict[int, tuple[int, str]] = {}
    for i in range(count):
        rec_off = name_offset + 6 + i * 12
        if rec_off + 12 > len(data):
            break
        platform_id, enc_id, _lang_id, name_id, length, str_off = struct.unpack_from(
            ">HHHHHH", data, rec_off
        )
        if name_id not in (1, 2, 4, 6, 16, 17):
            continue
        abs_off = name_offset + string_offset + str_off
        if abs_off + length > len(data):
            continue
        text = _decode_name_record(data[abs_off : abs_off + length], platform_id).strip()
        if not text:
            continue
        pref = 9
        if platform_id == 3 and enc_id in (1, 10):
            pref = 0
        elif platform_id == 0:
            pref = 1
        elif platform_id == 1:
            pref = 2
        if name_id not in best or pref < best[name_id][0]:
            best[name_id] = (pref, text)

    def get_name(name_id: int) -> str | None:
        item = best.get(name_id)
        return item[1] if item else None

    out: dict[str, str] = {}
    family = get_name(16) or get_name(1)
    style = get_name(17) or get_name(2)
    full = get_name(4)
    ps = get_name(6)
    if family:
        out["family"] = family
    if style:
        out["style"] = style
    if full:
        out["full_name"] = full
    if ps:
        out["postscript"] = ps
    return out


def font_param_from_metadata(meta: dict[str, str], fallback_name: str) -> str:
    family = meta.get("family") or fallback_name
    style = meta.get("style")
    if style:
        return f"{family}:style={style}"
    return family


def list_font_files(fonts_dir: Path) -> list[Path]:
    if not fonts_dir.is_dir():
        return []
    files = [p for p in fonts_dir.iterdir() if p.is_file() and p.suffix.lower() in FONT_EXTENSIONS]
    return sorted(files, key=lambda p: p.name.lower())


def css_font_family(filename: str) -> str:
    stem = Path(filename).stem
    return "font_" + "".join(ch if ch.isalnum() else "_" for ch in stem)


def list_fonts(fonts_dir: Path) -> list[dict[str, str]]:
    fonts: list[dict[str, str]] = []
    for f in list_font_files(fonts_dir):
        meta = read_font_metadata(f)
        family = meta.get("family") or f.stem
        style = meta.get("style") or "Regular"
        param = font_param_from_metadata(meta, f.stem)
        fonts.append(
            {
                "file": f.name,
                "family": family,
                "style": style,
                "param": param,
                "cssFamily": css_font_family(f.name),
            }
        )
    return fonts


def resolve_font_choice(font_name: str | None, fonts_dir: Path) -> tuple[Path | None, str | None]:
    """Devuelve (font_path, font_param) solo si `font_name` es un archivo de fonts/.

    Si font_name es None o vacío -> (None, None) para usar la fuente por defecto del modelo.
    Lanza ValueError si el nombre no corresponde a una fuente permitida.
    """
    if not font_name:
        return None, None
    for f in list_font_files(fonts_dir):
        if f.name == font_name:
            meta = read_font_metadata(f)
            param = font_param_from_metadata(meta, f.stem)
            return f.resolve(), param
    raise ValueError("Fuente no permitida o inexistente.")


def safe_filename(name: str) -> str:
    cleaned = []
    for ch in name:
        if ch.isalnum() or ch in (" ", "-", "_", "."):
            cleaned.append(ch)
        else:
            cleaned.append("_")
    result = "".join(cleaned).strip().strip(".")[:80] or "llavero"
    # Nombres reservados de Windows por si se usa en local
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if result.upper() in reserved:
        result += "_"
    return result
