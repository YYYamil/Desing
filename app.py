#!/usr/bin/env python3
r"""
Aplicación web (WSGI) para generar llaveros y nombres con base en STL.

- Interfaz web con dos herramientas: "Llaveros con nombre" y "Nombres con base".
- Trabajos asíncronos con progreso y descarga individual / ZIP.
- La herramienta de llaveros usa OpenSCAD; "Nombres con base" usa design.py
  (numpy, fontTools, shapely y mapbox-earcut) y no requiere OpenSCAD.
- Sin dependencias externas obligatorias para los llaveros (waitress es opcional).
"""

from __future__ import annotations

import io
import json
import math
import os
import shutil
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import core

try:  # La herramienta de nombres con base es opcional para no romper los llaveros.
    import design  # type: ignore
    DESIGN_IMPORT_ERROR: str | None = None
except Exception as _design_exc:  # pragma: no cover - depende del entorno
    design = None  # type: ignore
    DESIGN_IMPORT_ERROR = str(_design_exc)

BASE = Path(__file__).resolve().parent
SCAD_PATH = BASE / "porta_chaves_personalizavel_v6.scad"
FONTS_DIR = BASE / "fonts"
STATIC_DIR = BASE / "static"
DESIGN_ASSETS_DIR = BASE / "design_assets"
DESIGN_FONTS_DIR = DESIGN_ASSETS_DIR / "fonts"
DESIGN_PREVIEWS_DIR = DESIGN_ASSETS_DIR / "previews"
JOBS_DIR = Path(os.environ.get("LLAVERO_JOBS_DIR", str(Path(tempfile.gettempdir()) / "llavero_jobs")))
JOB_TTL_SECONDS = int(os.environ.get("LLAVERO_JOB_TTL", "3600"))
MAX_WORKERS = max(1, int(os.environ.get("LLAVERO_MAX_WORKERS", "1")))
OPENSCAD_TIMEOUT = int(os.environ.get("LLAVERO_OPENSCAD_TIMEOUT", "300"))

MAX_BODY_BYTES = 1_000_000
MAX_NAMES = 50
MAX_NAME_LEN = 50

DEFAULT_SETTINGS = {
    "base_height": 2.0,
    "name_height": 3.0,
    "text_scale": 1.0,
    "separation_mm": 0.6,
    "spacing": None,
    "symbol": None,
    "size": None,
}

ALLOWED_SYMBOLS = {"Nenhum", "Coracao", "Estrela", "Flor"}

STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
FONT_TYPES = {
    ".otf": "font/otf",
    ".ttf": "font/ttf",
    ".ttc": "font/collection",
    ".otc": "font/collection",
}


# --------------------------- validación --------------------------- #

class ValidationError(ValueError):
    pass


def parse_names(raw) -> list[str]:
    if not isinstance(raw, list):
        raise ValidationError("La lista de nombres es inválida.")
    names: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValidationError("Cada nombre debe ser texto.")
        name = item.strip()
        if not name:
            continue
        if len(name) > MAX_NAME_LEN:
            raise ValidationError(f"Nombre demasiado largo (máx. {MAX_NAME_LEN} caracteres).")
        if any(ord(ch) < 32 for ch in name):
            raise ValidationError("El nombre contiene caracteres de control.")
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    if not names:
        raise ValidationError("Debes indicar al menos un nombre.")
    if len(names) > MAX_NAMES:
        raise ValidationError(f"Demasiados nombres (máx. {MAX_NAMES}).")
    return names


def _number(payload: dict, key: str, default: float, lo: float, hi: float) -> float:
    value = payload.get(key, default)
    if value is None:
        value = default
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"El valor de '{key}' no es numérico.")
    if not math.isfinite(num) or not (lo <= num <= hi):
        raise ValidationError(f"'{key}' debe estar entre {lo} y {hi}.")
    return num


def _bounded_value(value, label: str, lo: float, hi: float, *, integer: bool = False):
    if value is None:
        raise ValidationError(f"Falta el valor de '{label}'.")
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"El valor de '{label}' no es numérico.")
    if not math.isfinite(num) or not (lo <= num <= hi):
        raise ValidationError(f"'{label}' debe estar entre {lo:g} y {hi:g}.")
    if integer:
        if int(num) != num:
            raise ValidationError(f"'{label}' debe ser un número entero.")
        return int(num)
    return num


