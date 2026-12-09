'use strict';

/* ==========================================================================
   MAP — click handler
   ========================================================================== */
map.on('click', (e) => {
  if (K.closureMode){
    L.DomEvent.stopPropagation(e);
    closureAddAt(e.latlng);
    return;
  }
  if (K.draw){
    kmzDrawAddPoint(e.latlng);
    return;
  }
  if (K.editGeom){
    kmzGeomAddPoint(e.latlng);
    return;
  }
  if (G.editMode?.type === 'set'){
    L.DomEvent.stopPropagation(e);
    gponHandleMapClickForSet(e.latlng);
    return;
  }
  if (__curPopup){ __curPopup.closePopup(); __curPopup = null; }

  const stopped = e.originalEvent?._stopped;
  if (stopped) return;

  if (K.linked) kmzClearLink();
  gponClearBranchHighlight();
});

function mapMenuClose(){
  const el = $('mapMenu');
  if (el) el.classList.add('hidden');
}

function mapMenuShow(latlng, containerPoint, items){
  const el = $('mapMenu');
  if (!el) return;
  el.innerHTML = '';
  for (const item of items){
    if (item === '-'){
      const sep = document.createElement('div');
      sep.className = 'menu-sep';
      el.appendChild(sep);
      continue;
    }
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'menu-item';
    b.textContent = item.label;
    b.onclick = ev => { ev.stopPropagation(); mapMenuClose(); item.action(); };
    el.appendChild(b);
  }
  el.classList.remove('hidden');

  const rect = map.getContainer().getBoundingClientRect();
  el.style.left = (rect.left + containerPoint.x) + 'px';
  el.style.top = (rect.top + containerPoint.y) + 'px';
  requestAnimationFrame(() => {
    const r = el.getBoundingClientRect();
    const maxX = window.innerWidth - r.width - 8;
    const maxY = window.innerHeight - r.height - 8;
    if (r.left > maxX) el.style.left = Math.max(8, maxX) + 'px';
    if (r.top > maxY) el.style.top = Math.max(8, maxY) + 'px';
  });
}

function kmzFindNearestRoute(latlng, maxPx = 24){
  const p = map.latLngToContainerPoint(latlng);
  let best = null, bestD = maxPx;
  for (const r of K.routes){
    for (const seg of kmzRouteSegments(r)){
      const a = map.latLngToContainerPoint(seg[0]);
      const b = map.latLngToContainerPoint(seg[1]);
      const dx = b.x - a.x, dy = b.y - a.y;
      const len2 = dx * dx + dy * dy;
      let t = len2 ? ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2 : 0;
      t = Math.max(0, Math.min(1, t));
      const d = Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy));
      if (d < bestD){ bestD = d; best = r; }
    }
  }
  return best;
}

map.on('click', () => mapMenuClose());
map.on('zoomstart movestart', () => mapMenuClose());
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') mapMenuClose();
});

map.on('contextmenu', (e) => {
  L.DomEvent.preventDefault(e);
  L.DomEvent.stopPropagation(e);

  const items = [];
  if (K.editGeom){
    items.push({ label: '➕ Добавить точку здесь', action: () => kmzGeomAddPoint(e.latlng) });
    items.push({ label: '↩ Отменить шаг', action: () => kmzGeomUndo() });
    items.push('-');
  }
  if (K.draw){
    items.push({ label: '↩ Убрать последний отрезок', action: () => kmzDrawUndoPoint() });
    items.push('-');
  }
  items.push({ label: '📍 Поставить муфту здесь', action: () => closureAddAt(e.latlng) });
  items.push({ label: '✏️ Начать маршрут здесь', action: () => {
    kmzDrawStart();
    kmzDrawAddPoint(e.latlng);
  } });
  const near = kmzFindNearestRoute(e.latlng);
  if (near){
    items.push({ label: `📐 Редактировать «${near.name}»`, action: () => kmzGeomBegin(near.id) });
  }
  mapMenuShow(e.latlng, e.containerPoint, items);
});

document.addEventListener('keydown', (e) => {
  if (!K.draw) return;
  const tag = (e.target?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea') return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z'){ e.preventDefault(); kmzDrawUndoPoint(); }
  else if (e.key === 'Escape'){
    e.preventDefault();
    if (K.draw.pending){ K.draw.pending = null; kmzDrawRender(); }
    else kmzDrawStop();
  }
  else if (e.key === 'Enter'){ e.preventDefault(); kmzDrawSave(); }
  else if (e.key === 'Backspace'){ e.preventDefault(); kmzDrawUndoPoint(); }
});

document.addEventListener('keydown', (e) => {
  if (!K.editGeom) return;
  const tag = (e.target?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea') return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z'){ e.preventDefault(); kmzGeomUndo(); }
  else if (e.key === 'Escape'){
    e.preventDefault();
    if (K.editGeom.pending){ K.editGeom.pending = null; kmzGeomRenderMarkers(); kmzGeomHint(); }
    else kmzGeomCancel();
  }
  else if (e.key === 'Enter'){ e.preventDefault(); kmzGeomSave(); }
});

// вне режимов Ctrl+Z откатывает последнее сохранение геометрии
document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  if (K.closureMode){ e.preventDefault(); closureToggle(false); }
  else if (K.closureEdit){ e.preventDefault(); closureEditToggle(false); }
});

document.addEventListener('keydown', (e) => {
  if (K.draw || K.editGeom) return;
  if (!K.geomUndoStack.length) return;
  const tag = (e.target?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea') return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z'){
    e.preventDefault();
    kmzGeomUndoLastSave();
  }
});


/* ==========================================================================
   KMZ EVENTS
   ========================================================================== */
$('btnUploadFiles').onclick = () => $('fileInput').click();
$('btnDraw').onclick = () => { if (K.draw) kmzDrawSave(); else kmzDrawStart(); };
$('btnSnap').onclick = () => kmzSnapToggle();
kmzSnapPaint();

$('btnAddClosure').onclick = () => closureToggle();

