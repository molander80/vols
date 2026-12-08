'use strict';

/* ==========================================================================
   SEARCH / THEME / MARKERS VISIBILITY / INIT
   ========================================================================== */
$('filter-branch').addEventListener('input', debounce(() => {
  G.branchFilter = $('filter-branch').value.trim().toLowerCase();
  gponApplyTreeFilter();
}, 150));

$('search').addEventListener('input', debounce(() => {
  const q = $('search').value.trim().toLowerCase();
  if (document.querySelector('.mode-switch button.active').dataset.mode === 'kmz'){
    K.search = q;
    kmzApplyFilters();
  } else {
    gponSearch(q);
  }
}, 180));

function applyTheme(t){
  document.documentElement.dataset.theme = t;
  $('theme').textContent = t === 'light' ? '☀️' : '🌙';
  try { localStorage.setItem('viewer-theme', t); } catch(_) {}
}
applyTheme(localStorage.getItem('viewer-theme') || 'dark');
$('theme').onclick = () =>
  applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');

$('btnMarkersVis').onclick = () => gponSetMarkersVisible(!G.markersVisible);

async function loadVersion(){
  try {
    const data = await (await fetch('/version')).json();
    const el = $('appVersion');
    if (el){
      el.textContent = 'v' + data.version;
      el.title = `Схема данных: ${data.schema} · Python ${data.python}`;
    }
  } catch (_){}
}

(async function init(){
  // восстанавливаем видимость меток ДО того, как загрузятся данные
  const savedVis = localStorage.getItem('gpon-markers-visible');
  G.markersVisible = savedVis === null ? true : savedVis === '1';

  await kmzLoadRoutes();
  await kmzLoadFolders();
  await closuresLoad();
  await mapsLoad();
  await gponLoadState();
  setMode('kmz');
  loadVersion();
  setCompact(localStorage.getItem('ui-compact') === '1');
  setSideTab(localStorage.getItem('side-tab') || 'routes');
  $('s-found').textContent = '—';
  $('btnMarkersVis').textContent = G.markersVisible ? '👁️' : '🙈';
  $('btnMarkersVis').title = G.markersVisible ? 'Скрыть GPON-метки' : 'Показать GPON-метки';
})();
