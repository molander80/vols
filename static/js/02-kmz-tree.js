'use strict';

/* ==========================================================================
   KMZ — LAYERS
   ========================================================================== */
const _simplifiedCache = new WeakMap();
const kmzSelectionLayer = L.layerGroup().addTo(map);
let __lastSelectionKey = null;

/* Выделение нескольких маршрутов рамкой (Ctrl + перетаскивание). */
function kmzSegmentsIntersect(ax, ay, bx, by, cx, cy, dx, dy){
  const orient = (px, py, qx, qy, rx, ry) =>
    (qx - px) * (ry - py) - (qy - py) * (rx - px);
  const o1 = orient(ax, ay, bx, by, cx, cy);
  const o2 = orient(ax, ay, bx, by, dx, dy);
  const o3 = orient(cx, cy, dx, dy, ax, ay);
  const o4 = orient(cx, cy, dx, dy, bx, by);
  if (((o1 > 0 && o2 < 0) || (o1 < 0 && o2 > 0)) &&
      ((o3 > 0 && o4 < 0) || (o3 < 0 && o4 > 0))) return true;
  const on = (px, py, qx, qy, rx, ry) =>
    rx >= Math.min(px, qx) && rx <= Math.max(px, qx) &&
    ry >= Math.min(py, qy) && ry <= Math.max(py, qy);
  return (o1 === 0 && on(ax, ay, bx, by, cx, cy)) ||
         (o2 === 0 && on(ax, ay, bx, by, dx, dy)) ||
         (o3 === 0 && on(cx, cy, dx, dy, ax, ay)) ||
         (o4 === 0 && on(cx, cy, dx, dy, bx, by));
}

function kmzRouteIntersectsRect(route, south, west, north, east){
  const segs = route.segments || [];
  const inside = (lat, lon) =>
    lat >= south && lat <= north && lon >= west && lon <= east;
  const edges = [
    [west, south, east, south],
    [east, south, east, north],
    [east, north, west, north],
    [west, north, west, south],
  ];
  for (const seg of segs){
    for (const p of seg) if (inside(p[0], p[1])) return true;
    for (let i = 0; i + 1 < seg.length; i++){
      const a = seg[i], b = seg[i + 1];
      for (const e of edges){
        if (kmzSegmentsIntersect(
          a[1], a[0], b[1], b[0], e[0], e[1], e[2], e[3])) return true;
      }
    }
  }
  return false;
}

function kmzRouteIdsInBounds(bounds){
  const south = bounds.getSouth();
  const west = bounds.getWest();
  const north = bounds.getNorth();
  const east = bounds.getEast();
  return K.routes
    .filter(r => kmzRouteIntersectsRect(r, south, west, north, east))
    .map(r => r.id);
}

function kmzSelectRoutesInBounds(bounds, add = true){
  const ids = kmzRouteIdsInBounds(bounds);
  if (add){
    for (const id of ids) K.mergeMarked.add(id);
  } else {
    K.mergeMarked = new Set(ids);
  }
  if (!ids.length){
    notify('В рамке нет маршрутов');
    return ids;
  }
  kmzRenderTree();
  toast(`Выбрано веток: ${K.mergeMarked.size}`, 'success');
  return ids;
}

function kmzSelectedBranches(){
  const known = new Set(G.onus.map(o => o.branch).filter(Boolean));
  const out = new Set();
  for (const r of K.routes){
    if (!K.mergeMarked.has(r.id)) continue;
    if (r.branch && known.has(r.branch)) out.add(r.branch);
    else if (r.name && known.has(r.name)) out.add(r.name);
  }
  return out;
}

function kmzSelectionClear(){
  K.mergeMarked.clear();
  kmzRenderTree();
}

