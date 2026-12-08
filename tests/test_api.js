'use strict';

/* Проверки того, что все запросы идут через единый API-клиент. */

const fs = require('fs');
const path = require('path');
const { jsFiles } = require('./js_sources');

const ROOT = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'templates', 'index.html'), 'utf8');

let failed = 0;
function check(name, cond, detail = ''){
  if (!cond) failed++;
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  [' + detail + ']' : ''}`);
}

const files = jsFiles();
const apiFile = files.find(f => f.endsWith('00-api.js'));
check('есть 00-api.js', !!apiFile);

const apiSrc = apiFile ? fs.readFileSync(apiFile, 'utf8') : '';
check('есть ApiError', apiSrc.includes('class ApiError'));
check('есть методы клиента',
  ['get:', 'post:', 'patch:', 'delete:', 'raw:'].every(k => apiSrc.includes(k)));

const others = files.filter(f => f !== apiFile);
const fetchUsers = others.filter(f => /\bfetch\(/.test(fs.readFileSync(f, 'utf8')));
check('вне клиента нет fetch(', fetchUsers.length === 0,
  fetchUsers.map(f => path.basename(f)).join(', '));

check('index подключает api первым',
  html.indexOf('/static/js/00-api.js') > -1 &&
  html.indexOf('/static/js/00-api.js') < html.indexOf('/static/js/01-core.js'));

const appSrc = fs.readFileSync(path.join(ROOT, 'static', 'app.js'), 'utf8');
check('версия через api', appSrc.includes("api.get('/version')"));

const rawCalls = others.reduce((n, f) =>
  n + (fs.readFileSync(f, 'utf8').match(/api\.raw\(/g) || []).length, 0);
check('скачивание через api.raw', rawCalls >= 2, String(rawCalls));

if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 9 проверок');
