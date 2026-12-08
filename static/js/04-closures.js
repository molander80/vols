'use strict';

/* ==========================================================================
   KMZ — МУФТЫ (точки на карте)
   ========================================================================== */
const closuresLayer = L.layerGroup().addTo(map);

function closureIcon(){
  return L.divIcon({
    className: 'closure-marker',
    html: '<div class="closure-dot"></div>',
    iconSize: [16, 16], iconAnchor: [8, 8],
  });
}

function closurePopupHtml(c){
  const undo = K.closureUndo.has(c.id)
    ? '<button type="button" data-act="undo">↩ Вернуть</button>'
    : '';
  return `<div class="onu-popup closure-popup">
    <div><b>${esc(c.name)}</b></div>
    <div style="margin-top:6px">
      <button type="button" data-act="rename">✏️ Имя</button>
      ${undo}
      <button type="button" data-act="delete">🗑 Удалить</button>
    </div>
  </div>`;
}

function closuresRender(){
  closuresLayer.clearLayers();
  K.closureMarkers.clear();
  for (const c of K.closures){
    if (K.closuresHidden.has(c.id)) continue;
    closuresAddMarker(c);
  }
}

function closureBuildTree(){
  const root = { name: '', children: new Map(), closures: [] };
  const ensure = (parts) => {
    let node = root;
    for (const part of parts){
      if (!part) continue;
      if (!node.children.has(part)){
        node.children.set(part, { name: part, children: new Map(), closures: [] });
      }
      node = node.children.get(part);
    }
    return node;
  };
  for (const c of K.closures){
    if (K.closureFilter && !(c.name || '').toLowerCase().includes(K.closureFilter)) continue;
    ensure((c.folder || 'Муфты').split('/').filter(Boolean)).closures.push(c);
  }
  for (const f of K.closureFolders){
    ensure(f.split('/').filter(Boolean));
  }
  return root;
}

function closureExpandFolder(pathStr){
  const parts = String(pathStr || 'Муфты').split('/').filter(Boolean);
  for (let i = 1; i <= parts.length; i++){
    K.expandedClosureFolders.add(parts.slice(0, i).join('/'));
  }
}

function closureCollectClosures(node){
  const out = [...node.closures];
  for (const child of node.children.values()) out.push(...closureCollectClosures(child));
  return out;
}

function closureUpdateBulk(){
  const n = K.closureMarked.size;
  const hint = $('closureBulkHint');
  if (hint){
    hint.textContent = n
      ? `Отмечено: ${n} — выберите действие`
      : 'Отмечено: 0 — нажмите ◻ в строке муфты';
  }
  for (const id of ['btnClosureBulkRename', 'btnClosureBulkDelete']){
    const btn = $(id);
    if (btn) btn.disabled = n === 0;
  }
}

function renderClosureTree(){
  const c = $('closureTree');
  if (!c) return;
  c.innerHTML = '';
  kmzRenderClosures(c);
  if (K.closureFilter && !c.querySelector('.closure-row')){
    const d = document.createElement('div');
    d.className = 'side-help';
    d.textContent = 'Ничего не найдено.';
    c.appendChild(d);
  }
  closureUpdateBulk();
}

function kmzRenderClosures(container){
  if (!K.closures.length && !K.closureFolders.size) return;
  const root = closureBuildTree();
  for (const child of root.children.values()) closureRenderNode(child, container, [], false);
}

function closureSubtreeCount(node){
  let n = node.closures.length;
  for (const child of node.children.values()) n += closureSubtreeCount(child);
  return n;
}

function closureRenderNode(node, container, parts, isRoot){
  if (!isRoot && K.closureFilter && closureSubtreeCount(node) === 0) return;
  const path = isRoot ? [] : [...parts, node.name];
  const pathStr = path.join('/');
  let inner = container;
  if (!isRoot && node.name){
    const { row, wrap } = closureMakeFolderRow(node, pathStr);
    container.append(row, wrap);
    inner = wrap;
  }
  for (const child of node.children.values()) closureRenderNode(child, inner, path, false);
  for (const c of node.closures) inner.appendChild(kmzBuildClosureRow(c));
}