def parse_settings(payload: dict) -> dict:
    base_height = _number(payload, "base_height", 2.0, 0.5, 20.0)
    name_height = _number(payload, "name_height", 3.0, 0.5, 60.0)
    if name_height <= base_height:
        raise ValidationError("La altura del nombre debe ser mayor que la altura de la base.")
    text_scale = _number(payload, "text_scale", 1.0, 0.3, 3.0)
    separation_mm = _number(payload, "separation_mm", 0.6, 0.0, 5.0)

    spacing = payload.get("spacing")
    if spacing is not None:
        spacing = _number(payload, "spacing", 1.0, 0.5, 1.5)

    size = payload.get("size")
    if size is not None:
        size = _number(payload, "size", 17, 8, 40)
        if int(size) != size:
            raise ValidationError("'size' debe ser entero.")
        size = int(size)

    symbol = payload.get("symbol")
    if symbol in ("", None):
        symbol = None
    elif symbol not in ALLOWED_SYMBOLS:
        raise ValidationError("Símbolo no permitido.")

    return {
        "base_height": base_height,
        "name_height": name_height,
        "text_scale": text_scale,
        "separation_mm": separation_mm,
        "spacing": spacing,
        "symbol": symbol,
        "size": size,
    }


def parse_design_settings(payload: dict, names: list[str]) -> tuple[dict, dict, Path]:
    """Valida fuente, base, parámetros globales y ajustes por nombre."""
    if design is None or not design.available():
        raise ValidationError("La herramienta 'Nombres con base' no está disponible en este servidor.")

    font_file = payload.get("font")
    base_file = payload.get("base")
    try:
        font_path = design.resolve_font(font_file)
        design.resolve_base(base_file)
    except ValueError as e:
        raise ValidationError(str(e))

    defaults = design.DEFAULT_SETTINGS
    limits = design.LIMITS

    def val(key: str, *, integer: bool = False):
        raw = payload.get(key, defaults[key])
        if raw is None or raw == "":
            raw = defaults[key]
        lo, hi = limits[key]
        return _bounded_value(raw, key, lo, hi, integer=integer)

    settings = {
        "font": font_file,
        "base": base_file,
        "altura": val("altura"),
        "offset_y": val("offset_y"),
        "espesor_nombre": val("espesor_nombre"),
        "espesor_base": val("espesor_base"),
        "diametro": val("diametro"),
        "curvas": val("curvas", integer=True),
    }

    adjustments_raw = payload.get("adjustments")
    if adjustments_raw is None:
        adjustments_raw = {}
    if not isinstance(adjustments_raw, dict):
        raise ValidationError("Los ajustes por nombre son inválidos.")
    adjustments: dict[str, dict[str, float]] = {}
    for name in names:
        raw = adjustments_raw.get(name)
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise ValidationError(f"Ajuste inválido para '{name}'.")
        adj: dict[str, float] = {}
        for key in ("altura", "offset_y"):
            value = raw.get(key, settings[key])
            if value is None or value == "":
                value = settings[key]
            lo, hi = limits[key]
            adj[key] = _bounded_value(value, f"{key} de '{name}'", lo, hi)
        adjustments[name] = adj

    reviewed_raw = payload.get("reviewed")
    if not isinstance(reviewed_raw, list) or any(not isinstance(x, str) for x in reviewed_raw):
        raise ValidationError("La lista de nombres revisados es inválida.")
    reviewed = {x.strip() for x in reviewed_raw if x.strip()}
    pending = [n for n in names if n not in reviewed]
    if pending:
        raise ValidationError(
            "Debes revisar todos los nombres antes de generar los STL. Pendientes: " + ", ".join(pending)
        )

    try:
        design.validate_glyphs(names, font_path)
    except ValueError as e:
        raise ValidationError(str(e))

    return settings, adjustments, font_path


# --------------------------- trabajos --------------------------- #