function kmzSelectionUpdate(){
  const known = new Set(K.routes.map(r => r.id));
  for (const id of [...K.mergeMarked]){
    if (!known.has(id)) K.mergeMarked.delete(id);
  }

  kmzSelectionLayer.clearLayers();
  for (const r of K.routes){
    if (!K.mergeMarked.has(r.id)) continue;
    for (const seg of r.segments || []){
      if (!seg || seg.length < 2) continue;
      const latlngs = seg.map(p => [p[0], p[1]]);
      L.polyline(latlngs, {
        color: '#ffffff', weight: 11, opacity: 0.85, interactive: false,
      }).addTo(kmzSelectionLayer);
      L.polyline(latlngs, {
        color: '#f59e0b', weight: 7, opacity: 0.95, dashArray: '10 7',
        interactive: false,
      }).addTo(kmzSelectionLayer);
    }
  }

  const bar = $('mapSelectionBar');
  const count = K.mergeMarked.size;
  if ($('mapSelectionCount')) $('mapSelectionCount').textContent = `Выбрано: ${count}`;
  if (bar) bar.classList.toggle('hidden', count === 0);

  // Оставляем на карте только ONU выбранных веток (без лишних пересчётов).
  const key = [...K.mergeMarked].sort((a, b) => a - b).join(',');
  if (key !== __lastSelectionKey){
    __lastSelectionKey = key;
    if (typeof gponApplyKmzLinkFilter === 'function') gponApplyKmzLinkFilter();
  }
}

function kmzStringToColor(str){
  let h = 0;
  for (let i = 0; i < str.length; i++) h = (h * 31 + str.charCodeAt(i)) | 0;
  return `hsl(${Math.abs(h) % 360}, 70%, 45%)`;
}

// Видимость маршрута на карте: сохранённое r.visible + режим просмотра.
// Изоляция (K.linked) живёт только в памяти и на сервере не сохраняется.
function kmzIsRouteShown(r){
  if (!r.visible) return false;
  if (K.linked && K.linked.id !== r.id) return false;
  if (r.branch && K.hiddenBranches.has(r.branch)) return false;
  return true;
}

function kmzSimplify(points, minDist = 3){
  if (points.length < 3) return points;
  const out = [points[0]];
  const R = 6371000, toRad = Math.PI / 180;
  let lastLat = points[0][0], lastLon = points[0][1];
  for (let i = 1; i < points.length - 1; i++){
    const [lat, lon] = points[i];
    const dLat = (lat - lastLat) * toRad;
    const dLon = (lon - lastLon) * toRad;
    const a = Math.sin(dLat / 2) ** 2 +
              Math.cos(lastLat * toRad) * Math.cos(lat * toRad) * Math.sin(dLon / 2) ** 2;
    const d = 2 * R * Math.asin(Math.sqrt(a));
    if (d >= minDist){ out.push([lat, lon]); lastLat = lat; lastLon = lon; }
  }
  out.push(points[points.length - 1]);
  return out;
}

// Геометрия маршрута — сеть отрезков: [[[lat, lon], [lat, lon]], ...].
// Старые данные с points (одна полилиния) конвертируются в цепочку на лету.
function kmzRouteSegments(r){
  if (r && Array.isArray(r.segments) && r.segments.length) return r.segments;
  const pts = (r && r.points) || [];
  const out = [];
  for (let i = 0; i < pts.length - 1; i++) out.push([pts[i], pts[i + 1]]);
  return out;
}

function kmzSegmentsDistanceKm(segments){
  let total = 0;
  for (const seg of segments || []) total += kmzDistanceKm(seg);
  return total;
}

function kmzBuildLayer(r){
  const segments = kmzRouteSegments(r);
  const color = kmzStringToColor(r.branch || r.name);

  // каждая пара точек рисуется отдельным отрезком, без соединения «через»
  const halo = L.polyline(segments, {
    color: '#ffffff', weight: 7, opacity: .75,
    lineCap: 'round', lineJoin: 'round', interactive: false,
  });
  const line = L.polyline(segments, {
    color, weight: 3.5, opacity: .95,
    lineCap: 'round', lineJoin: 'round',
  });

  line.on('click', (e) => {
    if (K.draw || K.editGeom) return;   // в режимах рисования/правки клик не изолирует
    L.DomEvent.stopPropagation(e);
    if (K.linked && K.linked.id === r.id) kmzClearLink();
    else kmzLinkRoute(r.id);
  });
  line.bindTooltip(r.name, { sticky: true });

  return L.layerGroup([halo, line]);
}

function kmzUpdateTooltips(){
  for (const r of K.routes){
    const group = K.layers.get(r.id);
    if (!group || !group.getLayers) continue;
    for (const layer of group.getLayers()){
      if (layer.getTooltip && layer.getTooltip()) layer.setTooltipContent(r.name);
    }
  }
}

