'use strict';

/* ==========================================================================
   CONSTANTS
   ========================================================================== */
const ACT = { SAVE: 'save', CANCEL: 'cancel', LINK: 'link-gpon' };
const CLS = {
  EDITABLE: 'editable',
  HIGHLIGHT: 'highlighted',
  LINKED: 'linked',
  BRANCH_HIGHLIGHT: 'branch-highlight',
  BRANCH_HIGHLIGHT_LINKED: 'branch-highlight-linked',
};

const GPON_STATUS_COLOR = {
  active: '#22c55e', off: '#94a3b8', block: '#ef4444', other: '#94a3b8',
};
const GPON_STATUS_CLASS = {
  active: 'stat-active', off: 'stat-off', block: 'stat-block', other: '',
};


/* ==========================================================================
   HELPERS
   ========================================================================== */
const $ = id => document.getElementById(id);
const esc = s => (s || '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const stripBOM = s => s.charCodeAt(0) === 0xFEFF ? s.slice(1) : s;

const patchRoute = (id, patch) =>
  fetch(`/route/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  }).catch(err => console.error('PATCH failed', id, err));

const patchRoutesBulk = (ids, patch) => {
  if (!ids || !ids.length) return Promise.resolve();
  return fetch('/routes/bulk', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ids, patch }),
  }).catch(err => console.warn('bulk patch failed', err));
};


/* ==========================================================================
   BASEMAPS — онлайн и локальные MBTiles
   ========================================================================== */
function mapLayerForLocal(m){
  if (localLayers.has(m.file)) return localLayers.get(m.file);
  const layer = L.tileLayer(`/maps/${encodeURIComponent(m.file)}/tile/{z}/{x}/{y}.png`, {
    minZoom: Number.isFinite(m.minzoom) ? m.minzoom : 0,
    maxZoom: Number.isFinite(m.maxzoom) ? m.maxzoom : 19,
    tms: m.scheme !== 'xyz',
    attribution: `Локальная карта: ${m.name}`,
  });
  localLayers.set(m.file, layer);
  return layer;
}

function mapsMenuToggle(force){
  const menu = $('mapsMenu');
  const btn = $('btnMaps');
  if (!menu || !btn) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  menu.classList.toggle('hidden', !open);
  btn.classList.toggle('active', open);
}

function mapsRenderMenu(){
  const menu = $('mapsMenu');
  if (!menu) return;
  menu.innerHTML = '';

  const sel = K.baseSel || { kind: 'online', name: 'OSM DE' };

  const caption = (text) => {
    const d = document.createElement('div');
    d.className = 'menu-caption';
    d.textContent = text;
    menu.appendChild(d);
  };

  caption('Онлайн');
  for (const name of Object.keys(basemaps)){
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'menu-item' + (sel.kind === 'online' && sel.name === name ? ' active' : '');
    b.textContent = name;
    b.onclick = () => mapsSetBase('online', name);
    menu.appendChild(b);
  }

  caption('Локальные (офлайн)');
  if (!K.localMaps.length){
    const d = document.createElement('div');
    d.className = 'menu-hint';
    d.textContent = 'Файлы .mbtiles не найдены';
    menu.appendChild(d);
  }
  for (const m of K.localMaps){
    const row = document.createElement('div');
    row.className = 'menu-row';

    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'menu-item' + (sel.kind === 'local' && sel.name === m.file ? ' active' : '');
    b.textContent = '🗺 ' + m.name;
    const zmin = Number.isFinite(m.minzoom) ? m.minzoom : '?';
    const zmax = Number.isFinite(m.maxzoom) ? m.maxzoom : '?';
    b.title = `${m.file} · z${zmin}–${zmax} · ${(m.size / 1048576).toFixed(1)} МБ`;
    b.onclick = () => mapsSetBase('local', m.file);

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'menu-del';
    del.textContent = '🗑';
    del.title = 'Удалить карту из приложения';
    del.onclick = async (ev) => {
      ev.stopPropagation();
      if (!await uiConfirm(`Удалить карту «${m.name}»?`, {
        title: 'Удаление карты', danger: true,
      })) return;
      try {
        await fetch(`/maps/${encodeURIComponent(m.file)}`, { method: 'DELETE' });
      } catch (err){ console.warn('map delete failed', err); }
      if (K.baseSel?.kind === 'local' && K.baseSel.name === m.file){
        mapsSetBase('online', 'OSM DE');
      }
      await mapsLoad();
    };

    row.append(b, del);
    menu.appendChild(row);
  }

  const up = document.createElement('button');
  up.type = 'button';
  up.className = 'menu-item';
  up.textContent = '📤 Загрузить .mbtiles…';
  up.onclick = () => {
    mapsMenuToggle(false);
    $('mapFileInput').click();
  };
  menu.appendChild(up);
}

function mapsSetBase(kind, name){
  const layer = kind === 'online'
    ? basemaps[name]
    : (() => {
        const m = K.localMaps.find(x => x.file === name);
        return m ? mapLayerForLocal(m) : null;
      })();
  if (!layer) return;
  for (const l of Object.values(basemaps)) if (map.hasLayer(l)) map.removeLayer(l);
  for (const l of localLayers.values()) if (map.hasLayer(l)) map.removeLayer(l);
  layer.addTo(map);
  activeBase = layer;
  K.baseSel = { kind, name };
  try { localStorage.setItem('base-map', JSON.stringify(K.baseSel)); } catch(_) {}
  mapsRenderMenu();
  mapsMenuToggle(false);
}

async function mapsLoad(){
  try {
    const res = await fetch('/maps');
    K.localMaps = await res.json();
  } catch (e){
    K.localMaps = [];
  }
  mapsRenderMenu();

  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('base-map') || 'null'); } catch(_) {}
  if (saved?.kind === 'local' && K.localMaps.some(m => m.file === saved.name)){
    mapsSetBase('local', saved.name);
    return;
  }
  mapsSetBase('online', saved?.kind === 'online' && basemaps[saved.name] ? saved.name : 'OSM DE');
}

$('btnMaps').onclick = e => { e.stopPropagation(); mapsMenuToggle(); };
document.addEventListener('click', e => {
  if (!e.target.closest('#mapsWrap')) mapsMenuToggle(false);
});

$('mapFileInput').onchange = async () => {
  const file = $('mapFileInput').files?.[0];
  if (!file) return;

  const fd = new FormData();
  fd.append('file', file);

  let result;
  try {
    result = await uploadWithProgress('/maps', fd, {
      label: `Загрузка карты: ${file.name}`,
      note: `Размер ${fmtBytes(file.size)} · проверка MBTiles`,
    });
  } catch (e){
    if (!e.aborted) notify('Не удалось загрузить карту: ' + e.message);
    return;
  }
  $('mapFileInput').value = '';
  const data = result.data || {};
  if (!result.ok){
    notify('Не удалось загрузить карту: ' + (data.error || result.status));
    return;
  }
  await mapsLoad();
  mapsSetBase('local', data.file);
  toast(`Карта загружена: ${data.name || data.file}`, 'success');
};


const createRoute = (payload) =>
  fetch('/routes', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).then(r => r.json()).catch(err => {
    console.warn('create route failed', err);
    return null;
  });


/* ==========================================================================
   STATE
   ========================================================================== */
const K = {
  routes: [],
  layers: new Map(),
  hiddenBranches: new Set(),
  mergeMarked: new Set(),
  customFolders: new Set(),
  dragPayload: null,
  search: '',
  linked: null,
  draw: null,
  editGeom: null,
  expandedFolders: new Set(),
  snapHint: null,
  geomUndoStack: [],
  snap: true,
  localMaps: [],
  baseSel: null,
  colorFilter: null,
  colorsShowExact: false,
  closures: [],
  closureFolders: new Set(),
  expandedClosureFolders: new Set(),
  closuresHidden: new Set(),
  closureMarkers: new Map(),
  closureMode: false,
  closureEdit: false,
  closureUndo: new Map(),
  closureMarked: new Set(),
  closureFilter: '',
};

const G = {
  geo: new Map(),
  onus: [],
  byBranch: new Map(),
  filters: { status: new Set(), branch: new Set() },
  branchLayers: {},
  allMarkers: [],
  searchMode: false,
  searchHighlightLayer: null,
  searchQuery: '',
  branchFilter: '',
  nogeoLimit: 200,
  geoFiles: [],
  vgFile: '',
  editMode: null,
  markersVisible: true,
  expandedFolders: new Set(),
  expandedBeforeSearch: null,
};


/* ==========================================================================
   MAP
   ========================================================================== */
const map = L.map('map', { preferCanvas: true, zoomControl: true }).setView([45.3, 38.1], 6);

const basemaps = {
  'OSM DE': L.tileLayer('https://tile.openstreetmap.de/{z}/{x}/{y}.png', { maxZoom: 19 }),
  'Esri Улицы': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', { maxZoom: 19 }),
  'Esri Спутник': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', { maxZoom: 19 }),
  'Esri Топо': L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}', { maxZoom: 19 }),
  'Carto Светлая': L.tileLayer('https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png', { maxZoom: 19, subdomains: 'abcd' }),
  'Carto Тёмная': L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', { maxZoom: 19, subdomains: 'abcd' }),
};
let activeBase = null;
const localLayers = new Map();

let __curPopup = null;


/* ==========================================================================
   MODE SWITCH
   ========================================================================== */
function setMode(mode){
  if (mode !== 'kmz' && mode !== 'gpon') return;
  if (K.draw) kmzDrawStop();
  if (K.editGeom) kmzGeomCancel();

  document.querySelectorAll('.mode-switch button').forEach(b => {
    b.classList.toggle('active', b.dataset.mode === mode);
  });

  const isKmz = mode === 'kmz';
  $('kmzControls').style.display = isKmz ? 'flex' : 'none';
  $('gponControls').style.display = isKmz ? 'none' : 'flex';
  $('sidebarKmz').classList.toggle('hidden', !isKmz);
  $('sidebarGpon').classList.toggle('hidden', isKmz);
  $('statKmz').classList.toggle('hidden', !isKmz);
  $('statGpon').classList.toggle('hidden', isKmz);
  $('search').placeholder = isKmz
    ? '🔎 Поиск по имени, ветке, папке…'
    : '🔎 Поиск: адрес, логин, ID, ветка…';

  if (isKmz){
    kmzRenderTree();
    kmzApplyFilters();
    $('s-routes').textContent = K.routes.length;
  } else {
    gponUpdateStats();
  }
  kmzUpdateLinkBadge();
}

document.querySelectorAll('.mode-switch button').forEach(b => {
  b.addEventListener('click', () => setMode(b.dataset.mode));
});
