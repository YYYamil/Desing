# Generador de llaveros (web)

Versión web de uso personal del generador de llaveros. Mantiene la misma lógica del modelo OpenSCAD (`porta_chaves_personalizavel_v6.scad`) y las fuentes de `fonts/`.

## Funcionalidad

- Interfaz web con previsualización 2D (base gris / nombre rojo).
- Selección de fuente desde `fonts/` con vista previa tipográfica en el desplegable.
- Alturas de base/anillo y altura total del nombre.
- Escala proporcional del texto y separación extra entre letras.
- Listado de nombres guardado en el navegador (`localStorage`).
- Trabajos asíncronos con progreso (cola de OpenSCAD, sin bloquear la petición).
- Descarga individual de cada STL y descarga de todos en ZIP.
- Carpetas temporales por trabajo y limpieza automática (TTL configurable).
- Validación de nombres, parámetros y whitelist de fuentes.

## Requisitos

- Python 3.10+.
- OpenSCAD instalado y en el `PATH` (`openscad --version`).
- Navegador para usar la interfaz.

Opcional (recomendado para servidor): `waitress` (incluido en `requirements.txt`).

## Instalación local

```bash
cd AppWeb
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
python server.py
```

Se abre `http://127.0.0.1:8765/`.

## Ejecución en servidor Ubuntu / Debian

```bash
sudo apt update
sudo apt install -y python3 python3-venv openscad
cd AppWeb
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python server.py --host 127.0.0.1 --port 8765 --no-browser
```

Para exponerlo directamente (sin proxy inverso):

```bash
python server.py --host 0.0.0.0 --port 8765 --no-browser
```

Recomendado: dejarlo escuchando en `127.0.0.1` y publicarlo con Nginx como proxy inverso.

### Notas Linux

- Si OpenSCAD se queja por falta de pantalla, el código ya intenta usar `QT_QPA_PLATFORM=offscreen` cuando no hay `DISPLAY`.
- Las fuentes de `fonts/` se cargan vía `XDG_DATA_HOME` para fontconfig.
- El proyecto mantiene los trabajos en memoria y en el directorio temporal del sistema (`/tmp/llavero_jobs` por defecto). Si se reinicia el proceso, los trabajos en curso se pierden.

### Variables de entorno

- `HOST`, `PORT`: host/puerto por defecto.
- `LLAVERO_JOBS_DIR`: carpeta base de trabajos (default: `<temp>/llavero_jobs`).
- `LLAVERO_JOB_TTL`: segundos antes de limpiar trabajos terminados (default: 3600).
- `LLAVERO_MAX_WORKERS`: procesos OpenSCAD simultáneos (default: 1).
- `LLAVERO_OPENSCAD_TIMEOUT`: timeout por nombre en segundos (default: 300).

## Estructura

```
AppWeb/
  app.py                          # aplicación WSGI, API y HTML
  server.py                       # arranque (waitress / wsgiref)
  core.py                         # generación OpenSCAD y metadatos de fuentes
  porta_chaves_personalizavel_v6.scad
  fonts/
  requirements.txt
  .gitignore
  README.md
```

## Licencias de fuentes

Antes de publicar o redistribuir este repo, verifica que las fuentes de `fonts/` permitan su uso/redistribución. Varias tienen nombres que indican uso personal/demo.