function kmzRemoveLayer(rid){
  const layer = K.layers.get(rid);
  if (!layer) return;
  if (map.hasLayer(layer)) map.removeLayer(layer);
  K.layers.delete(rid);
}

function kmzAddLayersFor(routes){
  let added = 0;
  for (const r of routes){
    if (K.layers.has(r.id)) continue;
    const layer = kmzBuildLayer(r);
    K.layers.set(r.id, layer);
    if (kmzIsRouteShown(r)) layer.addTo(map);
    added++;
  }
  return added;
}

function kmzFitAll(){
  if (K.linked) return;
  const bounds = [];
  for (const layer of K.layers.values()){
    try {
      const b = layer.getBounds?.();
      if (b && b.isValid()) bounds.push(b);
    } catch(_) {}
  }
  if (!bounds.length) return;
  const merged = bounds.reduce((acc, b) => acc.extend(b), bounds[0]);
  try { map.fitBounds(merged, { padding: [30, 30] }); } catch(_) {}
}

function kmzFitAllVisible(){
  const bounds = L.latLngBounds([]);
  for (const r of K.routes){
    const layer = K.layers.get(r.id);
    if (!layer || !map.hasLayer(layer)) continue;
    for (const seg of kmzRouteSegments(r)){
      for (const p of seg) bounds.extend(p);
    }
  }
  for (const c of K.closures){
    if (K.closuresHidden.has(c.id)) continue;
    bounds.extend([c.lat, c.lng]);
  }
  if (!bounds.isValid()){
    notify('Нет видимых объектов на карте.');
    return;
  }
  map.fitBounds(bounds.pad(0.06), { animate: true });
}

function kmzFitToLinkedRoute(){
  if (!K.linked) return;
  const pts = [];

  const r = K.routes.find(x => x.id === K.linked.id);
  for (const seg of kmzRouteSegments(r || {})) pts.push(...seg);

  const key = K.linked.key;
  const activeStatus = G.filters.status.size > 0;
  for (const o of G.onus){
    if (o.lat == null || o.lng == null) continue;
    if (activeStatus && !G.filters.status.has(o._statusKey)) continue;
    if (!gponBranchMatchesKmz(o.branch, key)) continue;
    pts.push([o.lat, o.lng]);
  }
  if (!pts.length) return;

  try { map.fitBounds(L.latLngBounds(pts), { padding: [60, 60], maxZoom: 17 }); }
  catch(_) {}
}

function kmzApplyFilters(){
  // в режимах правки/рисования поиск не прячет остальные маршруты:
  // нужен контекст соседних линий
  const q = (K.draw || K.editGeom) ? '' : K.search.toLowerCase();
  for (const r of K.routes){
    const layer = K.layers.get(r.id);
    if (!layer) continue;

    let visible = kmzIsRouteShown(r);
    if (q && !`${r.name} ${r.branch || ''} ${r.folder || ''}`.toLowerCase().includes(q)) visible = false;
    if (!K.draw && !K.editGeom && K.colorFilter
        && !kmzColorMatches(kmzStringToColor(r.name || ''))) visible = false;

    if (visible && !map.hasLayer(layer)) layer.addTo(map);
    if (!visible && map.hasLayer(layer)) map.removeLayer(layer);
  }
}


/* ==========================================================================
   KMZ — TREE
   ========================================================================== */
function kmzCollapseAllFolders(){
  const tree = $('folderTree');
  if (!tree) return;
  K.expandedFolders.clear();
  tree.querySelectorAll('.folder-children').forEach(ch => ch.classList.add('collapsed'));
  tree.querySelectorAll('.folder-toggle').forEach(t => t.textContent = '▸');
}

function kmzCollapseExceptRoute(routeId){
  const tree = $('folderTree');
  if (!tree) return;
  const route = K.routes.find(x => x.id === routeId);

  K.expandedFolders.clear();
  if (route && route.folder){
    const parts = String(route.folder).split('/').filter(Boolean);
    for (let i = 1; i <= parts.length; i++){
      K.expandedFolders.add(parts.slice(0, i).join('/'));
    }
  }

  __kmzCollapseGuard = true;
  try {
    kmzRenderTree();
  } finally {
    __kmzCollapseGuard = false;
  }

  const row = tree.querySelector(`.route-row[data-id="${routeId}"]`);
  if (!row) return;
  row.classList.add(CLS.LINKED);
  try { row.scrollIntoView({ block: 'center', behavior: 'smooth' }); } catch(_) {}
}


