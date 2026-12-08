/* Проверки чистых функций фильтра по цвету: разбор оттенка и диапазоны.

   Запуск (нужен node >= 14):
       node tests/test_colors.js
*/

'use strict';

const fs = require('fs');
const path = require('path');

const srcPath = path.join(__dirname, '..', 'static', 'app.js');
const src = fs.readFileSync(srcPath, 'utf8');

function extract(name){
  const marker = `function ${name}(`;
  const start = src.indexOf(marker);
  if (start === -1) throw new Error(`${name} not found`);
  let depth = 0;
  const bodyStart = src.indexOf('{', start);
  for (let i = bodyStart; i < src.length; i++){
    if (src[i] === '{') depth++;
    else if (src[i] === '}'){
      depth--;
      if (depth === 0) return src.slice(bodyStart + 1, i);
    }
  }
  throw new Error(`could not find end of ${name}`);
}

const colorHue = new Function('color', extract('colorHue'));
const colorInRange = new Function('hue', 'from', 'to', extract('colorInRange'));

let failed = 0;
function check(name, got, expected){
  const ok = got === expected;
  if (!ok) failed++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name} => ${JSON.stringify(got)}`
    + (ok ? '' : ` (ожидалось ${JSON.stringify(expected)})`));
}

console.log('1) разбор оттенка');
check("hsl(123, 70%, 45%)", colorHue('hsl(123, 70%, 45%)'), 123);
check("hsl(0, 70%, 45%)", colorHue('hsl(0, 70%, 45%)'), 0);
check("hsl(359,70%,45%)", colorHue('hsl(359,70%,45%)'), 359);
check('rgb без оттенка', colorHue('rgb(1, 2, 3)'), null);
check('пустая строка', colorHue(''), null);
check('null', colorHue(null), null);

console.log('2) диапазоны без перехода через 360');
check('20 в 15..45', colorInRange(20, 15, 45), true);
check('45 не входит (правая граница)', colorInRange(45, 15, 45), false);
check('14 не входит', colorInRange(14, 15, 45), false);

console.log('3) диапазоны с переходом через 360');
check('350 в 345..15', colorInRange(350, 345, 15), true);
check('10 в 345..15', colorInRange(10, 345, 15), true);
check('15 не входит', colorInRange(15, 345, 15), false);
check('344 не входит', colorInRange(344, 345, 15), false);

console.log('4) полный круг');
check('0 в 0..360', colorInRange(0, 0, 360), true);
check('359 в 0..360', colorInRange(359, 0, 360), true);

if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 15 проверок');
