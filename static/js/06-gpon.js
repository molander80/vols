'use strict';

/* ==========================================================================
   GPON — PARSERS
   ========================================================================== */
function gponDecodeBytes(buf){
  for (const enc of ['utf-8', 'windows-1251', 'koi8-r', 'iso-8859-5']){
    try {
      const t = new TextDecoder(enc, { fatal: true }).decode(buf);
      if (/[А-Яа-яЁё]/.test(t) && !t.includes('\uFFFD')) return stripBOM(t);
    } catch(_) {}
  }
  return stripBOM(new TextDecoder('windows-1251').decode(buf));
}

function gponDetectDelim(line){
  const c = {
    ';': (line.match(/;/g) || []).length,
    '\t': (line.match(/\t/g) || []).length,
    ',': (line.match(/,/g) || []).length,
  };
  let best = ';', max = 0;
  for (const [d, n] of Object.entries(c)) if (n > max){ max = n; best = d; }
  return best;
}

function gponParseCSV(text, delim){
  const rows = [];
  let i = 0, len = text.length, row = [], field = '', inQ = false;
  while (i < len){
    const ch = text[i];
    if (inQ){
      if (ch === '"'){
        if (text[i + 1] === '"'){ field += '"'; i += 2; continue; }
        inQ = false; i++; continue;
      }
      const next = text.indexOf('"', i);
      if (next < 0){ field += text.slice(i); i = len; break; }
      field += text.slice(i, next); i = next; continue;
    }
    if (ch === '"'){ inQ = true; i++; continue; }
    if (ch === delim){ row.push(field); field = ''; i++; continue; }
    if (ch === '\n' || ch === '\r'){
      row.push(field); rows.push(row); row = []; field = '';
      i += (ch === '\r' && text[i + 1] === '\n') ? 2 : 1;
      continue;
    }
    const nd = text.indexOf(delim, i), nn = text.indexOf('\n', i), nr = text.indexOf('\r', i);
    let next = -1;
    for (const c of [nd, nn, nr]) if (c >= 0 && (next < 0 || c < next)) next = c;
    if (next < 0){ field += text.slice(i); i = len; break; }
    field += text.slice(i, next); i = next;
  }
  if (field.length || row.length){ row.push(field); rows.push(row); }
  return rows;
}

const GPON_RE_ADDR = [
  [/ё/g, 'е'], [/[«»"'`]/g, ''], [/\s+/g, ' '], [/[(){}\[\]]/g, ''],
  [/\bдом\b/g, 'д'], [/\bд\.\s*/g, 'д '], [/\bкв\.?\s*/g, 'кв '],
  [/\bкорп\.?\s*/g, 'корп '], [/\bул\.\s*/g, 'ул '], [/\bпер\.\s*/g, 'пер '],
  [/\bснт\.?\s*/g, 'снт '], [/\bтер\.?\s*/g, 'тер '], [/,\s*,/g, ','],
];
const gponNormAddr = (a) => {
  if (!a) return '';
  let s = String(a).toLowerCase();
  for (const [re, to] of GPON_RE_ADDR) s = s.replace(re, to);
  return s.trim();
};

const gponBranch = (login) => {
  if (!login) return 'Прочее';
  const head = login.split(':')[0];
  const p = head.split('/');
  if (p.length < 5) return head;
  return `${p[0]}/${p[3]}/${p[4]}`;
};

function gponStatusKey(s){
  // Статусы приходят из CSV и могут быть null — приводим к строке
  const t = String(s == null ? '' : s).toLowerCase();
  if (!t) return 'other';
  // Русские формулировки: «Активна», «Отключена», «Заблокирована …»
  if (/активн/.test(t)) return 'active';
  if (/отключ|неактивн|отсутств|нет сигнала/.test(t)) return 'off';
  if (/заблокир|блок|недостат|приостанов|заморож|не ?оплач|долг/.test(t)) return 'block';
  // Английские статусы как запасной вариант
  if (/active|online|up\b|вкл/.test(t)) return 'active';
  if (/off|disabled|down\b|откл/.test(t)) return 'off';
  if (/block|suspend|freeze|неоплач/.test(t)) return 'block';
  return 'other';
}


/* ==========================================================================
   GPON — SAVE / LOAD
   ========================================================================== */
const gponSaveGeo = () =>
  fetch('/gpon/geo', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ geo: Object.fromEntries(G.geo), geoFiles: G.geoFiles }),
  }).catch(e => console.warn('gpon geo save failed', e));

const gponSaveOnus = () =>
  fetch('/gpon/onus', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ onus: G.onus, vgFile: G.vgFile }),
  }).catch(e => console.warn('gpon onus save failed', e));