/* ==========================================================================
   KMZ — RENDER TREE
   ========================================================================== */
function kmzBuildTree(){
  const root = { name: '', children: new Map(), routes: [] };
  const ensure = (parts) => {
    let n = root;
    for (const p of parts){
      if (!p) continue;
      if (!n.children.has(p)) n.children.set(p, { name: p, children: new Map(), routes: [] });
      n = n.children.get(p);
    }
    return n;
  };
  for (const r of K.routes) ensure((r.folder || '').split('/').filter(Boolean)).routes.push(r);
  for (const p of K.customFolders) ensure(p.split('/').filter(Boolean));
  return root;
}

function kmzCollectRoutes(node){
  const out = [...node.routes];
  for (const c of node.children.values()) out.push(...kmzCollectRoutes(c));
  return out;
}

let __kmzCollapseGuard = false;

function kmzRenderTree(){
  const c = $('folderTree');
  if (!c) return;
  c.innerHTML = '';
  kmzRenderNode(kmzBuildTree(), c, [], true);
  renderClosureTree();
  kmzSelectionUpdate();

  if (K.linked?.type === 'route' && !__kmzCollapseGuard){
    kmzCollapseExceptRoute(K.linked.id);
    setTimeout(() => {
      if (K.linked?.type === 'route') kmzCollapseExceptRoute(K.linked.id);
    }, 0);
  }
}

function kmzRenderNode(node, container, parts, isRoot){
  const path = isRoot ? [] : [...parts, node.name];
  const pathStr = path.join('/');

  if (!isRoot && node.name){
    const { row, wrap } = makeFolderRow(node, pathStr);
    container.append(row, wrap);
    // Свёрнутые папки не создают DOM для содержимого: при 1000+ маршрутах
    // это экономит тысячи узлов. Дети строятся при первом раскрытии.
    if (K.expandedFolders.has(pathStr)){
      kmzRenderChildren(node, wrap, path);
      wrap.dataset.built = '1';
    }
    return;
  }

  kmzRenderChildren(node, container, path);
}

function kmzRenderChildren(node, container, parts){
  for (const child of node.children.values()) kmzRenderNode(child, container, parts, false);
  for (const r of node.routes) container.appendChild(kmzBuildRouteRow(r));
}