$('btnMerge').onclick = async () => {
  const ids = [...K.mergeMarked];
  if (ids.length < 2){
    notify('Отметьте 2 и более маршрута кнопкой ◻ в дереве и нажмите «Объединить».');
    return;
  }
  const first = K.routes.find(r => r.id === ids[0]);
  const name = await uiPrompt({
    title: 'Объединение маршрутов',
    label: 'Название объединённого маршрута',
    value: first ? first.name : 'Объединённый маршрут',
  });
  if (name === null) return;

  try {
    await api.post('/merge', { ids, name: (name || '').trim() || 'Объединённый маршрут' });
  } catch (e){
    notify('Не удалось объединить: ' + e.message);
    return;
  }
  K.mergeMarked.clear();
  await kmzLoadRoutes({ fit: false });
  toast('Маршруты объединены', 'success');
};

async function moveRoutesToFolder(){
  let ids = [...K.mergeMarked];
  if (!ids.length){
    const needle = await uiPrompt({
      title: 'Перенос маршрутов',
      label: 'В имени которых есть',
      value: 'Муфта',
      placeholder: 'Например: Муфта',
    });
    if (needle === null) return;
    const q = needle.trim().toLowerCase();
    if (!q) return;
    ids = K.routes.filter(r => (r.name || '').toLowerCase().includes(q)).map(r => r.id);
    if (!ids.length){
      notify('Маршруты с таким текстом не найдены.');
      return;
    }
  }

  const folder = await uiPrompt({
    title: 'Перенос маршрутов',
    label: `Куда перенести ${ids.length} маршрут(ов)`,
    value: 'Муфта',
  });
  if (folder === null) return;
  const clean = folder.trim().replace(/^\/+|\/+$/g, '');
  if (!clean) return;

  for (const r of K.routes){
    if (ids.includes(r.id)) r.folder = clean;
  }
  K.customFolders.add(clean);
  K.expandedFolders.add(clean);
  kmzRenderTree();

  await patchRoutesBulk(ids, { folder: clean });
  await kmzFolderAdd(clean);
  await kmzLoadFolders();
  K.mergeMarked.clear();
  kmzRenderTree();
  toast(`Перенесено маршрутов: ${ids.length}`, 'success');
}

$('btnMoveToFolder').onclick = async () => {
  const tab = document.querySelector('.side-tab.active')?.dataset.tab;
  if (tab === 'closures'){
    await moveClosuresToFolder();
    return;
  }
  await moveRoutesToFolder();
};
$('btnRenameMask').onclick = async () => {
  let ids = [...K.mergeMarked];
  if (!ids.length){
    const needle = await uiPrompt({
      title: 'Массовое переименование',
      label: 'В имени которых есть',
      value: 'Измерение круга',
    });
    if (needle === null) return;
    const q = needle.trim().toLowerCase();
    if (!q) return;
    ids = K.routes.filter(r => (r.name || '').toLowerCase().includes(q)).map(r => r.id);
    if (!ids.length){
      notify('Маршруты с таким текстом не найдены.');
      return;
    }
  }

  const tpl = await uiPrompt({
    title: 'Массовое переименование',
    label: 'Новое имя (# заменится на номер по порядку)',
    value: 'Муфта #',
  });
  if (tpl === null) return;
  const template = tpl.trim();
  if (!template) return;

  // стабильная нумерация: сначала по папке, затем по старому имени
  const ordered = ids
    .map(id => K.routes.find(r => r.id === id))
    .filter(Boolean)
    .sort((a, b) => `${a.folder || ''}|${a.name || ''}`.localeCompare(`${b.folder || ''}|${b.name || ''}`, 'ru'))
    .map(r => r.id);

  let data;
  try {
    data = await api.post('/routes/rename', { ids: ordered, template });
  } catch (e){
    notify('Не удалось переименовать: ' + e.message);
    return;
  }
  K.mergeMarked.clear();
  await kmzLoadRoutes({ fit: false });
  toast(`Переименовано маршрутов: ${data.renamed}`, 'success');
};
$('btnUploadFolder').onclick = () => $('folderInput').click();
$('fileInput').onchange = e => kmzUpload([...e.target.files]);
$('folderInput').onchange = e => kmzUpload([...e.target.files]);

$('btnNewFolder').onclick = async () => {
  const n = await uiPrompt({
    title: 'Новая папка',
    label: 'Название (можно / для вложенности)',
    value: '',
  });
  if (n === null) return;
  const clean = n.trim().replace(/^\/+|\/+$/g, '');
  if (!clean) return;
  K.customFolders.add(clean);
  kmzFolderAdd(clean);
  kmzRenderTree();
};

$('btnExport').onclick = async () => {
  const ids = [];
  for (const r of K.routes){
    const l = K.layers.get(r.id);
    if (l && map.hasLayer(l)) ids.push(r.id);
  }
  if (!ids.length){ notify('Нет видимых маршрутов'); return; }
  const grp = await uiConfirm('Группировать по ветвям?', {
    title: 'Экспорт KMZ', ok: 'Группировать', cancel: 'Без группировки',
  });
  const res = await api.raw('POST', '/export', {
    body: { ids, group_by_branch: grp },
  });
  if (!res.ok){ notify('Не удалось экспортировать: HTTP ' + res.status); return; }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = 'routes.kmz'; a.click();
  URL.revokeObjectURL(url);
};