async function gponLoadState(){
  try {
    const data = await (await fetch('/gpon/state')).json();
    if (!(data.geo && Object.keys(data.geo).length) && !data.onus?.length) return false;

    G.geo = new Map(Object.entries(data.geo || {}));
    G.onus = (data.onus || []).map(o => {
      const g = G.geo.get(gponNormAddr(o.address));
      return { ...o, lat: g?.lat ?? null, lng: g?.lng ?? null, _statusKey: gponStatusKey(o.status || '') };
    });

    G.byBranch = new Map();
    for (const o of G.onus){
      if (!G.byBranch.has(o.branch)) G.byBranch.set(o.branch, []);
      G.byBranch.get(o.branch).push(o);
    }
    G.geoFiles = data.geoFiles || [];
    G.vgFile = data.vgFile || '';

    if (G.geoFiles.length){
      $('fileGeoBtn').classList.add('active');
      $('fileGeoBtn').childNodes[0].nodeValue = `📂 Excel × ${G.geoFiles.length} `;
    }
    if (G.vgFile){
      $('fileVgBtn').classList.add('active');
      $('fileVgBtn').childNodes[0].nodeValue = `📂 ${G.vgFile} `;
    }

    const matched = G.onus.filter(o => o.lat != null).length;
    $('diag').textContent =
      `geo: ${G.geo.size} адресов` +
      (G.geoFiles.length ? ` (файлов: ${G.geoFiles.length})` : '') + '\n' +
      `ONU: ${G.onus.length}, на карте ${matched}` +
      (G.vgFile ? ` (${G.vgFile})` : '');

    if (G.onus.length){
      gponBuildStatusFilter();
      gponBuildBranchFilter();
      gponBuildLayers();
      gponUpdateStats();
    }
    return true;
  } catch(e){
    console.warn('gpon state load failed', e);
    return false;
  }
}

async function gponClearState(){
  if (!await uiConfirm('Удалить сохранённые geo и vgroups? Это действие необратимо.', {
    title: 'Очистка GPON', danger: true,
  })) return;

  for (const k in G.branchLayers){ map.removeLayer(G.branchLayers[k]); delete G.branchLayers[k]; }
  G.allMarkers.length = 0;
  _markersByBranch.clear();
  _clusterMembers.clear();

  G.geo = new Map();
  G.onus = [];
  G.byBranch = new Map();
  G.geoFiles = [];
  G.vgFile = '';
  G.searchMode = false;

  if (G.searchHighlightLayer){ map.removeLayer(G.searchHighlightLayer); G.searchHighlightLayer = null; }
  G.editMode = null;
  gponHideEditHint();

  $('fileGeoBtn').classList.remove('active');
  $('fileGeoBtn').childNodes[0].nodeValue = '📂 Excel (geo*.xlsx) ';
  $('fileVgBtn').classList.remove('active');
  $('fileVgBtn').childNodes[0].nodeValue = '📂 vgroups.csv ';
  $('filter-status').innerHTML = '';
  $('filter-branch-list').innerHTML = '';
  const nl = $('gpon-nogeo-list'); if (nl) nl.innerHTML = '';
  const nc = $('nogeo-count'); if (nc) nc.textContent = '';
  $('diag').textContent = 'Загрузите Excel (geo*.xlsx) и vgroups.csv.';
  gponUpdateStats();

  try { await fetch('/gpon/state', { method: 'DELETE' }); }
  catch(e){ console.warn('gpon state delete failed', e); }
}

$('clear-gpon-data').onclick = gponClearState;


/* ==========================================================================
   GPON — MARKERS + POPUPS
   ========================================================================== */
const GPON_ICON_CACHE = {};
let _markersByBranch = new Map();
let _clusterMembers = new Map();

function gponGetIcon(color){
  if (GPON_ICON_CACHE[color]) return GPON_ICON_CACHE[color];
  return GPON_ICON_CACHE[color] = L.divIcon({
    className: 'onu-marker',
    html: `<div style="background:${color};width:14px;height:14px;border-radius:50%;
      border:2px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,.6)"></div>`,
    iconSize: [14, 14], iconAnchor: [7, 7],
  });
}

function gponBindPopup(layer){
  layer.bindPopup(gponBuildPopup(layer.__onu), {
    closeButton: false, offset: [0, -5], autoClose: false, closeOnClick: false, autoPan: false,
  });

  layer.on('mouseover', function(){
    if (layer._editModeActive) return;
    if (__curPopup && __curPopup !== this) __curPopup.closePopup();
    __curPopup = this;
    this.openPopup();
  });

  layer.on('click', function(e){
    L.DomEvent.stopPropagation(e);
    if (layer._editModeActive) return;
    gponHighlightBranchInTree(layer.__onu.branch);
  });

  layer.on('popupopen', () => {
    const el = layer.getPopup().getElement();
    if (!el) return;
    el.addEventListener('mousedown', ev => ev.stopPropagation());
    if (el.__clickBound) return;
    el.__clickBound = true;
    el.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const btn = ev.target.closest('button');
      if (!btn) return;
      const act = btn.dataset.action;
      if (act === ACT.SAVE){ ev.preventDefault(); gponSaveEditedMarker(layer); return; }
      if (act === ACT.CANCEL){ ev.preventDefault(); gponCancelEditMarker(layer); return; }
      if (btn.id?.startsWith('onu-edit-')){
        if (layer._editModeActive) return;
        ev.preventDefault();
        gponStartEditMarker(layer);
      }
    });
  });
}