function makeFolderRow(node, pathStr){
  const row = document.createElement('div');
  row.className = 'folder-row';
  row.dataset.folderPath = pathStr;
  row.draggable = true;

  const routes = kmzCollectRoutes(node);
  const total = routes.length;
  const visible = routes.filter(r => r.visible && !(r.branch && K.hiddenBranches.has(r.branch))).length;

  row.addEventListener('dragover', kmzFolderDragOver);
  row.addEventListener('dragleave', e => e.currentTarget.classList.remove('drop-target'));
  row.addEventListener('drop', kmzFolderDrop);
  row.addEventListener('dragstart', e => {
    K.dragPayload = { type: 'folder', path: pathStr };
    e.dataTransfer.effectAllowed = 'move';
  });
  row.addEventListener('dragend', () => { K.dragPayload = null; });

  const opened = K.expandedFolders.has(pathStr);
  const toggle = document.createElement('span');
  toggle.className = 'folder-toggle';
  toggle.textContent = opened ? '▾' : '▸';
  toggle.onclick = e => {
    e.stopPropagation();
    const ch = row.nextElementSibling;
    if (!ch?.classList.contains('folder-children')) return;
    const collapsed = ch.classList.toggle('collapsed');
    toggle.textContent = collapsed ? '▸' : '▾';
    if (collapsed) K.expandedFolders.delete(pathStr);
    else K.expandedFolders.add(pathStr);
    if (!collapsed && ch.dataset.built !== '1' && ch.__node){
      ch.innerHTML = '';
      kmzRenderChildren(ch.__node, ch, ch.__parts || []);
      ch.dataset.built = '1';
    }
  };

  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'folder-cb';
  cb.checked = total > 0 && visible === total;
  cb.indeterminate = visible > 0 && visible < total;
  cb.disabled = total === 0;
  cb.title = `${visible} из ${total} видимо`;
  cb.addEventListener('mousedown', e => { e.stopPropagation(); row.draggable = false; });
  cb.addEventListener('mouseup', e => { e.stopPropagation(); row.draggable = true; });
  cb.addEventListener('pointerdown', e => e.stopPropagation());
  cb.addEventListener('click', e => {
    e.stopPropagation();
    cb.indeterminate = false;
    kmzSetFolderVisible(node, cb.checked);
  });

  const nameSpan = document.createElement('span');
  nameSpan.className = 'folder-name';
  nameSpan.textContent = node.name;
  nameSpan.title = `${node.name} — ${visible}/${total}`;
  nameSpan.onclick = e => { e.stopPropagation(); toggle.onclick(e); };

  const cnt = document.createElement('span');
  cnt.className = 'folder-count';
  cnt.textContent = total ? `${visible}/${total}` : '';

  const actions = document.createElement('span');
  actions.className = 'folder-actions';
  actions.innerHTML = `
    <button data-act="rename-folder" title="Переименовать">✏️</button>
    <button data-act="new-subfolder" title="Подпапка">📁+</button>
    <button data-act="delete-folder" title="Удалить">🗑</button>`;
  actions.querySelector('[data-act="rename-folder"]').onclick = e => { e.stopPropagation(); kmzRenameFolder(pathStr); };
  actions.querySelector('[data-act="new-subfolder"]').onclick = async e => {
    e.stopPropagation();
    const sub = await uiPrompt({
      title: 'Новая подпапка', label: 'Имя подпапки', value: '',
    });
    if (sub === null) return;
    const name = sub.trim();
    if (!name) return;
    const full = `${pathStr}/${name}`;
    K.customFolders.add(full);
    kmzFolderAdd(full);
    kmzRenderTree();
  };
  actions.querySelector('[data-act="delete-folder"]').onclick = e => { e.stopPropagation(); kmzDeleteFolder(pathStr); };

  row.append(toggle, cb, nameSpan, cnt, actions);

  const wrap = document.createElement('div');
  wrap.className = 'folder-children';
  wrap.__node = node;
  wrap.__parts = pathStr.split('/');
  // дерево по умолчанию свернуто: раскрыто только то, что пользователь
  // открыл вручную в этой сессии
  if (!K.expandedFolders.has(pathStr)) wrap.classList.add('collapsed');
  else wrap.dataset.built = '1';

  return { row, wrap };
}

