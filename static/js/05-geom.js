'use strict';

/* ==========================================================================
   KMZ — РЕДАКТИРОВАНИЕ ГЕОМЕТРИИ (сеть отрезков)
   ========================================================================== */
const GEOM_LINE_STYLE = { color: '#fbbf24', weight: 4, opacity: .95 };

function kmzPointSegmentDistance(lat, lng, a, b){
  // приближение в плоских координатах: достаточно для выбора ближайшего отрезка
  const toRad = Math.PI / 180;
  const kx = Math.cos(lat * toRad);
  const px = lng * kx, py = lat;
  const ax = a[1] * kx, ay = a[0];
  const bx = b[1] * kx, by = b[0];
  const dx = bx - ax, dy = by - ay;
  const len2 = dx * dx + dy * dy;
  let t = len2 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

function kmzGeomKey(p){
  return `${Number(p[0]).toFixed(7)},${Number(p[1]).toFixed(7)}`;
}

function kmzGeomVertices(segments){
  const found = new Map();
  for (const seg of segments){
    for (const p of seg){
      const key = kmzGeomKey(p);
      if (!found.has(key)) found.set(key, [p[0], p[1]]);
    }
  }
  return [...found.entries()].map(([key, pt]) => ({ key, pt }));
}

function kmzMergeVertexSegments(segments, keep, drop){
  // все концы, совпадающие с drop, переносим в keep; вырожденные отрезки убираем
  const k = p => `${Number(p[0]).toFixed(7)},${Number(p[1]).toFixed(7)}`;
  const dropKey = k(drop);
  const out = [];
  for (const seg of segments){
    const a = k(seg[0]) === dropKey ? [keep[0], keep[1]] : [seg[0][0], seg[0][1]];
    const b = k(seg[1]) === dropKey ? [keep[0], keep[1]] : [seg[1][0], seg[1][1]];
    if (k(a) === k(b)) continue;
    out.push([a, b]);
  }
  return out;
}

function kmzGeomVertexByKey(key){
  const ed = K.editGeom;
  if (!ed) return null;
  for (const seg of ed.segments){
    for (const p of seg){
      if (kmzGeomKey(p) === key) return [p[0], p[1]];
    }
  }
  return null;
}

function kmzGeomMergeVertices(keepKey, dropKey){
  const ed = K.editGeom;
  if (!ed || keepKey === dropKey) return;
  const keep = kmzGeomVertexByKey(keepKey);
  const drop = kmzGeomVertexByKey(dropKey);
  if (!keep || !drop) return;
  kmzGeomPushHistory();
  ed.segments = kmzMergeVertexSegments(ed.segments, keep, drop);
  ed.selected = keepKey;
  ed.pending = null;
  ed.line.setLatLngs(ed.segments);
  kmzGeomRenderMarkers();
  kmzGeomHint();
}

function kmzGeomDegree(segments, key){
  let n = 0;
  for (const seg of segments){
    if (kmzGeomKey(seg[0]) === key) n++;
    if (kmzGeomKey(seg[1]) === key) n++;
  }
  return n;
}

function kmzGeomHint(text){
  const el = $('editHint');
  if (!el) return;
  if (!text){
    const ed = K.editGeom;
    if (!ed) return;
    const km = kmzSegmentsDistanceKm(ed.segments).toFixed(2);
    const route = K.routes.find(x => x.id === ed.id);
    const verts = kmzGeomVertices(ed.segments).length;
    const state = ed.pending ? ' · клик — конец отрезка' : ' · клик — начало отрезка';
    text = `${ed.append ? '➕' : '📐'} ${route ? route.name : 'маршрут'}: отрезков ${ed.segments.length} · вершин ${verts} · ${km} км${state} — ` +
      'клик по вершине — выбрать, Shift+клик — совместить точки, по линии — вставить, правый клик — удалить, Ctrl+Z — шаг назад, Enter — сохранить, Esc — отмена';
  }
  el.textContent = text;
  el.classList.remove('hidden');
}

function kmzGeomIcon(selected){
  return L.divIcon({
    className: 'geom-marker',
    html: `<div class="geom-dot${selected ? ' sel' : ''}"></div>`,
    iconSize: [12, 12], iconAnchor: [6, 6],
  });
}

function kmzGeomRenderMarkers(){
  const ed = K.editGeom;
  if (!ed) return;
  ed.markers.clearLayers();

  for (const { key, pt } of kmzGeomVertices(ed.segments)){
    const marker = L.marker(pt, {
      draggable: true, icon: kmzGeomIcon(ed.selected === key), zIndexOffset: 1000, keyboard: false,
    }).addTo(ed.markers);

    marker.on('click', (e) => {
      L.DomEvent.stopPropagation(e);
      // Shift+клик по второй вершине — слить её с выбранной
      if (e.originalEvent && e.originalEvent.shiftKey && ed.selected && ed.selected !== key){
        kmzGeomMergeVertices(ed.selected, key);
        return;
      }
      if (ed.pending && kmzGeomKey(ed.pending) !== key){
        kmzGeomConnect(ed.pending, pt);
        return;
      }
      ed.selected = key;
      ed.pending = [pt[0], pt[1]];
      kmzGeomRenderMarkers();
      kmzGeomHint();
    });

    marker.on('dragstart', () => { ed.selected = key; kmzGeomPushHistory(); });
    marker.on('drag', () => {
      const ll = marker.getLatLng();
      for (const seg of ed.segments){
        if (kmzGeomKey(seg[0]) === key) seg[0] = [ll.lat, ll.lng];
        if (kmzGeomKey(seg[1]) === key) seg[1] = [ll.lat, ll.lng];
      }
      ed.line.setLatLngs(ed.segments);
      kmzGeomHint();
    });
    marker.on('dragend', () => {
      const ll = marker.getLatLng();
      const snap = kmzSnapFind(ll, ed.id, { includeOwn: true, skipKey: key });
      const final = snap ? [snap.latlng.lat, snap.latlng.lng] : [ll.lat, ll.lng];
      for (const seg of ed.segments){
        if (kmzGeomKey(seg[0]) === key) seg[0] = [final[0], final[1]];
        if (kmzGeomKey(seg[1]) === key) seg[1] = [final[0], final[1]];
      }
      ed.selected = kmzGeomKey(final);
      ed.line.setLatLngs(ed.segments);
      kmzGeomRenderMarkers();
      kmzGeomHint();
    });
    marker.on('contextmenu', (e) => {
      L.DomEvent.stopPropagation(e);
      L.DomEvent.preventDefault(e);
      kmzGeomRemove(key);
    });
  }

  if (ed.pending && !kmzGeomVertices(ed.segments).some(v => v.key === kmzGeomKey(ed.pending))){
    L.circleMarker(ed.pending, DRAFT_DOT_STYLE).addTo(ed.markers);
  }
}

function kmzGeomBegin(routeId, { append = false } = {}){
  const r = K.routes.find(x => x.id === routeId);
  if (!r) return;
  if (K.draw) kmzDrawStop();
  if (K.editGeom) kmzGeomCancel();
  if (K.closureMode) closureToggle(false);
  if (K.closureEdit) closureEditToggle(false);
  if (K.linked) kmzClearLink(false);

  const segments = kmzRouteSegments(r).map(seg => seg.map(p => [p[0], p[1]]));
  K.editGeom = {
    id: r.id,
    segments,
    original: segments.map(seg => seg.map(p => [p[0], p[1]])),
    history: [],
    pending: null,
    selected: null,
    append: !!append,
    line: null,
    markers: L.layerGroup().addTo(map),
  };
  K.editGeom.line = L.polyline(K.editGeom.segments, GEOM_LINE_STYLE).addTo(map);
  K.editGeom.line.on('click', (e) => {
    L.DomEvent.stopPropagation(e);
    kmzGeomInsert(e.latlng);
  });
  kmzGeomRenderMarkers();

  if (append && segments.length){
    const leaf = kmzGeomVertices(segments).find(v => kmzGeomDegree(segments, v.key) === 1);
    if (leaf){
      K.editGeom.selected = leaf.key;
      K.editGeom.pending = [leaf.pt[0], leaf.pt[1]];
      map.setView(leaf.pt, Math.max(map.getZoom(), 16), { animate: true });
      kmzGeomRenderMarkers();
    }
  }
  kmzGeomHint();
  kmzApplyFilters();
}

function kmzGeomAppendBegin(routeId){
  kmzGeomBegin(routeId, { append: true });
}

function kmzGeomConnect(a, b){
  const ed = K.editGeom;
  if (!ed) return;
  if (kmzGeomKey(a) === kmzGeomKey(b)) return;
  kmzGeomPushHistory();
  ed.segments.push([[a[0], a[1]], [b[0], b[1]]]);
  ed.pending = [b[0], b[1]];
  ed.selected = kmzGeomKey(b);
  ed.line.setLatLngs(ed.segments);
  kmzGeomRenderMarkers();
  kmzGeomHint();
}

function kmzGeomAddPoint(latlng){
  const ed = K.editGeom;
  if (!ed) return;
  const snap = kmzSnapFind(latlng, ed.id);
  const ll = snap ? snap.latlng : latlng;
  const pt = [ll.lat, ll.lng];

  if (!ed.pending){
    ed.pending = pt;
    ed.selected = kmzGeomKey(pt);
    kmzGeomRenderMarkers();
    kmzGeomHint();
    return;
  }
  kmzGeomConnect(ed.pending, pt);
}

function kmzGeomInsert(latlng){
  const ed = K.editGeom;
  if (!ed) return;
  const snap = kmzSnapFind(latlng, ed.id);
  const pt = snap ? [snap.latlng.lat, snap.latlng.lng] : [latlng.lat, latlng.lng];

  let best = -1, bestD = Infinity;
  for (let i = 0; i < ed.segments.length; i++){
    const [a, b] = ed.segments[i];
    const d = kmzPointSegmentDistance(pt[0], pt[1], a, b);
    if (d < bestD){ bestD = d; best = i; }
  }
  if (best < 0) return;

  kmzGeomPushHistory();
  const [a, b] = ed.segments[best];
  ed.segments.splice(best, 1, [[a[0], a[1]], [pt[0], pt[1]]], [[pt[0], pt[1]], [b[0], b[1]]]);
  ed.selected = kmzGeomKey(pt);
  ed.pending = null;
  ed.line.setLatLngs(ed.segments);
  kmzGeomRenderMarkers();
  kmzGeomHint();
}

function kmzGeomRemove(key){
  const ed = K.editGeom;
  if (!ed) return;
  const incident = [];
  ed.segments.forEach((seg, i) => {
    if (kmzGeomKey(seg[0]) === key || kmzGeomKey(seg[1]) === key) incident.push(i);
  });
  if (!incident.length) return;
  if (incident.length === 1 && ed.segments.length === 1){
    kmzGeomHint('Нельзя удалить единственный отрезок');
    return;
  }
  if (incident.length > 2){
    kmzGeomHint('Вершина соединяет больше двух отрезков — удалить нельзя');
    return;
  }

  kmzGeomPushHistory();
  if (incident.length === 2){
    const [i, j] = incident;
    const segA = ed.segments[i], segB = ed.segments[j];
    const a = kmzGeomKey(segA[0]) === key ? segA[1] : segA[0];
    const b = kmzGeomKey(segB[0]) === key ? segB[1] : segB[0];
    const keep = Math.min(i, j), drop = Math.max(i, j);
    ed.segments[keep] = [[a[0], a[1]], [b[0], b[1]]];
    ed.segments.splice(drop, 1);
  } else {
    ed.segments.splice(incident[0], 1);
  }
  ed.selected = null;
  ed.pending = null;
  ed.line.setLatLngs(ed.segments);
  kmzGeomRenderMarkers();
  kmzGeomHint();
}

function kmzGeomCancel(){
  const ed = K.editGeom;
  if (!ed) return;
  for (const layer of [ed.line, ed.markers]){
    if (layer && map.hasLayer(layer)) map.removeLayer(layer);
  }
  K.editGeom = null;
  kmzSnapHintShow(null);
  kmzApplyFilters();
  const el = $('editHint');
  if (el) el.classList.add('hidden');
}

async function kmzGeomSave(){
  const ed = K.editGeom;
  if (!ed) return;
  if (!ed.segments.length){
    kmzGeomHint('Нужен хотя бы один отрезок');
    return;
  }
  const r = K.routes.find(x => x.id === ed.id);
  if (!r){ kmzGeomCancel(); return; }
  const segments = ed.segments.map(seg => seg.map(p => [p[0], p[1]]));

  try {
    const res = await fetch(`/route/${ed.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ segments }),
    });
    if (!res.ok){
      const err = await res.json().catch(() => ({}));
      notify('Не удалось сохранить маршрут: ' + (err.error || res.status));
      return;
    }
  } catch (e){
    notify('Не удалось сохранить маршрут: ' + e.message);
    return;
  }

  K.geomUndoStack.push({ id: ed.id, segments: ed.original.map(seg => seg.map(p => [p[0], p[1]])) });
  if (K.geomUndoStack.length > 20) K.geomUndoStack.shift();
  r.segments = segments;
  r.points = undefined;
  kmzGeomCancel();
  kmzRemoveLayer(r.id);
  kmzAddLayersFor([r]);
  kmzApplyFilters();
}

/* ==========================================================================
   KMZ — ПРИВЯЗКА К ВЕРШИНАМ И СЕГМЕНТАМ
   ========================================================================== */
const SNAP_PIXELS = 12;
let __lastSnapTs = 0;

function kmzClosestOnSegment(px, py, ax, ay, bx, by){
  const dx = bx - ax, dy = by - ay;
  const len2 = dx * dx + dy * dy;
  let t = len2 ? ((px - ax) * dx + (py - ay) * dy) / len2 : 0;
  t = Math.max(0, Math.min(1, t));
  const cx = ax + t * dx, cy = ay + t * dy;
  return { x: cx, y: cy, dist: Math.hypot(px - cx, py - cy) };
}

function kmzSnapTargets(excludeRouteId, opts = {}){
  const verts = [], segs = [];
  for (const r of K.routes){
    if (excludeRouteId != null && r.id === excludeRouteId) continue;
    for (const seg of kmzRouteSegments(r)){
      segs.push(seg);
      verts.push(seg[0], seg[1]);
    }
  }
  // при рисовании можно привязаться к уже нарисованным вершинам (ветвление)
  if (K.draw){
    for (const seg of K.draw.segments){ verts.push(seg[0], seg[1]); }
    if (K.draw.pending) verts.push(K.draw.pending);
  }
  // при перетаскивании вершины — привязка к другим вершинам того же маршрута,
  // чтобы две точки можно было точно совместить
  if (K.editGeom && opts.includeOwn){
    for (const seg of K.editGeom.segments){
      for (const p of seg){
        if (opts.skipKey && kmzGeomKey(p) === opts.skipKey) continue;
        verts.push(p);
      }
    }
  }
  return { verts, segs };
}

function kmzSnapFind(latlng, excludeRouteId, opts = {}){
  if (!K.snap) return null;
  const p = map.latLngToContainerPoint(latlng);
  const { verts, segs } = kmzSnapTargets(excludeRouteId, opts);
  let best = null, bestD = SNAP_PIXELS;

  // сначала вершины: привязка к существующей точке важнее, чем к линии
  for (const v of verts){
    const q = map.latLngToContainerPoint(v);
    const d = Math.hypot(p.x - q.x, p.y - q.y);
    if (d < bestD){ bestD = d; best = { latlng: L.latLng(v[0], v[1]), kind: 'vertex' }; }
  }

  for (const [a, b] of segs){
    const qa = map.latLngToContainerPoint(a);
    const qb = map.latLngToContainerPoint(b);
    const c = kmzClosestOnSegment(p.x, p.y, qa.x, qa.y, qb.x, qb.y);
    if (c.dist < bestD){
      bestD = c.dist;
      best = { latlng: map.containerPointToLatLng(L.point(c.x, c.y)), kind: 'segment' };
    }
  }
  return best;
}

function kmzSnapHintShow(snap){
  if (!K.snapHint){
    K.snapHint = L.marker([0, 0], {
      interactive: false, keyboard: false, zIndexOffset: 2000,
      icon: L.divIcon({ className: 'snap-ring', iconSize: [14, 14], iconAnchor: [7, 7], html: '' }),
    });
  }
  if (!snap){
    if (map.hasLayer(K.snapHint)) map.removeLayer(K.snapHint);
    return;
  }
  K.snapHint.setLatLng(snap.latlng);
  if (!map.hasLayer(K.snapHint)) K.snapHint.addTo(map);
}

map.on('mousemove', (e) => {
  if (!K.draw && !K.editGeom) return;
  const now = Date.now();
  if (now - __lastSnapTs < 50) return;
  __lastSnapTs = now;
  kmzSnapHintShow(kmzSnapFind(e.latlng, K.editGeom ? K.editGeom.id : null));
});

function kmzGeomPushHistory(){
  const ed = K.editGeom;
  if (!ed) return;
  if (!ed.history) ed.history = [];
  ed.history.push(ed.segments.map(seg => seg.map(p => [p[0], p[1]])));
  if (ed.history.length > 50) ed.history.shift();
}

function kmzGeomUndo(){
  const ed = K.editGeom;
  if (!ed) return;
  if (!ed.history || !ed.history.length){
    kmzGeomHint('Отменять нечего');
    return;
  }
  ed.segments = ed.history.pop();
  ed.selected = null;
  ed.pending = null;
  ed.line.setLatLngs(ed.segments);
  kmzGeomRenderMarkers();
  kmzGeomHint();
}

async function kmzGeomUndoLastSave(){
  // идём по стеку отмен, пропуская удалённые маршруты
  let u = null, r = null;
  while (K.geomUndoStack.length){
    u = K.geomUndoStack.pop();
    r = K.routes.find(x => x.id === u.id);
    if (r) break;
    u = null;
  }
  if (!u || !r) return;
  try {
    const res = await fetch(`/route/${u.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ segments: u.segments }),
    });
    if (!res.ok){
      notify('Не удалось отменить: ' + res.status);
      return;
    }
  } catch (e){
    notify('Не удалось отменить: ' + e.message);
    return;
  }
  r.segments = u.segments.map(seg => seg.map(p => [p[0], p[1]]));
  r.points = undefined;
  kmzRemoveLayer(r.id);
  kmzAddLayersFor([r]);
  kmzApplyFilters();
  kmzGeomHint('↩ Геометрия маршрута восстановлена');
  setTimeout(() => {
    const el = $('editHint');
    if (el && !K.editGeom && !K.draw) el.classList.add('hidden');
  }, 2000);
}