function gponBuildPopup(o){
  const hasCoords = (o.lat != null && o.lng != null);
  return `<div class="onu-popup">
    <div><b>Ветка:</b> ${esc(o.branch)}</div>
    <div><b>ONU ID:</b> ${esc(o.id)}</div>
    <div><b>Логин:</b> ${esc(o.login)}</div>
    <div><b>Статус:</b> <span class="${GPON_STATUS_CLASS[o._statusKey] || ''}">${esc(o.status)}</span></div>
    <hr style="margin:5px 0;border:none;border-top:1px solid #ddd">
    <div><b>Адрес:</b> ${esc(o.address)}</div>
    <div style="margin-top:6px">
      <button type="button" id="onu-edit-${esc(o.id)}" class="warn">📌 ${hasCoords ? 'Перетащить' : 'Указать место'}</button>
    </div>
  </div>`;
}

function gponBuildLayers(){
  for (const k in G.branchLayers){ map.removeLayer(G.branchLayers[k]); delete G.branchLayers[k]; }
  G.allMarkers.length = 0;
  _markersByBranch = new Map();
  _clusterMembers = new Map();

  G.byBranch.forEach((onus, branch) => {
    const cluster = L.markerClusterGroup({
      maxClusterRadius: 45, disableClusteringAtZoom: 17,
      showCoverageOnHover: false, chunkedLoading: true,
      chunkInterval: 100, chunkDelay: 30,
    });
    const arr = [];
    for (const p of onus){
      if (p.lat == null) continue;
      const m = L.marker([p.lat, p.lng], {
        icon: gponGetIcon(GPON_STATUS_COLOR[p._statusKey]),
        draggable: false,
      });
      m.__onu = p;
      gponBindPopup(m);
      arr.push(m);
      G.allMarkers.push(m);
    }
    cluster.addLayers(arr);
    G.branchLayers[branch] = cluster;
    _markersByBranch.set(branch, arr);
    _clusterMembers.set(branch, new Set(arr));
    if (G.markersVisible) cluster.addTo(map);
  });

  gponApplyKmzLinkFilter();
  if (K.linked && G.markersVisible) setTimeout(() => kmzFitToLinkedRoute(), 150);
  gponRebuildNogeoList();
}

function gponApplyFilters(){
  if (!G.markersVisible){
    for (const k in G.branchLayers){
      const c = G.branchLayers[k];
      if (map.hasLayer(c)) map.removeLayer(c);
    }
    return;
  }

  const { status: fs, branch: fb } = G.filters;
  const activeStatus = fs.size > 0;
  const activeBranch = fb.size > 0;

  const wanted = new Map();
  for (const m of G.allMarkers){
    const o = m.__onu;
    if (o.lat == null) continue;
    if (activeStatus && !fs.has(o._statusKey)) continue;
    if (activeBranch && !fb.has(o.branch)) continue;
    (wanted.get(o.branch) ?? wanted.set(o.branch, []).get(o.branch)).push(m);
  }

  for (const branch in G.branchLayers){
    const cluster = G.branchLayers[branch];
    const arr = wanted.get(branch) || [];
    const has = arr.length > 0;
    const on = map.hasLayer(cluster);

    if (has && !on && !G.searchMode) cluster.addTo(map);
    if (!has && on) map.removeLayer(cluster);
    if (!has) continue;

    const cur = _clusterMembers.get(branch);
    if (cur && cur.size === arr.length){
      let same = true;
      for (const m of arr){ if (!cur.has(m)){ same = false; break; } }
      if (same) continue;
    }
    cluster.clearLayers();
    cluster.addLayers(arr);
    _clusterMembers.set(branch, new Set(arr));
  }
}


/* ==========================================================================
   GPON — EDIT COORDS
   ========================================================================== */
const gponGeoKeyForOnu = (o) => gponNormAddr(o.address);

function gponStartEditMarker(marker){
  const o = marker.__onu;

  G.editMode = {
    type: 'move', onuId: o.id, marker,
    originalLat: o.lat, originalLng: o.lng,
    originalGeoKey: gponGeoKeyForOnu(o),
  };

  marker.dragging?.enable();
  marker.setZIndexOffset(9999);
  marker.getElement()?.classList.add(CLS.EDITABLE);
  marker._editModeActive = true;
  marker.closePopup();

  const curLat = o.lat != null ? o.lat.toFixed(7) : '';
  const curLng = o.lng != null ? o.lng.toFixed(7) : '';

  marker.setPopupContent(`
    <div class="onu-popup onu-edit-popup">
      <div><b>Ветка:</b> ${esc(o.branch)}</div>
      <div><b>ONU ID:</b> ${esc(o.id)}</div>
      <div><b>Логин:</b> ${esc(o.login)}</div>
      <div style="margin-top:6px;display:grid;grid-template-columns:1fr 1fr;gap:6px">
        <label>Широта
          <input type="text" id="onu-lat-${esc(o.id)}" value="${curLat}" inputmode="decimal" autocomplete="off" />
        </label>
        <label>Долгота
          <input type="text" id="onu-lng-${esc(o.id)}" value="${curLng}" inputmode="decimal" autocomplete="off" />
        </label>
      </div>
      <div style="margin-top:8px">
        <button type="button" class="primary" data-action="${ACT.SAVE}">✓ Сохранить</button>
        <button type="button" data-action="${ACT.CANCEL}">↺ Отменить</button>
      </div>
      <div style="color:var(--muted);font-size:11px;margin-top:4px">
        Введите координаты или перетащите метку.
      </div>
    </div>
  `);

  marker.openPopup();

  setTimeout(() => {
    const latEl = document.getElementById(`onu-lat-${o.id}`);
    const lngEl = document.getElementById(`onu-lng-${o.id}`);
    if (!latEl || !lngEl) return;

    const sync = () => {
      const ll = marker.getLatLng();
      latEl.value = ll.lat.toFixed(7);
      lngEl.value = ll.lng.toFixed(7);
    };
    marker.on('drag', sync);
    marker.on('dragend', () => {
      sync();
      if (!marker.isPopupOpen()) marker.openPopup();
    });
  }, 0);

  gponShowEditHint('Введите координаты вручную или перетащите метку, затем «✓ Сохранить».');
}