function kmzBuildRouteRow(r){
  const li = document.createElement('div');
  li.className = 'route-row';
  if (K.colorFilter && !kmzColorMatches(kmzStringToColor(r.name || ''))){
    li.classList.add('color-dim');
  }
  li.dataset.id = r.id;
  li.draggable = true;

  li.addEventListener('dragstart', e => {
    K.dragPayload = { type: 'route', id: r.id };
    e.dataTransfer.effectAllowed = 'move';
    li.classList.add('dragging');
  });
  li.addEventListener('dragend', () => {
    K.dragPayload = null;
    li.classList.remove('dragging');
    document.querySelectorAll('.folder-row.drop-target').forEach(el => el.classList.remove('drop-target'));
  });

  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.checked = r.visible;
  cb.addEventListener('mousedown', e => { e.stopPropagation(); li.draggable = false; });
  cb.addEventListener('mouseup', e => { e.stopPropagation(); li.draggable = true; });
  cb.addEventListener('click', e => e.stopPropagation());
  cb.addEventListener('pointerdown', e => e.stopPropagation());
  cb.onchange = async () => {
    r.visible = cb.checked;
    kmzApplyFilters();
    await patchRoute(r.id, { visible: r.visible });
  };

  const nameSpan = document.createElement('span');
  nameSpan.className = 'route-name';
  nameSpan.textContent = r.name;
  nameSpan.title = `${r.name}${r.branch ? ' — ' + r.branch : ''}`;

  const actions = document.createElement('span');
  actions.className = 'route-actions';
  actions.innerHTML = `
    <button data-act="${ACT.LINK}" title="Связать с GPON">🔗</button>
    <button data-act="geom" title="Редактировать точки на карте">📐</button>
    <button data-act="append" title="Продолжить с конца — или выберите любую вершину">➕</button>
    <button data-act="rename" title="Переименовать">✏️</button>
    <button data-act="info" title="Информация о маршруте">ℹ</button>
<button data-act="pdf" title="PDF участка карты">🖨</button>
    <button data-act="merge" title="Отметить для объединения">${K.mergeMarked.has(r.id) ? '☑' : '◻'}</button>
    <button data-act="delete" title="Удалить">✕</button>`;
  actions.querySelector(`[data-act="${ACT.LINK}"]`).onclick = e => {
    e.stopPropagation();
    kmzLinkRoute(r.id);
  };
  actions.querySelector('[data-act="pdf"]').onclick = e => {
    e.stopPropagation();
    mapPdfOpen([r.id]);
  };
  actions.querySelector('[data-act="info"]').onclick = e => {
    e.stopPropagation();
    kmzShowRouteInfo(r.id);
  };
  actions.querySelector('[data-act="geom"]').onclick = e => {
    e.stopPropagation();
    // повторное нажатие на том же маршруте сохраняет правку
    if (K.editGeom && K.editGeom.id === r.id) kmzGeomSave();
    else kmzGeomBegin(r.id);
  };
  actions.querySelector('[data-act="append"]').onclick = e => {
    e.stopPropagation();
    kmzGeomAppendBegin(r.id);
  };
  actions.querySelector('[data-act="rename"]').onclick = async () => {
    const nn = await uiPrompt({
      title: 'Переименование маршрута', label: 'Новое имя', value: r.name,
    });
    if (nn === null) return;
    const name = nn.trim();
    if (!name) return;
    r.name = name;
    await patchRoute(r.id, { name });
    kmzRenderTree();
  };
  actions.querySelector('[data-act="merge"]').onclick = () => {
    const wasMarked = K.mergeMarked.has(r.id);
    if (wasMarked) K.mergeMarked.delete(r.id);
    else K.mergeMarked.add(r.id);
    li.classList.toggle('merge-marked', !wasMarked);
    actions.querySelector('[data-act="merge"]').textContent = wasMarked ? '◻' : '☑';
    kmzSelectionUpdate();
  };
  actions.querySelector('[data-act="delete"]').onclick = async () => {
    if (!await uiConfirm(`Удалить "${r.name}"?`, {
      title: 'Удаление маршрута', danger: true,
    })) return;
    if (K.editGeom?.id === r.id) kmzGeomCancel();
    if (K.linked?.id === r.id) kmzClearLink();
    await api.delete(`/route/${r.id}`);
    K.routes = K.routes.filter(x => x.id !== r.id);
    kmzRemoveLayer(r.id);
    kmzRenderTree();
    $('s-routes').textContent = K.routes.length;
    toast('Маршрут удалён в корзину', 'success');
  };

  li.append(cb, nameSpan, actions);
  if (K.mergeMarked.has(r.id)) li.classList.add('merge-marked');
  return li;
}


/* ==========================================================================
   KMZ — DnD
   ========================================================================== */
function kmzFolderDragOver(e){
  if (!K.dragPayload) return;
  e.preventDefault();
  e.stopPropagation();
  e.dataTransfer.dropEffect = 'move';
  e.currentTarget.classList.add('drop-target');
}

async function kmzFolderDrop(e){
  e.preventDefault();
  e.stopPropagation();
  e.currentTarget.classList.remove('drop-target');
  const payload = K.dragPayload;
  if (!payload) return;
  const target = e.currentTarget.dataset.folderPath || '';
  if (payload.type === 'route') await kmzMoveRoutes([payload.id], target);
  else if (payload.type === 'folder') await kmzMoveFolder(payload.path, target);
  K.dragPayload = null;
}

async function kmzMoveRoutes(ids, folder){
  const affected = K.routes.filter(r => ids.includes(r.id));
  if (!affected.length) return;
  const oldFolders = new Set();
  for (const r of affected){
    if (r.folder) oldFolders.add(r.folder);
    r.folder = folder;
  }
  K.customFolders.delete(folder);
  kmzRenderTree();
  await patchRoutesBulk(affected.map(r => r.id), { folder });

  for (const old of oldFolders){
    const still = K.routes.some(r => r.folder === old || (r.folder || '').startsWith(old + '/'));
    if (!still && K.customFolders.has(old)){
      K.customFolders.delete(old);
      kmzFolderDelete(old);
    }
  }
}

