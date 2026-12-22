#!/usr/bin/env python3
r"""
Aplicación web (WSGI) para generar llaveros STL personalizados.

- Interfaz web con previsualización 2D, fuentes de fonts/ y listado local (localStorage).
- Trabajos asíncronos con progreso y descarga individual / ZIP.
- Sin dependencias externas obligatorias (waitress es opcional para servidor).
"""

from __future__ import annotations

import io
import json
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

BASE = Path(__file__).resolve().parent
SCAD_PATH = BASE / "porta_chaves_personalizavel_v6.scad"
FONTS_DIR = BASE / "fonts"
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
    if not (lo <= num <= hi):
        raise ValidationError(f"'{key}' debe estar entre {lo} y {hi}.")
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

    def create(self, names: list[str], settings: dict, font_file: str | None) -> Job:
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

    def _run_job(self, job_id: str) -> None:
        job = self.get(job_id)
        if not job:
            return
        self._set(job_id, status="running")
        try:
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
                    with self._lock:
                        j = self._jobs.get(job_id)
                        if j:
                            j.results.append(
                                {"name": name, "filename": filename, "ok": ok, "size": size, "error": err}
                            )
                            j.completed = idx + 1
            finally:
                reg.remove_all()

            self._set(job_id, status="done", current=None)
        except Exception as e:
            self._set(job_id, status="error", current=None, error=str(e))
            traceback.print_exc()


JOBS = JobManager()


# --------------------------- HTML --------------------------- #