function closureMakeFolderRow(node, pathStr){
  const closures = closureCollectClosures(node);
  const total = closures.length;
  const visible = closures.filter(c => !K.closuresHidden.has(c.id)).length;

  const row = document.createElement('div');
  row.className = 'folder-row';
  row.dataset.closureFolder = pathStr;
  row.draggable = true;

  row.addEventListener('dragover', closureFolderDragOver);
  row.addEventListener('dragleave', e => e.currentTarget.classList.remove('drop-target'));
  row.addEventListener('drop', closureFolderDrop);
  row.addEventListener('dragstart', e => {
    K.dragPayload = { type: 'closure-folder', path: pathStr };
    e.dataTransfer.effectAllowed = 'move';
  });
  row.addEventListener('dragend', () => { K.dragPayload = null; });

  const opened = K.expandedClosureFolders.has(pathStr) || !!K.closureFilter;
  const toggle = document.createElement('span');
  toggle.className = 'folder-toggle';
  toggle.textContent = opened ? '▾' : '▸';
  toggle.onclick = e => {
    e.stopPropagation();
    const ch = row.nextElementSibling;
    if (ch?.classList.contains('folder-children')){
      const collapsed = ch.classList.toggle('collapsed');
      toggle.textContent = collapsed ? '▸' : '▾';
      if (collapsed) K.expandedClosureFolders.delete(pathStr);
      else K.expandedClosureFolders.add(pathStr);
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
  cb.onclick = e => {
    e.stopPropagation();
    for (const c of closures){
      if (cb.checked) K.closuresHidden.delete(c.id);
      else K.closuresHidden.add(c.id);
    }
    closuresRender();
    kmzRenderTree();
  };

  const name = document.createElement('span');
  name.className = 'folder-name';
  name.textContent = node.name;
  name.title = `${node.name} — ${visible}/${total}`;
  name.onclick = e => { e.stopPropagation(); toggle.onclick(e); };

  const cnt = document.createElement('span');
  cnt.className = 'folder-count';
  cnt.textContent = total ? `${visible}/${total}` : '';

  const actions = document.createElement('span');
  actions.className = 'folder-actions';
  actions.innerHTML = `
    <button data-act="closure-rename-folder" title="Переименовать">✏️</button>
    <button data-act="closure-new-subfolder" title="Подпапка">📁+</button>
    <button data-act="closure-delete-folder" title="Удалить">🗑</button>`;

  actions.querySelector('[data-act="closure-rename-folder"]').onclick = async e => {
    e.stopPropagation();
    const cur = pathStr.split('/').pop();
    const nn = prompt('Новое имя папки муфт:', cur);
    if (!nn || !nn.trim() || nn.trim() === cur) return;
    const parent = pathStr.split('/').slice(0, -1).join('/');
    const np = parent ? `${parent}/${nn.trim()}` : nn.trim();
    await closureFolderRename(pathStr, np);
  };

  actions.querySelector('[data-act="closure-new-subfolder"]').onclick = async e => {
    e.stopPropagation();
    const sub = prompt('Имя подпапки муфт:');
    if (!sub || !sub.trim()) return;
    try {
      await fetch('/closures/folders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: `${pathStr}/${sub.trim()}` }),
      });
    } catch (err){ console.warn('closure folder add failed', err); }
    closureExpandFolder(`${pathStr}/${sub.trim()}`);
    await closuresLoad();
  };

  actions.querySelector('[data-act="closure-delete-folder"]').onclick = async e => {
    e.stopPropagation();
    if (!await uiConfirm(`Удалить папку "${pathStr}"? Муфты переместятся в родительскую.`, {
      title: 'Удаление папки муфт', danger: true,
    })) return;
    try {
      await fetch('/closures/folders', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: pathStr }),
      });
    } catch (err){ console.warn('closure folder delete failed', err); }
    await closuresLoad();
  };

  row.append(toggle, cb, name, cnt, actions);

  const wrap = document.createElement('div');
  wrap.className = 'folder-children';
  if (!opened) wrap.classList.add('collapsed');

  return { row, wrap };
}