$('btnExportTree').onclick = async () => {
  if (!K.routes.length){ notify('Дерево пустое — нечего выгружать.'); return; }

  const visibleCount = K.routes.filter(r => r.visible).length;
  const onlyVisible = await uiConfirm(
    'Выгружать только видимые маршруты?\n\n'
      + `Всего: ${K.routes.length}, видимых: ${visibleCount}.`,
    { title: 'Выгрузка дерева', ok: 'Только видимые', cancel: 'Все маршруты' },
  );

  const btn = $('btnExportTree');
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = '⏳ Собираю…';

  try {
    const res = await api.raw('POST', '/export_tree', {
      body: { only_visible: onlyVisible },
    });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = 'routes_tree.zip'; a.click();
    URL.revokeObjectURL(url);
  } catch(e){
    console.error('export_tree failed', e);
    notify('Не удалось выгрузить дерево: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
};

let dragCounter = 0;
window.addEventListener('dragenter', e => {
  if (K.linked) return;
  if (!e.dataTransfer.types.includes('Files')) return;
  dragCounter++;
});
window.addEventListener('dragleave', () => {
  dragCounter = Math.max(0, dragCounter - 1);
});
window.addEventListener('dragover', e => {
  if (e.dataTransfer.types.includes('Files')) e.preventDefault();
});
window.addEventListener('drop', async e => {
  if (K.dragPayload) return;
  e.preventDefault();
  dragCounter = 0;
  const items = [...(e.dataTransfer.items || [])];
  if (!items.length){ kmzUpload([...e.dataTransfer.files]); return; }
  const files = [];
  async function walk(entry, path){
    if (entry.isFile){
      const f = await new Promise((res, rej) => entry.file(res, rej));
      Object.defineProperty(f, 'webkitRelativePath', { value: path + f.name });
      files.push(f);
    } else if (entry.isDirectory){
      const reader = entry.createReader();
      const entries = await new Promise(res => {
        const all = [];
        const read = () => reader.readEntries(b => {
          if (!b.length) res(all); else { all.push(...b); read(); }
        });
        read();
      });
      for (const c of entries) await walk(c, path + entry.name + '/');
    }
  }
  for (const it of items){
    const entry = it.webkitGetAsEntry?.();
    if (entry) await walk(entry, '');
  }
  if (files.length) kmzUpload(files);
});


/* ==========================================================================
   GPON EVENTS
   ========================================================================== */
$('fileGeo').onchange = async e => {
  const files = [...(e.target.files || [])];
  if (!files.length) return;

  $('diag').textContent = `Чтение ${files.length} файлов…`;
  const out = new Map();
  const results = await Promise.all(files.map(async f => {
    try {
      const buf = await f.arrayBuffer();
      const r = gponParseGeoWorkbook(buf, f.name, out);
      return { name: f.name, ...r, ok: true };
    } catch(err){ return { name: f.name, ok: false, error: err.message }; }
  }));

  G.geo = out;
  G.geoFiles = files.map(f => f.name);
  $('fileGeoBtn').classList.add('active');
  $('fileGeoBtn').childNodes[0].nodeValue = `📂 Excel × ${files.length} `;

  const lines = results.map(r => r.ok ? `  ✓ ${r.name}: ${r.added}` : `  ✗ ${r.name}: ${r.error}`);
  const total = results.reduce((s, r) => s + (r.ok ? r.added : 0), 0);
  $('diag').textContent = `Excel: ${files.length} файл., адресов: ${total}\n` + lines.join('\n');

  if (G.onus.length) await gponReindex();
  await gponSaveGeo();
  e.target.value = '';
};

$('fileVg').onchange = async e => {
  const f = e.target.files[0];
  if (!f) return;

  try {
    const text = gponDecodeBytes(await f.arrayBuffer());
    const r = gponParseVgroups(text);
    G.vgFile = f.name;
    $('fileVgBtn').classList.add('active');
    $('fileVgBtn').childNodes[0].nodeValue = `📂 ${f.name} `;
    $('diag').textContent = `${f.name}: ${r.total} ONU, на карте ${r.matched}, без координат ${r.unmatched}`;
    gponBuildStatusFilter();
    gponBuildBranchFilter();
    gponBuildLayers();
    gponUpdateStats();
    await gponSaveOnus();
  } catch(err){ notify('CSV: ' + err.message); }
  e.target.value = '';
};

async function gponReindex(){
  let m = 0, u = 0;
  for (const o of G.onus){
    const g = G.geo.get(gponNormAddr(o.address));
    o.lat = g?.lat ?? null;
    o.lng = g?.lng ?? null;
    if (g) m++; else u++;
  }
  gponBuildStatusFilter();
  gponBuildBranchFilter();
  gponBuildLayers();
  gponUpdateStats();
  $('diag').textContent = `geo: ${G.geo.size} адресов · ONU: ${G.onus.length} · на карте ${m} · без координат ${u}`;
  await gponSaveGeo();
  await gponSaveOnus();
}

$('reset-filters').onclick = () => {
  G.filters.status.clear();
  G.filters.branch.clear();
  document.querySelectorAll('#sidebarGpon input[data-filter]').forEach(i => i.checked = false);
  document.querySelectorAll('#sidebarGpon .group-check, #sidebarGpon .subgroup-check, #sidebarGpon .subsub-check')
    .forEach(i => { i.checked = false; i.indeterminate = false; });
  $('filter-branch').value = '';
  G.branchFilter = '';
  gponApplyTreeFilter();
  gponClearBranchHighlight();
  gponApplyKmzLinkFilter();
};


/* ==========================================================================
   KMZ — ФИЛЬТР ПО ЦВЕТУ ЛИНИЙ
   ========================================================================== */
function colorsMenuToggle(force){
  const menu = $('colorsMenu');
  const btn = $('btnColors');
  if (!menu || !btn) return;
  const open = typeof force === 'boolean' ? force : menu.classList.contains('hidden');
  menu.classList.toggle('hidden', !open);
  btn.classList.toggle('active', open || !!K.colorFilter);
}

const COLOR_PRESETS = [
  { label: 'Красные', from: 345, to: 15, sample: '#dc2626' },
  { label: 'Оранжевые', from: 15, to: 45, sample: '#ea580c' },
  { label: 'Жёлтые', from: 45, to: 70, sample: '#ca8a04' },
  { label: 'Зелёные', from: 70, to: 160, sample: '#16a34a' },
  { label: 'Бирюзовые', from: 160, to: 195, sample: '#0d9488' },
  { label: 'Голубые', from: 195, to: 220, sample: '#0284c7' },
  { label: 'Синие', from: 220, to: 260, sample: '#2563eb' },
  { label: 'Фиолетовые', from: 260, to: 300, sample: '#7c3aed' },
  { label: 'Пурпурные', from: 300, to: 345, sample: '#c026d3' },
];

function colorHue(color){
  const m = /hsl\(\s*(\d+)/.exec(color || '');
  return m ? Number(m[1]) : null;
}

function colorInRange(hue, from, to){
  if (from <= to) return hue >= from && hue < to;
  return hue >= from || hue < to;
}

function kmzColorMatches(color){
  const filter = K.colorFilter;
  if (!filter) return true;
  if (filter.mode === 'exact') return color === filter.value;
  const hue = colorHue(color);
  return hue !== null && colorInRange(hue, filter.from, filter.to);
}

function colorFilterCount(){
  let n = 0;
  for (const r of K.routes){
    if (kmzColorMatches(kmzStringToColor(r.name || ''))) n++;
  }
  return n;
}

function colorsSetFilter(filter){
  K.colorFilter = filter;
  kmzApplyFilters();
  kmzRenderTree();
  colorsRenderMenu();
  colorsMenuToggle(false);
}

function colorsRenderMenu(){
  const menu = $('colorsMenu');
  if (!menu) return;
  menu.innerHTML = '';

  const counts = new Map();
  for (const r of K.routes){
    const c = kmzStringToColor(r.name || '');
    counts.set(c, (counts.get(c) || 0) + 1);
  }
  const known = [...counts.entries()].sort((a, b) => b[1] - a[1]);

  const caption = document.createElement('div');
  caption.className = 'menu-caption';
  caption.textContent = 'Цвета линий';
  menu.appendChild(caption);

  const all = document.createElement('button');
  all.type = 'button';
  all.className = 'menu-item' + (K.colorFilter ? '' : ' active');
  all.textContent = `Все цвета — ${K.routes.length}`;
  all.onclick = () => colorsSetFilter(null);
  menu.appendChild(all);

  const presetCaption = document.createElement('div');
  presetCaption.className = 'menu-caption';
  presetCaption.textContent = 'Диапазоны';
  menu.appendChild(presetCaption);

  for (const preset of COLOR_PRESETS){
    const count = colorPresetCount(preset);
    const active = K.colorFilter?.mode === 'hue'
      && K.colorFilter.from === preset.from
      && K.colorFilter.to === preset.to;
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'menu-item' + (active ? ' active' : '');
    b.disabled = count === 0;
    b.title = `Оттенки ${preset.from}–${preset.to}°`;
    b.innerHTML = `<span class="color-dot" style="background:${preset.sample}"></span>`
      + `${preset.label} — ${count}`;
    b.onclick = () => colorsSetFilter({
      mode: 'hue', from: preset.from, to: preset.to, label: preset.label,
    });
    menu.appendChild(b);
  }

  const exactToggle = document.createElement('button');
  exactToggle.type = 'button';
  exactToggle.className = 'menu-item';
  exactToggle.textContent = `Точные оттенки (${known.length}) `
    + (K.colorsShowExact ? '▾' : '▸');
  exactToggle.onclick = () => {
    K.colorsShowExact = !K.colorsShowExact;
    colorsRenderMenu();
  };
  menu.appendChild(exactToggle);

  if (K.colorsShowExact){
    for (const [color, count] of known){
      const active = K.colorFilter?.mode === 'exact' && K.colorFilter.value === color;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'menu-item' + (active ? ' active' : '');
      b.title = color;
      b.innerHTML = `<span class="color-dot" style="background:${color}"></span>${count} линий`;
      b.onclick = () => colorsSetFilter({ mode: 'exact', value: color });
      menu.appendChild(b);
    }
  }

  if (K.colorFilter){
    const sep = document.createElement('div');
    sep.className = 'menu-sep';
    menu.appendChild(sep);

    const mark = document.createElement('button');
    mark.type = 'button';
    mark.className = 'menu-item';
    const what = K.colorFilter.mode === 'hue'
      ? 'диапазона'
      : 'оттенка';
    mark.textContent = `◻ Отметить все линии ${what} (${colorFilterCount()})`;
    mark.onclick = () => {
      for (const r of K.routes){
        if (kmzColorMatches(kmzStringToColor(r.name || ''))) K.mergeMarked.add(r.id);
      }
      colorsMenuToggle(false);
      kmzRenderTree();
    };
    menu.appendChild(mark);
  }
}

function colorPresetCount(preset){
  let n = 0;
  for (const r of K.routes){
    const hue = colorHue(kmzStringToColor(r.name || ''));
    if (hue !== null && colorInRange(hue, preset.from, preset.to)) n++;
  }
  return n;
}

$('btnColors').onclick = e => { e.stopPropagation(); colorsMenuToggle(); };
document.addEventListener('click', e => {
  if (!e.target.closest('#colorsWrap')) colorsMenuToggle(false);
});

/* ==========================================================================
   KMZ — КАРТОЧКА ИНФОРМАЦИИ О МАРШРУТЕ
   ========================================================================== */
function kmzCloseRouteInfo(){
  const modal = $('infoModal');
  if (modal) modal.classList.add('hidden');
}

function kmzShowRouteInfo(rid){
  const r = K.routes.find(x => x.id === rid);
  if (!r) return;

  const segs = kmzRouteSegments(r);
  const keys = new Set();
  let points = 0;
  for (const seg of segs){
    for (const p of seg){
      keys.add(kmzGeomKey(p));
      points++;
    }
  }
  const km = kmzSegmentsDistanceKm(segs);
  const color = kmzStringToColor(r.branch || r.name);

  $('infoTitle').textContent = r.name;
  $('infoBody').innerHTML = `
    <div class="info-row"><span>Папка</span><span>${esc(r.folder || '—')}</span></div>
    <div class="info-row"><span>Ветка</span><span>${esc(r.branch || '—')}</span></div>
    <div class="info-row"><span>Длина</span><span>${km.toFixed(3)} км</span></div>
    <div class="info-row"><span>Отрезков</span><span>${segs.length}</span></div>
    <div class="info-row"><span>Вершин</span><span>${keys.size} (точек: ${points})</span></div>
    <div class="info-row"><span>Видимость</span><span>${r.visible ? 'видим' : 'скрыт'}</span></div>
    <div class="info-row"><span>Цвет</span><span><i class="info-swatch" style="background:${color}"></i>${esc(color)}</span></div>
    <div class="info-row"><span>ID</span><span>${r.id}</span></div>`;

  const modal = $('infoModal');
  modal.dataset.routeId = String(r.id);
  modal.classList.remove('hidden');
}

$('btnFitAll').onclick = () => kmzFitAllVisible();
$('infoClose').onclick = kmzCloseRouteInfo;
$('infoClose2').onclick = kmzCloseRouteInfo;
$('infoModal').addEventListener('click', e => {
  if (e.target === $('infoModal')) kmzCloseRouteInfo();
});
$('infoEdit').onclick = () => {
  const id = Number($('infoModal').dataset.routeId);
  kmzCloseRouteInfo();
  if (id) kmzGeomBegin(id);
};
$('infoLink').onclick = () => {
  const id = Number($('infoModal').dataset.routeId);
  kmzCloseRouteInfo();
  if (id) kmzLinkRoute(id);
};

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') kmzCloseRouteInfo();
});

document.addEventListener('keydown', e => {
  if (e.key.toLowerCase() !== 'f' || e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (e.target?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
  e.preventDefault();
  kmzFitAllVisible();
});

/* ==========================================================================
   ЗАГРУЗКА ФАЙЛОВ — прогресс и отмена
   ========================================================================== */
let __uploadXhr = null;

function uploadPercent(loaded, total){
  if (!total) return 0;
  return Math.max(0, Math.min(100, Math.round((loaded / total) * 100)));
}

function fmtBytes(bytes){
  const n = Number(bytes) || 0;
  if (n >= 1024 ** 3) return (n / 1024 ** 3).toFixed(2) + ' ГБ';
  if (n >= 1024 ** 2) return (n / 1024 ** 2).toFixed(1) + ' МБ';
  if (n >= 1024) return (n / 1024).toFixed(1) + ' КБ';
  return n + ' Б';
}

function uploadProgressShow(label, note){
  const el = $('uploadProgress');
  if (!el) return;
  el.classList.remove('hidden');
  $('upLabel').textContent = label || 'Загрузка файла';
  $('upNote').textContent = note || '';
  $('upPercent').textContent = '0%';
  $('upFill').style.width = '0%';
}

function uploadProgressSet(loaded, total){
  const pct = uploadPercent(loaded, total);
  $('upPercent').textContent = total
    ? `${pct}% · ${fmtBytes(loaded)} / ${fmtBytes(total)}`
    : '…';
  $('upFill').style.width = pct + '%';
}

function uploadProgressHide(delay = 700){
  const el = $('uploadProgress');
  if (!el) return;
  setTimeout(() => el.classList.add('hidden'), delay);
}

function uploadWithProgress(url, formData, opts = {}){
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    __uploadXhr = xhr;
    xhr.open('POST', url);
    uploadProgressShow(opts.label, opts.note);

    xhr.upload.onprogress = e => {
      if (e.lengthComputable) uploadProgressSet(e.loaded, e.total);
    };
    xhr.onload = () => {
      __uploadXhr = null;
      uploadProgressHide();
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (_){}
      resolve({
        ok: xhr.status >= 200 && xhr.status < 300,
        status: xhr.status,
        data,
      });
    };
    xhr.onerror = () => {
      __uploadXhr = null;
      uploadProgressHide();
      reject(new Error('ошибка сети'));
    };
    xhr.onabort = () => {
      __uploadXhr = null;
      uploadProgressHide(0);
      const err = new Error('загрузка отменена');
      err.aborted = true;
      reject(err);
    };
    xhr.send(formData);
  });
}

$('upCancel').onclick = () => {
  if (__uploadXhr) __uploadXhr.abort();
};

/* ==========================================================================
   КОРЗИНА — восстановление удалённых маршрутов и муфт
   ========================================================================== */
let __trashItems = [];

function trashModalClose(){
  const modal = $('trashModal');
  if (modal) modal.classList.add('hidden');
}

function formatTrashDate(value){
  if (!value) return '';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString('ru-RU', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
  });
}

