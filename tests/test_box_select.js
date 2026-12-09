'use strict';

/* Геометрия выделения маршрутов рамкой. */

const fs = require('fs');
const path = require('path');
const { readAllJs } = require('./js_sources');

const src = readAllJs();

function extractSource(name){
  const marker = `function ${name}(`;
  const start = src.indexOf(marker);
  if (start === -1) throw new Error(`${name} not found`);
  let depth = 0;
  const bodyStart = src.indexOf('{', start);
  for (let i = bodyStart; i < src.length; i++){
    if (src[i] === '{') depth++;
    else if (src[i] === '}'){
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`end of ${name} not found`);
}

const factory = new Function(
  extractSource('kmzSegmentsIntersect') + '\n' +
  extractSource('kmzRouteIntersectsRect') + '\n' +
  extractSource('kmzPointSegDist') + '\n' +
  'return { kmzSegmentsIntersect, kmzRouteIntersectsRect, kmzPointSegDist };'
);
const { kmzSegmentsIntersect, kmzRouteIntersectsRect, kmzPointSegDist } = factory();

let failed = 0;
function check(name, cond){
  if (!cond) failed++;
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}`);
}

console.log('1) пересечение отрезков');
check('крест', kmzSegmentsIntersect(0, 0, 10, 10, 0, 10, 10, 0));
check('параллельные вне', !kmzSegmentsIntersect(0, 0, 10, 0, 0, 2, 10, 2));
check('общий конец', kmzSegmentsIntersect(0, 0, 10, 0, 10, 0, 20, 0));

console.log('2) маршрут и рамка');
const rect = [40, 40, 60, 60]; // south, west, north, east
check('точка внутри',
  kmzRouteIntersectsRect({ segments: [[[50, 50], [70, 70]]] }, ...rect));
check('пересекает без вершин внутри',
  kmzRouteIntersectsRect({ segments: [[[30, 50], [70, 50]]] }, ...rect));
check('рамка целиком внутри маршрута',
  kmzRouteIntersectsRect({ segments: [[[0, 0], [100, 100]]] }, ...rect));
check('маршрут далеко',
  !kmzRouteIntersectsRect({ segments: [[[0, 0], [10, 10]]] }, ...rect));
check('пустой маршрут',
  !kmzRouteIntersectsRect({ segments: [] }, ...rect));

console.log('3) расстояние до линии (Ctrl+клик)');
check('точка на отрезке', kmzPointSegDist(5, 0, 0, 0, 10, 0) < 1e-9);
check('точка рядом', Math.abs(kmzPointSegDist(5, 5, 0, 0, 10, 0) - 5) < 1e-9);
check('точка за концом', kmzPointSegDist(15, 0, 0, 0, 10, 0) === 5);

if (failed){
  console.error(`\n${failed} проверок не прошли`);
  process.exit(1);
}
console.log('\nOK: 11 проверок');
