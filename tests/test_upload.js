/* Проверки чистых функций индикатора загрузки: проценты и формат размера.

   Запуск (нужен node >= 14):
       node tests/test_upload.js
*/

'use strict';

const fs = require('fs');
const path = require('path');

const src = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');

function extract(name, args){
  const marker = `function ${name}(`;
  const start = src.indexOf(marker);
  if (start === -1) throw new Error(`${name} not found`);
  let depth = 0;
  const bodyStart = src.indexOf('{', start);
  for (let i = bodyStart; i < src.length; i++){
    if (src[i] === '{') depth++;
    else if (src[i] === '}'){
      depth--;
      if (depth === 0){
        return new Function(...args, src.slice(bodyStart + 1, i));
      }
    }
  }
  throw new Error(`could not find end of ${name}`);
}

const uploadPercent = extract('uploadPercent', ['loaded', 'total']);
const fmtBytes = extract('fmtBytes', ['bytes']);

let failed = 0;
function check(name, got, expected){
  const ok = got === expected;
  if (!ok) failed++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name} => ${JSON.stringify(got)}`
    + (ok ? '' : ` (ожидалось ${JSON.stringify(expected)})`));
}

console.log('1) проценты');
check('0 из 100', uploadPercent(0, 100), 0);
check('50 из 100', uploadPercent(50, 100), 50);
check('1 из 3', uploadPercent(1, 3), 33);
check('99 из 100', uploadPercent(99, 100), 99);
check('округление 99.6%', uploadPercent(996, 1000), 100);
check('переполнение', uploadPercent(200, 100), 100);
check('нет размера', uploadPercent(0, 0), 0);
check('отрицательное', uploadPercent(-5, 100), 0);

console.log('2) формат размера');
check('0 Б', fmtBytes(0), '0 Б');
check('512 Б', fmtBytes(512), '512 Б');
check('1024 Б', fmtBytes(1024), '1.0 КБ');
check('1536 Б', fmtBytes(1536), '1.5 КБ');
check('1 МБ', fmtBytes(1048576), '1.0 МБ');
check('1.5 МБ', fmtBytes(1572864), '1.5 МБ');
check('1 ГБ', fmtBytes(1073741824), '1.00 ГБ');
check('1.5 ГБ', fmtBytes(1610612736), '1.50 ГБ');
check('null', fmtBytes(null), '0 Б');

if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 17 проверок');
