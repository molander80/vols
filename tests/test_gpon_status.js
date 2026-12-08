/* Smoke-тест клиентской функции gponStatusKey (из templates/index.html).

   Извлекает тело функции из static/app.js и проверяет маппинг статусов
   на ключи active/off/block/other. Запуск (нужен node >= 14):

       node tests/test_gpon_status.js
*/

'use strict';

const fs = require('fs');
const path = require('path');

const srcPath = path.join(__dirname, '..', 'static', 'app.js');
const html = fs.readFileSync(srcPath, 'utf8');

// Извлекаем тело функции gponStatusKey (от 'function gponStatusKey' до парной '}')
const marker = 'function gponStatusKey(';
const start = html.indexOf(marker);
if (start === -1) {
  console.error('gponStatusKey not found in static/app.js');
  process.exit(1);
}

let depth = 0;
let bodyStart = html.indexOf('{', start);
let i = bodyStart;
let end = -1;
for (; i < html.length; i++) {
  if (html[i] === '{') depth++;
  else if (html[i] === '}') {
    depth--;
    if (depth === 0) { end = i; break; }
  }
}
if (end === -1) {
  console.error('could not locate end of gponStatusKey body');
  process.exit(1);
}

const body = html.slice(bodyStart + 1, end);
const gponStatusKey = new Function('s', body);

const cases = [
  // [вход, ожидаемый ключ]
  ['Активна (0)', 'active'],
  ['Заблокирована из-за нехватки средств (4)', 'block'],
  ['Отключена', 'off'],
  ['Active', 'active'],
  ['disabled', 'off'],
  ['Blocked', 'block'],
  ['Не оплачено', 'block'],
  ['', 'other'],
  [null, 'other'],
  [undefined, 'other'],
  ['какой-то неизвестный статус', 'other'],
];

let failed = 0;
for (const [input, expected] of cases) {
  const got = gponStatusKey(input);
  const ok = got === expected;
  if (!ok) failed++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  gponStatusKey(${JSON.stringify(input)}) => ${got}${ok ? '' : ` (ожидалось ${expected})`}`);
}

// --- gponBranchVisible (фильтр веток и общий поиск) ---
const marker2 = 'function gponBranchVisible(';
const start2 = html.indexOf(marker2);
if (start2 === -1) {
  console.error('gponBranchVisible not found in static/app.js');
  process.exit(1);
}

let depth2 = 0;
const bodyStart2 = html.indexOf('{', start2);
let end2 = -1;
for (let j = bodyStart2; j < html.length; j++) {
  if (html[j] === '{') depth2++;
  else if (html[j] === '}') {
    depth2--;
    if (depth2 === 0) { end2 = j; break; }
  }
}
if (end2 === -1) {
  console.error('could not locate end of gponBranchVisible body');
  process.exit(1);
}

const gponBranchVisible = new Function(
  'name', 'q', 'b', html.slice(bodyStart2 + 1, end2));

const filterCases = [
  [['bdcom-sla2/GPON0/3', '', ''], true],
  [['bdcom-sla2/GPON0/3', 'bdcom', ''], true],
  [['bdcom-sla2/GPON0/3', 'xyz', ''], false],
  [['bdcom-sla2/GPON0/3', '', 'gpon0'], true],
  [['bdcom-sla2/GPON0/3', '', 'gpon1'], false],
  [['bdcom-sla2/GPON0/3', 'bdcom', 'gpon0/3'], true],
  [['bdcom-sla2/GPON0/3', 'bdcom', 'slav'], false],
  [['BDCOM-SLA2/GPON0/3', 'bdcom', ''], true],
  [['', '', ''], true],
];

for (const [args, expected] of filterCases) {
  const got = gponBranchVisible(...args);
  const ok = got === expected;
  if (!ok) failed++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  gponBranchVisible(${JSON.stringify(args)}) => ${got}${ok ? '' : ` (ожидалось ${expected})`}`);
}

if (failed) {
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log(`\nOK: ${cases.length + filterCases.length} проверок`);
