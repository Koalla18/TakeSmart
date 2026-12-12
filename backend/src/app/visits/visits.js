'use strict';

const $ = id => document.getElementById(id);
const editor = $('editor');
const login = $('login');
const modal = $('modal');
const mobile = matchMedia('(max-width: 840px)');
const base = '/api/v1/admin';
const tokenKey = 'takesmart_admin_token';
const pageSize = 30;
let completed = false;
let offset = 0;
let requestId = 0;
let editing = null;
let toastTimer;
let searchTimer;

function element(tag, text, className = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function toast(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 2600);
}

function showLogin(message = '') {
  ++requestId;
  clearTimeout(searchTimer);
  modal.close();
  resetForm();
  $('nav').hidden = $('board').hidden = true;
  $('list').replaceChildren();
  $('query').value = '';
  login.hidden = false;
  login.querySelector('.error').textContent = message;
}

async function renew(previous) {
  const refresh = async () => {
    const token = localStorage.getItem(tokenKey);
    if (token !== previous || !token) return token;
    const response = await fetch(base + '/refresh', { method: 'POST' });
    if (!response.ok && response.status !== 401) throw new Error('Не удалось обновить сессию');
    const next = response.ok ? (await response.json()).access_token : null;
    if (localStorage.getItem(tokenKey) !== previous) return localStorage.getItem(tokenKey);
    if (next) localStorage.setItem(tokenKey, next);
    else localStorage.removeItem(tokenKey);
    return next;
  };
  return navigator.locks ? navigator.locks.request('takesmart-admin-refresh', refresh) : refresh();
}

