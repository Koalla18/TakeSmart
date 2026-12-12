'use strict';

const $ = id => document.getElementById(id);
const editor = $('editor');
if (location.pathname.endsWith('/embedded')) document.body.classList.add('embedded');
const login = $('login');
const modal = $('modal');
const scroller = editor.querySelector('.form-scroll');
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
  selectedDay = '';
  marked.clear();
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
const amount = id => $(id).value.replace(/\s/g, '').replace(',', '.');
const validAmount = value => /^\d{1,10}(\.\d{1,2})?$/.test(value);
const formatted = value => Number(value).toLocaleString('ru-RU', { maximumFractionDigits: 2 });

function difference(price, estimate) {
  const cents = Math.round(Number(price) * 100) - Math.round(Number(estimate) * 100);
  return {
    label: cents < 0 ? 'В пользу клиента' : cents > 0 ? 'К доплате' : 'Без доплаты',
    value: money(Math.abs(cents) / 100),
  };
}

function updateBalance() {
  const price = amount('price');
  const estimate = amount('estimate');
  const box = $('balance');
  box.hidden = !validAmount(price) || Number(price) <= 0;
  if (box.hidden) return;
  const exchanging = $('exchange').checked;
  const pending = exchanging && (!validAmount(estimate) || !$('trade').value.trim());
  const result = pending ? { label: 'Доплата', value: 'После оценки' } :
    exchanging ? difference(price, estimate) : { label: 'Стоимость', value: money(price) };
  box.classList.toggle('pending', pending);
  box.querySelector('span').textContent = result.label;
  box.querySelector('strong').textContent = result.value;
}

for (const id of ['price', 'estimate']) {
  $(id).onblur = () => {
    if (validAmount(amount(id))) $(id).value = formatted(amount(id));
  };
}

function rangeLabel(offer) {
  if (offer.min_price == null || offer.max_price == null) return '';
  if (Number(offer.min_price) === Number(offer.max_price)) return money(offer.min_price);
  return formatted(offer.min_price) + '–' + money(offer.max_price);
}

function fitModel() {
  const field = $('model');
  if (!field.clientWidth) return;
  field.style.height = 'auto';
  field.style.height = (field.scrollHeight + 2) + 'px';
}
window.addEventListener('resize', fitModel);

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

let selectedDay = '';
let month = dayKey().slice(0, 7) + '-01';
let marked = new Set();

function monthDate() {
  return new Date(month + 'T12:00:00Z');
}

function selectDate(key) {
  selectedDay = key;
  if (key) month = key.slice(0, 7) + '-01';
  $('toggleDates').setAttribute('aria-expanded', 'false');
  $('calendar').classList.remove('open');
  switchTab(completed);
}

function drawCalendar() {
  const date = monthDate();
  const caption = date.toLocaleDateString('ru-RU', { month: 'long', timeZone: zone });
  $('month').textContent = caption[0].toUpperCase() + caption.slice(1) + ' ' + date.getUTCFullYear();
  const start = (date.getUTCDay() + 6) % 7;
  const today = dayKey();
  const grid = $('days');
  grid.replaceChildren();
  const last = new Date(date);
  last.setUTCMonth(last.getUTCMonth() + 1, 0);
  const cells = Math.ceil((start + last.getUTCDate()) / 7) * 7;
  date.setUTCDate(1 - start);
  for (let i = 0; i < cells; i++) {
    const key = date.toISOString().slice(0, 10);
    const day = element('button', String(date.getUTCDate()));
    const hasVisits = marked.has(key);
    day.setAttribute('aria-label', dayLabel(key) + (hasVisits ? ', есть визиты' : ''));
    day.setAttribute('aria-pressed', String(key === selectedDay));
    if (key === today) day.setAttribute('aria-current', 'date');
    if (hasVisits) day.classList.add('marked');
    if (key.slice(0, 7) !== month.slice(0, 7)) day.classList.add('outside');
    day.onclick = () => selectDate(selectedDay === key ? '' : key);
    grid.append(day);
    date.setUTCDate(date.getUTCDate() + 1);
  }
  $('allDays').setAttribute('aria-pressed', String(!selectedDay));
  $('filterToday').setAttribute('aria-pressed', String(selectedDay === today));
  $('filterTomorrow').setAttribute('aria-pressed', String(selectedDay === tomorrow()));
  $('clearDay').hidden = !selectedDay;
  $('clearDay').textContent = selectedDay ? 'Визит · ' + dayLabel(selectedDay) + '  ×' : '';
}