async function kmzMoveFolder(src, dst){
  if (!src || dst === src || dst.startsWith(src + '/')) return;
  const base = src.split('/').pop();
  const np = dst ? `${dst}/${base}` : base;

  // один запрос на сервер вместо PATCH на каждый маршрут
  await kmzFolderMove(src, np);
  await kmzLoadRoutes();
  await kmzLoadFolders();
  kmzRenderTree();
}

async function kmzRenameFolder(oldPath){
  const cur = oldPath.split('/').pop();
  const nn = await uiPrompt({
    title: 'Переименование папки', label: 'Новое имя папки', value: cur,
  });
  if (nn === null) return;
  const name = nn.trim();
  if (!name || name === cur) return;
  const parent = oldPath.split('/').slice(0, -1).join('/');
  const np = parent ? `${parent}/${name}` : name;

  await kmzFolderMove(oldPath, np);
  await kmzLoadRoutes();
  await kmzLoadFolders();
  kmzRenderTree();
}

async function kmzDeleteFolder(path){
  const affected = K.routes.filter(r => r.folder === path || (r.folder || '').startsWith(path + '/'));
  if (affected.length && !await uiConfirm(
      `В папке "${path}" ${affected.length} маршрут(ов). Переместить в корень?`,
      { title: 'Удаление папки', ok: 'Переместить в корень' })) return;

  for (const r of affected) r.folder = '';
  K.customFolders.delete(path);
  for (const f of [...K.customFolders]) if (f.startsWith(path + '/')) K.customFolders.delete(f);

  kmzRenderTree();
  await patchRoutesBulk(affected.map(r => r.id), { folder: '' });
  await kmzFolderDelete(path);
}

function kmzSetFolderVisible(node, visible){
  const routes = kmzCollectRoutes(node);
  if (!routes.length) return;
  for (const r of routes){
    r.visible = visible;
    if (r.branch){
      visible ? K.hiddenBranches.delete(r.branch) : K.hiddenBranches.add(r.branch);
    }
  }
  kmzApplyFilters();
  kmzRenderTree();
  patchRoutesBulk(routes.map(r => r.id), { visible });
}


/* Ctrl+клик по линии — выбрать/снять ветку; Ctrl+перетаскивание — рамка. */
function kmzPointSegDist(px, py, x1, y1, x2, y2){
  const dx = x2 - x1, dy = y2 - y1;
  const len2 = dx * dx + dy * dy;
  const t = len2
    ? Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / len2))
    : 0;
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
}

function kmzRouteAtLatLng(latlng, tolerancePx = 10){
  const click = map.latLngToLayerPoint(latlng);
  let best = null;
  let bestDist = tolerancePx;
  for (const r of K.routes){
    if (!kmzIsRouteShown(r)) continue;
    for (const seg of r.segments || []){
      let prev = null;
      for (const p of seg){
        const pt = map.latLngToLayerPoint(L.latLng(p[0], p[1]));
        if (prev){
          const d = kmzPointSegDist(click.x, click.y, prev.x, prev.y, pt.x, pt.y);
          if (d <= bestDist){
            bestDist = d;
            best = r;
          }
        }
        prev = pt;
      }
    }
  }
  return best;
}

function kmzToggleRouteSelection(id){
  const r = K.routes.find(x => x.id === id);
  if (!r) return;
  const had = K.mergeMarked.has(id);
  if (had) K.mergeMarked.delete(id);
  else K.mergeMarked.add(id);
  kmzRenderTree();
  toast(had ? `Снято: ${r.name}` : `Выбрано: ${r.name}`, had ? 'info' : 'success');
}

