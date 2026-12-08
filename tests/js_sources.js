'use strict';

// Общий загрузчик исходников фронтенда: модули static/js/*.js + static/app.js.
// Порядок важен: он совпадает с порядком подключения в templates/index.html.

const fs = require('fs');
const path = require('path');

const ROOT = path.join(__dirname, '..');

function jsFiles(){
  const dir = path.join(ROOT, 'static', 'js');
  const files = fs.readdirSync(dir)
    .filter(name => name.endsWith('.js'))
    .sort()
    .map(name => path.join(dir, name));
  files.push(path.join(ROOT, 'static', 'app.js'));
  return files;
}

function readAllJs(){
  return jsFiles().map(file => fs.readFileSync(file, 'utf8')).join('\n\n');
}

module.exports = { jsFiles, readAllJs };