async function gponSaveEditedMarker(marker){
  const o = marker.__onu;
  const latEl = document.getElementById(`onu-lat-${o.id}`);
  const lngEl = document.getElementById(`onu-lng-${o.id}`);

  let newLat, newLng, manual = false;

  if (latEl && lngEl){
    const latV = String(latEl.value).trim().replace(',', '.');
    const lngV = String(lngEl.value).trim().replace(',', '.');
    if (latV && lngV){
      const lat = parseFloat(latV);
      const lng = parseFloat(lngV);
      if (!isFinite(lat) || !isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180){
        notify('Некорректные координаты. Широта: -90..90, долгота: -180..180.');
        return;
      }
      newLat = lat; newLng = lng; manual = true;
    }
  }
  if (!manual){
    const ll = marker.getLatLng();
    newLat = ll.lat; newLng = ll.lng;
  }

  o.lat = newLat;
  o.lng = newLng;
  marker.setLatLng([newLat, newLng]);

  const key = gponGeoKeyForOnu(o);
  G.geo.set(key, { lat: newLat, lng: newLng, address: o.address });

  try {
    const res = await fetch('/gpon/geo/point', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ addr: key, lat: newLat, lng: newLng, address: o.address }),
    });
    if (!res.ok) console.warn('server returned', res.status);
  } catch(e){ console.warn('save geo point failed', e); }

  marker.dragging?.disable();
  marker.setZIndexOffset(0);
  marker._editModeActive = false;
  marker.off('drag');
  marker.off('dragend');
  marker.getElement()?.classList.remove(CLS.EDITABLE);
  G.editMode = null;
  gponHideEditHint();

  marker.closePopup();
  gponBindPopup(marker);
  gponUpdateStats();
}

function gponCancelEditMarker(marker){
  if (!G.editMode) return;
  const o = marker.__onu;
  const { originalLat, originalLng } = G.editMode;

  o.lat = originalLat; o.lng = originalLng;
  marker.setLatLng([originalLat, originalLng]);
  marker.dragging?.disable();
  marker.setZIndexOffset(0);
  marker._editModeActive = false;
  marker.off('drag');
  marker.off('dragend');
  marker.getElement()?.classList.remove(CLS.EDITABLE);
  G.editMode = null;
  gponHideEditHint();

  marker.closePopup();
  gponBindPopup(marker);
}

const gponShowEditHint = (text) => { const el = $('editHint'); if (el){ el.textContent = text; el.classList.remove('hidden'); } };
const gponHideEditHint = () => { $('editHint')?.classList.add('hidden'); };

/* ---------- Установка координат с нуля ---------- */
function gponStartSetCoord(onuId){
  const o = G.onus.find(x => x.id === onuId);
  if (!o) return;
  G.editMode = { type: 'set', onuId };
  gponShowEditHint('Кликните по карте, чтобы указать координаты для ONU ' + (o.login || o.id));
}

function gponHandleMapClickForSet(latlng){
  if (!G.editMode || G.editMode.type !== 'set') return;
  const o = G.onus.find(x => x.id === G.editMode.onuId);
  if (!o) return;

  o.lat = latlng.lat;
  o.lng = latlng.lng;
  const key = gponGeoKeyForOnu(o);
  G.geo.set(key, { lat: latlng.lat, lng: latlng.lng, address: o.address });

  fetch('/gpon/geo/point', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ addr: key, lat: latlng.lat, lng: latlng.lng, address: o.address }),
  }).catch(e => console.warn('save geo point failed', e));

  G.editMode = null;
  gponHideEditHint();
  gponBuildLayers();
  gponUpdateStats();
}

/* ---------- «Без координат» ---------- */
function gponRebuildNogeoList(){
  const el = $('gpon-nogeo-list');
  const cnt = $('nogeo-count');
  if (!el) return;

  const noGeo = G.onus.filter(o => o.lat == null || o.lng == null);
  if (cnt) cnt.textContent = noGeo.length ? `(${noGeo.length})` : '';

  if (!noGeo.length){
    el.innerHTML = '<div style="padding:6px 8px;color:var(--muted);font-size:12px">Все ONU имеют координаты 🎉</div>';
    return;
  }

  const limit = G.nogeoLimit || 200;
  const shown = noGeo.slice(0, limit);
  const frag = document.createDocumentFragment();
  for (const o of shown){
    const row = document.createElement('div');
    row.className = 'gpon-nogeo-item';
    row.innerHTML = `
      <span class="addr" title="${esc(o.address)} — ${esc(o.login)}">${esc(o.address)}</span>
      <button data-onu="${esc(o.id)}">📍</button>`;
    row.querySelector('button').onclick = () => gponStartSetCoord(o.id);
    frag.appendChild(row);
  }
  if (noGeo.length > limit){
    const more = document.createElement('div');
    more.className = 'gpon-nogeo-item';
    const left = noGeo.length - limit;
    more.innerHTML = `<span class="addr" style="color:var(--muted)">… и ещё ${left}</span>`
      + `<button data-nogeo-more="1">Ещё ${Math.min(200, left)}</button>`;
    more.querySelector('button').onclick = () => {
      G.nogeoLimit = limit + 200;
      gponRebuildNogeoList();
    };
    frag.appendChild(more);
  }
  el.replaceChildren(frag);
}