function kmzBuildClosureRow(c){
  const row = document.createElement('div');
  row.className = 'route-row closure-row'
    + (K.closureMarked.has(c.id) ? ' merge-marked' : '');
  row.draggable = true;

  row.addEventListener('dragstart', e => {
    K.dragPayload = { type: 'closure', id: c.id };
    e.dataTransfer.effectAllowed = 'move';
    row.classList.add('dragging');
  });
  row.addEventListener('dragend', () => {
    K.dragPayload = null;
    row.classList.remove('dragging');
    document.querySelectorAll('.folder-row.drop-target')
      .forEach(el => el.classList.remove('drop-target'));
  });

  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'folder-cb';
  cb.checked = !K.closuresHidden.has(c.id);
  cb.addEventListener('mousedown', e => { e.stopPropagation(); row.draggable = false; });
  cb.addEventListener('mouseup', e => { e.stopPropagation(); row.draggable = true; });
  cb.onclick = e => {
    e.stopPropagation();
    if (cb.checked) K.closuresHidden.delete(c.id);
    else K.closuresHidden.add(c.id);
    closuresRender();
    kmzRenderTree();
  };

  const name = document.createElement('span');
  name.className = 'route-name';
  name.textContent = c.name;
  name.title = `${c.name} · ${Number(c.lat).toFixed(6)}, ${Number(c.lng).toFixed(6)}`;
  name.onclick = () => {
    closureExpandFolder(c.folder);
    renderClosureTree();
    map.setView([c.lat, c.lng], Math.max(map.getZoom(), 17), { animate: true });
    const marker = K.closureMarkers.get(c.id);
    if (marker) marker.openPopup();
  };

  const actions = document.createElement('span');
  actions.className = 'route-actions';
  actions.innerHTML = `<button data-act="mark" title="Отметить для массовых операций">`
    + `${K.closureMarked.has(c.id) ? '☑' : '◻'}</button>` +
    `<button data-act="rename" title="Переименовать">✏️</button>` +
    `<button data-act="delete" title="Удалить">✕</button>`;

  actions.querySelector('[data-act="mark"]').onclick = e => {
    e.stopPropagation();
    if (K.closureMarked.has(c.id)) K.closureMarked.delete(c.id);
    else K.closureMarked.add(c.id);
    renderClosureTree();
  };

  actions.querySelector('[data-act="rename"]').onclick = async e => {
    e.stopPropagation();
    const nn = prompt('Название муфты:', c.name);
    if (!nn || !nn.trim()) return;
    c.name = nn.trim();
    try {
      await fetch(`/closures/${c.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: c.name }),
      });
    } catch (err){ console.warn('closure rename failed', err); }
    closuresRender();
    kmzRenderTree();
  };

  actions.querySelector('[data-act="delete"]').onclick = async e => {
    e.stopPropagation();
    if (!await uiConfirm(`Удалить муфту "${c.name}"?`, {
      title: 'Удаление муфты', danger: true,
    })) return;
    try { await fetch(`/closures/${c.id}`, { method: 'DELETE' }); }
    catch (err){ console.warn('closure delete failed', err); }
    K.closures = K.closures.filter(x => x.id !== c.id);
    closuresRender();
    kmzRenderTree();
    toast('Муфта удалена в корзину', 'success');
  };

  row.append(cb, name, actions);
  return row;
}

async function closureFolderRename(oldPath, newPath){
  try {
    await fetch('/closures/folders/rename', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ old: oldPath, new: newPath }),
    });
  } catch (e){ console.warn('closure folder rename failed', e); }
  await closuresLoad();
}

function closureFolderDragOver(e){
  const payload = K.dragPayload;
  if (!payload) return;
  if (payload.type !== 'closure' && payload.type !== 'closure-folder') return;
  e.preventDefault();
  e.stopPropagation();
  e.dataTransfer.dropEffect = 'move';
  e.currentTarget.classList.add('drop-target');
}

async function closureFolderDrop(e){
  e.preventDefault();
  e.stopPropagation();
  e.currentTarget.classList.remove('drop-target');
  const payload = K.dragPayload;
  K.dragPayload = null;
  if (!payload) return;

  const target = e.currentTarget.dataset.closureFolder || '';
  if (payload.type === 'closure'){
    const c = K.closures.find(x => x.id === payload.id);
    if (!c) return;
    try {
      await fetch(`/closures/${c.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ folder: target }),
      });
    } catch (err){ console.warn('closure move failed', err); }
    if (target) closureExpandFolder(target);
    await closuresLoad();
  } else if (payload.type === 'closure-folder'){
    const src = payload.path;
    if (!src || src === target || target.startsWith(src + '/')) return;
    const base = src.split('/').pop();
    const np = target ? `${target}/${base}` : base;
    await closureFolderRename(src, np);
  }
}
function closuresAddMarker(c){
  const marker = L.marker([c.lat, c.lng], {
    icon: closureIcon(), draggable: !!K.closureEdit, zIndexOffset: 500, keyboard: false,
  }).addTo(closuresLayer);

  K.closureMarkers.set(c.id, marker);
  marker.bindTooltip(c.name, { sticky: true });
  marker.bindPopup(closurePopupHtml(c), { closeButton: false, offset: [0, -6] });

  marker.on('dragend', async () => {
    const ll = marker.getLatLng();
    K.closureUndo.set(c.id, { lat: c.lat, lng: c.lng });
    c.lat = ll.lat;
    c.lng = ll.lng;
    try {
      await fetch(`/closures/${c.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lat: c.lat, lng: c.lng }),
      });
    } catch (e){ console.warn('closure move failed', e); }
    closuresRender();
  });

  marker.on('popupopen', () => {
    const el = marker.getPopup().getElement();
    if (!el) return;
    el.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('button');
      if (!btn) return;
      ev.stopPropagation();
      if (btn.dataset.act === 'rename'){
        const nn = prompt('Название муфты:', c.name);
        if (!nn || !nn.trim()) return;
        c.name = nn.trim();
        try {
          await fetch(`/closures/${c.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: c.name }),
          });
        } catch (e){ console.warn('closure rename failed', e); }
        marker.closePopup();
        closuresRender();
        kmzRenderTree();
      } else if (btn.dataset.act === 'undo'){
        const old = K.closureUndo.get(c.id);
        if (!old) return;
        c.lat = old.lat;
        c.lng = old.lng;
        K.closureUndo.delete(c.id);
        try {
          await fetch(`/closures/${c.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lat: c.lat, lng: c.lng }),
          });
        } catch (err){ console.warn('closure undo failed', err); }
        marker.closePopup();
        closuresRender();
      } else if (btn.dataset.act === 'delete'){
        if (!await uiConfirm(`Удалить муфту "${c.name}"?`, {
      title: 'Удаление муфты', danger: true,
    })) return;
        try { await fetch(`/closures/${c.id}`, { method: 'DELETE' }); }
        catch (e){ console.warn('closure delete failed', e); }
        K.closures = K.closures.filter(x => x.id !== c.id);
        K.closureUndo.delete(c.id);
        K.closureMarked.delete(c.id);
        marker.closePopup();
        closuresRender();
        kmzRenderTree();
      }
    });
  });
}

async function closuresLoad(){
  try {
    const res = await fetch('/closures');
    K.closures = await res.json();
    try {
      const folders = await (await fetch('/closures/folders')).json();
      K.closureFolders = new Set(folders);
    } catch (_){ K.closureFolders = new Set(); }
    closuresRender();
    kmzRenderTree();
  } catch (e){ console.warn('closures load failed', e); }
}

function closureToggle(on){
  K.closureMode = typeof on === 'boolean' ? on : !K.closureMode;
  if (K.closureMode){
    if (K.draw) kmzDrawStop();
    if (K.editGeom) kmzGeomCancel();
    if (K.closureEdit) closureEditToggle(false);
  }
  const btn = $('btnAddClosure');
  if (btn){
    btn.classList.toggle('active', K.closureMode);
    btn.title = K.closureMode
      ? 'Кликните по карте, чтобы поставить муфту (Esc — отмена)'
      : 'Поставить муфту на карту';
  }
  map.getContainer().style.cursor = K.closureMode ? 'crosshair' : '';
}

function closureEditToggle(on){
  K.closureEdit = typeof on === 'boolean' ? on : !K.closureEdit;
  if (K.closureEdit && K.closureMode) closureToggle(false);
  const btn = $('btnClosureEdit');
  if (btn){
    btn.classList.toggle('active', K.closureEdit);
    btn.title = K.closureEdit
      ? 'Режим перемещения включён: тяните маркеры муфт, Esc — выключить'
      : 'Перемещать муфты по карте';
  }
  map.getContainer().style.cursor = K.closureMode
    ? 'crosshair'
    : (K.closureEdit ? 'move' : '');
  closuresRender();
}

async function closureAddAt(latlng){
  const def = `Муфта ${K.closures.length + 1}`;
  const name = prompt('Название муфты:', def);
  if (name === null) return;

  let res;
  try {
    res = await fetch('/closures', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: (name || '').trim() || def,
        lat: latlng.lat,
        lng: latlng.lng,
      }),
    });
  } catch (e){
    notify('Не удалось добавить муфту: ' + e.message);
    return;
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok){
    notify('Не удалось добавить муфту: ' + (data.error || res.status));
    return;
  }
  K.closures.push(data);
  closureExpandFolder(data.folder);
  closuresRender();
  kmzRenderTree();
  closureToggle(false);
  toast('Муфта добавлена', 'success');
}
