(function () {
  'use strict';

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
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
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
})();