function renderTrash(items){
  __trashItems = items || [];
  const body = $('trashBody');
  body.innerHTML = '';
  $('trashCount').textContent = __trashItems.length ? `— ${__trashItems.length}` : '';
  $('trashRestoreAll').disabled = !__trashItems.length;
  $('trashPurge').disabled = !__trashItems.length;

  if (!__trashItems.length){
    const d = document.createElement('div');
    d.className = 'side-help';
    d.textContent = 'Корзина пуста.';
    body.appendChild(d);
    return;
  }

  for (const item of __trashItems){
    const row = document.createElement('div');
    row.className = 'trash-row';

    const icon = document.createElement('span');
    icon.textContent = item.type === 'route' ? '📐' : '📍';

    const name = document.createElement('span');
    name.className = 'trash-name';
    name.textContent = (item.folder ? item.folder + ' / ' : '')
      + (item.name || 'без имени');
    name.title = name.textContent;

    const meta = document.createElement('span');
    meta.className = 'trash-meta';
    meta.textContent = formatTrashDate(item.deletedAt);

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'trash-restore';
    btn.textContent = '↩';
    btn.title = 'Восстановить';
    btn.onclick = () => trashRestore([item.tid]);

    row.append(icon, name, meta, btn);
    body.appendChild(row);
  }
}

