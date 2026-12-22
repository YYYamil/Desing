(function () {
  'use strict';

  const STORAGE_NAMES = 'llavero.design.names.v1';
  const STORAGE_STATE = 'llavero.design.state.v1';
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const MAX_NAMES = 50;
  const MAX_NAME_LEN = 50;

  let META = null;
  let state = null;
  let NAMES = [];
  let selectedFont = null;
  let selectedBase = null;
  let designInitialized = false;
  let designInitStarted = false;
  let designBusy = false;
  let currentJobId = null;
  let pollTimer = null;
  const designFontReady = new Set();
  const designFontPending = new Map();

  // ---------- referencias DOM ----------
  const navKeychain = document.getElementById('navKeychain');
  const navDesign = document.getElementById('navDesign');
  const viewKeychain = document.getElementById('view-keychain');
  const viewDesign = document.getElementById('view-design');

  const designUnavailable = document.getElementById('designUnavailable');
  const designWorkspace = document.getElementById('designWorkspace');

  const designFontSelect = document.getElementById('designFontSelect');
  const designFontTrigger = document.getElementById('designFontTrigger');
  const designFontTriggerLabel = document.getElementById('designFontTriggerLabel');
  const designFontOptions = document.getElementById('designFontOptions');
  const designFontMeta = document.getElementById('designFontMeta');

  const designBaseGrid = document.getElementById('designBaseGrid');
  const designBaseMeta = document.getElementById('designBaseMeta');

  const designDefaultAltura = document.getElementById('designDefaultAltura');
  const designDefaultOffsetY = document.getElementById('designDefaultOffsetY');
  const designEspesorNombre = document.getElementById('designEspesorNombre');
  const designEspesorBase = document.getElementById('designEspesorBase');
  const designDiametro = document.getElementById('designDiametro');
  const designCurvas = document.getElementById('designCurvas');

  const designNamesEditor = document.getElementById('designNamesEditor');
  const designBtnSaveNames = document.getElementById('designBtnSaveNames');
  const designBtnImport = document.getElementById('designBtnImport');
  const designImportFile = document.getElementById('designImportFile');
  const designNamesInfo = document.getElementById('designNamesInfo');

  const designBtnPrev = document.getElementById('designBtnPrev');
  const designBtnNext = document.getElementById('designBtnNext');
  const designReviewCounter = document.getElementById('designReviewCounter');
  const designPreviewSvg = document.getElementById('designPreviewSvg');
  const designPreviewInfo = document.getElementById('designPreviewInfo');
  const designOffsetYNumber = document.getElementById('designOffsetYNumber');
  const designOffsetYRange = document.getElementById('designOffsetYRange');
  const designAlturaNumber = document.getElementById('designAlturaNumber');
  const designAlturaRange = document.getElementById('designAlturaRange');
  const designReviewBadge = document.getElementById('designReviewBadge');
  const designBtnResetAdjust = document.getElementById('designBtnResetAdjust');
  const designBtnMarkReviewed = document.getElementById('designBtnMarkReviewed');
  const designBtnGenerate = document.getElementById('designBtnGenerate');
  const designStatus = document.getElementById('designStatus');

  const designResultsCard = document.getElementById('designResultsCard');
  const designResultsTitle = document.getElementById('designResultsTitle');
  const designResultsBody = document.getElementById('designResultsBody');

  const settingInputs = [
    [designDefaultAltura, 'altura'],
    [designDefaultOffsetY, 'offset_y'],
    [designEspesorNombre, 'espesor_nombre'],
    [designEspesorBase, 'espesor_base'],
    [designDiametro, 'diametro'],
    [designCurvas, 'curvas'],
  ];

  // ---------- utilidades ----------
  function escapeHtml(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function clamp(n, lo, hi) { return Math.min(hi, Math.max(lo, n)); }
  function round1(n) { return Math.round(n * 10) / 10; }
  function fmt1(n) { return (Math.round(Number(n) * 10) / 10).toFixed(1); }
  function numberOr(value, fallback) {
    const n = typeof value === 'number' ? value : parseFloat(value);
    return Number.isFinite(n) ? n : fallback;
  }
  function formatSettingValue(value, key) {
    if (key === 'curvas') return String(Math.round(Number(value)));
    const n = Math.round(Number(value) * 10) / 10;
    return String(n);
  }
  function normalizeSetting(key, raw) {
    const limits = (META && META.limits && META.limits[key]) || [raw, raw];
    const n = clamp(Number(raw), limits[0], limits[1]);
    if (key === 'curvas') return Math.round(n);
    return round1(n);
  }

  function setDesignStatus(msg, kind) {
    designStatus.textContent = msg;
    designStatus.className = 'status' + (kind ? ' ' + kind : '');
  }

  function parseNames(text) {
    const seen = new Set();
    const out = [];
    for (const raw of String(text || '').split(/\r?\n/)) {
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
      if (!Array.isArray(arr)) return [];
      return parseNames(arr.map(String).join('\n'));
    } catch (e) { return []; }
  }
  function saveNamesToStorage() {
    try { localStorage.setItem(STORAGE_NAMES, JSON.stringify(NAMES)); } catch (e) {}
  }
  function loadStoredState() {
    try {
      const raw = JSON.parse(localStorage.getItem(STORAGE_STATE) || 'null');
      return raw && typeof raw === 'object' ? raw : null;
    } catch (e) { return null; }
  }
  function saveState() {
    if (!state) return;
    try {
      localStorage.setItem(STORAGE_STATE, JSON.stringify({
        version: 1,
        font: state.font,
        base: state.base,
        settings: state.settings,
        adjustments: state.adjustments,
        reviewed: Array.from(state.reviewed),
        index: state.index,
      }));
    } catch (e) {}
  }

  async function getJson(url) {
    const res = await fetch(url, { cache: 'no-store' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('Error HTTP ' + res.status));
    return data;
  }
  async function postJson(url, payload) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('Error HTTP ' + res.status));
    return data;
  }

  // ---------- estado ----------
  function buildInitialState() {
    const stored = loadStoredState() || {};
    const defaults = META.defaults || {};
    const limits = META.limits || {};
    const fontFiles = new Set(META.fonts.map(f => f.file));
    const baseFiles = new Set(META.bases.map(b => b.file));
    const ss = (stored.settings && typeof stored.settings === 'object') ? stored.settings : {};

    const settings = {};
    for (const key of ['altura', 'offset_y', 'espesor_nombre', 'espesor_base', 'diametro', 'curvas']) {
      const fallback = numberOr(defaults[key], key === 'curvas' ? 18 : 0);
      let val = numberOr(ss[key], fallback);
      const lim = limits[key] || [fallback, fallback];
      val = clamp(val, lim[0], lim[1]);
      if (key === 'curvas') val = Math.round(val);
      else val = round1(val);
      settings[key] = val;
    }

    const storedFontValid = typeof stored.font === 'string' && fontFiles.has(stored.font);
    const storedBaseValid = typeof stored.base === 'string' && baseFiles.has(stored.base);
    const font = storedFontValid ? stored.font : defaults.font;
    const base = storedBaseValid ? stored.base : defaults.base;

    const adjSrc = (stored.adjustments && typeof stored.adjustments === 'object') ? stored.adjustments : {};
    const limAltura = limits.altura || [5, 60];
    const limOffset = limits.offset_y || [-50, 50];
    const adjustments = {};
    for (const name of NAMES) {
      const raw = adjSrc[name];
      if (raw && typeof raw === 'object') {
        adjustments[name] = {
          altura: round1(clamp(numberOr(raw.altura, settings.altura), limAltura[0], limAltura[1])),
          offset_y: round1(clamp(numberOr(raw.offset_y, settings.offset_y), limOffset[0], limOffset[1])),
        };
      } else {
        adjustments[name] = { altura: round1(settings.altura), offset_y: round1(settings.offset_y) };
      }
    }

    const reviewed = new Set();
    if (storedFontValid && storedBaseValid && Array.isArray(stored.reviewed)) {
      const nameSet = new Set(NAMES);
      for (const n of stored.reviewed) {
        if (typeof n === 'string' && nameSet.has(n)) reviewed.add(n);
      }
    }

    let index = 0;
    if (NAMES.length) {
      index = Math.trunc(numberOr(stored.index, 0));
      index = Math.max(0, Math.min(index, NAMES.length - 1));
    }

    return { font, base, settings, adjustments, reviewed, index };
  }

  function ensureAdjustments(prevName) {
    const nameSet = new Set(NAMES);
    for (const name of NAMES) {
      if (!state.adjustments[name] || typeof state.adjustments[name] !== 'object') {
        state.adjustments[name] = {
          altura: round1(state.settings.altura),
          offset_y: round1(state.settings.offset_y),
        };
      }
    }
    for (const name of Object.keys(state.adjustments)) {
      if (!nameSet.has(name)) delete state.adjustments[name];
    }
    for (const name of Array.from(state.reviewed)) {
      if (!nameSet.has(name)) state.reviewed.delete(name);
    }
    if (prevName && nameSet.has(prevName)) {
      state.index = NAMES.indexOf(prevName);
    } else if (!NAMES.length) {
      state.index = 0;
    } else {
      state.index = Math.max(0, Math.min(state.index, NAMES.length - 1));
    }
  }

  function currentName() {
    if (!state || !NAMES.length) return null;
    const idx = Math.max(0, Math.min(state.index, NAMES.length - 1));
    return NAMES[idx] || null;
  }
  function currentAdjustment() {
    const name = currentName();
    if (!name) return null;
    if (!state.adjustments[name]) {
      state.adjustments[name] = { altura: round1(state.settings.altura), offset_y: round1(state.settings.offset_y) };
    }
    return state.adjustments[name];
  }
  function allReviewed() {
    return NAMES.length > 0 && NAMES.every(n => state.reviewed.has(n));
  }

  // ---------- validación de glifos ----------
  function fontHasCodepoint(font, cp) {
    const ranges = (font && font.charset) || [];
    for (const range of ranges) {
      if (cp >= range[0] && cp <= range[1]) return true;
      if (cp < range[0]) break;
    }
    return false;
  }
  function missingGlyphsForName(name, font) {
    if (!font || !font.charset) return [];
    const missing = [];
    const seen = new Set();
    for (const ch of String(name)) {
      if (/\s/.test(ch) || seen.has(ch)) continue;
      if (!fontHasCodepoint(font, ch.codePointAt(0))) {
        seen.add(ch);
        missing.push(ch);
      }
    }
    return missing;
  }
  function glyphIssues() {
    if (!selectedFont) return [];
    const issues = [];
    for (const name of NAMES) {
      const chars = missingGlyphsForName(name, selectedFont);
      if (chars.length) issues.push({ name, chars });
    }
    return issues;
  }
  function hasGlyphIssue(name) {
    if (!name || !selectedFont) return false;
    return missingGlyphsForName(name, selectedFont).length > 0;
  }
  function namesValidation() {
    if (NAMES.length > MAX_NAMES) {
      return { ok: false, message: 'Máximo ' + MAX_NAMES + ' nombres (hay ' + NAMES.length + ').' };
    }
    const tooLong = NAMES.find(n => Array.from(n).length > MAX_NAME_LEN);
    if (tooLong) {
      return { ok: false, message: 'Nombre demasiado largo (máx. ' + MAX_NAME_LEN + ' caracteres): ' + tooLong };
    }
    const issues = glyphIssues();
    if (issues.length) {
      const detail = issues.slice(0, 3).map(x => '"' + x.name + '" (' + x.chars.join(' ') + ')').join('; ');
      const extra = issues.length > 3 ? ' y ' + (issues.length - 3) + ' más' : '';
      return {
        ok: false,
        message: 'La fuente "' + selectedFont.family + '" no incluye caracteres de: ' + detail + extra + '.',
      };
    }
    return { ok: true, message: '' };
  }

  // ---------- fuente ----------
  function ensureDesignFontLoaded(font) {
    if (!font || !document.fonts || !document.fonts.load) return;
    if (designFontReady.has(font.file) || designFontPending.has(font.file)) return;
    const p = document.fonts.load('100px "' + font.cssFamily + '"', 'Nombre')
      .catch(() => {})
      .then(() => {
        designFontReady.add(font.file);
        designFontPending.delete(font.file);
        if (designInitialized && !viewDesign.hidden) renderDesignPreview();
      });
    designFontPending.set(font.file, p);
  }

  function updateFontUI() {
    if (!selectedFont) {
      designFontTriggerLabel.style.fontFamily = '';
      designFontTriggerLabel.textContent = 'Selecciona una fuente...';
      designFontMeta.textContent = 'Fuentes cargadas desde design_assets/fonts';
      return;
    }
    designFontTriggerLabel.style.fontFamily = JSON.stringify(selectedFont.cssFamily) + ', sans-serif';
    designFontTriggerLabel.textContent = selectedFont.family;
    let meta = 'Fuente: ' + selectedFont.file + ' (' + selectedFont.param + ')';
    if (selectedFont.license_warning) meta += ' · Uso personal / demo';
    designFontMeta.textContent = meta;
  }

  function buildDesignFontOptions() {
    designFontOptions.innerHTML = '';
    const sampleName = currentName() || 'Nombre';
    for (const f of META.fonts) {
      const opt = document.createElement('div');
      opt.className = 'font-option' + (selectedFont && selectedFont.file === f.file ? ' selected' : '');
      opt.setAttribute('role', 'option');
      const sample = document.createElement('div');
      sample.className = 'sample';
      sample.style.fontFamily = JSON.stringify(f.cssFamily) + ', sans-serif';
      sample.textContent = sampleName;
      const meta = document.createElement('div');
      meta.className = 'meta';
      let metaHtml = '<span>' + escapeHtml(f.family) + '</span><span>' + escapeHtml(f.style) + '</span>';
      if (f.license_warning) metaHtml += '<span class="personal-tag">Uso personal / demo</span>';
      meta.innerHTML = metaHtml;
      opt.appendChild(sample);
      opt.appendChild(meta);
      opt.addEventListener('click', () => {
        if (designBusy) return;
        selectDesignFont(f);
      });
      designFontOptions.appendChild(opt);
    }
  }

  function openFontDropdown() {
    if (designBusy || !META) return;
    designFontSelect.classList.add('open');
    designFontTrigger.setAttribute('aria-expanded', 'true');
    buildDesignFontOptions();
  }
  function closeFontDropdown() {
    designFontSelect.classList.remove('open');
    designFontTrigger.setAttribute('aria-expanded', 'false');
  }
  function toggleFontDropdown() {
    if (designFontSelect.classList.contains('open')) closeFontDropdown(); else openFontDropdown();
  }

  function selectDesignFont(font) {
    if (!font || !state) return;
    closeFontDropdown();
    if (state.font === font.file) return;
    const hadReviewed = state.reviewed.size > 0;
    state.font = font.file;
    selectedFont = font;
    if (hadReviewed) state.reviewed.clear();
    saveState();
    updateFontUI();
    ensureDesignFontLoaded(font);
    updateReviewUI();
    if (hadReviewed) {
      setDesignStatus('Fuente cambiada: vuelve a revisar todos los nombres antes de generar.', null);
    } else {
      refreshStatus();
    }
  }

  designFontTrigger.addEventListener('click', (e) => { e.preventDefault(); toggleFontDropdown(); });
  document.addEventListener('click', (e) => { if (!designFontSelect.contains(e.target)) closeFontDropdown(); });

  // ---------- base ----------
  function updateBaseMeta() {
    if (!selectedBase) {
      designBaseMeta.textContent = 'Selecciona una base';
      return;
    }
    designBaseMeta.textContent = selectedBase.label + ' · ' +
      selectedBase.width_mm.toFixed(1) + ' × ' + selectedBase.height_mm.toFixed(1) + ' mm';
  }

  function renderBaseGrid() {
    designBaseGrid.innerHTML = '';
    for (const b of META.bases) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'base-card' + (selectedBase && selectedBase.file === b.file ? ' selected' : '');
      btn.disabled = designBusy;
      btn.title = b.label + ' · ' + b.width_mm.toFixed(1) + ' × ' + b.height_mm.toFixed(1) + ' mm';
      if (b.preview && b.preview.url) {
        const img = document.createElement('img');
        img.src = b.preview.url;
        img.alt = b.label;
        btn.appendChild(img);
      } else {
        const ph = document.createElement('span');
        ph.className = 'small';
        ph.textContent = 'Sin preview';
        btn.appendChild(ph);
      }
      const label = document.createElement('span');
      label.className = 'base-name';
      label.textContent = b.label;
      btn.appendChild(label);
      btn.addEventListener('click', () => {
        if (designBusy) return;
        selectDesignBase(b);
      });
      designBaseGrid.appendChild(btn);
    }
  }

  function selectDesignBase(base) {
    if (!base || !state) return;
    if (state.base === base.file) return;
    const hadReviewed = state.reviewed.size > 0;
    state.base = base.file;
    selectedBase = base;
    if (hadReviewed) state.reviewed.clear();
    saveState();
    renderBaseGrid();
    updateBaseMeta();
    updateReviewUI();
    if (hadReviewed) {
      setDesignStatus('Base cambiada: vuelve a revisar todos los nombres antes de generar.', null);
    } else {
      refreshStatus();
    }
  }

  // ---------- parámetros globales ----------
  function syncSettingsInputs() {
    for (const [el, key] of settingInputs) {
      el.value = formatSettingValue(state.settings[key], key);
    }
  }

  function applySettingValue(key, raw) {
    if (!state || !Number.isFinite(raw)) return;
    const val = normalizeSetting(key, raw);
    if (state.settings[key] === val) return;
    const hadReviewed = state.reviewed.size > 0;
    state.settings[key] = val;
    if (key === 'diametro' && hadReviewed) {
      state.reviewed.clear();
      saveState();
      updateReviewUI();
      setDesignStatus('Diámetro cambiado: vuelve a revisar todos los nombres antes de generar.', null);
      return;
    }
    saveState();
    updateReviewUI();
    refreshStatus();
  }

  for (const [el, key] of settingInputs) {
    el.addEventListener('input', () => {
      if (!state || designBusy) return;
      const raw = parseFloat(el.value);
      if (Number.isFinite(raw)) applySettingValue(key, raw);
    });
    el.addEventListener('change', () => {
      if (!state) return;
      const raw = parseFloat(el.value);
      if (Number.isFinite(raw)) applySettingValue(key, raw);
      el.value = formatSettingValue(state.settings[key], key);
    });
  }

  // ---------- listado de nombres ----------
  function updateNamesInfo() {
    if (!state) return;
    let text = '';
    let cls = 'small names-info';
    if (!NAMES.length) {
      text = 'Listado vacío.';
    } else if (NAMES.length > MAX_NAMES) {
      text = 'Máximo ' + MAX_NAMES + ' nombres (hay ' + NAMES.length + ').';
      cls += ' err';
    } else {
      const tooLong = NAMES.find(n => Array.from(n).length > MAX_NAME_LEN);
      if (tooLong) {
        text = 'Hay nombres de más de ' + MAX_NAME_LEN + ' caracteres.';
        cls += ' err';
      } else {
        const rev = NAMES.filter(n => state.reviewed.has(n)).length;
        text = NAMES.length + ' nombre(s) · ' + rev + '/' + NAMES.length + ' revisado(s)';
        if (rev === NAMES.length) cls += ' ok';
      }
    }
    designNamesInfo.textContent = text;
    designNamesInfo.className = cls;
  }

  function applyNamesFromEditor() {
    if (!state) return;
    const prevName = currentName();
    NAMES = parseNames(designNamesEditor.value);
    ensureAdjustments(prevName);
    saveNamesToStorage();
    saveState();
    updateReviewUI();
    refreshStatus();
  }

  designNamesEditor.addEventListener('input', applyNamesFromEditor);

  designBtnSaveNames.addEventListener('click', () => {
    if (!state || designBusy) return;
    NAMES = parseNames(designNamesEditor.value);
    designNamesEditor.value = NAMES.join('\n');
    ensureAdjustments(currentName());
    saveNamesToStorage();
    saveState();
    updateReviewUI();
    setDesignStatus('Listado guardado en este navegador (' + NAMES.length + ' nombre(s)).', 'ok');
  });

  designBtnImport.addEventListener('click', () => {
    if (!state || designBusy) return;
    designImportFile.click();
  });

  designImportFile.addEventListener('change', async () => {
    const file = designImportFile.files && designImportFile.files[0];
    designImportFile.value = '';
    if (!file || !state || designBusy) return;
    if (file.size > 1024 * 1024) {
      setDesignStatus('El archivo es demasiado grande (máx. 1 MB).', 'err');
      return;
    }
    try {
      let text = await file.text();
      text = text.replace(/^\uFEFF/, '');
      NAMES = parseNames(text);
      designNamesEditor.value = NAMES.join('\n');
      ensureAdjustments(null);
      saveNamesToStorage();
      saveState();
      updateReviewUI();
      if (!NAMES.length) {
        setDesignStatus('El archivo no contiene nombres válidos.', 'err');
      } else {
        const nv = namesValidation();
        if (!nv.ok) setDesignStatus('Listado importado con avisos: ' + nv.message, 'err');
        else setDesignStatus('Listado importado: ' + NAMES.length + ' nombre(s).', 'ok');
      }
    } catch (e) {
      setDesignStatus('No se pudo leer el archivo: ' + e.message, 'err');
    }
  });

  // ---------- revisión / ajustes ----------
  function syncAdjustmentControls(skipEl) {
    const adj = currentAdjustment();
    if (!adj) {
      if (skipEl !== designOffsetYRange) designOffsetYRange.value = fmt1(state.settings.offset_y);
      if (skipEl !== designOffsetYNumber) designOffsetYNumber.value = fmt1(state.settings.offset_y);
      if (skipEl !== designAlturaRange) designAlturaRange.value = fmt1(state.settings.altura);
      if (skipEl !== designAlturaNumber) designAlturaNumber.value = fmt1(state.settings.altura);
      return;
    }
    const y = fmt1(adj.offset_y);
    const h = fmt1(adj.altura);
    if (skipEl !== designOffsetYRange) designOffsetYRange.value = y;
    if (skipEl !== designOffsetYNumber) designOffsetYNumber.value = y;
    if (skipEl !== designAlturaRange) designAlturaRange.value = h;
    if (skipEl !== designAlturaNumber) designAlturaNumber.value = h;
  }

  function setAdjustment(key, raw, sourceEl) {
    const name = currentName();
    if (!name || designBusy || !Number.isFinite(raw)) return;
    const adj = currentAdjustment();
    const limits = (META.limits && META.limits[key]) || [raw, raw];
    const val = round1(clamp(raw, limits[0], limits[1]));
    if (adj[key] === val) {
      syncAdjustmentControls(sourceEl);
      return;
    }
    adj[key] = val;
    if (state.reviewed.has(name)) state.reviewed.delete(name);
    saveState();
    syncAdjustmentControls(sourceEl);
    updateReviewUI(sourceEl);
    refreshStatus();
  }

  designOffsetYRange.addEventListener('input', () => {
    setAdjustment('offset_y', parseFloat(designOffsetYRange.value), designOffsetYRange);
  });
  designAlturaRange.addEventListener('input', () => {
    setAdjustment('altura', parseFloat(designAlturaRange.value), designAlturaRange);
  });
  designOffsetYNumber.addEventListener('input', () => {
    const raw = parseFloat(designOffsetYNumber.value);
    if (Number.isFinite(raw)) setAdjustment('offset_y', raw, designOffsetYNumber);
  });
  designAlturaNumber.addEventListener('input', () => {
    const raw = parseFloat(designAlturaNumber.value);
    if (Number.isFinite(raw)) setAdjustment('altura', raw, designAlturaNumber);
  });
  function normalizeAdjustNumber(el, key) {
    const name = currentName();
    if (!name) return;
    const raw = parseFloat(el.value);
    if (Number.isFinite(raw)) setAdjustment(key, raw, el);
    const adj = currentAdjustment();
    el.value = adj ? fmt1(adj[key]) : fmt1(state.settings[key]);
  }
  designOffsetYNumber.addEventListener('change', () => normalizeAdjustNumber(designOffsetYNumber, 'offset_y'));
  designAlturaNumber.addEventListener('change', () => normalizeAdjustNumber(designAlturaNumber, 'altura'));

  function markCurrentReviewed() {
    const name = currentName();
    if (!name || designBusy) return;
    if (hasGlyphIssue(name)) {
      setDesignStatus('La fuente no incluye algunos caracteres de "' + name + '". Corrige el nombre o cambia la fuente.', 'err');
      return;
    }
    if (!state.reviewed.has(name)) {
      state.reviewed.add(name);
      saveState();
      updateReviewUI();
      refreshStatus();
    }
  }

  function goPrev() {
    if (!state || designBusy || state.index <= 0) return;
    state.index -= 1;
    saveState();
    updateReviewUI();
    refreshStatus();
  }

  function goNext() {
    if (!state || designBusy) return;
    const name = currentName();
    if (!name) return;
    const last = state.index >= NAMES.length - 1;
    if (!state.reviewed.has(name) && !hasGlyphIssue(name)) {
      state.reviewed.add(name);
    }
    if (!last) state.index += 1;
    saveState();
    updateReviewUI();
    if (last && allReviewed()) {
      setDesignStatus('Listado completo. Ya puedes generar todos los STL.', 'ok');
    } else {
      refreshStatus();
    }
  }

  function resetCurrentAdjustment() {
    const name = currentName();
    if (!name || designBusy) return;
    const adj = currentAdjustment();
    const newAltura = round1(state.settings.altura);
    const newOffset = round1(state.settings.offset_y);
    if (adj.altura === newAltura && adj.offset_y === newOffset) {
      setDesignStatus('El nombre ya usa los valores globales.', null);
      return;
    }
    state.adjustments[name] = { altura: newAltura, offset_y: newOffset };
    const wasReviewed = state.reviewed.delete(name);
    saveState();
    updateReviewUI();
    if (wasReviewed) {
      setDesignStatus('"' + name + '" volvió a quedar pendiente de revisión.', null);
    } else {
      refreshStatus();
    }
  }

  designBtnMarkReviewed.addEventListener('click', markCurrentReviewed);
  designBtnPrev.addEventListener('click', goPrev);
  designBtnNext.addEventListener('click', goNext);
  designBtnResetAdjust.addEventListener('click', resetCurrentAdjustment);

  // ---------- vista previa SVG ----------
  function svgEl(tag, attrs, text) {
    const el = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const key of Object.keys(attrs)) el.setAttribute(key, String(attrs[key]));
    }
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function renderDesignPreview() {
    if (!designInitialized || !state) return;
    if (viewDesign.hidden) return;
    const svg = designPreviewSvg;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    svg.appendChild(svgEl('rect', { x: 0, y: 0, width: 220, height: 220, fill: '#ffffff' }));

    if (!selectedBase || !selectedBase.preview) {
      svg.appendChild(svgEl('text', {
        x: 110, y: 112, 'text-anchor': 'middle', 'font-family': 'Segoe UI, system-ui, sans-serif',
        'font-size': 8, fill: '#8a7f79',
      }, 'Sin vista previa de la base'));
      designPreviewInfo.textContent = 'Sin vista previa de la base.';
      return;
    }

    const p = selectedBase.preview;
    if (p.url) {
      svg.appendChild(svgEl('image', {
        href: p.url, x: 0, y: 0, width: 220, height: 220, preserveAspectRatio: 'none',
      }));
    } else {
      svg.appendChild(svgEl('text', {
        x: 110, y: 112, 'text-anchor': 'middle', 'font-family': 'Segoe UI, system-ui, sans-serif',
        'font-size': 8, fill: '#8a7f79',
      }, 'Sin preview para ' + selectedBase.label));
    }

    const name = currentName();
    if (!name) {
      svg.appendChild(svgEl('text', {
        x: 110, y: 116, 'text-anchor': 'middle', 'font-family': 'Segoe UI, system-ui, sans-serif',
        'font-size': 7.5, fill: '#6f6762', 'paint-order': 'stroke', stroke: '#ffffff', 'stroke-width': 3,
      }, 'Sin nombres para previsualizar'));
      designPreviewInfo.textContent = 'Sin nombres para previsualizar.';
      return;
    }

    const adj = currentAdjustment();
    const s = p.px_per_mm;
    const cx = p.offset_x + (p.center_x - p.min_x) * s;
    const cy = p.offset_y + (p.max_y - p.center_y) * s;
    const nameCy = cy - adj.offset_y * s;
    const heightPx = adj.altura * s;
    const family = (selectedFont ? selectedFont.cssFamily : 'sans-serif') + ', sans-serif';
    ensureDesignFontLoaded(selectedFont);

    // Centro de la base (referencia Y=0)
    svg.appendChild(svgEl('line', { x1: cx - 5, y1: cy, x2: cx + 5, y2: cy, stroke: '#005ac8', 'stroke-width': 0.9 }));
    svg.appendChild(svgEl('line', { x1: cx, y1: cy - 5, x2: cx, y2: cy + 5, stroke: '#005ac8', 'stroke-width': 0.9 }));

    // Texto del nombre (se mide con getBBox para escalarlo a la altura real)
    const textEl = svgEl('text', {
      x: 0, y: 0, 'font-family': family, 'font-size': 100, 'font-weight': 400,
      fill: '#ff0000', 'xml:space': 'preserve',
    }, name);
    svg.appendChild(textEl);

    let bbox = null;
    try { bbox = textEl.getBBox(); } catch (e) { bbox = null; }
    if (!bbox || !Number.isFinite(bbox.width) || !Number.isFinite(bbox.height) || bbox.width <= 0 || bbox.height <= 0) {
      bbox = { x: 0, y: -75, width: Math.max(1, name.length) * 55, height: 75 };
    }

    const scale = heightPx / bbox.height;
    const bcx = bbox.x + bbox.width / 2;
    const bcy = bbox.y + bbox.height / 2;
    const tx = cx;
    const ty = nameCy;
    textEl.setAttribute('transform',
      'translate(' + tx.toFixed(3) + ' ' + ty.toFixed(3) + ') scale(' + scale.toFixed(6) + ') translate(' + (-bcx).toFixed(3) + ' ' + (-bcy).toFixed(3) + ')');

    const left = tx - (bbox.width * scale) / 2;
    const right = tx + (bbox.width * scale) / 2;
    const top = ty - heightPx / 2;
    const bottom = ty + heightPx / 2;

    // Caja del texto
    svg.appendChild(svgEl('rect', {
      x: left, y: top, width: Math.max(0.5, right - left), height: heightPx,
      fill: 'none', stroke: '#ffaaaa', 'stroke-width': 0.7,
    }));

    // Guía horizontal azul: posición Y
    svg.appendChild(svgEl('line', {
      x1: 0, y1: ty, x2: 220, y2: ty,
      stroke: '#005ac8', 'stroke-width': 0.9, 'stroke-dasharray': '4 3',
    }));
    const yLabelY = clamp(ty > 15 ? ty - 2.5 : ty + 8, 9, 216);
    svg.appendChild(svgEl('text', {
      x: 4, y: yLabelY, 'font-family': 'Segoe UI, system-ui, sans-serif', 'font-size': 6.5,
      'font-weight': 700, fill: '#0046b4', 'paint-order': 'stroke', stroke: '#ffffff', 'stroke-width': 2.6,
      'stroke-linejoin': 'round',
    }, 'Y = ' + fmt1(adj.offset_y) + ' mm'));

    // Guía vertical verde: altura
    let gx = right + 5;
    let labelSide = 'right';
    if (gx > 211) { gx = left - 5; labelSide = 'left'; }
    gx = clamp(gx, 7, 213);
    svg.appendChild(svgEl('line', { x1: gx, y1: top, x2: gx, y2: bottom, stroke: '#008c00', 'stroke-width': 1.2 }));
    svg.appendChild(svgEl('line', { x1: gx - 3.5, y1: top, x2: gx + 3.5, y2: top, stroke: '#008c00', 'stroke-width': 1.2 }));
    svg.appendChild(svgEl('line', { x1: gx - 3.5, y1: bottom, x2: gx + 3.5, y2: bottom, stroke: '#008c00', 'stroke-width': 1.2 }));
    const hText = 'H = ' + fmt1(adj.altura) + ' mm';
    const hLabelY = clamp((top + bottom) / 2, 10, 214);
    let hx = gx + 4;
    let anchor = 'start';
    if (labelSide === 'left' || hx + hText.length * 3.5 > 217) {
      hx = gx - 4;
      anchor = 'end';
    }
    hx = clamp(hx, 3, 217);
    svg.appendChild(svgEl('text', {
      x: hx, y: hLabelY, 'text-anchor': anchor,
      'font-family': 'Segoe UI, system-ui, sans-serif', 'font-size': 6.5, 'font-weight': 700,
      fill: '#007a00', 'paint-order': 'stroke', stroke: '#ffffff', 'stroke-width': 2.6,
      'stroke-linejoin': 'round',
    }, hText));

    // El texto rojo queda por encima de las guías
    svg.appendChild(textEl);

    const missing = missingGlyphsForName(name, selectedFont);
    let info = 'Nombre: "' + name + '" | Posición Y: ' + fmt1(adj.offset_y) + ' mm | Altura: ' +
      fmt1(adj.altura) + ' mm | Espesor Z: no afecta la vista';
    if (missing.length) info += ' | Aviso: la fuente no incluye ' + missing.join(' ');
    const widthMm = (bbox.width * scale) / s;
    if (widthMm > selectedBase.width_mm * 1.05) info += ' | El nombre es más ancho que la base.';
    designPreviewInfo.textContent = info;
  }

  // ---------- estado de revisión / generación ----------
  function updateGenerateState() {
    if (!designInitialized) {
      designBtnGenerate.disabled = true;
      return;
    }
    const nv = namesValidation();
    const ready = !designBusy && NAMES.length > 0 && nv.ok && allReviewed() && !!selectedFont && !!selectedBase;
    designBtnGenerate.disabled = !ready;
    designBtnGenerate.textContent = NAMES.length ? 'Generar STLs (' + NAMES.length + ')' : 'Generar STLs';
  }

  function refreshStatus() {
    if (designBusy || !designInitialized) return;
    if (!NAMES.length) {
      setDesignStatus('Agregá nombres al listado para comenzar.', null);
      return;
    }
    const nv = namesValidation();
    if (!nv.ok) {
      setDesignStatus(nv.message, 'err');
      return;
    }
    const pending = NAMES.length - state.reviewed.size;
    if (pending > 0) {
      setDesignStatus(pending + ' nombre(s) pendiente(s) de revisión.', null);
      return;
    }
    setDesignStatus('Listado revisado — listo para generar.', 'ok');
  }

  function updateReviewUI(skipEl) {
    if (!designInitialized) return;
    const name = currentName();
    const hasName = !!name;
    const adj = hasName ? currentAdjustment() : null;
    const issue = hasName && hasGlyphIssue(name);
    const reviewed = hasName && state.reviewed.has(name);

    syncAdjustmentControls(skipEl || null);

    designBtnPrev.disabled = designBusy || !hasName || state.index <= 0;
    designBtnNext.disabled = designBusy || !hasName;
    designBtnNext.textContent = (hasName && state.index >= NAMES.length - 1) ? 'Terminar ✓' : 'Siguiente ›';
    designOffsetYRange.disabled = designBusy || !hasName;
    designOffsetYNumber.disabled = designBusy || !hasName;
    designAlturaRange.disabled = designBusy || !hasName;
    designAlturaNumber.disabled = designBusy || !hasName;
    designBtnResetAdjust.disabled = designBusy || !hasName;
    designBtnMarkReviewed.disabled = designBusy || !hasName || reviewed || issue;
    designBtnMarkReviewed.textContent = reviewed ? '✓ Revisado' : 'Marcar revisado';

    designReviewCounter.textContent = hasName
      ? ((state.index + 1) + ' / ' + NAMES.length + ' — ' + name)
      : 'Sin nombres';

    if (issue) {
      designReviewBadge.className = 'badge err';
      designReviewBadge.textContent = 'Caracteres no disponibles';
    } else if (reviewed) {
      designReviewBadge.className = 'badge ok';
      designReviewBadge.textContent = '✓ Revisado';
    } else {
      designReviewBadge.className = 'badge warn';
      designReviewBadge.textContent = hasName ? 'Pendiente de revisión' : 'Sin nombres';
    }

    renderDesignPreview();
    updateNamesInfo();
    updateGenerateState();
  }

  function setDesignBusy(busy) {
    designBusy = !!busy;
    if (!designInitialized) return;
    designFontTrigger.disabled = designBusy;
    designNamesEditor.disabled = designBusy;
    designBtnSaveNames.disabled = designBusy;
    designBtnImport.disabled = designBusy;
    for (const [el] of settingInputs) el.disabled = designBusy;
    for (const btn of designBaseGrid.querySelectorAll('.base-card')) btn.disabled = designBusy;
    if (designBusy) closeFontDropdown();
    updateReviewUI();
  }

  // ---------- trabajos ----------
  function renderDesignJob(job) {
    let text = '';
    if (job.status === 'queued') text = 'En cola...';
    else if (job.status === 'running') text = 'Generando ' + job.completed + '/' + job.total + (job.current ? ' — ' + job.current : '');
    else if (job.status === 'done') text = 'Terminado: ' + (job.ok_count || 0) + '/' + job.total + ' STL generados.';
    else text = 'Error: ' + (job.error || 'desconocido');
    setDesignStatus(text, job.status === 'error' ? 'err' : (job.status === 'done' ? 'ok' : null));

    designResultsCard.style.display = 'block';
    designResultsTitle.textContent = 'Resultados' + (job.status === 'done' ? ' (' + (job.ok_count || 0) + '/' + job.total + ')' : '');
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
    designResultsBody.innerHTML = html;
  }

  function pollDesignJob() {
    if (!currentJobId) return;
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
      const id = currentJobId;
      try {
        const job = await getJson('/api/jobs/' + encodeURIComponent(id));
        if (id !== currentJobId) return;
        renderDesignJob(job);
        if (job.status === 'done' || job.status === 'error') {
          currentJobId = null;
          setDesignBusy(false);
          return;
        }
        pollDesignJob();
      } catch (e) {
        setDesignStatus('Error consultando el trabajo: ' + e.message, 'err');
        currentJobId = null;
        setDesignBusy(false);
      }
    }, 900);
  }

  async function startDesignJob() {
    if (designBusy || !designInitialized) return;
    if (!NAMES.length) { setDesignStatus('No hay nombres para generar.', 'err'); return; }
    const nv = namesValidation();
    if (!nv.ok) { setDesignStatus(nv.message, 'err'); return; }
    if (!allReviewed()) { setDesignStatus('Revisa todos los nombres antes de generar los STL.', 'err'); return; }

    setDesignBusy(true);
    currentJobId = null;
    clearTimeout(pollTimer);
    designResultsCard.style.display = 'none';
    designResultsBody.innerHTML = '';
    setDesignStatus('Creando trabajo...', null);

    const adjustmentsPayload = {};
    for (const name of NAMES) {
      const adj = state.adjustments[name] || {};
      adjustmentsPayload[name] = {
        altura: numberOr(adj.altura, state.settings.altura),
        offset_y: numberOr(adj.offset_y, state.settings.offset_y),
      };
    }
    const payload = {
      names: NAMES,
      font: state.font,
      base: state.base,
      altura: state.settings.altura,
      offset_y: state.settings.offset_y,
      espesor_nombre: state.settings.espesor_nombre,
      espesor_base: state.settings.espesor_base,
      diametro: state.settings.diametro,
      curvas: state.settings.curvas,
      reviewed: Array.from(state.reviewed),
      adjustments: adjustmentsPayload,
    };

    try {
      const job = await postJson('/api/design/jobs', payload);
      currentJobId = job.id;
      renderDesignJob(job);
      pollDesignJob();
    } catch (e) {
      setDesignStatus('Error: ' + e.message, 'err');
      setDesignBusy(false);
    }
  }

  designBtnGenerate.addEventListener('click', startDesignJob);

  // ---------- navegación entre vistas ----------
  function showView(viewName) {
    const isDesign = viewName === 'design';
    viewKeychain.hidden = isDesign;
    viewDesign.hidden = !isDesign;
    navKeychain.classList.toggle('active', !isDesign);
    navDesign.classList.toggle('active', isDesign);
    if (isDesign) {
      navDesign.setAttribute('aria-current', 'page');
      navKeychain.removeAttribute('aria-current');
      document.title = 'Nombres con base — Taller 3D';
      if (designInitialized) renderDesignPreview();
      if (!designInitStarted) initDesign();
    } else {
      navKeychain.setAttribute('aria-current', 'page');
      navDesign.removeAttribute('aria-current');
      document.title = 'Generador de Llaveros';
      closeFontDropdown();
    }
  }

  navKeychain.addEventListener('click', () => showView('keychain'));
  navDesign.addEventListener('click', () => showView('design'));

  // ---------- carga inicial ----------
  function showDesignUnavailable(message) {
    designUnavailable.textContent = message;
    designUnavailable.style.display = 'block';
    designWorkspace.style.display = 'none';
    designResultsCard.style.display = 'none';
  }

  async function initDesign() {
    if (designInitStarted) return;
    designInitStarted = true;
    try {
      const meta = await getJson('/api/design/meta');
      if (!meta || !meta.available) {
        showDesignUnavailable((meta && meta.error) || 'La herramienta Nombres con base no está disponible.');
        return;
      }
      META = meta;
      NAMES = loadNamesFromStorage();
      state = buildInitialState();
      selectedFont = META.fonts.find(f => f.file === state.font) || META.fonts[0];
      selectedBase = META.bases.find(b => b.file === state.base) || META.bases[0];
      if (!selectedFont || !selectedBase) {
        showDesignUnavailable('No hay fuentes o bases disponibles.');
        return;
      }
      state.font = selectedFont.file;
      state.base = selectedBase.file;
      designInitialized = true;
      syncSettingsInputs();
      designNamesEditor.value = NAMES.join('\n');
      updateFontUI();
      renderBaseGrid();
      updateBaseMeta();
      ensureDesignFontLoaded(selectedFont);
      updateReviewUI();
      refreshStatus();
      if (!viewDesign.hidden) renderDesignPreview();
    } catch (e) {
      showDesignUnavailable('No se pudo cargar la herramienta Nombres con base: ' + e.message);
    }
  }

  // La vista de llaveros queda visible por defecto; design se inicializa en segundo plano.
  initDesign();
})();
