#!/usr/bin/env python3
r"""
Núcleo de generación de "Nombres con base" para la versión web.

Adaptado de GeneradorNombresConBase/generar_stl_nombres_v2.py y
generar_bases_con_nombres_final.py, sin Tkinter, Pillow ni WinRT.

- Convierte texto a contornos con fontTools y shapely.
- Extruye el nombre y lo combina con una base STL.
- Genera STL binarios (sin reparación automática de Windows).
- Expone metadatos de fuentes, bases y previews para la interfaz web.
"""

from __future__ import annotations

import math
import re
import struct
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import numpy as np
from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon
from shapely.ops import unary_union

import core

BASE = Path(__file__).resolve().parent
ASSETS_DIR = BASE / "design_assets"
BASES_DIR = ASSETS_DIR / "bases"
PREVIEWS_DIR = ASSETS_DIR / "previews"
FONTS_DIR = ASSETS_DIR / "fonts"

PREVIEW_SIZE = 220
PREVIEW_FIT = 200.0
PREVIEW_DEFAULT_DIAMETER = 80.0
PREVIEW_DEFAULT_BASE_THICKNESS = 3.5

DEFAULT_SETTINGS = {
    "font": "Indonesia Script.otf",
    "base": "Base2.stl",
    "altura": 35.0,
    "offset_y": -18.7,
    "espesor_nombre": 4.3,
    "espesor_base": 3.5,
    "diametro": 80.0,
    "curvas": 18,
}

LIMITS = {
    "altura": (5.0, 60.0),
    "offset_y": (-50.0, 50.0),
    "espesor_nombre": (0.5, 20.0),
    "espesor_base": (0.5, 20.0),
    "diametro": (20.0, 200.0),
    "curvas": (6, 48),
}


def available() -> bool:
    """Indica si están disponibles los assets mínimos de la herramienta."""
    return (
        FONTS_DIR.is_dir()
        and BASES_DIR.is_dir()
        and any(p.is_file() and p.suffix.lower() in core.FONT_EXTENSIONS for p in FONTS_DIR.iterdir())
        and any(p.is_file() and p.suffix.lower() == ".stl" for p in BASES_DIR.iterdir())
    )


# --------------------------- nombres y archivos --------------------------- #

def safe_stem(name: str, max_len: int = 60) -> str:
    """Nombre de archivo seguro, similar a nombre_salida() del script original."""
    text = str(name).strip()
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", text)
    text = re.sub(r"\s+", "_", text)
    text = text.strip(" .")
    if len(text) > max_len:
        text = text[:max_len].rstrip(" .")
    if not text:
        text = "nombre"
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if text.split(".")[0].upper() in reserved:
        text += "_"
    return text


def output_filename(name: str, base_file: str, suffix: int = 0) -> str:
    stem = safe_stem(name)
    base_stem = safe_stem(Path(base_file).stem, max_len=40)
    extra = f"_{suffix}" if suffix > 0 else ""
    return f"{stem}_{base_stem}{extra}.stl"


# --------------------------- recursos permitidos --------------------------- #

def list_font_files() -> list[Path]:
    return core.list_font_files(FONTS_DIR)


def list_base_files() -> list[Path]:
    if not BASES_DIR.is_dir():
        return []
    return sorted(
        [p for p in BASES_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".stl"],
        key=lambda p: p.name.lower(),
    )


def resolve_font(font_name: str | None) -> Path:
    if not isinstance(font_name, str) or not font_name:
        raise ValueError("Selecciona una fuente.")
    for p in list_font_files():
        if p.name == font_name:
            return p.resolve()
    raise ValueError("Fuente no permitida o inexistente.")


def resolve_base(base_name: str | None) -> Path:
    if not isinstance(base_name, str) or not base_name:
        raise ValueError("Selecciona una base.")
    for p in list_base_files():
        if p.name == base_name:
            return p.resolve()
    raise ValueError("Base no permitida o inexistente.")


# --------------------------- extracción de contornos --------------------------- #

def _flatten_quadratic(p0, p1, p2, steps=12):
    pts = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt * mt * p0[0] + 2 * mt * t * p1[0] + t * t * p2[0]
        y = mt * mt * p0[1] + 2 * mt * t * p1[1] + t * t * p2[1]
        pts.append((x, y))
    return pts