async function trashOpen(){
  let data = {};
  try {
    data = await api.get('/trash');
  } catch (e){
    notify('Не удалось открыть корзину: ' + e.message);
    return;
  }
  renderTrash(data.items || []);
  $('trashModal').classList.remove('hidden');
}

async function trashRestore(tids){
  let data = {};
  try {
    data = await api.post('/trash/restore', { tids });
  } catch (e){
    notify('Не удалось восстановить: ' + e.message);
    return;
  }
  await kmzLoadRoutes();
  await closuresLoad();
  await trashOpen();
  const restored = (Number(data.routes) || 0) + (Number(data.closures) || 0);
  if (restored) toast(`Восстановлено: ${restored}`, 'success');
}

async function trashPurgeAll(){
  if (!__trashItems.length) return;
  if (!await uiConfirm(
      `Очистить корзину (${__trashItems.length})? Восстановить удалённое будет нельзя.`,
      { title: 'Очистка корзины', ok: 'Очистить', danger: true })) return;

  try {
    await api.delete('/trash', {});
  } catch (e){
    notify('Не удалось очистить: ' + e.message);
    return;
  }
  await trashOpen();
  toast('Корзина очищена', 'success');
}

/* ==========================================================================
   PDF ФРАГМЕНТА КАРТЫ
   ========================================================================== */
let __mapPdfRouteIds = null;

function mapPdfOpen(routeIds){
  __mapPdfRouteIds = routeIds && routeIds.length ? routeIds.slice() : null;
  if (__mapPdfRouteIds){
    const names = K.routes
      .filter(r => __mapPdfRouteIds.includes(r.id))
      .map(r => r.name)
      .join(', ');
    $('mapPdfScope').textContent = `Маршрут: ${names || '—'}`;
  } else {
    $('mapPdfScope').textContent = 'Текущий вид карты';
  }
  editMenuToggle(false);
  $('mapPdfModal').classList.remove('hidden');
}