HTML_TEMPLATE = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Generador de Llaveros</title>
<style>
__FONT_FACES__
:root {
  --bg: #f6f3ef;
  --panel: #fffdfb;
  --ink: #2b2522;
  --muted: #6f6762;
  --accent: #c45a3b;
  --line: #e6ddd8;
  --ok: #2f7a4f;
  --err: #b23a3a;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
  color: var(--ink);
  background:
    radial-gradient(1200px 500px at 10% -10%, #f0e2db 0%, transparent 70%),
    radial-gradient(900px 400px at 100% 0%, #efe9e2 0%, transparent 70%),
    var(--bg);
  min-height: 100vh;
}
.wrap { max-width: 1100px; margin: 28px auto; padding: 0 20px 40px; }
header { display: flex; align-items: baseline; justify-content: space-between; gap: 16px; margin-bottom: 20px; }
h1 { margin: 0; font-size: 28px; font-weight: 700; letter-spacing: 0.2px; }
.sub { color: var(--muted); margin-top: 6px; font-size: 14px; }
.grid { display: grid; grid-template-columns: 420px 1fr; gap: 20px; }
@media (max-width: 980px) { .grid { grid-template-columns: 1fr; } }
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 18px;
  box-shadow: 0 6px 18px rgba(50, 35, 25, 0.04);
}
.card h2 { margin: 0 0 14px 0; font-size: 15px; color: #4a413d; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6px; }
label { display: block; font-size: 13px; color: var(--muted); margin-bottom: 6px; font-weight: 600; }
input[type="text"], input[type="number"] {
  width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid #d9cdc7;
  background: #fff; font-size: 16px; color: var(--ink); outline: none;
}
input[type="text"]:focus, input[type="number"]:focus { border-color: #d19a88; box-shadow: 0 0 0 3px #f6e6e1; }
textarea {
  width: 100%; padding: 10px 12px; border-radius: 10px; border: 1px solid #d9cdc7;
  background: #fff; font-size: 13px; color: var(--ink); outline: none; resize: vertical;
  font-family: Consolas, "SF Mono", monospace; line-height: 1.45;
}
textarea:focus { border-color: #d19a88; box-shadow: 0 0 0 3px #f6e6e1; }
.field { margin-bottom: 16px; }
.font-select { position: relative; }
.font-select-trigger {
  width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid #d9cdc7;
  background: #fff; font-size: 18px; color: var(--ink); cursor: pointer;
  display: flex; align-items: center; justify-content: space-between; gap: 10px; min-height: 48px;
}
.font-select-trigger:focus { outline: none; border-color: #d19a88; box-shadow: 0 0 0 3px #f6e6e1; }
.font-select-trigger .chev { color: var(--muted); font-size: 12px; font-family: system-ui, sans-serif; flex-shrink: 0; }
.font-select-trigger .label { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.font-select.open .font-select-trigger { border-bottom-left-radius: 0; border-bottom-right-radius: 0; border-color: #d19a88; }
.font-options {
  display: none; position: absolute; top: 100%; left: 0; right: 0; background: #fff;
  border: 1px solid #d19a88; border-top: none; border-bottom-left-radius: 10px; border-bottom-right-radius: 10px;
  max-height: 340px; overflow-y: auto; z-index: 20; box-shadow: 0 10px 24px rgba(40,30,25,0.10);
}
.font-select.open .font-options { display: block; }
.font-option { padding: 12px 14px; cursor: pointer; border-bottom: 1px solid #f2ece9; display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.font-option:last-child { border-bottom: none; }
.font-option:hover { background: #fbf3f0; }
.font-option.selected { background: #f7ece8; }
.font-option .sample { font-size: 22px; color: #2f2825; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; }
.font-option .meta { font-size: 11px; color: #8a807a; font-family: "Segoe UI", system-ui, sans-serif; flex-shrink: 0; text-align: right; }
.font-option .meta span { display: block; }
.preview-box { border: 1px solid var(--line); border-radius: 12px; background: linear-gradient(180deg, #fff 0%, #fbf7f5 100%); min-height: 180px; display: flex; align-items: center; justify-content: center; padding: 14px; position: relative; overflow: hidden; }
.preview-sub { font-size: 12px; color: #8a7f79; display: flex; justify-content: space-between; gap: 10px; font-family: "Segoe UI", system-ui, sans-serif; margin-top: 8px; }
.preview-note { margin-top: 10px; font-size: 12px; color: var(--muted); }
.actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; }
button, .btn-link {
  border: none; border-radius: 10px; padding: 12px 18px; font-size: 14px; font-weight: 700;
  cursor: pointer; font-family: "Segoe UI", system-ui, sans-serif; text-decoration: none; display: inline-block;
}
.btn-primary { background: var(--accent); color: #fff; }
.btn-primary:hover { background: #b24e31; }
.btn-secondary { background: #efe7e3; color: #4a3f3a; }
.btn-secondary:hover { background: #e6dbd6; }
.btn-link { background: #2f7a4f; color: #fff; }
.btn-link:hover { background: #276743; }
button:disabled { opacity: 0.6; cursor: wait; }
.status { margin-top: 14px; padding: 12px 14px; border-radius: 10px; font-size: 13px; background: #f7f3f1; border: 1px solid #ece4e0; min-height: 44px; white-space: pre-wrap; font-family: Consolas, "SF Mono", monospace; color: #4a4441; }
.status.ok { border-color: #cfe3d7; background: #f2f8f5; color: #285f41; }
.status.err { border-color: #efcfcf; background: #fbf4f4; color: #8a2f2f; }
.small { font-size: 12px; color: var(--muted); margin-top: 8px; }
.row { display: flex; gap: 10px; align-items: center; }
.row > * { flex: 1; }
.results-list { display: flex; flex-direction: column; gap: 8px; }
.result-item { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 12px; border: 1px solid var(--line); border-radius: 10px; background: #fff; font-size: 13px; }
.result-item .name { font-weight: 700; }
.result-item .meta { color: var(--muted); font-size: 12px; }
.result-item .error { color: var(--err); font-size: 12px; }
.result-item a { padding: 8px 12px; font-size: 12px; }
.results-card { margin-top: 20px; display: none; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>Generador de llaveros</h1>
      <div class="sub">Elige una fuente, previsualiza el nombre y genera STL con OpenSCAD. El listado se guarda en este navegador.</div>
    </div>
  </header>

  <div class="grid">
    <div class="card">
      <h2>Configuración</h2>

      <div class="field">
        <label for="nameInput">Nombre a previsualizar / generar</label>
        <input id="nameInput" type="text" value="Yamil" placeholder="Escribe un nombre..." />
      </div>

      <div class="field">
        <label>Alturas (mm, medidas desde Z=0)</label>
        <div class="row">
          <div>
            <label for="baseHeightInput">Base + anillo</label>
            <input id="baseHeightInput" type="number" min="0.5" max="20" step="0.1" value="2" />
          </div>
          <div>
            <label for="nameHeightInput">Nombre (Z total)</label>
            <input id="nameHeightInput" type="number" min="0.5" max="60" step="0.1" value="3" />
          </div>
        </div>
        <div class="small" id="heightInfo">El texto se extruye: Nombre - Base = 1.0 mm</div>
      </div>

      <div class="field">
        <label for="textScaleInput">Tamaño proporcional del texto (X/Y)</label>
        <input id="textScaleInput" type="number" min="0.3" max="3" step="0.05" value="1" />
        <div class="small">1 = tamaño actual; 1.2 = 20% más grande; 0.8 = 20% más pequeño.</div>
      </div>

      <div class="field">
        <label for="separationInput">Separación extra entre letras (mm)</label>
        <input id="separationInput" type="number" min="0" max="5" step="0.1" value="0.6" />
        <div class="small">Añade una folga fija entre caracteres. La base sigue el contorno de las letras.</div>
      </div>

      <div class="field">
        <label>Fuente (el desplegable muestra la tipografía)</label>
        <div class="font-select" id="fontSelect">
          <button type="button" class="font-select-trigger" id="fontTrigger" aria-haspopup="listbox" aria-expanded="false">
            <span class="label" id="fontTriggerLabel">Selecciona una fuente...</span>
            <span class="chev">▼</span>
          </button>
          <div class="font-options" id="fontOptions" role="listbox"></div>
        </div>
        <div class="small" id="fontMeta">Fuentes cargadas desde <code>fonts/</code></div>
      </div>

      <div class="field">
        <label for="namesEditor">Nombres del listado (se guardan en este navegador, uno por línea)</label>
        <textarea id="namesEditor" rows="6" spellcheck="false"></textarea>
        <div class="row" style="margin-top:8px;">
          <button class="btn-secondary" type="button" id="btnSaveNames">Guardar listado</button>
          <span class="small" id="namesInfo" style="flex:2;"></span>
        </div>
      </div>

      <div class="actions">
        <button class="btn-primary" id="btnGenerateOne">Generar STL (este nombre)</button>
        <button class="btn-secondary" id="btnGenerateAll">Generar todos (listado)</button>
      </div>

      <div class="status" id="status">Listo.</div>
    </div>

    <div class="card">
      <h2>Previsualización 2D (base gris / nombre rojo)</h2>
      <div class="preview-box">
        <svg id="preview2d" viewBox="0 0 900 180" width="100%" height="100%" role="img" aria-label="Previsualización 2D del llavero"></svg>
      </div>
      <div class="preview-sub">
        <span id="previewFontName">Fuente: (por defecto del modelo)</span>
        <span id="previewSpacing">Separación: 0.6 mm</span>
      </div>
      <div class="preview-note">
        Tipografía, separación y contorno de la base en una sola vista. El nombre rojo queda encima en la impresión 3D.
      </div>
    </div>
  </div>

  <div class="card results-card" id="resultsCard">
    <h2 id="resultsTitle">Resultados</h2>
    <div id="resultsBody"></div>
  </div>
</div>

<script>
const FONTS = __FONTS_JSON__;
const STORAGE_NAMES = 'llavero.names.v1';
let NAMES = [];
let selectedFont = null;
let currentJobId = null;
let pollTimer = null;

const nameInput = document.getElementById('nameInput');
const baseHeightInput = document.getElementById('baseHeightInput');
const nameHeightInput = document.getElementById('nameHeightInput');
const textScaleInput = document.getElementById('textScaleInput');
const separationInput = document.getElementById('separationInput');
const heightInfo = document.getElementById('heightInfo');
const previewFontName = document.getElementById('previewFontName');
const previewSpacing = document.getElementById('previewSpacing');
const fontSelect = document.getElementById('fontSelect');
const fontTrigger = document.getElementById('fontTrigger');
const fontTriggerLabel = document.getElementById('fontTriggerLabel');
const fontOptions = document.getElementById('fontOptions');
const statusEl = document.getElementById('status');
const namesInfo = document.getElementById('namesInfo');
const namesEditor = document.getElementById('namesEditor');
const btnSaveNames = document.getElementById('btnSaveNames');
const btnGenerateOne = document.getElementById('btnGenerateOne');
const btnGenerateAll = document.getElementById('btnGenerateAll');
const resultsCard = document.getElementById('resultsCard');
const resultsBody = document.getElementById('resultsBody');
const resultsTitle = document.getElementById('resultsTitle');

function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

function setStatus(msg, kind) {
  statusEl.textContent = msg;
  statusEl.className = 'status' + (kind ? ' ' + kind : '');
}

function setBusy(busy) {
  btnGenerateOne.disabled = busy;
  btnGenerateAll.disabled = busy;
  btnSaveNames.disabled = busy;
}

function currentName() { return nameInput.value.trim() || 'Nombre'; }

function currentHeights() {
  const base = parseFloat(baseHeightInput.value);
  const nameTop = parseFloat(nameHeightInput.value);
  return { base: Number.isFinite(base) ? base : 2, name: Number.isFinite(nameTop) ? nameTop : 3 };
}
function currentTextScale() {
  const scale = parseFloat(textScaleInput.value);
  return Number.isFinite(scale) && scale > 0 ? scale : 1;
}
function currentSeparation() {
  const s = parseFloat(separationInput.value);
  return Number.isFinite(s) && s >= 0 ? s : 0.6;
}

function parseNames(text) {
  const seen = new Set();
  const out = [];
  for (const raw of text.split(/\r?\n/)) {
    const name = raw.trim();
    if (!name || seen.has(name)) continue;
    seen.add(name);
    out.push(name);
  }
  return out;
}

function loadNamesFromStorage() {
  try {
    const arr = JSON.parse(localStorage.getItem(STORAGE_NAMES) || '[]');
    return Array.isArray(arr) ? arr.map(String).map(s => s.trim()).filter(Boolean) : [];
  } catch (e) { return []; }
}

function refreshNamesUI() {
  namesInfo.textContent = NAMES.length ? (NAMES.length + ' nombre(s)') : 'Listado vacío.';
  namesEditor.value = NAMES.join('\n');
}

function saveNamesToStorage() {
  NAMES = parseNames(namesEditor.value);
  try { localStorage.setItem(STORAGE_NAMES, JSON.stringify(NAMES)); } catch (e) {}
  refreshNamesUI();
}

btnSaveNames.addEventListener('click', () => {
  saveNamesToStorage();
  setStatus('Listado guardado en este navegador (' + NAMES.length + ' nombre(s)).', 'ok');
});

function updateHeightInfo() {
  const h = currentHeights();
  const diff = (h.name - h.base).toFixed(1);
  if (!(h.name > h.base)) {
    heightInfo.textContent = 'La altura del nombre debe ser mayor que la de la base.';
    heightInfo.style.color = '#b23a3a';
    return null;
  }
  heightInfo.style.color = '';
  heightInfo.textContent = 'El texto se extruye: Nombre - Base = ' + diff + ' mm';
  return diff;
}

function update2DPreview() {
  const svg = document.getElementById('preview2d');
  if (!svg) return;
  const name = escapeHtml(currentName());
  const scale = currentTextScale();
  const sep = currentSeparation();
  const pxPerMm = 4;
  const fontSize = 17 * scale * pxPerMm;
  const letterSpacing = sep * pxPerMm;
  const strokeWidth = 2 * 2.2 * pxPerMm;
  const family = selectedFont ? selectedFont.cssFamily + ', sans-serif' : 'Georgia, serif';
  const approxW = Math.max(1, currentName().length * fontSize * 0.68 + Math.max(0, currentName().length - 1) * letterSpacing + 60);
  const k = Math.min(1, 820 / approxW);
  const common = 'font-family="' + family + '" font-size="' + fontSize + '" letter-spacing="' + letterSpacing + '" dominant-baseline="central"';
  svg.innerHTML = ''
    + '<g transform="translate(70,90) scale(' + k + ')">'
    +   '<circle cx="-8" cy="0" r="19.2" fill="#9b9b9b" />'
    +   '<rect x="-8" y="-12" width="22" height="24" rx="10" fill="#9b9b9b" />'
    +   '<circle cx="-8" cy="0" r="8.4" fill="#fffdfb" />'
    +   '<text x="0" y="0" ' + common + ' fill="#9b9b9b" stroke="#9b9b9b" stroke-width="' + strokeWidth + '" stroke-linejoin="round" paint-order="stroke">' + name + '</text>'
    +   '<text x="0" y="0" ' + common + ' fill="#d64545">' + name + '</text>'
    + '</g>';
}

function updatePreview() {
  updateHeightInfo();
  update2DPreview();
  previewSpacing.textContent = 'Separación: ' + currentSeparation().toFixed(1) + ' mm';
  if (selectedFont) {
    fontTriggerLabel.style.fontFamily = JSON.stringify(selectedFont.cssFamily) + ', sans-serif';
    fontTriggerLabel.textContent = selectedFont.family;
    previewFontName.textContent = 'Fuente: ' + selectedFont.file + ' (' + selectedFont.param + ')';
  } else {
    fontTriggerLabel.style.fontFamily = '';
    fontTriggerLabel.textContent = 'Selecciona una fuente...';
    previewFontName.textContent = 'Fuente: (por defecto del modelo)';
  }
}

function buildFontOptions() {
  fontOptions.innerHTML = '';
  const def = document.createElement('div');
  def.className = 'font-option' + (selectedFont === null ? ' selected' : '');
  def.setAttribute('role', 'option');
  def.innerHTML = '<div class="sample" style="font-family: Georgia, serif; font-style: italic;">' + escapeHtml(currentName()) + '</div>'
    + '<div class="meta"><span>Por defecto</span><span>Z003 Medium Italic</span></div>';
  def.addEventListener('click', () => {
    selectedFont = null;
    closeDropdown();
    buildFontOptions();
    updatePreview();
  });
  fontOptions.appendChild(def);

  for (const f of FONTS) {
    const opt = document.createElement('div');
    opt.className = 'font-option' + (selectedFont && selectedFont.file === f.file ? ' selected' : '');
    opt.setAttribute('role', 'option');
    const sample = document.createElement('div');
    sample.className = 'sample';
    sample.style.fontFamily = JSON.stringify(f.cssFamily) + ', sans-serif';
    sample.textContent = currentName();
    const meta = document.createElement('div');
    meta.className = 'meta';
    meta.innerHTML = '<span>' + escapeHtml(f.family) + '</span><span>' + escapeHtml(f.style) + '</span>';
    opt.appendChild(sample);
    opt.appendChild(meta);
    opt.addEventListener('click', () => {
      selectedFont = f;
      closeDropdown();
      buildFontOptions();
      updatePreview();
      if (document.fonts && document.fonts.load) {
        document.fonts.load('40px ' + JSON.stringify(f.cssFamily)).then(update2DPreview).catch(() => {});
      }
    });
    fontOptions.appendChild(opt);
  }
}

function openDropdown() {
  fontSelect.classList.add('open');
  fontTrigger.setAttribute('aria-expanded', 'true');
  buildFontOptions();
}
function closeDropdown() {
  fontSelect.classList.remove('open');
  fontTrigger.setAttribute('aria-expanded', 'false');
}
function toggleDropdown() {
  if (fontSelect.classList.contains('open')) closeDropdown(); else openDropdown();
}
fontTrigger.addEventListener('click', (e) => { e.preventDefault(); toggleDropdown(); });
document.addEventListener('click', (e) => { if (!fontSelect.contains(e.target)) closeDropdown(); });

nameInput.addEventListener('input', () => {
  updatePreview();
  if (fontSelect.classList.contains('open')) buildFontOptions();
});
baseHeightInput.addEventListener('input', updatePreview);
nameHeightInput.addEventListener('input', updatePreview);
textScaleInput.addEventListener('input', updatePreview);
separationInput.addEventListener('input', updatePreview);

async function postJson(url, payload) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('Error HTTP ' + res.status));
  return data;
}
async function getJson(url) {
  const res = await fetch(url, { cache: 'no-store' });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('Error HTTP ' + res.status));
  return data;
}

function settingsPayload() {
  const h = currentHeights();
  return {
    base_height: h.base,
    name_height: h.name,
    text_scale: currentTextScale(),
    separation_mm: currentSeparation()
  };
}

function renderJob(job) {
  let text = '';
  if (job.status === 'queued') text = 'En cola...';
  else if (job.status === 'running') text = 'Generando ' + job.completed + '/' + job.total + (job.current ? ' — ' + job.current : '');
  else if (job.status === 'done') text = 'Terminado: ' + (job.ok_count || 0) + '/' + job.total + ' STL generados.';
  else text = 'Error: ' + (job.error || 'desconocido');
  setStatus(text, job.status === 'error' ? 'err' : (job.status === 'done' ? 'ok' : null));

  resultsCard.style.display = 'block';
  let html = '';
  if (job.zip_url) {
    html += '<div class="actions" style="margin:0 0 12px 0;"><a class="btn-link" href="' + job.zip_url + '">Descargar todos (ZIP)</a></div>';
  }
  html += '<div class="results-list">';
  for (const r of job.results) {
    const sizeKb = r.ok ? (r.size / 1024).toFixed(1) + ' KB' : '';
    html += '<div class="result-item">';
    html += '<div><div class="name">' + escapeHtml(r.name) + '</div>';
    if (r.ok) html += '<div class="meta">' + escapeHtml(r.filename) + ' · ' + sizeKb + '</div>';
    else html += '<div class="error">' + escapeHtml(r.error || 'Error') + '</div>';
    html += '</div>';
    if (r.ok) html += '<a class="btn-link" href="' + r.download_url + '">Descargar STL</a>';
    html += '</div>';
  }
  if (!job.results.length) html += '<div class="small">Aún no hay archivos generados.</div>';
  html += '</div>';
  resultsBody.innerHTML = html;
}

function pollJob() {
  if (!currentJobId) return;
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    const id = currentJobId;
    try {
      const job = await getJson('/api/jobs/' + encodeURIComponent(id));
      if (id !== currentJobId) return;
      renderJob(job);
      if (job.status === 'done' || job.status === 'error') { setBusy(false); return; }
      pollJob();
    } catch (e) {
      setStatus('Error consultando el trabajo: ' + e.message, 'err');
      setBusy(false);
    }
  }, 900);
}

async function startJob(names) {
  if (!names.length) { setStatus('No hay nombres para generar.', 'err'); return; }
  const h = currentHeights();
  if (!(h.name > h.base)) { setStatus('La altura del nombre debe ser mayor que la de la base.', 'err'); return; }
  setBusy(true);
  currentJobId = null;
  clearTimeout(pollTimer);
  resultsCard.style.display = 'none';
  resultsBody.innerHTML = '';
  setStatus('Creando trabajo...', null);
  try {
    const payload = Object.assign({ names: names, font: selectedFont ? selectedFont.file : null }, settingsPayload());
    const job = await postJson('/api/jobs', payload);
    currentJobId = job.id;
    renderJob(job);
    pollJob();
  } catch (e) {
    setStatus('Error: ' + e.message, 'err');
    setBusy(false);
  }
}

btnGenerateOne.addEventListener('click', () => {
  const name = nameInput.value.trim();
  if (!name) { setStatus('Escribe un nombre primero.', 'err'); return; }
  startJob([name]);
});
btnGenerateAll.addEventListener('click', () => {
  NAMES = parseNames(namesEditor.value);
  if (!NAMES.length) { setStatus('El listado está vacío.', 'err'); return; }
  startJob(NAMES);
});

NAMES = loadNamesFromStorage();
if (!NAMES.length) NAMES = [];
refreshNamesUI();
if (NAMES.length) nameInput.value = NAMES[0];
buildFontOptions();
updatePreview();
</script>
</body>
</html>
"""


def build_font_faces(fonts: list[dict]) -> str:
    lines = []
    for f in fonts:
        url = "/fonts/" + quote(f["file"])
        lines.append(
            f'@font-face {{ font-family: "{f["cssFamily"]}"; src: url("{url}"); font-display: swap; }}'
        )
    return "\n".join(lines)


def html_page() -> str:
    fonts = core.list_fonts(FONTS_DIR)
    fonts_json = json.dumps(fonts, ensure_ascii=False).replace("</", "<\\/")
    return (
        HTML_TEMPLATE
        .replace("__FONT_FACES__", build_font_faces(fonts))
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


# --------------------------- WSGI app --------------------------- #

def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = unquote(urlparse(environ.get("PATH_INFO", "/") or "/").path)
    try:
        # ---- index ----
        if method == "GET" and path in ("/", "/index.html"):
            return _respond(start_response, 200, html_page(), "text/html; charset=utf-8")

        # ---- health ----
        if method == "GET" and path == "/api/health":
            return _json_response(start_response, 200, {"ok": True, "openscad": bool(core.find_openscad())})

        # ---- fonts list ----
        if method == "GET" and path == "/api/fonts":
            return _json_response(start_response, 200, {"fonts": core.list_fonts(FONTS_DIR)})

        # ---- font files ----
        if method == "GET" and path.startswith("/fonts/"):
            name = path[len("/fonts/"):]
            if not name or "/" in name or "\\" in name or ".." in name:
                return _respond(start_response, 403, "Forbidden", "text/plain; charset=utf-8")
            file_path = (FONTS_DIR / name).resolve()
            try:
                file_path.relative_to(FONTS_DIR.resolve())
            except ValueError:
                return _respond(start_response, 403, "Forbidden", "text/plain; charset=utf-8")
            if not file_path.is_file():
                return _respond(start_response, 404, "Not found", "text/plain; charset=utf-8")
            ext = file_path.suffix.lower()
            ctype = "font/otf" if ext == ".otf" else ("font/ttf" if ext == ".ttf" else "application/octet-stream")
            data = file_path.read_bytes()
            headers = [("Cache-Control", "public, max-age=86400")]
            return _respond(start_response, 200, data, ctype, headers)

        # ---- create job ----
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

        # ---- job status ----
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
                zip_name = f"llaveros_{job.id[:8]}.zip"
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