function kmzSnapPaint(){
  const btn = $('btnSnap');
  if (!btn) return;
  btn.classList.toggle('active', !!K.snap);
  btn.title = K.snap
    ? 'Привязка включена: точки липнут к вершинам и линиям (нажмите, чтобы выключить)'
    : 'Привязка выключена (нажмите, чтобы включить)';
}

function kmzSnapToggle(value){
  K.snap = typeof value === 'boolean' ? value : !K.snap;
  if (!K.snap && K.snapHint && map.hasLayer(K.snapHint)) map.removeLayer(K.snapHint);
  try { localStorage.setItem('kmz-snap', K.snap ? '1' : '0'); } catch(_) {}
  kmzSnapPaint();
}

try { K.snap = localStorage.getItem('kmz-snap') !== '0'; } catch(_) {}


/* ==========================================================================
   KMZ ↔ GPON LINK
   ========================================================================== */
function gponBranchMatchesKmz(gponBranch, kmzKey){
  if (!gponBranch || !kmzKey) return false;
  const gb = String(gponBranch).toLowerCase();
  const kk = String(kmzKey).toLowerCase();

  if (gb === kk) return true;
  if (gb.endsWith('/' + kk)) return true;

  const gbParts = gb.split('/');
  const kkParts = kk.split('/');
  if (kkParts.length <= gbParts.length){
    for (let i = 0; i < kkParts.length; i++){
      if (gbParts[gbParts.length - kkParts.length + i] !== kkParts[i]) return false;
    }
    return true;
  }
  return false;
}