async function api(path, method = 'GET', data) {
  const send = token => fetch(base + '/visits' + path, {
    method, headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
  const token = localStorage.getItem(tokenKey);
  let response = token ? await send(token) : null;
  if (response?.status === 401) {
    const next = await renew(token);
    if (next) response = await send(next);
  }
  if (!response || response.status === 401) {
    showLogin('Войдите снова, чтобы продолжить');
    throw new Error('Сессия истекла');
  }
  if (response.ok) return response.json();
  const error = await response.json().catch(() => ({}));
  const detail = error.detail || error.details?.[0]?.message?.replace(/^Value error, /, '');
  const failure = new Error(detail || 'Не удалось выполнить запрос. Повторите попытку.');
  failure.status = response.status;
  throw failure;
}

function message(error) {
  return error instanceof TypeError ? 'Нет связи с сервером. Проверьте соединение.' : error.message;
}

login.onsubmit = async event => {
  event.preventDefault();
  const button = login.querySelector('button');
  button.disabled = true;
  try {
    const response = await fetch(base + '/token', {
      method: 'POST', body: new URLSearchParams(new FormData(login)),
    });
    if (!response.ok) throw new Error(response.status === 400 ? 'Неверный логин или пароль' : 'Не удалось войти');
    localStorage.setItem(tokenKey, (await response.json()).access_token);
    login.reset();
    switchTab(false);
  } catch (error) {
    login.querySelector('.error').textContent = message(error);
  } finally {
    button.disabled = false;
  }
};

$('logout').onclick = async () => {
  localStorage.removeItem(tokenKey);
  showLogin();
  const revoke = () => fetch(base + '/logout', { method: 'POST' });
  await (navigator.locks ? navigator.locks.request('takesmart-admin-refresh', revoke) : revoke()).catch(() => {});
};
window.addEventListener('storage', event => {
  if (event.key === tokenKey && !event.newValue) showLogin();
});

const money = value => Number(value).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' ₽';
const zone = 'Europe/Moscow';
function dayKey(date = new Date()) {
  return date.toLocaleDateString('sv-SE', { timeZone: zone });
}
const tomorrow = () => dayKey(new Date(Date.now() + 86400000));
function dayLabel(key) {
  if (!key) return 'Дата уточняется';
  const date = new Date(key + 'T12:00:00+03:00');
  const caption = date.toLocaleDateString('ru-RU', {
    timeZone: zone, day: 'numeric', month: 'long', year: key.slice(0, 4) === dayKey().slice(0, 4) ? undefined : 'numeric',
  });
  if (key === dayKey()) return 'Сегодня, ' + caption;
  if (key === tomorrow()) return 'Завтра, ' + caption;
  return caption;
}

function card(item) {
  const row = document.createElement('article');
  const time = item.visit_time?.slice(0, 5);
  if (item.completed_at) {
    const finished = new Date(item.completed_at).toLocaleTimeString('ru-RU', { timeZone: zone, hour: '2-digit', minute: '2-digit' });
    row.append(element('div', 'Выполнена в ' + finished, 'schedule done'));
    if (item.visit_date) row.append(element('small', 'Визит · ' + dayLabel(item.visit_date) + (time ? ', ' + time : '')));
  } else if (item.visit_date) {
    row.append(element('div', time || 'Время уточняется', 'schedule'));
  }
  const line = element('div', '', 'bar');
  line.append(element('strong', item.model), element('span', money(item.price), 'money'));
  const contact = element('div', item.visitor ? item.visitor + ' · ' : '', 'contact');
  if (item.phone.length === 4) {
    contact.append('••• ' + item.phone);
  } else {
    const phone = element('a', item.phone);
    phone.href = 'tel:' + (item.phone.length === 11 && item.phone.startsWith('7') ? '+' : '') + item.phone;
    contact.append(phone);
  }
  row.append(line, contact);
  if (item.trade_in_model) row.append(element('div', 'Трейд-ин · ' + item.trade_in_model, 'trade'));
  if (item.note) row.append(element('p', item.note, 'note'));

  const actions = element('div', '', 'actions');
  const edit = element('button', 'Изменить');
  edit.onclick = () => openForm(item);
  const status = element('button', item.completed_at ? 'В активные' : '✓ Выполнена', 'status');
  status.onclick = async () => {
    status.disabled = true;
    try {
      const updated = await api('/entries/' + item.id + '/status', 'PATCH', {
        version: item.version, completed: !item.completed_at,
      });
      // Не разрешаем старой форме затереть изменения коллеги после обновления списка.
      if (editing?.id === item.id && editing.version === item.version) editing.version = updated.version;
      toast(updated.completed_at ? 'Заявка завершена' : 'Заявка снова в активных');
      await load();
    } catch (error) {
      if (error.status === 409 || error.status === 404) await load();
      $('listError').textContent = message(error);
    } finally {
      status.disabled = false;
    }
  };
  actions.append(edit, status);
  row.append(actions);
  return row;
}

function render(result) {
  const list = $('list');
  list.replaceChildren();
  $('active').querySelector('span').textContent = result.active;
  $('completed').querySelector('span').textContent = result.completed;
  const total = completed ? result.completed : result.active;
  $('pages').hidden = total <= pageSize;
  $('pages').querySelector('span').textContent = (offset + 1) + '–' + (offset + result.items.length) + ' из ' + total;
  $('prev').disabled = offset === 0;
  $('next').disabled = offset + pageSize >= total;
  let previous;
  for (const item of result.items) {
    const day = completed ? dayKey(new Date(item.completed_at)) : item.visit_date;
    if (previous !== day) list.append(element('h3', dayLabel(day)));
    previous = day;
    list.append(card(item));
  }
  if (!total) {
    const empty = element('div', '', 'empty');
    const filtered = $('query').value.trim();
    empty.append(element('strong', filtered ? 'Ничего не найдено' : completed ? 'Завершённых заявок пока нет' : 'Активных заявок нет'));
    empty.append(filtered ? 'Проверьте запрос или откройте другую вкладку.' :
      completed ? 'Здесь можно будет найти заявку и вернуть её в работу.' : 'Создайте заявку, когда договоритесь о визите.');
    list.append(empty);
  }
}

async function load() {
  if ($('board').hidden) return;
  const id = ++requestId;
  $('prev').disabled = $('next').disabled = true;
  $('listError').textContent = '';
  $('list').setAttribute('aria-busy', 'true');
  try {
    const result = await api('/search', 'POST', { completed, offset, limit: pageSize, query: $('query').value.trim() });
    if (id !== requestId) return;
    if (!result.items.length && offset) {
      offset = 0;
      return load();
    }
    render(result);
  } catch (error) {
    if (id === requestId) $('listError').textContent = message(error);
  } finally {
    if (id === requestId) $('list').setAttribute('aria-busy', 'false');
  }
}

function switchTab(done) {
  clearTimeout(searchTimer);
  completed = done;
  offset = 0;
  login.hidden = true;
  $('nav').hidden = $('board').hidden = false;
  $('active').setAttribute('aria-pressed', String(!done));
  $('completed').setAttribute('aria-pressed', String(done));
  $('list').replaceChildren();
  $('pages').hidden = true;
  load();
}
$('active').onclick = () => switchTab(false);
$('completed').onclick = () => switchTab(true);
$('reload').onclick = load;
$('prev').onclick = () => { offset -= pageSize; load(); window.scrollTo(0, 0); };
$('next').onclick = () => { offset += pageSize; load(); window.scrollTo(0, 0); };
$('query').oninput = () => {
  ++requestId;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => switchTab(completed), 220);
};
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !$('board').hidden) load();
});