@dataclass
class Job:
    id: str
    created: float
    total: int
    names: list[str]
    settings: dict
    font_file: str | None
    dir: Path
    kind: str = "keychain"
    base_file: str | None = None
    adjustments: dict = field(default_factory=dict)
    status: str = "queued"
    completed: int = 0
    current: str | None = None
    results: list[dict] = field(default_factory=list)
    error: str | None = None

    def public(self) -> dict:
        results = []
        for idx, r in enumerate(self.results):
            item = {
                "index": idx,
                "name": r["name"],
                "filename": r["filename"],
                "ok": bool(r["ok"]),
                "size": int(r.get("size", 0)),
                "error": r.get("error") or None,
            }
            if r["ok"]:
                item["download_url"] = f"/api/jobs/{self.id}/download/{idx}"
            results.append(item)
        ok_count = sum(1 for r in self.results if r["ok"])
        return {
            "id": self.id,
            "kind": self.kind,
            "base": self.base_file,
            "status": self.status,
            "total": self.total,
            "completed": self.completed,
            "current": self.current,
            "error": self.error,
            "results": results,
            "ok_count": ok_count,
            "zip_url": f"/api/jobs/{self.id}/download.zip" if ok_count else None,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="llavero")
        JOBS_DIR.mkdir(parents=True, exist_ok=True)

    def _cleanup_locked(self) -> None:
        now = time.time()
        expired = [
            jid
            for jid, job in self._jobs.items()
            if now - job.created > JOB_TTL_SECONDS and job.status in ("done", "error")
        ]
        for jid in expired:
            job = self._jobs.pop(jid, None)
            if job:
                shutil.rmtree(job.dir, ignore_errors=True)

    def cleanup(self) -> None:
        with self._lock:
            self._cleanup_locked()

    def create(
        self,
        names: list[str],
        settings: dict,
        font_file: str | None,
        *,
        kind: str = "keychain",
        base_file: str | None = None,
        adjustments: dict | None = None,
    ) -> Job:
        self.cleanup()
        job_id = uuid.uuid4().hex
        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        job = Job(
            id=job_id,
            created=time.time(),
            total=len(names),
            names=names,
            settings=settings,
            font_file=font_file,
            dir=job_dir,
            kind=kind,
            base_file=base_file,
            adjustments=adjustments or {},
        )
        with self._lock:
            self._jobs[job_id] = job
        self._executor.submit(self._run_job, job_id)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _set(self, job_id: str, **changes) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            for k, v in changes.items():
                setattr(job, k, v)

    def _append_result(self, job_id: str, result: dict, completed: int) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.results.append(result)
                job.completed = completed

    def _run_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if not job:
            return
        self._set(job_id, status="running")
        try:
            if job.kind == "design":
                self._run_design_job(job_id)
            else:
                self._run_keychain_job(job_id)
            self._set(job_id, status="done", current=None)
        except Exception as e:
            self._set(job_id, status="error", current=None, error=str(e))
            traceback.print_exc()

    def _run_keychain_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if not job:
            return
        openscad = core.find_openscad()
        if not openscad:
            raise RuntimeError("OpenSCAD no está instalado o no se encontró en el PATH.")
        if not SCAD_PATH.is_file():
            raise RuntimeError("No se encontró el archivo .scad del modelo.")

        try:
            font_path, font_param = core.resolve_font_choice(job.font_file, FONTS_DIR)
        except ValueError as e:
            raise RuntimeError(str(e))

        reg = core.FontRegistration()
        if font_path:
            reg.add(font_path)

        used_names: set[str] = set()
        try:
            for idx, name in enumerate(job.names):
                self._set(job_id, current=name)
                base = core.safe_filename(name)
                filename = base + ".stl"
                n = 2
                while filename.lower() in used_names:
                    filename = f"{base}_{n}.stl"
                    n += 1
                used_names.add(filename.lower())

                out_path = job.dir / filename
                ok, err, size = core.generate_to_path(
                    openscad,
                    SCAD_PATH,
                    out_path,
                    name,
                    font=font_param,
                    font_path=font_path,
                    size=job.settings.get("size"),
                    symbol=job.settings.get("symbol"),
                    text_scale=job.settings.get("text_scale"),
                    spacing=job.settings.get("spacing"),
                    separation_mm=job.settings.get("separation_mm"),
                    base_height=job.settings.get("base_height"),
                    name_height=job.settings.get("name_height"),
                    timeout=OPENSCAD_TIMEOUT,
                )
                self._append_result(
                    job_id,
                    {"name": name, "filename": filename, "ok": ok, "size": size, "error": err},
                    idx + 1,
                )
        finally:
            reg.remove_all()

    def _run_design_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if not job:
            return
        if design is None or not design.available():
            raise RuntimeError("La herramienta 'Nombres con base' no está disponible en este servidor.")

        base_path = design.resolve_base(job.base_file)
        font_path = design.resolve_font(job.font_file)
        settings = job.settings

        base_tris, centro = design.load_base(
            base_path,
            settings["espesor_base"],
            settings["diametro"],
        )
        font = design.load_font(font_path)
        try:
            used_names: set[str] = set()
            for idx, name in enumerate(job.names):
                self._set(job_id, current=name)
                adj = job.adjustments.get(name) or {}
                altura = float(adj.get("altura", settings["altura"]))
                offset_y = float(adj.get("offset_y", settings["offset_y"]))

                filename = design.output_filename(name, job.base_file)
                if filename.lower() in used_names:
                    suffix = 2
                    while True:
                        candidate = design.output_filename(name, job.base_file, suffix)
                        if candidate.lower() not in used_names:
                            filename = candidate
                            break
                        suffix += 1
                used_names.add(filename.lower())

                out_path = job.dir / filename
                ok = True
                err = ""
                size = 0
                try:
                    size = design.generate_name_stl(
                        name,
                        font,
                        base_tris,
                        centro,
                        altura,
                        offset_y,
                        settings["espesor_nombre"],
                        settings["curvas"],
                        out_path,
                    )
                except Exception as e:
                    ok = False
                    err = str(e) or type(e).__name__
                    try:
                        out_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    traceback.print_exc()

                self._append_result(
                    job_id,
                    {"name": name, "filename": filename, "ok": ok, "size": size, "error": err},
                    idx + 1,
                )
        finally:
            font.close()


