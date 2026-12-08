/* Проверки тостов и отказа от блокирующих alert/confirm.

   Запуск (нужен node >= 14):
       node tests/test_toast.js
*/

'use strict';

const fs = require('fs');
const path = require('path');

const src = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
const html = fs.readFileSync(path.join(__dirname, '..', 'templates', 'index.html'), 'utf8');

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

const toastTypeFor = extract('toastTypeFor', ['message']);

let failed = 0;
function check(name, cond, detail = ''){
  if (!cond) failed++;
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  [' + detail + ']' : ''}`);
}

console.log('1) тип уведомления');
const errorCases = [
  'Не удалось загрузить: сеть',
  'Ошибка сервера',
  'Некорректные координаты',
  'Нет видимых объектов на карте.',
  'Дерево пустое — нечего выгружать.',
  'CSV: неверный разделитель',
];
for (const message of errorCases){
  check(`error: ${message.slice(0, 28)}`, toastTypeFor(message) === 'error', toastTypeFor(message));
}

const infoCases = [
  'Добавлено маршрутов: 3',
  'Маршруты объединены',
  'Перенесено муфт: 2',
  'Маршруты с таким текстом не найдены.',
  '',
];
for (const message of infoCases){
  check(`info: ${message || '(пусто)'}`, toastTypeFor(message) === 'info', toastTypeFor(message));
}

console.log('2) блокирующих диалогов не осталось');
check('нет alert(', !/\balert\(/.test(src));
check('нет confirm(', !/\bconfirm\(/.test(src));
check('есть модальное подтверждение', /id="confirmModal"/.test(html));
check('есть контейнер тостов', /id="toastStack"/.test(html));

if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 19 проверок');