function mapPdfClose(){
  $('mapPdfModal')?.classList.add('hidden');
}

function mapPdfRawBbox(){
  if (__mapPdfRouteIds){
    let south = 90, west = 180, north = -90, east = -180, any = false;
    for (const r of K.routes){
      if (!__mapPdfRouteIds.includes(r.id)) continue;
      for (const seg of r.segments || []){
        for (const p of seg){
          south = Math.min(south, p[0]); north = Math.max(north, p[0]);
          west = Math.min(west, p[1]); east = Math.max(east, p[1]);
          any = true;
        }
      }
    }
    if (any) return { south, west, north, east };
  }
  const b = map.getBounds();
  return { south: b.getSouth(), west: b.getWest(), north: b.getNorth(), east: b.getEast() };
}

function mapPdfExpand(bbox, meters){
  const latPad = meters / 111320;
  const lonPad = meters / (111320 * Math.max(0.2, Math.cos(bbox.south * Math.PI / 180)));
  return {
    south: bbox.south - latPad,
    west: bbox.west - lonPad,
    north: bbox.north + latPad,
    east: bbox.east + lonPad,
  };
}

function mapPdfSegDistanceM(lat, lng, a, b){
  const lat0 = (a[0] + b[0] + lat) / 3 * Math.PI / 180;
  const mPerLon = 111320 * Math.cos(lat0);
  const ax = a[1] * mPerLon, ay = a[0] * 111320;
  const bx = b[1] * mPerLon, by = b[0] * 111320;
  const px = lng * mPerLon, py = lat * 111320;
  const dx = bx - ax, dy = by - ay;
  const len2 = dx * dx + dy * dy;
  const t = len2 ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2)) : 0;
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

function mapPdfDistanceToRoutes(lat, lng){
  let best = Infinity;
  for (const r of K.routes){
    if (!__mapPdfRouteIds?.includes(r.id)) continue;
    for (const seg of r.segments || []){
      for (let i = 0; i + 1 < seg.length; i++){
        best = Math.min(best, mapPdfSegDistanceM(lat, lng, seg[i], seg[i + 1]));
      }
    }
  }
  return best;
}

function mapPdfCollectOnus(bbox, maxMeters){
  if (!$('mapPdfGpon').checked) return [];

  const branches = new Set();
  const knownBranches = new Set(
    G.onus.map(o => o.branch).filter(Boolean));
  if (__mapPdfRouteIds){
    for (const r of K.routes){
      if (!__mapPdfRouteIds.includes(r.id)) continue;
      // Ветка может быть в поле branch, а может совпадать с именем
      // маршрута (KMZ-маршруты bdcom-.../GPON0/N).
      if (r.branch && knownBranches.has(r.branch)) branches.add(r.branch);
      else if (r.name && knownBranches.has(r.name)) branches.add(r.name);
    }
  }
  const branchMatches = branches.size > 0;

  const out = [];
  for (const o of G.onus){
    if (o.lat == null || o.lng == null) continue;
    if (o.lat < bbox.south || o.lat > bbox.north) continue;
    if (o.lng < bbox.west || o.lng > bbox.east) continue;

    // Если у маршрута есть ветка GPON — берём только её ONU.
    if (branchMatches && !branches.has(o.branch)) continue;

    // И не весь прямоугольник, а только точки рядом с линией маршрута.
    if (__mapPdfRouteIds && maxMeters &&
        mapPdfDistanceToRoutes(o.lat, o.lng) > maxMeters + 50){
      continue;
    }

    out.push({
      address: o.address, login: o.login, branch: o.branch,
      status: o.status, lat: o.lat, lng: o.lng,
    });
    if (out.length >= 3000) break;
  }
  return out;
}