function changeMonth(step) {
  const date = monthDate();
  date.setUTCMonth(date.getUTCMonth() + step);
  month = date.toISOString().slice(0, 10);
  marked.clear();
  drawCalendar();
  load();
}
$('prevMonth').onclick = () => changeMonth(-1);
$('nextMonth').onclick = () => changeMonth(1);
$('allDays').onclick = $('clearDay').onclick = () => selectDate('');
$('filterToday').onclick = () => selectDate(dayKey());
$('filterTomorrow').onclick = () => selectDate(tomorrow());
$('toggleDates').onclick = () => {
  const open = $('calendar').classList.toggle('open');
  $('toggleDates').setAttribute('aria-expanded', String(open));
};

function card(item) {
  const row = document.createElement('article');
  const done = Boolean(item.completed_at);
  const time = item.visit_time?.slice(0, 5);
  const schedule = element('div', '', 'schedule');
  if (done) {
    const finished = new Date(item.completed_at).toLocaleTimeString('ru-RU', { timeZone: zone, hour: '2-digit', minute: '2-digit' });
    schedule.append(element('b', finished, 'done'), element('small', 'Выполнена'));
  } else {
    schedule.append(element('b', time || '– – : – –'));
    if (!time) schedule.append(element('small', 'Уточнить'));
  }
  const details = element('div', '', 'details');
  const contact = element('div', '', 'contact');
  if (item.visitor) contact.append(element('strong', item.visitor));
  if (item.phone.length === 4) {
    contact.append(element('span', '••• ' + item.phone));
  } else {
    const phone = element('a', item.phone);
    phone.href = 'tel:' + (item.phone.length === 11 && item.phone.startsWith('7') ? '+' : '') + item.phone;
    contact.append(phone);
  }
  details.append(contact, element('div', item.model, 'product'));
  if (done) details.append(element('small', 'Визит · ' + dayLabel(item.visit_date) + (time ? ', ' + time : '')));
  const price = element('div', '', 'money');
  price.append(element('strong', money(item.price)));
  if (item.trade_in_model) {
    const estimate = item.trade_in_estimate;
    const tradeText = 'Трейд-ин · ' + item.trade_in_model;
    details.append(element('div', tradeText + (estimate == null ? ' · оценка уточняется' : ' ≈ ' + money(estimate)), 'trade'));
    if (estimate != null) {
      const delta = difference(item.price, estimate);
      price.append(element('small', delta.label + ' ' + delta.value));
    }
  }
  if (item.note) details.append(element('p', item.note, 'note'));
  row.append(schedule, details, price);
  const actions = element('div', '', 'actions');
  const edit = element('button', 'Изменить', 'edit');
  edit.onclick = () => openForm(item);
  const status = element('button', item.completed_at ? 'В активные' : '✓ Выполнена', 'status');
  status.onclick = async () => {
    status.disabled = true;
    try {
      const updated = await api('/entries/' + item.id + '/status', 'PATCH', {
        version: item.version, completed: !item.completed_at,
      });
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
  marked = new Set(result.days || []);
  drawCalendar();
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
    const filtered = $('query').value.trim() || selectedDay;
    empty.append($('emptyArt').content.cloneNode(true));
    empty.append(element('strong', filtered ? 'Нет заявок по этому фильтру' :
      completed ? 'Завершённых заявок пока нет' : 'Пока нет активных заявок'));
    empty.append(element('p', filtered ? 'Выберите другую дату или измените запрос.' :
      completed ? 'Здесь появятся заявки, которые вы отметите выполненными.' :
      'Когда договоритесь с клиентом, добавьте его визит в расписание.'));
    if (filtered) {
      const reset = element('button', 'Сбросить фильтры');
      reset.onclick = () => { $('query').value = ''; selectDate(''); };
      empty.append(reset);
    }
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
    const result = await api('/search', 'POST', {
      completed, offset, limit: pageSize, query: $('query').value.trim(),
      visit_date: selectedDay || null, calendar_month: month,
    });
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
  drawCalendar();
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
    if (isTrade) {
      $('range').hidden = true;
      // При смене устройства нельзя переносить на него оценку предыдущего.
      if ($('estimate').value) $('estimate').value = '';
    } else {
      fitModel();
    }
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
          const hint = isTrade ? rangeLabel(result) : result.price ? money(result.price) : '';
          if (hint) option.append(element('strong', hint));
          option.onmousedown = e => e.preventDefault();
          option.onclick = () => {
            if (isTrade && input.value.trim() !== result.name) $('estimate').value = '';
            input.value = result.name;
            if (!isTrade) {
              suggestedPrice = Number(result.price) > 0 ? formatted(result.price) : '';
              $('price').value = suggestedPrice;
            }
            dirty = true;
            close();
            if (isTrade) {
              $('range').hidden = !hint;
              $('range').textContent = hint ? 'По справочнику · ' + hint : '';
              $('estimate').focus();
            } else {
              fitModel();
              $('price').select();
            }
            updateBalance();
          };
          list.append(option);
        }
        if (!results.length) list.append(element('small', 'Нет в каталоге. Можно оставить своё название.'));
      } catch {
        if (id !== request) return;
        list.replaceChildren(element('small', 'Каталог недоступен. Введите модель вручную.'));
      }
      list.hidden = false;
      const room = scroller.getBoundingClientRect().bottom - input.getBoundingClientRect().bottom;
      if (room < Math.min(list.scrollHeight + 10, 186)) {
        input.scrollIntoView({ block: 'start', behavior: 'instant' });
      }
      input.setAttribute('aria-expanded', 'true');
    }, 170);
  };
  input.onkeydown = event => {
    if (!isTrade && event.key === 'Enter' && (list.hidden || index < 0)) {
      event.preventDefault();
      close();
      $('price').focus();
      return;
    }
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
  updateBalance();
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

for (const button of document.querySelectorAll('[data-minutes]')) {
  button.onclick = () => {
    const next = new Date(Date.now() + Number(button.dataset.minutes) * 60000);
    setDay(dayKey(next));
    $('time').value = next.toLocaleTimeString('en-GB', { timeZone: zone, hour: '2-digit', minute: '2-digit' });
    dirty = true;
  };
}

let dirty = false;
editor.oninput = () => {
  dirty = true;
  editor.querySelector('.error').textContent = '';
  updateBalance();
};
function resetForm() {
  editor.reset();
  scroller.scrollTop = 0;
  $('range').hidden = true;
  $('model').style.height = '';
  editing = null;
  dirty = false;
  editor.querySelector('.error').textContent = '';
  $('title').textContent = 'Новая заявка';
  $('save').textContent = 'Создать заявку';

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

    $('model').value = item.model;
    $('price').value = formatted(item.price);
    $('visitor').value = item.visitor || '';
    $('phone').value = item.phone;
    $('note').value = item.note || '';
    $('exchange').checked = Boolean(item.trade_in_model);
    $('trade').value = item.trade_in_model || '';
    if (item.trade_in_estimate != null) $('estimate').value = formatted(item.trade_in_estimate);
    updateTrade();
    setDay(item.visit_date || '');
    $('time').value = item.visit_time?.slice(0, 5) || '';
  }
  if (!item && selectedDay) setDay(selectedDay);
  modal.showModal();
  scroller.scrollTop = 0;
  fitModel();
  if (window.matchMedia('(pointer: fine)').matches) $('model').focus({ preventScroll: true });
  if (item) $('model').setSelectionRange(0, 0);
}
$('new').onclick = () => openForm(null);
$('discard').onclick = $('cancel').onclick = () => {
  if ($('save').disabled || !canDiscard()) return;
  modal.close();
  resetForm();
};
modal.oncancel = event => { event.preventDefault(); $('cancel').click(); };
editor.onsubmit = async event => {
  event.preventDefault();
  if ($('save').disabled) return;
  const errorBox = editor.querySelector('.error');
  errorBox.textContent = '';
  const price = amount('price');
  const estimate = $('exchange').checked ? amount('estimate') : '';
  const phone = $('phone').value.trim();
  if (estimate && !validAmount(estimate)) {
    errorBox.textContent = 'Укажите оценку в рублях или оставьте поле пустым';
    $('estimate').focus();
    return;
  }
  if (!validAmount(price) || Number(price) <= 0) {
    errorBox.textContent = 'Укажите цену в рублях, например 89 900';
    return;
  }
  if (!/^(\d{4}|\+?\d{10,15})$/.test(phone.replace(/[\s()\-]/g, ''))) {
    errorBox.textContent = 'Введите полный номер или последние 4 цифры';
    return;
  }
  const data = {
    model: $('model').value.trim().replace(/\s+/g, ' '), price, phone,
    trade_in_estimate: estimate || null,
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
      if (selectedDay !== data.visit_date) selectedDay = '';
      month = (data.visit_date || dayKey()).slice(0, 7) + '-01';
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