(function initKmzBoxSelect(){
  const el = map.getContainer();
  let active = false;
  let suppressClickUntil = 0;

  el.addEventListener('mousedown', ev => {
    if (!ev.ctrlKey || ev.button !== 0 || active) return;
    if (K.draw || K.editGeom || K.closureMode || K.closureEdit) return;
    if (ev.target.closest?.('.leaflet-control, .leaflet-popup, button, a')) return;

    ev.preventDefault();
    ev.stopPropagation();
    suppressClickUntil = Date.now() + 900;
    active = true;

    const dragging = map.dragging.enabled();
    map.dragging.disable();
    el.style.userSelect = 'none';

    const startLatLng = map.mouseEventToLatLng(ev);
    const startX = ev.clientX;
    const startY = ev.clientY;
    let moved = false;
    let rect = null;

    const move = e => {
      if (!moved && Math.hypot(e.clientX - startX, e.clientY - startY) > 5){
        moved = true;
        rect = L.rectangle(L.latLngBounds(startLatLng, startLatLng), {
          color: '#f59e0b', weight: 2, opacity: 0.95, fill: true,
          fillOpacity: 0.10, dashArray: '6 4', interactive: false,
        }).addTo(map);
      }
      if (moved && rect){
        rect.setBounds(L.latLngBounds(startLatLng, map.mouseEventToLatLng(e)));
      }
    };

    const up = () => {
      document.removeEventListener('mousemove', move);
      document.removeEventListener('mouseup', up);
      el.style.userSelect = '';
      if (dragging) map.dragging.enable();
      active = false;

      if (moved && rect){
        const bounds = rect.getBounds();
        map.removeLayer(rect);
        kmzSelectRoutesInBounds(bounds, true);
        return;
      }

      const route = kmzRouteAtLatLng(startLatLng, 10);
      if (route){
        kmzToggleRouteSelection(route.id);
      } else {
        notify('Ctrl+клик — по линии ветки; Ctrl+перетаскивание — рамка');
      }
    };

    document.addEventListener('mousemove', move);
    document.addEventListener('mouseup', up);
  }, true);

  el.addEventListener('click', ev => {
    if (ev.ctrlKey && Date.now() < suppressClickUntil){
      ev.preventDefault();
      ev.stopPropagation();
    }
  }, true);
})();

const kmzFolderAdd = (path) =>
  api.post('/folders', { path })
    .catch(e => console.warn('folder add failed', e));

const kmzFolderDelete = (path) =>
  api.delete('/folders', { path })
    .catch(e => console.warn('folder delete failed', e));

const kmzFolderRename = (oldPath, newPath) =>
  api.post('/folders/rename', { old: oldPath, new: newPath })
    .catch(e => console.warn('folder rename failed', e));

const kmzFolderMove = (oldPath, newPath) =>
  api.post('/folders/move', { old: oldPath, new: newPath })
    .catch(e => console.warn('folder move failed', e));

async function kmzLoadRoutes({ fit = true } = {}){
  const fresh = await api.get('/routes');

  const wasEmpty = K.routes.length === 0;
  const oldIds = new Set(K.routes.map(r => r.id));
  const newIds = new Set(fresh.map(r => r.id));

  for (const id of oldIds){
    if (!newIds.has(id)) kmzRemoveLayer(id);
  }

  const oldById = new Map(K.routes.map(r => [r.id, r]));
  K.routes = fresh.map(r => {
    const prev = oldById.get(r.id);
    if (prev && prev.points === r.points) return prev;
    return r;
  });

  kmzRenderTree();

  const brandNew = K.routes.filter(r => !oldIds.has(r.id));
  const addedCount = kmzAddLayersFor(brandNew);

  if (fit && (wasEmpty || addedCount > 0)) kmzFitAll();
  kmzApplyFilters();
  kmzUpdateTooltips();
  colorsRenderMenu();
  $('s-routes').textContent = K.routes.length;
}

async function kmzLoadFolders(){
  try {
    K.customFolders = new Set(await api.get('/folders'));
  } catch(e){ console.warn('folders load failed', e); }
}

async function kmzUpload(files){
  if (!files.length) return;
  const fd = new FormData();
  for (const f of files){
    fd.append('files[]', f, f.name);
    fd.append('paths[]', f.webkitRelativePath || f.name);
  }

  let result;
  try {
    result = await uploadWithProgress('/upload', fd, {
      label: `Загрузка KMZ: ${files.length} файл(ов)`,
      note: 'После передачи сервер разбирает файлы',
    });
  } catch (e){
    if (!e.aborted) notify('Не удалось загрузить: ' + e.message);
    return;
  }

  const data = result.data || {};
  await kmzLoadRoutes();
  if (!result.ok){
    notify('Не удалось загрузить: ' + (data.error || result.status));
    return;
  }

  const added = Number(data.added) || 0;
  const skipped = Number(data.skipped) || 0;
  if (added || skipped){
    toast(skipped
      ? `Добавлено маршрутов: ${added}. Пропущено дубликатов: ${skipped}.`
      : `Добавлено маршрутов: ${added}.`, 'success');
  }
}