JOBS = JobManager()


# --------------------------- HTML / assets --------------------------- #

def build_font_faces(fonts: list[dict]) -> str:
    lines = []
    for f in fonts:
        url = "/fonts/" + quote(f["file"])
        lines.append(
            f'@font-face {{ font-family: "{f["cssFamily"]}"; src: url("{url}"); font-display: swap; }}'
        )
    return "\n".join(lines)


def build_design_font_faces() -> str:
    if design is None:
        return ""
    try:
        meta = design.get_meta()
    except Exception:
        return ""
    lines = []
    for f in meta.get("fonts", []):
        lines.append(
            f'@font-face {{ font-family: "{f["cssFamily"]}"; src: url("{f["url"]}"); font-display: swap; }}'
        )
    return "\n".join(lines)


def html_page() -> str:
    fonts = core.list_fonts(FONTS_DIR)
    fonts_json = json.dumps(fonts, ensure_ascii=False).replace("</", "<\\/")
    template = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    faces = build_font_faces(fonts)
    design_faces = build_design_font_faces()
    if design_faces:
        faces = faces + "\n" + design_faces
    return (
        template
        .replace("__FONT_FACES__", faces)
        .replace("__FONTS_JSON__", fonts_json)
    )


# --------------------------- HTTP helpers --------------------------- #

def _respond(start_response, status: int, body: bytes | str, content_type: str, extra_headers: list[tuple[str, str]] | None = None):
    if isinstance(body, str):
        body = body.encode("utf-8")
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    ]
    if extra_headers:
        extra_keys = {k.lower() for k, _ in extra_headers}
        headers = [(k, v) for k, v in headers if k.lower() not in extra_keys]
        headers.extend(extra_headers)
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [body]


def _json_response(start_response, status: int, payload: dict):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return _respond(start_response, status, body, "application/json; charset=utf-8")