async function mapPdfBuild(){
  const btn = $('mapPdfBuild');
  const oldText = btn.textContent;
  const buffer = Number($('mapPdfBuffer').value) || 200;
  const raw = mapPdfRawBbox();
  const expanded = mapPdfExpand(raw, buffer);
  const payload = {
    buffer_m: buffer,
    zoom_offset: Number($('mapPdfZoom').value) || 0,
    include_gpon: $('mapPdfGpon').checked,
    include_list: $('mapPdfList').checked,
    onus: mapPdfCollectOnus(expanded, buffer),
    base: K.baseSel || { kind: 'online' },
    title: __mapPdfRouteIds ? 'PDF участка: маршрут' : 'PDF текущего вида карты',
  };
  if (__mapPdfRouteIds) payload.route_ids = __mapPdfRouteIds;
  else payload.bbox = [raw.south, raw.west, raw.north, raw.east];

  btn.disabled = true;
  btn.textContent = '⏳ Формирую…';
  try {
    const res = await api.raw('POST', '/reports/map.pdf', { body: payload });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const blob = await res.blob();
    const obj = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = obj;
    a.download = 'VOLS_map.pdf';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(obj), 1000);
    toast('PDF карты сохранён', 'success');
    mapPdfClose();
  } catch (e){
    notify('Не удалось сформировать PDF карты: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

$('btnMapPdf').onclick = () => {
  if (K.mergeMarked && K.mergeMarked.size) mapPdfOpen([...K.mergeMarked]);
  else mapPdfOpen(null);
};
$('mapPdfClose').onclick = mapPdfClose;
$('mapPdfBuild').onclick = mapPdfBuild;
$('mapPdfModal').addEventListener('click', e => {
  if (e.target === $('mapPdfModal')) mapPdfClose();
});

$('mapSelectionPdf').onclick = () => {
  if (K.mergeMarked.size) mapPdfOpen([...K.mergeMarked]);
};
$('mapSelectionClear').onclick = () => kmzSelectionClear();
/* ==========================================================================
   ОТЧЁТЫ — Excel и PDF
   ========================================================================== */
function reportsModalClose(){
  $('reportsModal')?.classList.add('hidden');
}

async function downloadReport(url, filename){
  try {
    const res = await api.raw('GET', url);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const blob = await res.blob();
    const obj = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = obj;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(obj), 1000);
    toast('Отчёт сохранён: ' + filename, 'success');
  } catch (e){
    notify('Не удалось сформировать отчёт: ' + e.message);
  }
}

$('btnReports').onclick = () => {
  editMenuToggle(false);
  $('reportsModal').classList.remove('hidden');
};
$('reportsClose').onclick = reportsModalClose;
$('reportsModal').addEventListener('click', e => {
  if (e.target === $('reportsModal')) reportsModalClose();
});
$('reportXlsx').onclick = () => downloadReport('/reports/report.xlsx', 'VOLS_report.xlsx');
$('reportPdf').onclick = () => downloadReport('/reports/summary.pdf', 'VOLS_summary.pdf');
$('btnTrash').onclick = () => { editMenuToggle(false); trashOpen(); };
$('trashClose').onclick = trashModalClose;
$('trashClose2').onclick = trashModalClose;
$('trashRestoreAll').onclick = () => trashRestore(__trashItems.map(i => i.tid));
$('trashPurge').onclick = trashPurgeAll;
$('trashModal').addEventListener('click', e => {
  if (e.target === $('trashModal')) trashModalClose();
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') trashModalClose();
});

/* ==========================================================================
   УВЕДОМЛЕНИЯ — тосты и модальное подтверждение
   ========================================================================== */
function toast(message, type = 'info', timeout = 4000){
  const stack = $('toastStack');
  if (!stack) return;
  const el = document.createElement('div');
  el.className = `toast toast-${type}`;

  const span = document.createElement('span');
  span.className = 'toast-text';
  span.textContent = String(message == null ? '' : message);

  const close = document.createElement('button');
  close.type = 'button';
  close.textContent = '✕';
  close.title = 'Закрыть';
  close.onclick = () => el.remove();

  el.append(span, close);
  stack.appendChild(el);
  setTimeout(() => { if (el.isConnected) el.remove(); }, timeout);
}

function toastTypeFor(message){
  const text = String(message == null ? '' : message);
  return /^(Не удалось|Ошибка|Некорректн|Нет видим|Дерево пустое|CSV:)/i.test(text)
    ? 'error'
    : 'info';
}

function notify(message){
  const text = String(message == null ? '' : message);
  const type = toastTypeFor(text);
  toast(text, type, type === 'error' ? 6000 : 4000);
}

let __confirmResolve = null;

function uiConfirm(text, opts = {}){
  return new Promise(resolve => {
    if (__confirmResolve){ __confirmResolve(false); }
    __confirmResolve = resolve;
    $('confirmTitle').textContent = opts.title || 'Подтверждение';
    $('confirmText').textContent = text;
    $('confirmOk').textContent = opts.ok || 'OK';
    $('confirmCancel').textContent = opts.cancel || 'Отмена';
    $('confirmOk').classList.toggle('danger', !!opts.danger);
    $('confirmModal').classList.remove('hidden');
  });
}

function confirmClose(value){
  const resolve = __confirmResolve;
  __confirmResolve = null;
  $('confirmModal').classList.add('hidden');
  if (resolve) resolve(value);
}

$('confirmOk').onclick = () => confirmClose(true);
$('confirmCancel').onclick = () => confirmClose(false);
$('confirmModal').addEventListener('click', e => {
  if (e.target === $('confirmModal')) confirmClose(false);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !$('confirmModal').classList.contains('hidden')){
    confirmClose(false);
  }
});

/* --------------------------------------------------------------------------
   Единое окно ввода вместо системного prompt()
   uiPrompt({title,label,value,placeholder,validate}) -> Promise<string|null>
   -------------------------------------------------------------------------- */
let __promptResolve = null;
let __promptValidate = null;
let __promptFocus = null;

function promptDefaultValidate(value){
  const text = String(value == null ? '' : value).trim();
  if (!text) return 'Имя не может быть пустым';
  if (text.length > 200) return 'Слишком длинное имя (до 200 символов)';
  if (/[\u0000-\u001f]/.test(text)) return 'Имя содержит недопустимые символы';
  return null;
}

function promptShowError(message){
  const box = $('promptError');
  if (!box) return;
  box.textContent = message;
  box.classList.remove('hidden');
  $('promptInput')?.focus();
}

function promptClearError(){
  const box = $('promptError');
  if (!box) return;
  box.textContent = '';
  box.classList.add('hidden');
}

function uiPrompt(opts = {}){
  return new Promise(resolve => {
    if (__promptResolve){
      const previous = __promptResolve;
      __promptResolve = null;
      previous(null);
    }
    __promptResolve = resolve;
    __promptValidate = typeof opts.validate === 'function'
      ? opts.validate
      : promptDefaultValidate;
    __promptFocus = document.activeElement;

    $('promptTitle').textContent = opts.title || 'Ввод';
    const label = $('promptLabel');
    label.textContent = opts.label || '';
    label.classList.toggle('hidden', !opts.label);
    const input = $('promptInput');
    input.value = opts.value == null ? '' : String(opts.value);
    input.placeholder = opts.placeholder || '';
    $('promptOk').textContent = opts.ok || 'OK';
    $('promptCancel').textContent = opts.cancel || 'Отмена';
    promptClearError();
    $('promptModal').classList.remove('hidden');

    requestAnimationFrame(() => {
      input.focus();
      input.select();
    });
  });
}

function promptClose(value){
  const resolve = __promptResolve;
  __promptResolve = null;
  __promptValidate = null;
  $('promptModal').classList.add('hidden');
  promptClearError();
  if (resolve) resolve(value);

  const previous = __promptFocus;
  __promptFocus = null;
  if (previous && previous.isConnected){
    requestAnimationFrame(() => previous.focus());
  }
}

function promptSubmit(){
  if (!__promptResolve) return;
  const input = $('promptInput');
  const problem = __promptValidate ? __promptValidate(input.value) : null;
  if (problem){
    promptShowError(typeof problem === 'string' ? problem : 'Некорректное значение');
    return;
  }
  promptClose(input.value);
}

$('promptOk').onclick = () => promptSubmit();
$('promptCancel').onclick = () => promptClose(null);
$('promptClose').onclick = () => promptClose(null);
$('promptModal').addEventListener('click', e => {
  if (e.target === $('promptModal')) promptClose(null);
});
$('promptInput').addEventListener('input', promptClearError);
$('promptInput').addEventListener('keydown', e => {
  if (e.key === 'Enter'){
    e.preventDefault();
    promptSubmit();
  }
});