function autocomplete(input, list, isTrade) {
  let timer, request = 0, index = -1;
  let suggestedPrice = null;
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-controls', list.id);
  input.setAttribute('aria-autocomplete', 'list');
  list.setAttribute('role', 'listbox');
  function close() {
    clearTimeout(timer);
    request++;
    index = -1;
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  close();
  input.onblur = close;
  input.oninput = () => {
    close();
    if (!isTrade && suggestedPrice !== null) {
      if ($('price').value === suggestedPrice) $('price').value = '';
      suggestedPrice = null;
    }
    const query = input.value.trim();
    if (!query || query.length > 100) return;
    const id = request;
    timer = setTimeout(async () => {
      try {
        const results = await api('/suggest?trade_in=' + isTrade + '&q=' + encodeURIComponent(query));
        if (id !== request) return;
        list.replaceChildren();
        for (const [i, result] of results.entries()) {
          const option = element('button', result.name);
          option.type = 'button';
          option.tabIndex = -1;
          option.id = list.id + '-' + i;
          option.setAttribute('role', 'option');
          if (result.price) option.append(element('strong', money(result.price)));
          option.onmousedown = e => e.preventDefault();
          option.onclick = () => {
            input.value = result.name;
            if (!isTrade) {
              suggestedPrice = Number(result.price) > 0 ? String(Number(result.price)).replace('.', ',') : '';
              $('price').value = suggestedPrice;
            }
            dirty = true;
            close();
            if (!isTrade) $('price').select();
          };
          list.append(option);
        }
        if (!results.length) list.append(element('small', 'Нет в каталоге. Можно оставить своё название.'));
      } catch {
        if (id !== request) return;
        list.replaceChildren(element('small', 'Каталог недоступен. Введите модель вручную.'));
      }
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    }, 170);
  };
  input.onkeydown = event => {
    if (list.hidden) return;
    if (event.key === 'Escape') { event.preventDefault(); close(); return; }
    const options = list.querySelectorAll('button');
    if (!options.length) return;
    if (event.key === 'Enter' && index >= 0) {
      event.preventDefault();
      options[index].click();
    } else if (['ArrowUp', 'ArrowDown'].includes(event.key)) {
      event.preventDefault();
      if (index === -1 && event.key === 'ArrowUp') index = options.length - 1;
      else index = (index + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
      options.forEach((option, i) => option.setAttribute('aria-selected', String(index === i)));
      input.setAttribute('aria-activedescendant', options[index].id);
      options[index].scrollIntoView({ block: 'nearest' });
    }
  };
  editor.addEventListener('reset', () => {
    suggestedPrice = null;
    close();
    list.replaceChildren();
  });
}
autocomplete($('model'), $('models'), false);
autocomplete($('trade'), $('trades'), true);

function updateTrade() {
  $('tradeField').hidden = !$('exchange').checked;
  $('trade').required = $('exchange').checked;
}
$('exchange').onchange = () => {
  updateTrade();
  if ($('exchange').checked) $('trade').focus();
};

function setDay(day) {
  $('day').value = day;
  if (!day) $('time').value = '';
  $('today').setAttribute('aria-pressed', String(day === dayKey()));
  $('tomorrow').setAttribute('aria-pressed', String(day === tomorrow()));
  $('unknown').setAttribute('aria-pressed', String(!day));
}
$('day').onchange = () => setDay($('day').value);
$('time').onchange = () => { if ($('time').value && !$('day').value) setDay(dayKey()); };
function chooseDay(day) {
  if ($('day').value !== day) dirty = true;
  setDay(day);
}
$('today').onclick = () => chooseDay(dayKey());
$('tomorrow').onclick = () => chooseDay(tomorrow());
$('unknown').onclick = () => chooseDay('');

let dirty = false;
editor.oninput = () => { dirty = true; };
function resetForm() {
  editor.reset();
  editor.scrollTop = 0;
  editing = null;
  dirty = false;
  editor.querySelector('.error').textContent = '';
  $('title').textContent = 'Новая заявка';
  $('save').textContent = 'Создать заявку';
  $('cancel').hidden = !mobile.matches;
  updateTrade();
  setDay(dayKey());
}
function canDiscard() {
  return !dirty || window.confirm('Закрыть форму без сохранения изменений?');
}
function openForm(item) {
  if ($('save').disabled || !canDiscard()) return;
  resetForm();
  if (item) {
    editing = { ...item };
    $('title').textContent = 'Изменить заявку';
    $('save').textContent = 'Сохранить изменения';
    $('cancel').hidden = false;
    $('model').value = item.model;
    $('price').value = String(Number(item.price)).replace('.', ',');
    $('visitor').value = item.visitor || '';
    $('phone').value = item.phone;
    $('note').value = item.note || '';
    $('exchange').checked = Boolean(item.trade_in_model);
    $('trade').value = item.trade_in_model || '';
    updateTrade();
    setDay(item.visit_date || '');
    $('time').value = item.visit_time?.slice(0, 5) || '';
  }
  if (mobile.matches) {
    modal.append(editor);
    modal.showModal();
    modal.scrollTop = 0;
  } else {
    editor.scrollIntoView({ block: 'nearest' });
  }
  $('model').focus();
}
$('new').onclick = () => openForm(null);
$('cancel').onclick = () => {
  if ($('save').disabled || !canDiscard()) return;
  modal.close();
  resetForm();
};
modal.oncancel = event => { event.preventDefault(); $('cancel').click(); };
mobile.onchange = () => {
  if (!mobile.matches) {
    modal.close();
    $('side').append(editor);
  } else if (editing || dirty) {
    modal.append(editor);
    modal.showModal();
  }
  $('cancel').hidden = !editing && !mobile.matches;
};
editor.onsubmit = async event => {
  event.preventDefault();
  if ($('save').disabled) return;
  const errorBox = editor.querySelector('.error');
  errorBox.textContent = '';
  const price = $('price').value.replace(/\s/g, '').replace(',', '.');
  const phone = $('phone').value.trim();
  if (!/^\d{1,10}(\.\d{1,2})?$/.test(price) || Number(price) <= 0) {
    errorBox.textContent = 'Укажите цену в рублях, например 89 900';
    return;
  }
  if (!/^(\d{4}|\+?\d{10,15})$/.test(phone.replace(/[\s()\-]/g, ''))) {
    errorBox.textContent = 'Введите полный номер или последние 4 цифры';
    return;
  }
  const data = {
    model: $('model').value.trim(), price, phone,
    trade_in_model: $('exchange').checked ? $('trade').value.trim() : null,
    visitor: $('visitor').value.trim() || null, note: $('note').value.trim() || null,
    visit_date: $('day').value || null, visit_time: $('time').value || null,
  };
  if (!data.model || data.trade_in_model === '') {
    errorBox.textContent = 'Укажите модель устройства';
    return;
  }
  $('save').disabled = true;
  editor.inert = true;
  const current = editing;
  try {
    if (current) {
      await api('/entries/' + current.id, 'PUT', { ...data, version: current.version });
    } else {
      await api('/entries', 'POST', data);
    }
    modal.close();
    resetForm();
    toast(current ? 'Изменения сохранены' : 'Заявка создана');
    if (current) await load();
    else {
      $('query').value = '';
      switchTab(false);
    }
  } catch (error) {
    errorBox.textContent = message(error);
    if (!$('board').hidden) await load();
  } finally {
    editor.inert = false;
    $('save').disabled = false;
  }
};
resetForm();
if (localStorage.getItem(tokenKey)) switchTab(false);
else showLogin();
