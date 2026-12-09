'use strict';

/* ==========================================================================
   KMZ — РИСОВАНИЕ МАРШРУТА (отрезками)
   ========================================================================== */
const DRAW_LINE_STYLE = { color: '#38bdf8', weight: 3, dashArray: '6 6', opacity: .95 };
const DRAFT_DOT_STYLE = { radius: 4, color: '#38bdf8', weight: 2, fillColor: '#fff', fillOpacity: 1 };

function kmzDistanceKm(points){
  if (!points || points.length < 2) return 0;
  const R = 6371, toRad = Math.PI / 180;
  let total = 0;
  for (let i = 1; i < points.length; i++){
    const [lat1, lon1] = points[i - 1];
    const [lat2, lon2] = points[i];
    const dLat = (lat2 - lat1) * toRad;
    const dLon = (lon2 - lon1) * toRad;
    const a = Math.sin(dLat / 2) ** 2 +
              Math.cos(lat1 * toRad) * Math.cos(lat2 * toRad) * Math.sin(dLon / 2) ** 2;
    total += 2 * R * Math.asin(Math.sqrt(a));
  }
  return total;
}

function kmzDrawHint(text){
  const el = $('editHint');
  if (!el) return;
  if (!text){
    const n = K.draw ? K.draw.segments.length : 0;
    const km = K.draw ? kmzSegmentsDistanceKm(K.draw.segments) : 0;
    const tail = K.draw && K.draw.pending ? 'клик задаёт конец отрезка' : 'клик задаёт начало отрезка';
    text = `✏️ Отрезков: ${n} · ${km.toFixed(2)} км — ${tail} · Ctrl+Z — убрать отрезок, правый клик — меню, Enter — сохранить, Esc — завершить`;
  }
  el.textContent = text;
  el.classList.remove('hidden');
}

function kmzDrawRender(){
  if (!K.draw) return;
  if (!K.draw.line){
    K.draw.line = L.polyline(K.draw.segments, DRAW_LINE_STYLE).addTo(map);
    K.draw.dots = L.layerGroup().addTo(map);
  }
  K.draw.line.setLatLngs(K.draw.segments);
  K.draw.dots.clearLayers();

  const seen = new Set();
  const addDot = (p) => {
    const key = `${p[0].toFixed(7)},${p[1].toFixed(7)}`;
    if (seen.has(key)) return;
    seen.add(key);
    L.circleMarker(p, DRAFT_DOT_STYLE).addTo(K.draw.dots);
  };
  for (const seg of K.draw.segments){ addDot(seg[0]); addDot(seg[1]); }
  if (K.draw.pending) addDot(K.draw.pending);

  kmzDrawHint();
}

function kmzDrawStart(){
  if (K.draw) return;
  if (K.editGeom) kmzGeomCancel();
  if (K.closureMode) closureToggle(false);
  if (K.closureEdit) closureEditToggle(false);
  if (K.linked) kmzClearLink(false);
  K.draw = { segments: [], pending: null, line: null, dots: null };
  map.doubleClickZoom.disable();
  const btn = $('btnDraw');
  if (btn){ btn.classList.add('active'); btn.textContent = '✏️ Рисую…'; }
  kmzDrawRender();
  kmzApplyFilters();
}

function kmzDrawStop(){
  if (!K.draw) return;
  for (const layer of [K.draw.line, K.draw.dots]){
    if (layer && map.hasLayer(layer)) map.removeLayer(layer);
  }
  K.draw = null;
  map.doubleClickZoom.enable();
  const btn = $('btnDraw');
  if (btn){ btn.classList.remove('active'); btn.textContent = '✏️ Рисовать'; }
  kmzSnapHintShow(null);
  kmzApplyFilters();
  const el = $('editHint');
  if (el) el.classList.add('hidden');
}

function kmzDrawAddPoint(latlng){
  if (!K.draw) return;
  const snap = kmzSnapFind(latlng, null);
  let ll = snap ? snap.latlng : latlng;
  // привязка к собственной «висящей» точке не должна блокировать рисование
  if (snap && K.draw.pending && kmzGeomKey([ll.lat, ll.lng]) === kmzGeomKey(K.draw.pending)){
    ll = latlng;
  }
  const point = [ll.lat, ll.lng];

  if (!K.draw.pending){
    K.draw.pending = point;         // первый клик — начало отрезка
    kmzDrawRender();
    return;
  }

  const [plat, plng] = K.draw.pending;
  if (Math.abs(plat - point[0]) < 1e-9 && Math.abs(plng - point[1]) < 1e-9) return;

  K.draw.segments.push([[plat, plng], point]);
  K.draw.pending = point;           // следующий отрезок продолжается с конца
  kmzDrawRender();
}

function kmzDrawUndoPoint(){
  if (!K.draw) return;
  if (K.draw.segments.length){
    const last = K.draw.segments.pop();
    K.draw.pending = last[0];
  } else {
    K.draw.pending = null;
  }
  kmzDrawRender();
}

async function kmzDrawSave(){
  if (!K.draw) return;
  if (!K.draw.segments.length){
    kmzDrawHint('Нужен хотя бы один отрезок');
    return;
  }
  const name = await uiPrompt({
    title: 'Сохранение маршрута',
    label: 'Название маршрута',
    value: 'Новый маршрут',
  });
  if (name === null) return;
  const segments = K.draw.segments.map(seg => seg.map(p => [p[0], p[1]]));
  const route = await createRoute({ name: (name || '').trim() || 'Новый маршрут', segments });
  if (!route || route.error){
    notify('Не удалось сохранить маршрут: ' + ((route && route.error) || 'ошибка сети'));
    return;
  }
  kmzDrawStop();
  await kmzLoadRoutes({ fit: false });
}