function gponApplyKmzLinkFilter(){
  if (!G.markersVisible){
    for (const k in G.branchLayers){
      const c = G.branchLayers[k];
      if (map.hasLayer(c)) map.removeLayer(c);
    }
    return;
  }
  if (!K.linked){
    gponApplyFilters();
    return;
  }

  const key = K.linked.key;
  const activeStatus = G.filters.status.size > 0;
  const wanted = new Map();

  for (const m of G.allMarkers){
    const o = m.__onu;
    if (o.lat == null) continue;
    if (activeStatus && !G.filters.status.has(o._statusKey)) continue;
    if (!gponBranchMatchesKmz(o.branch, key)) continue;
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

function gponHighlightLinkedBranches(){
  const root = $('filter-branch-list');
  if (!root) return;

  root.querySelectorAll(`.filter-item.${CLS.BRANCH_HIGHLIGHT_LINKED}`)
      .forEach(el => el.classList.remove(CLS.BRANCH_HIGHLIGHT_LINKED));

  if (!K.linked) return;

  const key = K.linked.key;
  for (const el of root.querySelectorAll('.filter-item')){
    const cb = el.querySelector('input[data-filter="branch"]');
    if (cb && gponBranchMatchesKmz(cb.value, key)){
      el.classList.add(CLS.BRANCH_HIGHLIGHT_LINKED);
    }
  }
}

function kmzLinkRoute(routeId){
  const r = K.routes.find(x => x.id === routeId);
  if (!r) return;

  if (K.linked?.id === routeId){ kmzClearLink(); return; }
  if (K.linked) kmzClearLink();

  const key = r.branch || r.name;
  K.linked = { type: 'route', id: r.id, key, folder: r.folder || '' };

  // Изоляция — режим просмотра: r.visible на сервере не трогаем, иначе
  // клик по линии переписывает сохранённые данные всех маршрутов.
  kmzApplyFilters();

  kmzUpdateLinkBadge();
  gponApplyKmzLinkFilter();
  gponHighlightLinkedBranches();

  kmzFitToLinkedRoute();
  setTimeout(() => { if (K.linked?.id === routeId) kmzFitToLinkedRoute(); }, 150);

  kmzCollapseExceptRoute(routeId);
  setTimeout(() => { if (K.linked?.id === routeId) kmzCollapseExceptRoute(routeId); }, 0);

  document.querySelectorAll(
    '#filter-branch-list .branch-group, #filter-branch-list .branch-subgroup, #filter-branch-list .branch-subsub'
  ).forEach(p => {
    p.classList.remove('collapsed');
    const tt = p.querySelector(':scope > .branch-group-head .toggle-g, '
                            + ':scope > .branch-subgroup-head .toggle-s, '
                            + ':scope > .branch-subsub-head .toggle-ss');
    if (tt) tt.textContent = '▾';
    if (p.dataset.key) G.expandedFolders.add(p.dataset.key);
  });
}

function kmzClearLink(fit = true){
  if (!K.linked) return;
  K.linked = null;
  kmzApplyFilters();

  const tree = $('folderTree');
  if (tree){
    tree.querySelectorAll('.route-row.linked').forEach(r => r.classList.remove(CLS.LINKED));
  }

  kmzUpdateLinkBadge();
  gponApplyKmzLinkFilter();
  gponHighlightLinkedBranches();
  if (fit) setTimeout(() => kmzFitAll(), 100);
}

function kmzUpdateLinkBadge(){
  const b = $('linkBadge');
  const t = $('linkBadgeText');
  if (!b || !t) return;
  if (!K.linked){ b.classList.add('hidden'); return; }
  b.classList.remove('hidden');
  t.textContent = `Связка: ${K.linked.key}`;
}

$('linkBadgeClear').onclick = () => kmzClearLink();
