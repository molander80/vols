/* Статические проверки ленивого дерева и touch-режима.

   Запуск: node tests/test_ui.js
*/
'use strict';

const fs = require('fs');
const path = require('path');

const { readAllJs } = require('./js_sources');
const src = readAllJs();
const html = fs.readFileSync(path.join(__dirname, '..', 'templates', 'index.html'), 'utf8');

let failed = 0;
function check(name, cond){
  if (!cond) failed++;
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}`);
}

console.log('1) ленивая отрисовка дерева');
check('есть kmzRenderChildren', src.includes('function kmzRenderChildren('));
check('дети строятся по expandedFolders', src.includes('if (K.expandedFolders.has(pathStr)){'));
check('маркер построения dataset.built', src.includes("dataset.built = '1'"));
check('защита от рекурсии', src.includes('__kmzCollapseGuard'));
check('отметка без полной перерисовки',
  src.includes("textContent = wasMarked ? '◻' : '☑'"));

console.log('2) touch-режим');
check('есть media hover/pointer', html.includes('@media (hover: none), (pointer: coarse)'));
const touchBlock = html.slice(html.indexOf('@media (hover: none)'));
check('действия строк видны', /\.route-actions[^{]*\{[^}]*display:inline-flex/.test(touchBlock));
check('крупные кнопки действий', /\.route-actions button[^{]*\{[^}]*min-height:32px/.test(touchBlock));
check('крупные чекбоксы', /\.folder-cb[^{]*\{[^}]*width:18px/.test(touchBlock));
console.log('3) отчёты');
check('кнопка отчётов', html.includes('id="btnReports"'));
check('модальное окно отчётов', html.includes('id="reportsModal"'));

console.log('3) PDF карты');
check('кнопка PDF карты', html.includes('id="btnMapPdf"'));
check('модальное окно PDF карты', html.includes('id="mapPdfModal"'));
console.log('4) фильтр GPON в PDF карты');
check('ветка маршрута', src.includes('knownBranches'));
check('расстояние до линии', src.includes('mapPdfDistanceToRoutes'));
check('выбор масштаба карты', html.includes('id="mapPdfZoom"'));
console.log('5) выделение рамкой');
check('панель выделения', html.includes('id="mapSelectionBar"'));
check('кнопка PDF выделенных', html.includes('id="mapSelectionPdf"'));
check('снятие выделения', src.includes('kmzSelectionClear'));
check('фильтр GPON по выделенным веткам', src.includes('kmzSelectedBranches'));
console.log('6) окно ввода');
check('модальное окно uiPrompt', html.includes('id="promptModal"'));
check('функция uiPrompt', src.includes('function uiPrompt('));
const noComments = src.replace(/\/\*[\s\S]*?\*\//g, '');
check('нет системного prompt()', !/\bprompt\(/.test(noComments));
if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 23 проверки');