def _read_json(environ) -> dict:
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        raise ValidationError("Content-Length inválido.")
    if length > MAX_BODY_BYTES:
        raise ValidationError("La petición es demasiado grande.")
    raw = environ["wsgi.input"].read(length) if length > 0 else b"{}"
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValidationError("JSON inválido.")
    if not isinstance(data, dict):
        raise ValidationError("Se esperaba un objeto JSON.")
    return data


def _content_disposition(filename: str) -> str:
    ascii_name = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "._- ")) else "_" for ch in filename)
    if not ascii_name.strip():
        ascii_name = "archivo"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def _serve_dir_file(
    start_response,
    base_dir: Path,
    rel_name: str,
    content_types: dict[str, str],
    cache_control: str,
):
    if not rel_name or "/" in rel_name or "\\" in rel_name or ".." in rel_name or "\x00" in rel_name:
        return _respond(start_response, 403, "Forbidden", "text/plain; charset=utf-8")
    base = base_dir.resolve()
    file_path = (base / rel_name).resolve()
    try:
        file_path.relative_to(base)
    except ValueError:
        return _respond(start_response, 403, "Forbidden", "text/plain; charset=utf-8")
    if not file_path.is_file():
        return _respond(start_response, 404, "Not found", "text/plain; charset=utf-8")
    ext = file_path.suffix.lower()
    ctype = content_types.get(ext)
    if not ctype:
        return _respond(start_response, 403, "Forbidden", "text/plain; charset=utf-8")
    return _respond(
        start_response,
        200,
        file_path.read_bytes(),
        ctype,
        [("Cache-Control", cache_control)],
    )


# --------------------------- WSGI app --------------------------- #