document.addEventListener('keydown', e => {
  const modal = $('promptModal');
  if (!modal || modal.classList.contains('hidden')) return;

  if (e.key === 'Escape'){
    e.preventDefault();
    e.stopImmediatePropagation();
    promptClose(null);
    return;
  }
  if (e.key === 'Enter'){
    e.preventDefault();
    e.stopImmediatePropagation();
    if (document.activeElement === $('promptCancel') ||
        document.activeElement === $('promptClose')){
      promptClose(null);
    } else {
      promptSubmit();
    }
    return;
  }
  if (e.key === 'Tab'){
    const focusables = [$('promptClose'), $('promptInput'), $('promptCancel'), $('promptOk')]
      .filter(Boolean);
    const index = focusables.indexOf(document.activeElement);
    const next = e.shiftKey
      ? (index <= 0 ? focusables.length - 1 : index - 1)
      : (index + 1) % focusables.length;
    e.preventDefault();
    focusables[next].focus();
  }
}, true);

/* ==========================================================================
   UI — меню редактирования, сворачивание панели, вкладки
   ========================================================================== */
function editMenuToggle(force){
  const panel = $('editMenuPanel');
  const btn = $('btnEditMenu');
  if (!panel || !btn) return;
  const open = typeof force === 'boolean' ? force : panel.classList.contains('hidden');
  panel.classList.toggle('hidden', !open);
  btn.classList.toggle('active', open);
}
$('btnEditMenu').onclick = e => { e.stopPropagation(); editMenuToggle(); };
document.addEventListener('click', e => {
  if (!e.target.closest('#editMenu')) editMenuToggle(false);
});
document.querySelectorAll('#editMenuPanel .menu-item').forEach(b => {
  b.addEventListener('click', () => editMenuToggle(false));
});

function setCompact(on){
  const bar = document.querySelector('.topbar');
  if (!bar) return;
  bar.classList.toggle('compact', on);
  const btn = $('btnCollapse');
  if (btn) btn.textContent = on ? '▾' : '▴';
  try { localStorage.setItem('ui-compact', on ? '1' : '0'); } catch(_) {}
}
$('btnCollapse').onclick = () =>
  setCompact(!document.querySelector('.topbar').classList.contains('compact'));

function setSideTab(tab){
  document.querySelectorAll('.side-tab').forEach(b =>
    b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.side-panel').forEach(p =>
    p.classList.toggle('hidden', p.dataset.panel !== tab));
  try { localStorage.setItem('side-tab', tab); } catch(_) {}
}
document.querySelectorAll('.side-tab').forEach(b => {
  b.onclick = () => setSideTab(b.dataset.tab);
});

const TOOL_BUTTONS = {
  btnToolsDraw: 'btnDraw',
  btnToolsClosure: 'btnAddClosure',
  btnToolsMerge: 'btnMerge',
  btnToolsRename: 'btnRenameMask',
  btnToolsMove: 'btnMoveToFolder',
  btnToolsTrash: 'btnTrash',
};
for (const [toolId, targetId] of Object.entries(TOOL_BUTTONS)){
  const el = $(toolId);
  if (el) el.onclick = () => $(targetId).click();
}

$('btnClosureEdit').onclick = () => closureEditToggle();

$('closureFilter').addEventListener('input', debounce(() => {
  K.closureFilter = $('closureFilter').value.trim().toLowerCase();
  renderClosureTree();
}, 150));

$('btnClosureBulkDelete').onclick = async () => {
  const ids = [...K.closureMarked];
  if (!ids.length) return;
  if (!await uiConfirm(`Удалить отмеченные муфты (${ids.length})?`, {
    title: 'Удаление муфт', danger: true,
  })) return;

  let data = {};
  try {
    data = await api.post('/closures/delete', { ids });
  } catch (e){
    notify('Не удалось удалить: ' + e.message);
    return;
  }
  K.closureMarked.clear();
  await closuresLoad();
  toast(`Удалено муфт: ${data.deleted}`, 'success');
};

$('btnClosureBulkRename').onclick = async () => {
  const ids = [...K.closureMarked];
  if (!ids.length) return;
  const tpl = await uiPrompt({
    title: 'Массовое переименование муфт',
    label: 'Новое имя (# — номер по порядку)',
    value: 'Муфта #',
  });
  if (tpl === null) return;
  if (!tpl.trim()) return;

  const ordered = ids
    .map(id => K.closures.find(c => c.id === id))
    .filter(Boolean)
    .sort((a, b) => `${a.folder || ''}|${a.name || ''}`
      .localeCompare(`${b.folder || ''}|${b.name || ''}`, 'ru'))
    .map(c => c.id);

  let data = {};
  try {
    data = await api.post('/closures/rename', { ids: ordered, template: tpl.trim() });
  } catch (e){
    notify('Не удалось переименовать: ' + e.message);
    return;
  }
  K.closureMarked.clear();
  await closuresLoad();
  toast(`Переименовано муфт: ${data.renamed}`, 'success');
};

closureUpdateBulk();

async function moveClosuresToFolder(){
  if (!K.closures.length){
    notify('Муфт пока нет.');
    return;
  }

  let ids = [...K.closureMarked];
  if (!ids.length){
    const needle = await uiPrompt({
      title: 'Перенос муфт',
      label: 'В имени которых есть',
      value: '',
      placeholder: 'Например: bdcom-sla2/GPON0/3',
    });
    if (needle === null) return;
    const q = needle.trim().toLowerCase();
    if (!q) return;

    const matches = K.closures.filter(c => (c.name || '').toLowerCase().includes(q));
    if (!matches.length){
      notify('Муфты с таким текстом не найдены.');
      return;
    }
    ids = matches.map(c => c.id);
  }

  const folder = await uiPrompt({
    title: 'Перенос муфт',
    label: `Куда перенести ${ids.length} муфт(ы)`,
    value: '',
    placeholder: 'Например: Муфты/bdcom-sla2/3',
  });
  if (folder === null) return;
  const target = folder.trim().replace(/^\/+|\/+$/g, '');
  if (!target) return;

  let data = {};
  try {
    data = await api.post('/closures/move', { ids, folder: target });
  } catch (e){
    notify('Не удалось перенести: ' + e.message);
    return;
  }
  K.closureMarked.clear();
  closureExpandFolder(target);
  await closuresLoad();
  toast(`Перенесено муфт: ${data.moved}`, 'success');
}