/* ==========================================================================
   GPON — HIGHLIGHT BRANCH IN TREE
   ========================================================================== */
function gponClearBranchHighlight(){
  $('filter-branch-list')?.querySelectorAll(`.filter-item.${CLS.BRANCH_HIGHLIGHT}`)
    .forEach(el => el.classList.remove(CLS.BRANCH_HIGHLIGHT));
}

function gponHighlightBranchInTree(branch){
  const root = $('filter-branch-list');
  if (!root) return;
  gponClearBranchHighlight();
  if (!branch) return;

  let target = null;
  for (const el of root.querySelectorAll('.filter-item')){
    if (el.querySelector('input[data-filter="branch"]')?.value === branch){ target = el; break; }
  }
  if (!target) return;

  target.classList.add(CLS.BRANCH_HIGHLIGHT);

  let p = target.parentElement;
  while (p && p !== root){
    p.classList.remove('collapsed');
    const tt = p.querySelector(':scope > .branch-group-head .toggle-g, '
                            + ':scope > .branch-subgroup-head .toggle-s, '
                            + ':scope > .branch-subsub-head .toggle-ss');
    if (tt) tt.textContent = '▾';
    if (p.dataset.key) G.expandedFolders.add(p.dataset.key);
    p = p.parentElement;
  }
  try { target.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch(_) {}
}


/* ==========================================================================
   GPON — PARSERS (WORKBOOK + CSV)
   ========================================================================== */
function gponParseGeoWorkbook(buf, fname, out){
  const wb = XLSX.read(buf, { type: 'array' });
  const rows = XLSX.utils.sheet_to_json(wb.Sheets[wb.SheetNames[0]], { header: 1, raw: true });

  let h = -1;
  for (let i = 0; i < Math.min(rows.length, 30); i++){
    if (rows[i]?.some(c => String(c).trim() === 'Широта')){ h = i; break; }
  }
  if (h < 0) throw new Error(`«${fname}»: нет столбца «Широта»`);

  const header = rows[h];
  const cLat = header.findIndex(x => String(x).trim() === 'Широта');
  const cLng = header.findIndex(x => String(x).trim() === 'Долгота');
  const cAddr = header.findIndex(x => String(x).trim() === 'Описание');
  if (cLat < 0 || cLng < 0) throw new Error('Нет «Широта»/«Долгота»');
  if (cAddr < 0) throw new Error('Нет «Описание»');

  let added = 0, skipped = 0;
  for (let i = h + 1; i < rows.length; i++){
    const r = rows[i];
    if (!r) continue;
    const lat = parseFloat(String(r[cLat]).replace(',', '.'));
    const lng = parseFloat(String(r[cLng]).replace(',', '.'));
    const addr = r[cAddr];
    if (!addr || isNaN(lat) || isNaN(lng)){ skipped++; continue; }
    out.set(gponNormAddr(addr), { lat, lng, address: addr });
    added++;
  }
  return { added, skipped };
}

function gponParseVgroups(text){
  const first = text.split(/\r?\n/)[0] || '';
  const delim = gponDetectDelim(first);
  const rows = gponParseCSV(text, delim);
  if (!rows.length) return { matched: 0, unmatched: 0, total: 0 };

  const header = rows[0].map(h => (h || '').replace(/^"|"$/g, '').trim());
  let iLogin = header.indexOf('Логин');
  if (iLogin < 0){
    const probe = rows[1] || [];
    for (let i = 0; i < probe.length; i++){
      if ((probe[i] || '').includes('/')){ iLogin = i; break; }
    }
  }
  if (iLogin < 0) iLogin = 1;
  const iID = header.indexOf('ID') >= 0 ? header.indexOf('ID') : 0;
  const iAddr = header.indexOf('Адрес') >= 0 ? header.indexOf('Адрес') : 8;
  const iStat = header.findIndex(h => h.startsWith('Блокировка'));

  const onus = [], byBranch = new Map();
  let matched = 0, unmatched = 0;

  for (let i = 1; i < rows.length; i++){
    const r = rows[i];
    if (!r) continue;
    const login = (r[iLogin] || '').trim();
    const addr = (r[iAddr] || '').trim();
    if (!login || !addr || login === 'null' || addr === 'null') continue;

    const g = G.geo.get(gponNormAddr(addr));
    const status = iStat >= 0 ? (r[iStat] || '').trim() : '';
    const o = {
      id: (r[iID] || '').trim(),
      login, address: addr, status,
      branch: gponBranch(login),
      lat: g?.lat ?? null,
      lng: g?.lng ?? null,
      _statusKey: gponStatusKey(status),
    };
    onus.push(o);
    if (!byBranch.has(o.branch)) byBranch.set(o.branch, []);
    byBranch.get(o.branch).push(o);
    if (g) matched++; else unmatched++;
  }
  G.onus = onus;
  G.byBranch = byBranch;
  return { matched, unmatched, total: onus.length };
}


/* ==========================================================================
   GPON — STATS + FILTERS
   ========================================================================== */
function gponUpdateStats(){
  let matched = 0;
  for (const o of G.onus) if (o.lat != null) matched++;
  $('s-branches').textContent = G.byBranch.size;
  $('s-onus').textContent = G.onus.length;
  $('s-matched').textContent = matched;
}

function gponBuildStatusFilter(){
  const items = [
    { key: 'active', label: '🟢 Активна', cls: 'stat-active' },
    { key: 'off', label: '⚪ Отключена', cls: 'stat-off' },
    { key: 'block', label: '🔴 Заблокирована', cls: 'stat-block' },
    { key: 'other', label: '⚪ Другое' },
  ];
  const frag = document.createDocumentFragment();
  for (const s of items){
    const l = document.createElement('label');
    l.className = 'filter-item';
    l.innerHTML = `<input type="checkbox" data-filter="status" value="${s.key}">
      <span class="${s.cls || ''}">${s.label}</span>`;
    frag.appendChild(l);
  }
  $('filter-status').replaceChildren(frag);
}

function gponBuildBranchFilter(){
  const el = $('filter-branch-list');

  const tree = new Map();
  for (const [branch, onus] of G.byBranch){
    const g = gponBranchGroup(branch);
    const s = gponBranchSubgroup(branch);
    const ss = gponBranchSubsub(branch);
    if (!tree.has(g)) tree.set(g, new Map());
    const sg = tree.get(g);
    if (!sg.has(s)) sg.set(s, new Map());
    const ssg = sg.get(s);
    if (!ssg.has(ss)) ssg.set(ss, []);
    ssg.get(ss).push({ branch, cnt: onus.length });
  }

  const RANK = { 'slav*': 0, 'bdcom-*': 1, '— Прочие': 2 };
  const sorted = [...tree.keys()].sort((a, b) =>
    (RANK[a] ?? 3) - (RANK[b] ?? 3) || a.localeCompare(b, 'ru'));

  const frag = document.createDocumentFragment();
  for (const gname of sorted) frag.appendChild(renderBranchGroup(gname, tree.get(gname)));
  el.replaceChildren(frag);

  if (!el.__bound){
    el.__bound = true;
    el.addEventListener('click', gponFilterClick);
    el.addEventListener('change', gponFilterChange);
  }

  gponApplyTreeFilter();
  gponSyncChecks();
  gponHighlightLinkedBranches();
}

function renderBranchGroup(gname, subs){
  let gB = 0, gO = 0;
  subs.forEach(ssMap => ssMap.forEach(arr => {
    gB += arr.length;
    arr.forEach(({ cnt }) => gO += cnt);
  }));

  const gEl = document.createElement('div');
  gEl.className = 'branch-group';
  gEl.dataset.key = 'g:' + gname;
  const gOpen = G.expandedFolders.has(gEl.dataset.key);
  if (!gOpen) gEl.classList.add('collapsed');
  gEl.innerHTML = `<label class="branch-group-head">
    <input type="checkbox" class="group-check" data-group="${esc(gname)}">
    <span class="toggle-g">${gOpen ? '▾' : '▸'}</span>
    <span class="g-name">${esc(gname)}</span>
    <span class="g-cnt">${gB} / ${gO}</span></label>`;
  const gList = document.createElement('div');
  gList.className = 'branch-group-list';

  const sortedSubs = [...subs.keys()].sort((a, b) => a.localeCompare(b, 'ru'));
  for (const sname of sortedSubs){
    gList.appendChild(renderBranchSubgroup(sname, subs.get(sname), gname));
  }
  gEl.appendChild(gList);
  return gEl;
}

function renderBranchSubgroup(sname, ssMap, gname){
  let sB = 0, sO = 0;
  ssMap.forEach(arr => {
    sB += arr.length;
    arr.forEach(({ cnt }) => sO += cnt);
  });

  const sEl = document.createElement('div');
  sEl.className = 'branch-subgroup';
  sEl.dataset.key = `s:${gname}/${sname}`;
  const sOpen = G.expandedFolders.has(sEl.dataset.key);
  if (!sOpen) sEl.classList.add('collapsed');
  sEl.innerHTML = `<label class="branch-subgroup-head">
    <input type="checkbox" class="subgroup-check" data-subgroup="${esc(sname)}">
    <span class="toggle-s">${sOpen ? '▾' : '▸'}</span>
    <span class="s-name">${esc(sname)}</span>
    <span class="s-cnt">${sB} / ${sO}</span></label>`;
  const sList = document.createElement('div');
  sList.className = 'branch-subgroup-list';

  const sortedSS = [...ssMap.keys()].sort((a, b) => a.localeCompare(b, 'ru'));
  for (const ssname of sortedSS){
    if (ssname === ''){
      for (const { branch, cnt } of ssMap.get(ssname)) sList.appendChild(renderBranchLeaf(branch, cnt));
      continue;
    }
    sList.appendChild(renderBranchSubsub(ssname, ssMap.get(ssname), sEl.dataset.key));
  }
  sEl.appendChild(sList);
  return sEl;
}

function renderBranchSubsub(ssname, items, sKey){
  let ssO = 0;
  for (const { cnt } of items) ssO += cnt;

  const ss = document.createElement('div');
  ss.className = 'branch-subsub';
  ss.dataset.key = `ss:${sKey}/${ssname}`;
  const ssOpen = G.expandedFolders.has(ss.dataset.key);
  if (!ssOpen) ss.classList.add('collapsed');
  ss.innerHTML = `<label class="branch-subsub-head">
    <input type="checkbox" class="subsub-check" data-subsub="${esc(ssname)}">
    <span class="toggle-ss">${ssOpen ? '▾' : '▸'}</span>
    <span class="ss-name">${esc(ssname)}</span>
    <span class="ss-cnt">${items.length} / ${ssO}</span></label>`;
  const ssList = document.createElement('div');
  ssList.className = 'branch-subsub-list';
  for (const { branch, cnt } of items) ssList.appendChild(renderBranchLeaf(branch, cnt));
  ss.appendChild(ssList);
  return ss;
}

function renderBranchLeaf(branch, cnt){
  const l = document.createElement('label');
  l.className = 'filter-item';
  l.dataset.branch = branch.toLowerCase();
  l.innerHTML = `<input type="checkbox" data-filter="branch" value="${esc(branch)}">
    <span class="name">${esc(branch)}</span><span class="cnt">${cnt}</span>`;
  return l;
}

const gponBranchGroup = (b) => {
  if (!b || b.charCodeAt(0) === 45) return '— Прочие';
  const l = b.toLowerCase();
  if (l.startsWith('bdcom')) return 'bdcom-*';
  if (l.startsWith('slav')) return 'slav*';
  return '— Прочие';
};
const gponBranchSubgroup = (b) => {
  if (!b) return '—';
  const i = b.indexOf('/');
  return i <= 0 ? b : b.slice(0, i);
};
const gponBranchSubsub = (b) => {
  if (!b) return '';
  const f = b.indexOf('/'), l = b.lastIndexOf('/');
  return (f <= 0 || l <= f) ? '' : b.slice(0, l);
};

function gponFilterClick(e){
  const head = e.target.closest('.branch-group-head, .branch-subgroup-head, .branch-subsub-head');
  if (!head) return;
  const t = e.target;
  if (!t.classList.contains('toggle-g') && !t.classList.contains('toggle-s') && !t.classList.contains('toggle-ss')) return;
  e.preventDefault(); e.stopPropagation();
  const block = head.parentElement;
  block.classList.toggle('collapsed');
  const collapsed = block.classList.contains('collapsed');
  const tt = head.querySelector('.toggle-g, .toggle-s, .toggle-ss');
  if (tt) tt.textContent = collapsed ? '▸' : '▾';
  if (block.dataset.key){
    if (collapsed) G.expandedFolders.delete(block.dataset.key);
    else G.expandedFolders.add(block.dataset.key);
  }
}

function gponFilterChange(e){
  const t = e.target;
  if (!(t instanceof HTMLInputElement)) return;

  gponClearBranchHighlight();

  if (t.matches('input[data-filter="branch"]')){
    const set = G.filters.branch;
    t.checked ? set.add(t.value) : set.delete(t.value);
    gponApplyKmzLinkFilter(); gponSyncChecks();
    return;
  }
  if (t.matches('input[data-filter="status"]')){
    const set = G.filters.status;
    t.checked ? set.add(t.value) : set.delete(t.value);
    gponApplyKmzLinkFilter();
    return;
  }
  const box = t.closest('.group-check, .subgroup-check, .subsub-check');
  if (!box) return;
  const container = box.closest('.branch-group, .branch-subgroup, .branch-subsub');
  if (!container) return;
  const set = G.filters.branch;
  const checks = container.querySelectorAll('input[data-filter="branch"]');
  for (const c of checks){
    c.checked = box.checked;
    box.checked ? set.add(c.value) : set.delete(c.value);
  }
  gponApplyKmzLinkFilter(); gponSyncChecks();
}

function gponSyncChecks(){
  const root = $('filter-branch-list');
  const syncPair = (box, checks) => {
    if (!box) return;
    let c = 0;
    for (const x of checks) if (x.checked) c++;
    box.checked = c === checks.length && checks.length > 0;
    box.indeterminate = c > 0 && c < checks.length;
  };
  for (const group of root.querySelectorAll('.branch-group')){
    syncPair(group.querySelector('.group-check'), group.querySelectorAll('input[data-filter="branch"]'));
    for (const sub of group.querySelectorAll('.branch-subgroup')){
      syncPair(sub.querySelector('.subgroup-check'), sub.querySelectorAll('input[data-filter="branch"]'));
      for (const ss of sub.querySelectorAll('.branch-subsub')){
        syncPair(ss.querySelector('.subsub-check'), ss.querySelectorAll('input[data-filter="branch"]'));
      }
    }
  }
}


/* ==========================================================================
   GPON — SEARCH
   ========================================================================== */
function gponBranchVisible(name, q, b){
  const value = (name || '').toLowerCase();
  return (!q || value.includes(q)) && (!b || value.includes(b));
}

function gponApplyTreeFilter(){
  const root = $('filter-branch-list');
  if (!root) return;
  const q = (G.searchQuery || '').toLowerCase();
  const b = (G.branchFilter || '').toLowerCase();
  const active = !!(q || b);

  for (const group of root.querySelectorAll('.branch-group')){
    let any = false;
    for (const sub of group.querySelectorAll('.branch-subgroup')){
      let subAny = false;
      for (const ss of sub.querySelectorAll('.branch-subsub')){
        let ssAny = false;
        for (const el of ss.querySelectorAll('.filter-item')){
          const show = gponBranchVisible(el.dataset.branch, q, b);
          el.style.display = show ? '' : 'none';
          if (show) any = subAny = ssAny = true;
        }
        ss.style.display = ssAny ? '' : 'none';
      }
      for (const el of sub.querySelectorAll(':scope > .branch-subgroup-list > .filter-item')){
        const show = gponBranchVisible(el.dataset.branch, q, b);
        el.style.display = show ? '' : 'none';
        if (show) any = subAny = true;
      }
      sub.style.display = subAny ? '' : 'none';
    }
    group.style.display = any ? '' : 'none';
  }

  if (active){
    if (!G.expandedBeforeSearch){
      G.expandedBeforeSearch = new Set(G.expandedFolders);
    }
    root.querySelectorAll('.branch-group, .branch-subgroup, .branch-subsub').forEach(p => {
      p.classList.remove('collapsed');
      const tt = p.querySelector('.toggle-g, .toggle-s, .toggle-ss');
      if (tt) tt.textContent = '▾';
    });
  } else if (G.expandedBeforeSearch){
    G.expandedFolders = G.expandedBeforeSearch;
    G.expandedBeforeSearch = null;
    root.querySelectorAll('.branch-group, .branch-subgroup, .branch-subsub').forEach(p => {
      const collapsed = p.dataset.key ? !G.expandedFolders.has(p.dataset.key) : false;
      p.classList.toggle('collapsed', collapsed);
      const tt = p.querySelector('.toggle-g, .toggle-s, .toggle-ss');
      if (tt) tt.textContent = collapsed ? '▸' : '▾';
    });
  }
}

function gponSearch(q){
  G.searchQuery = q || '';
  gponApplyTreeFilter();
  const root = $('filter-branch-list');

  if (G.searchHighlightLayer){ map.removeLayer(G.searchHighlightLayer); G.searchHighlightLayer = null; }

  if (!q){
    G.searchMode = false;
    gponApplyKmzLinkFilter();
    $('s-found').textContent = '—';
    return;
  }

  if (!G.markersVisible){
    $('s-found').textContent = '—';
    return;
  }

  const hits = G.onus.filter(o => o.lat != null &&
    (o.id + ' ' + o.login + ' ' + o.address + ' ' + o.status + ' ' + o.branch).toLowerCase().includes(q));

  G.searchMode = true;
  for (const k in G.branchLayers) if (map.hasLayer(G.branchLayers[k])) map.removeLayer(G.branchLayers[k]);

  const layer = L.layerGroup();
  for (const o of hits){
    const c = L.circleMarker([o.lat, o.lng], {
      radius: 14, color: '#38bdf8', weight: 3, fillColor: '#38bdf8', fillOpacity: .15,
    });
    c.__onu = o;
    gponBindPopup(c);
    c.addTo(layer);
  }
  layer.addTo(map);
  G.searchHighlightLayer = layer;
  if (hits.length) map.setView([hits[0].lat, hits[0].lng], Math.max(map.getZoom(), 15));
  $('s-found').textContent = hits.length;
}


/* ==========================================================================
   GPON — SHOW / HIDE MARKERS
   ========================================================================== */
function gponSetMarkersVisible(visible){
  G.markersVisible = !!visible;

  if (G.markersVisible){
    const q = ($('search') && $('search').value ? $('search').value : '').trim().toLowerCase();
    const active = document.querySelector('.mode-switch button.active');
    const inGpon = active && active.dataset.mode === 'gpon';
    if (inGpon && q){
      gponSearch(q);            // восстановить подсветку поиска
    } else if (K.linked){
      gponApplyKmzLinkFilter();
    } else {
      gponApplyFilters();
    }
  } else {
    for (const k in G.branchLayers){
      const c = G.branchLayers[k];
      if (map.hasLayer(c)) map.removeLayer(c);
    }
    if (G.searchHighlightLayer){
      map.removeLayer(G.searchHighlightLayer);
      G.searchHighlightLayer = null;
    }
    G.searchMode = false;       // иначе после включения слои не вернутся
  }

  const btn = $('btnMarkersVis');
  if (btn){
    btn.textContent = G.markersVisible ? '👁️' : '🙈';
    btn.title = G.markersVisible ? 'Скрыть GPON-метки' : 'Показать GPON-метки';
  }

  try { localStorage.setItem('gpon-markers-visible', G.markersVisible ? '1' : '0'); } catch(_) {}
}