def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = unquote(urlparse(environ.get("PATH_INFO", "/") or "/").path)
    try:
        # ---- index ----
        if method == "GET" and path in ("/", "/index.html"):
            return _respond(start_response, 200, html_page(), "text/html; charset=utf-8")

        # ---- static frontend ----
        if method == "GET" and path.startswith("/static/"):
            rel = path[len("/static/"):]
            return _serve_dir_file(start_response, STATIC_DIR, rel, STATIC_TYPES, "public, max-age=300")

        # ---- health ----
        if method == "GET" and path == "/api/health":
            return _json_response(
                start_response,
                200,
                {
                    "ok": True,
                    "openscad": bool(core.find_openscad()),
                    "design": bool(design is not None and design.available()),
                },
            )

        # ---- keychain fonts list ----
        if method == "GET" and path == "/api/fonts":
            return _json_response(start_response, 200, {"fonts": core.list_fonts(FONTS_DIR)})

        # ---- keychain font files ----
        if method == "GET" and path.startswith("/fonts/"):
            name = path[len("/fonts/"):]
            return _serve_dir_file(start_response, FONTS_DIR, name, FONT_TYPES, "public, max-age=86400")

        # ---- design metadata ----
        if method == "GET" and path == "/api/design/meta":
            if design is None:
                return _json_response(
                    start_response,
                    200,
                    {
                        "available": False,
                        "error": "La herramienta 'Nombres con base' no está disponible: "
                        + (DESIGN_IMPORT_ERROR or "faltan dependencias."),
                    },
                )
            try:
                meta = design.get_meta()
            except Exception as e:
                traceback.print_exc()
                return _json_response(
                    start_response,
                    200,
                    {"available": False, "error": f"No se pudieron cargar los recursos: {e}"},
                )
            if not meta.get("available"):
                return _json_response(
                    start_response,
                    200,
                    {
                        "available": False,
                        "error": "No se encontraron fuentes o bases en design_assets.",
                    },
                )
            return _json_response(start_response, 200, meta)

        # ---- design assets: fonts ----
        if method == "GET" and path.startswith("/design-assets/fonts/"):
            name = path[len("/design-assets/fonts/"):]
            return _serve_dir_file(start_response, DESIGN_FONTS_DIR, name, FONT_TYPES, "public, max-age=86400")

        # ---- design assets: base previews ----
        if method == "GET" and path.startswith("/design-assets/previews/"):
            name = path[len("/design-assets/previews/"):]
            return _serve_dir_file(
                start_response,
                DESIGN_PREVIEWS_DIR,
                name,
                {".png": "image/png"},
                "public, max-age=86400",
            )

        # ---- create keychain job ----
        if method == "POST" and path == "/api/jobs":
            payload = _read_json(environ)
            names = parse_names(payload.get("names"))
            settings = parse_settings(payload)
            font_file = payload.get("font") or None
            if font_file is not None and not isinstance(font_file, str):
                raise ValidationError("Fuente inválida.")
            try:
                core.resolve_font_choice(font_file, FONTS_DIR)
            except ValueError as e:
                raise ValidationError(str(e))
            if not core.find_openscad():
                return _json_response(start_response, 503, {"error": "OpenSCAD no está instalado o no se encontró en el PATH."})
            job = JOBS.create(names, settings, font_file)
            return _json_response(start_response, 201, job.public())

        # ---- create design job ----
        if method == "POST" and path == "/api/design/jobs":
            if design is None or not design.available():
                return _json_response(
                    start_response,
                    503,
                    {"error": "La herramienta 'Nombres con base' no está disponible en este servidor."},
                )
            payload = _read_json(environ)
            names = parse_names(payload.get("names"))
            settings, adjustments, _font_path = parse_design_settings(payload, names)
            job = JOBS.create(
                names,
                settings,
                settings["font"],
                kind="design",
                base_file=settings["base"],
                adjustments=adjustments,
            )
            return _json_response(start_response, 201, job.public())

        # ---- job status / downloads ----
        if method == "GET" and path.startswith("/api/jobs/"):
            rest = path[len("/api/jobs/"):]
            parts = rest.split("/")
            job_id = parts[0]
            job = JOBS.get(job_id)
            if not job:
                return _json_response(start_response, 404, {"error": "Trabajo no encontrado o expirado."})

            if len(parts) == 1:
                return _json_response(start_response, 200, job.public())

            if len(parts) == 2 and parts[1] == "download.zip":
                with JOBS._lock:
                    results = [r for r in job.results if r["ok"]]
                if not results:
                    return _json_response(start_response, 404, {"error": "No hay STL para descargar."})
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for r in results:
                        fp = (job.dir / r["filename"]).resolve()
                        try:
                            fp.relative_to(job.dir.resolve())
                        except ValueError:
                            continue
                        if fp.is_file():
                            zf.write(fp, arcname=r["filename"])
                prefix = "nombres_con_base" if job.kind == "design" else "llaveros"
                zip_name = f"{prefix}_{job.id[:8]}.zip"
                return _respond(
                    start_response, 200, buf.getvalue(), "application/zip",
                    [("Content-Disposition", _content_disposition(zip_name))],
                )

            if len(parts) == 3 and parts[1] == "download":
                try:
                    idx = int(parts[2])
                except ValueError:
                    return _json_response(start_response, 404, {"error": "Archivo no encontrado."})
                with JOBS._lock:
                    if idx < 0 or idx >= len(job.results):
                        return _json_response(start_response, 404, {"error": "Archivo no encontrado."})
                    result = dict(job.results[idx])
                if not result.get("ok"):
                    return _json_response(start_response, 404, {"error": "Ese STL no se generó correctamente."})
                fp = (job.dir / result["filename"]).resolve()
                try:
                    fp.relative_to(job.dir.resolve())
                except ValueError:
                    return _json_response(start_response, 403, {"error": "Acceso denegado."})
                if not fp.is_file():
                    return _json_response(start_response, 404, {"error": "Archivo no encontrado."})
                return _respond(
                    start_response, 200, fp.read_bytes(), "model/stl",
                    [("Content-Disposition", _content_disposition(result["filename"]))],
                )

            return _json_response(start_response, 404, {"error": "Ruta no encontrada."})

        return _respond(start_response, 404, "Not found", "text/plain; charset=utf-8")
    except ValidationError as e:
        return _json_response(start_response, 400, {"error": str(e)})
    except Exception:
        traceback.print_exc()
        return _json_response(start_response, 500, {"error": "Error interno del servidor."})