def _flatten_cubic(p0, p1, p2, p3, steps=16):
    pts = []
    for i in range(1, steps + 1):
        t = i / steps
        mt = 1 - t
        x = mt * mt * mt * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t * t * t * p3[0]
        y = mt * mt * mt * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t * t * t * p3[1]
        pts.append((x, y))
    return pts


class ContourPen(BasePen):
    """Pen que recoge contornos aplanados (listas de puntos)."""

    def __init__(self, glyphSet, steps=16):
        super().__init__(glyphSet)
        self.steps = steps
        self.contours: list[list[tuple[float, float]]] = []
        self._current: list[tuple[float, float]] = []
        self._start = None

    def _moveTo(self, p0):
        if self._current:
            self.contours.append(self._current)
        self._current = [(float(p0[0]), float(p0[1]))]
        self._start = (float(p0[0]), float(p0[1]))

    def _lineTo(self, p1):
        self._current.append((float(p1[0]), float(p1[1])))

    def _curveToOne(self, p1, p2, p3):
        p0 = self._current[-1]
        self._current.extend(_flatten_cubic(p0, p1, p2, p3, steps=self.steps))

    def _qCurveToOne(self, p1, p2):
        p0 = self._current[-1]
        self._current.extend(_flatten_quadratic(p0, p1, p2, steps=max(8, self.steps // 2)))

    def _closePath(self):
        if self._current:
            if self._start and (
                abs(self._current[-1][0] - self._start[0]) > 1e-6
                or abs(self._current[-1][1] - self._start[1]) > 1e-6
            ):
                self._current.append(self._start)
            if len(self._current) >= 4:
                self.contours.append(self._current)
        self._current = []
        self._start = None

    def _endPath(self):
        if self._current and len(self._current) >= 4:
            if self._current[0] != self._current[-1]:
                self._current.append(self._current[0])
            self.contours.append(self._current)
        self._current = []
        self._start = None


def contours_from_glyph(glyphSet, glyphName: str, steps: int = 16) -> list[list[tuple[float, float]]]:
    glyph = glyphSet[glyphName]
    pen = ContourPen(glyphSet, steps=steps)
    glyph.draw(pen)
    if pen._current and len(pen._current) >= 4:
        if pen._current[0] != pen._current[-1]:
            pen._current.append(pen._current[0])
        pen.contours.append(pen._current)
    clean = []
    for c in pen.contours:
        if len(c) < 4:
            continue
        simp = [c[0]]
        for p in c[1:]:
            if abs(p[0] - simp[-1][0]) > 1e-7 or abs(p[1] - simp[-1][1]) > 1e-7:
                simp.append(p)
        if len(simp) >= 4:
            clean.append(simp)
    return clean


def contours_to_polygons(contours: list[list[tuple[float, float]]]) -> list[Polygon]:
    """Convierte contornos de un glifo en polígonos (con agujeros)."""
    if not contours:
        return []

    polys = []
    for c in contours:
        if len(c) < 4:
            continue
        poly = Polygon(c)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty:
            continue
        if isinstance(poly, MultiPolygon):
            for p in poly.geoms:
                if not p.is_empty:
                    polys.append(p)
        elif isinstance(poly, Polygon):
            polys.append(poly)

    if not polys:
        return []

    polys = sorted(polys, key=lambda p: abs(p.area), reverse=True)
    outers: list[Polygon] = []
    used_as_hole: set[int] = set()
    for i, p in enumerate(polys):
        if i in used_as_hole:
            continue
        is_hole = False
        for j, o in enumerate(outers):
            if o.contains(p.representative_point()):
                outers[j] = Polygon(o.exterior.coords, list(o.interiors) + [list(p.exterior.coords)])
                used_as_hole.add(i)
                is_hole = True
                break
        if not is_hole:
            outers.append(p)

    result = []
    for p in outers:
        if not p.is_valid:
            p = p.buffer(0)
        if p.is_empty:
            continue
        if isinstance(p, MultiPolygon):
            result.extend([g for g in p.geoms if not g.is_empty])
        elif isinstance(p, Polygon):
            result.append(p)
    return result


# --------------------------- fuente --------------------------- #

class FontData:
    """Fuente cargada una vez por trabajo para reutilizarla con varios nombres."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.font = TTFont(str(self.path))
        self.glyph_set = self.font.getGlyphSet()
        self.cmap = self.font.getBestCmap() or {}
        self.hmtx = self.font["hmtx"]
        self.units_per_em = self.font["head"].unitsPerEm
        self.kern_table: dict[tuple[str, str], int] = {}
        try:
            if "kern" in self.font:
                for sub in self.font["kern"].kernTables:
                    if getattr(sub, "coverage", 0) & 1:
                        self.kern_table.update(sub.kernTable)
        except Exception:
            pass

    def close(self) -> None:
        try:
            self.font.close()
        except Exception:
            pass


def load_font(path: Path) -> FontData:
    return FontData(path)


def missing_characters(name: str, font: FontData) -> list[str]:
    """Caracteres del nombre (sin espacios) que la fuente no incluye."""
    missing: list[str] = []
    seen: set[str] = set()
    for ch in name:
        if ch.isspace() or ch in seen:
            continue
        if ord(ch) not in font.cmap:
            seen.add(ch)
            missing.append(ch)
    return missing


def validate_glyphs(names: list[str], font_path: Path) -> None:
    font = load_font(font_path)
    try:
        problems = []
        for name in names:
            missing = missing_characters(name, font)
            if missing:
                chars = " ".join(repr(ch) for ch in missing)
                problems.append(f'"{name}" ({chars})')
        if problems:
            raise ValueError(
                "La fuente seleccionada no incluye algunos caracteres: " + "; ".join(problems) + "."
            )
    finally:
        font.close()


def text_to_polygons(text: str, font: FontData, steps: int = 18) -> tuple[list[Polygon], float]:
    x_cursor = 0.0
    all_polys: list[Polygon] = []
    prev_gname = None

    for ch in text:
        if ch.isspace():
            gname = font.cmap.get(ord(ch))
            if gname and gname in font.hmtx.metrics:
                x_cursor += font.hmtx.metrics[gname][0]
            else:
                x_cursor += font.units_per_em * 0.3
            prev_gname = None
            continue

        gname = font.cmap.get(ord(ch))
        if not gname:
            prev_gname = None
            continue

        if prev_gname and (prev_gname, gname) in font.kern_table:
            x_cursor += font.kern_table[(prev_gname, gname)]

        try:
            contours = contours_from_glyph(font.glyph_set, gname, steps=steps)
        except Exception:
            contours = []

        polys = contours_to_polygons(contours)
        for p in polys:
            coords = [(x + x_cursor, y) for x, y in p.exterior.coords]
            holes = [[(x + x_cursor, y) for x, y in ring.coords] for ring in p.interiors]
            moved = Polygon(coords, holes)
            if not moved.is_valid:
                moved = moved.buffer(0)
            if not moved.is_empty:
                if isinstance(moved, MultiPolygon):
                    all_polys.extend([g for g in moved.geoms if not g.is_empty])
                elif isinstance(moved, Polygon):
                    all_polys.append(moved)

        advance = font.hmtx.metrics[gname][0] if gname in font.hmtx.metrics else font.units_per_em * 0.5
        x_cursor += advance
        prev_gname = gname

    return all_polys, x_cursor


# --------------------------- geometría 2D / 3D --------------------------- #

def _iter_polygons(geom):
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return [p for p in geom.geoms if not p.is_empty]
    if isinstance(geom, GeometryCollection):
        out = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def scale_polygons_to_height(polys: list[Polygon], target_height_mm: float) -> list[Polygon]:
    if not polys:
        return []
    geom = unary_union(polys)
    minx, miny, maxx, maxy = geom.bounds
    height = maxy - miny
    if height <= 0:
        return polys
    scale = target_height_mm / height

    result = []
    for p in _iter_polygons(geom):
        coords = [((x - minx) * scale, (y - miny) * scale) for x, y in p.exterior.coords]
        holes = [[((x - minx) * scale, (y - miny) * scale) for x, y in ring.coords] for ring in p.interiors]
        sp = Polygon(coords, holes)
        if not sp.is_valid:
            sp = sp.buffer(0)
        if not sp.is_empty:
            result.extend(_iter_polygons(sp))
    return result


def triangulate_polygon(poly: Polygon) -> np.ndarray:
    """Devuelve triángulos (nx3x2) para una cara 2D con agujeros usando earcut."""
    from mapbox_earcut import triangulate_float64

    rings = [np.array(poly.exterior.coords[:-1], dtype=np.float64)]
    for interior in poly.interiors:
        rings.append(np.array(interior.coords[:-1], dtype=np.float64))
    if not rings:
        return np.zeros((0, 3, 2), dtype=np.float64)

    verts = np.vstack(rings)
    ring_end_indices = []
    offset = 0
    for r in rings:
        offset += len(r)
        ring_end_indices.append(offset)
    ring_end_indices = np.array(ring_end_indices, dtype=np.uint32)

    try:
        tri_idx = triangulate_float64(verts, ring_end_indices)
    except Exception:
        try:
            tri_idx = triangulate_float64(verts, ring_end_indices[:-1])
        except Exception:
            return np.zeros((0, 3, 2), dtype=np.float64)

    tri_idx = np.asarray(tri_idx, dtype=np.int64).reshape(-1, 3)
    return verts[tri_idx]


def stl_triangles_from_polygons(polys: list[Polygon], thickness_mm: float) -> np.ndarray:
    def add_tri(v1, v2, v3, out):
        v1 = np.array(v1, dtype=np.float64)
        v2 = np.array(v2, dtype=np.float64)
        v3 = np.array(v3, dtype=np.float64)
        n = np.cross(v2 - v1, v3 - v1)
        if np.linalg.norm(n) < 1e-12:
            return
        out.append([v1, v2, v3])

    triangles: list[list[np.ndarray]] = []
    z0, z1 = 0.0, float(thickness_mm)

    for poly in polys:
        poly = poly.buffer(0)
        if poly.is_empty:
            continue
        for p in _iter_polygons(poly):
            if p.area < 1e-6:
                continue
            tris2d = triangulate_polygon(p)
            for tri in tris2d:
                a, b, c = tri
                add_tri((a[0], a[1], z1), (b[0], b[1], z1), (c[0], c[1], z1), triangles)
                add_tri((b[0], b[1], z0), (a[0], a[1], z0), (c[0], c[1], z0), triangles)

            rings = [list(p.exterior.coords)] + [list(r.coords) for r in p.interiors]
            for ring in rings:
                for i in range(len(ring) - 1):
                    x1, y1 = ring[i]
                    x2, y2 = ring[i + 1]
                    if abs(x1 - x2) < 1e-9 and abs(y1 - y2) < 1e-9:
                        continue
                    add_tri((x1, y1, z0), (x2, y2, z0), (x2, y2, z1), triangles)
                    add_tri((x1, y1, z0), (x2, y2, z1), (x1, y1, z1), triangles)

    if not triangles:
        raise RuntimeError("No se generaron triángulos para el nombre.")
    return np.array(triangles, dtype=np.float64)


def generate_name_tris(
    nombre: str,
    font: FontData,
    altura: float,
    espesor: float,
    curvas: int,
) -> np.ndarray:
    missing = missing_characters(nombre, font)
    if missing:
        chars = " ".join(repr(ch) for ch in missing)
        raise ValueError(f'La fuente no incluye estos caracteres de "{nombre}": {chars}.')
    polys, _ = text_to_polygons(nombre, font, steps=curvas)
    if not polys:
        raise RuntimeError("No se pudieron obtener contornos del nombre.")
    polys = scale_polygons_to_height(polys, altura)
    if not polys:
        raise RuntimeError("No hay geometría después de escalar el nombre.")
    return stl_triangles_from_polygons(polys, espesor)


# --------------------------- STL base / combinación --------------------------- #

def read_stl_binary(path: Path) -> np.ndarray | None:
    data = Path(path).read_bytes()
    if len(data) < 84:
        return None
    n = struct.unpack_from("<I", data, 80)[0]
    if 84 + n * 50 != len(data):
        return None
    dt = np.dtype([("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    if dt.itemsize != 50:
        return None
    arr = np.frombuffer(data, dtype=dt, offset=84, count=n)
    return arr["v"].astype(np.float64).copy()


def normalizar_normales(tris: np.ndarray) -> np.ndarray:
    v0 = tris[:, 0]
    v1 = tris[:, 1]
    v2 = tris[:, 2]
    n = np.cross(v1 - v0, v2 - v0)
    norm = np.linalg.norm(n, axis=1)
    valid = norm > 1e-12
    n[valid] = n[valid] / norm[valid, None]
    n[~valid] = (0.0, 0.0, 1.0)
    return n


def write_stl_binary(tris: np.ndarray, ruta: Path) -> None:
    normales = normalizar_normales(tris)
    dt = np.dtype([("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    arr = np.zeros(len(tris), dtype=dt)
    arr["n"] = normales
    arr["v"] = tris
    arr["a"] = 0
    header = f"Base+Nombre - {Path(ruta).name}".encode("ascii", "ignore")
    header = (header + b" " * 80)[:80]
    with open(ruta, "wb") as f:
        f.write(header)
        f.write(struct.pack("<I", len(tris)))
        f.write(arr.tobytes())


def bounds(tris: np.ndarray):
    v = tris.reshape(-1, 3)
    return v.min(axis=0), v.max(axis=0)


def scale_z(tris: np.ndarray, target_thickness: float) -> np.ndarray:
    out = tris.copy()
    mn, mx = bounds(out)
    thickness = mx[2] - mn[2]
    if thickness <= 1e-9:
        return out
    s = target_thickness / thickness
    out[:, :, 2] = (out[:, :, 2] - mn[2]) * s
    return out


def mover(tris: np.ndarray, dx: float, dy: float, dz: float) -> np.ndarray:
    out = tris.copy()
    out[:, :, 0] += dx
    out[:, :, 1] += dy
    out[:, :, 2] += dz
    return out


def encontrar_centro_circulo(tris: np.ndarray, diametro_objetivo: float = 80.0):
    """Busca el centro de la circunferencia/base de ~diámetro objetivo en XY.

    Misma estrategia que el script original: evalúa capas Z, prefiere capas
    cercanas al diámetro objetivo y penaliza centros alejados del origen.
    """
    v = tris.reshape(-1, 3)
    zmin, zmax = v[:, 2].min(), v[:, 2].max()
    if zmax - zmin <= 0:
        mn, mx = bounds(tris)
        return ((mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2)

    z_edges = np.linspace(zmin, zmax, 41)
    candidatos = []
    for i in range(len(z_edges) - 1):
        mask = (v[:, 2] >= z_edges[i]) & (v[:, 2] <= z_edges[i + 1])
        if mask.sum() < 50:
            continue
        xy = v[mask][:, :2]
        mn, mx = xy.min(axis=0), xy.max(axis=0)
        w, h = mx[0] - mn[0], mx[1] - mn[1]
        cx, cy = (mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2
        candidatos.append((cx, cy, w, h, i / 40))

    if not candidatos:
        mn, mx = bounds(tris)
        return ((mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2)

    scored = []
    for cx, cy, w, h, zt in candidatos:
        size = max(w, h)
        dist0 = math.hypot(cx, cy)
        score = abs(size - diametro_objetivo) + 5.0 * dist0 - 2.0 * min(w, h)
        scored.append((score, cx, cy, w, h, zt))
    scored.sort(key=lambda x: x[0])

    best = scored[: max(3, min(10, len(scored)))]
    cx = float(np.median([b[1] for b in best]))
    cy = float(np.median([b[2] for b in best]))
    return cx, cy


def load_base(base_path: Path, espesor_base: float, diametro: float) -> tuple[np.ndarray, tuple[float, float]]:
    base_tris = read_stl_binary(base_path)
    if base_tris is None or len(base_tris) == 0:
        raise ValueError("La base seleccionada no es un STL binario válido.")
    base_tris = scale_z(base_tris, float(espesor_base))
    bmn, _ = bounds(base_tris)
    base_tris = mover(base_tris, 0, 0, -bmn[2])
    centro = encontrar_centro_circulo(base_tris, float(diametro))
    return base_tris, centro


def generate_name_stl(
    nombre: str,
    font: FontData,
    base_tris: np.ndarray,
    centro: tuple[float, float],
    altura: float,
    offset_y: float,
    espesor_nombre: float,
    curvas: int,
    out_path: Path,
) -> int:
    """Genera un STL combinado base + nombre. Devuelve el tamaño en bytes."""
    nombre_tris = generate_name_tris(nombre, font, float(altura), float(espesor_nombre), int(curvas))
    nmn, _ = bounds(nombre_tris)
    nombre_tris = mover(nombre_tris, 0, 0, -nmn[2])
    nmn, nmx = bounds(nombre_tris)
    ncx = (nmn[0] + nmx[0]) / 2
    ncy = (nmn[1] + nmx[1]) / 2
    nombre_tris = mover(
        nombre_tris,
        centro[0] - ncx,
        centro[1] - ncy + float(offset_y),
        0,
    )
    combinado = np.vstack([base_tris, nombre_tris])
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_stl_binary(combinado, out_path)
    return out_path.stat().st_size


# --------------------------- metadatos para la web --------------------------- #

def _charset_ranges(font_path: Path) -> list[list[int]]:
    font = TTFont(str(font_path), lazy=True)
    try:
        cmap = font.getBestCmap() or {}
        cps = sorted(cp for cp in cmap.keys() if cp >= 33)
    finally:
        try:
            font.close()
        except Exception:
            pass
    ranges: list[list[int]] = []
    for cp in cps:
        if ranges and cp == ranges[-1][1] + 1:
            ranges[-1][1] = cp
        else:
            ranges.append([cp, cp])
    return ranges


def _base_label(stem: str) -> str:
    m = re.fullmatch(r"Base(\d+)", stem, re.IGNORECASE)
    if m:
        return f"Base {m.group(1)}"
    return stem.replace("_", " ")


def _font_entries() -> list[dict]:
    entries = []
    for f in core.list_fonts(FONTS_DIR):
        path = FONTS_DIR / f["file"]
        entry = dict(f)
        entry["url"] = "/design-assets/fonts/" + quote(f["file"])
        entry["charset"] = _charset_ranges(path)
        entry["license_warning"] = bool(
            re.search(r"PERSONAL|DEMO", f.get("family", "") + " " + f.get("style", ""), re.IGNORECASE)
        )
        entries.append(entry)
    return entries


@lru_cache(maxsize=1)
def _base_entries() -> tuple[dict, ...]:
    entries: list[dict] = []
    for p in list_base_files():
        tris = read_stl_binary(p)
        if tris is None or len(tris) == 0:
            continue
        v = tris.reshape(-1, 3)
        mn_xy = v[:, :2].min(axis=0)
        mx_xy = v[:, :2].max(axis=0)
        w = float(mx_xy[0] - mn_xy[0])
        h = float(mx_xy[1] - mn_xy[1])
        if w <= 0 or h <= 0:
            continue

        scaled = scale_z(tris, PREVIEW_DEFAULT_BASE_THICKNESS)
        smn, _ = bounds(scaled)
        scaled = mover(scaled, 0, 0, -smn[2])
        centro = encontrar_centro_circulo(scaled, PREVIEW_DEFAULT_DIAMETER)

        scale = PREVIEW_FIT / max(w, h)
        preview_file = p.stem + ".png"
        has_preview = (PREVIEWS_DIR / preview_file).is_file()
        preview = {
            "url": ("/design-assets/previews/" + quote(preview_file)) if has_preview else None,
            "width": PREVIEW_SIZE,
            "height": PREVIEW_SIZE,
            "px_per_mm": scale,
            "offset_x": (PREVIEW_SIZE - w * scale) / 2.0,
            "offset_y": (PREVIEW_SIZE - h * scale) / 2.0,
            "min_x": float(mn_xy[0]),
            "max_y": float(mx_xy[1]),
            "center_x": float(centro[0]),
            "center_y": float(centro[1]),
        }
        entries.append(
            {
                "file": p.name,
                "stem": p.stem,
                "label": _base_label(p.stem),
                "width_mm": w,
                "height_mm": h,
                "center": [float(centro[0]), float(centro[1])],
                "bbox": {
                    "min_x": float(mn_xy[0]),
                    "max_x": float(mx_xy[0]),
                    "min_y": float(mn_xy[1]),
                    "max_y": float(mx_xy[1]),
                },
                "preview": preview,
            }
        )
    return tuple(entries)


@lru_cache(maxsize=1)
def get_meta() -> dict:
    fonts = _font_entries()
    bases = [dict(b) for b in _base_entries()]
    defaults = dict(DEFAULT_SETTINGS)
    if fonts:
        if defaults["font"] not in {f["file"] for f in fonts}:
            defaults["font"] = fonts[0]["file"]
    if bases:
        if defaults["base"] not in {b["file"] for b in bases}:
            defaults["base"] = bases[0]["file"]
    limits = {k: list(v) for k, v in LIMITS.items()}
    return {
        "available": bool(fonts and bases),
        "defaults": defaults,
        "limits": limits,
        "fonts": fonts,
        "bases": bases,
        "preview_size": PREVIEW_SIZE,
        "repair": False,
        "note": "La reparación automática de STL (algoritmo de Windows) no está disponible en la versión web.",
    }
