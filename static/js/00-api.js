'use strict';

/* ==========================================================================
   ЕДИНЫЙ API-КЛИЕНТ
   ==========================================================================
   Все JSON-запросы к серверу идут через этот модуль:
     api.get(url)            -> данные ответа
     api.post(url, body)     -> данные ответа
     api.patch(url, body)    -> данные ответа
     api.delete(url, body)   -> данные ответа
     api.raw(method, url, {body}) -> Response (для blob/скачивания)
   При HTTP-ошибке бросается ApiError с .status и .data (там серверный error).
*/

class ApiError extends Error {
  constructor(message, status, data){
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

async function apiRequest(method, url, options = {}){
  const { body, form, signal, raw = false } = options;
  const init = { method, signal, headers: {} };

  if (form !== undefined){
    init.body = form;
  } else if (body !== undefined){
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(url, init);
  } catch (err){
    throw new ApiError(`Сеть недоступна: ${err.message}`, 0, null);
  }

  if (raw) return res;

  const contentType = res.headers.get('content-type') || '';
  let data = null;
  try {
    data = contentType.includes('application/json')
      ? await res.json()
      : await res.text();
  } catch (_){
    data = null;
  }

  if (!res.ok){
    const message = (data && data.error) || `HTTP ${res.status}`;
    throw new ApiError(message, res.status, data);
  }
  return data;
}

const api = {
  get: (url, options) => apiRequest('GET', url, options),
  post: (url, body, options) => apiRequest('POST', url, { ...options, body }),
  patch: (url, body, options) => apiRequest('PATCH', url, { ...options, body }),
  delete: (url, body, options) => apiRequest('DELETE', url, { ...options, body }),
  raw: (method, url, options) => apiRequest(method, url, { ...options, raw: true }),
};
