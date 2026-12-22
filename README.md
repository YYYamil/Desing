# Generador de llaveros y nombres con base (web)

Versión web de uso personal con dos herramientas:

- **Llaveros con nombre**: misma lógica del modelo OpenSCAD (`porta_chaves_personalizavel_v6.scad`) y las fuentes de `fonts/`.
- **Nombres con base**: adaptación web de `GeneradorNombresConBase/generador_nombres_base_v4_gui.py`, con revisión obligatoria por nombre, ajustes individuales de altura y posición Y, y generación de STL combinados base + nombre.

## Funcionalidad

### Llaveros con nombre

- Interfaz web con previsualización 2D (base gris / nombre rojo).
- Selección de fuente desde `fonts/` con vista previa tipográfica en el desplegable.
- Alturas de base/anillo y altura total del nombre.
- Escala proporcional del texto y separación extra entre letras.
- Listado de nombres guardado en el navegador (`localStorage`, clave `llavero.names.v1`).
- Trabajos asíncronos con progreso (cola de OpenSCAD, sin bloquear la petición).
- Descarga individual de cada STL y descarga de todos en ZIP.

### Nombres con base

- Menú lateral para cambiar entre ambas herramientas.
- Selección de fuente desde `design_assets/fonts/` con vista previa tipográfica.
- Selección de base entre `Base1` y `Base7` con miniaturas (`design_assets/previews/`).
- Parámetros globales: altura y posición Y por defecto, espesor del nombre, espesor de la base, diámetro de referencia y calidad de curvas.
- Listado propio, editable en la web e importable desde un archivo `.txt` (se guarda en `localStorage`, clave `llavero.design.names.v1`; la sesión completa usa `llavero.design.state.v1`).
- Revisión obligatoria de todos los nombres antes de generar. Por cada nombre se puede ajustar la altura (5–60 mm) y la posición Y (-50–50 mm).
- Vista previa SVG con la base en gris, el nombre en rojo y guías de posición Y (azul) y altura (verde).
- Si se cambia la fuente, la base o el diámetro de referencia, la revisión se reinicia.
- Generación asíncrona de STL `Nombre_BaseX.stl` con progreso y descarga individual o ZIP.
- Aviso si la fuente no incluye algún carácter del nombre (no se omiten caracteres en silencio).
- La reparación automática de STL con el algoritmo de Windows (`Windows.Graphics.Printing3D`) **no está disponible en Linux** y queda pendiente para una futura versión; los STL se generan sin ese paso.

### General

- Trabajos asíncronos con progreso, carpeta temporal por trabajo y limpieza automática (TTL configurable).
- Descarga individual de cada STL y descarga de todos en ZIP.
- Validación de nombres, parámetros y whitelist de fuentes/bases.
- La herramienta de llaveros sigue funcionando aunque falten las dependencias opcionales de "Nombres con base".

## Requisitos

- Python 3.10+.
- OpenSCAD instalado y en el `PATH` (`openscad --version`) para **Llaveros con nombre**.
- Para **Nombres con base**: `numpy`, `fonttools`, `shapely` y `mapbox-earcut` (incluidos en `requirements.txt`).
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
- "Nombres con base" no usa OpenSCAD ni Tkinter ni Pillow; la vista previa se dibuja en el navegador.
- La generación de "Nombres con base" es pura geometría Python (fontTools + shapely + numpy + mapbox-earcut) y funciona en el servidor Linux.

### Variables de entorno

- `HOST`, `PORT`: host/puerto por defecto.
- `LLAVERO_JOBS_DIR`: carpeta base de trabajos (default: `<temp>/llavero_jobs`).
- `LLAVERO_JOB_TTL`: segundos antes de limpiar trabajos terminados (default: 3600).
- `LLAVERO_MAX_WORKERS`: trabajos simultáneos (default: 1).
- `LLAVERO_OPENSCAD_TIMEOUT`: timeout por nombre en segundos para llaveros (default: 300).

## API

- `GET /api/health`: estado del servidor, OpenSCAD y disponibilidad de "Nombres con base".
- `GET /api/fonts`: fuentes de llaveros.
- `POST /api/jobs`: crea un trabajo de llaveros.
- `GET /api/design/meta`: fuentes, bases, límites, defaults y metadatos de previews de "Nombres con base".
- `POST /api/design/jobs`: crea un trabajo de "Nombres con base". Requiere `names`, `font`, `base`, `reviewed` (todos los nombres) y acepta `adjustments` por nombre y parámetros globales.
- `GET /api/jobs/<id>`: estado y resultados del trabajo (sirve para ambos tipos).
- `GET /api/jobs/<id>/download/<índice>`: descarga un STL.
- `GET /api/jobs/<id>/download.zip`: descarga todos los STL del trabajo.
- `GET /fonts/<archivo>` y `GET /design-assets/fonts|previews/<archivo>`: assets estáticos con whitelist.

## Estructura

```
AppWeb/
  app.py                          # aplicación WSGI, API y rutas
  server.py                       # arranque (waitress / wsgiref)
  core.py                         # generación OpenSCAD y metadatos de fuentes
  design.py                       # geometría y metadatos de "Nombres con base"
  static/
    index.html                    # interfaz de ambas herramientas
    styles.css
    keychain.js
    design.js
  design_assets/
    bases/Base1.stl ... Base7.stl
    previews/Base1.png ... Base7.png
    fonts/                        # 17 fuentes de la herramienta de nombres con base
  fonts/                          # fuentes de llaveros
  porta_chaves_personalizavel_v6.scad
  requirements.txt
  .gitignore
  README.md
```

La carpeta local `GeneradorNombresConBase/` (scripts originales, configs, 3MF, `__pycache__`, etc.) no se versiona en este repo; solo se copiaron los assets necesarios y se adaptó la lógica a `design.py`.

## Licencias de fuentes

Antes de publicar o redistribuir este repo, verifica que las fuentes de `fonts/` y `design_assets/fonts/` permitan su uso/redistribución. Varias tienen nombres o metadatos que indican uso personal/demo (`PERSONAL_USE_ONLY`, `demo`, etc.).
