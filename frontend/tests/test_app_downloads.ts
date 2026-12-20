import { strict as assert } from 'node:assert'
import test from 'node:test'
import { ADMIN_NAV, isAdminSection } from '../src/pages/admin/adminNav'
import { emptyChoice, filterApps, money, prepareInquiry, summarize, toggleBundle, type Catalog } from '../src/lib/appDownloads'

const banks = { id: 'banks', app_ids: ['alpha', 'sber'], name: 'Банки', published: true, price: 800 }
const other = { ...banks, id: 'other', app_ids: ['sber', 'vk'] }
const catalog: Catalog = {
  unit_price: 500,
  apps: [
    { id: 'sber', name: 'СберБанк', category: 'Банки', aliases: 'sber' },
    { id: 'alpha', name: 'Альфа-Банк', category: 'Банки', aliases: 'alfa' },
    { id: 'vk', name: 'ВКонтакте', category: 'Общение', aliases: 'вк vk' },
    { id: 't', name: 'Т-Банк', category: 'Банки', aliases: 'тинькофф' },
  ],
  bundles: [banks, other],
}

test('No automatic discounts for individual apps', () => {
  assert.equal(summarize(catalog, { singles: catalog.apps.map(a => a.id), packs: [] }).total, 2000)
  assert.equal(summarize(catalog, emptyChoice).count, 0)
})

test('A selected bundle replaces duplicate singles and cannot overlap another', () => {
  const selected = toggleBundle(catalog, { singles: ['alpha', 'vk'], packs: [] }, banks)
  assert.deepEqual(selected, { singles: ['vk'], packs: ['banks'] })
  assert.deepEqual(toggleBundle(catalog, selected, other), selected)
  const sum = summarize(catalog, selected)
  assert.deepEqual([sum.count, sum.total, sum.saved], [3, 1300, 200])
  const inquiry = prepareInquiry(catalog, sum)
  assert.equal(new URL(inquiry.href).searchParams.get('text'), inquiry.text)
  assert.equal(inquiry.text.split('Альфа-Банк').length, 2)
  assert.deepEqual(toggleBundle(catalog, selected, banks), { singles: ['vk'], packs: [] })
  assert.deepEqual(toggleBundle(catalog, emptyChoice, { ...banks, published: false }), emptyChoice)
})

test('Search recognises aliases, punctuation and category filters without changing the source', () => {
  for (const [term, id] of [['вк', 'vk'], ['ТИНЬКОФФ', 't'], ['альфа банк', 'alpha']]) {
    assert.equal(filterApps(catalog.apps, 'Все', term)[0].id, id)
  }
  assert.equal(filterApps(catalog.apps, 'Банки', 'вк').length, 0)
  assert.equal(filterApps(catalog.apps, 'Банки', '', true)[0].id, 'alpha')
  assert.equal(catalog.apps[0].id, 'sber')
})

test('Staff navigation exposes bundles and retires both former routes', () => {
  const ids = ADMIN_NAV.flatMap(g => g.items.map(i => i.id))
  for (const id of ['visits', 'installs']) assert.equal(isAdminSection(id), false)
  for (const id of ['orders', 'bundles', 'analytics', 'avito']) assert.ok(ids.some(key => key === id))
})

test('Promo affects the whole inquiry including a bundle and a single, but not a changed subtotal', () => {
  const cart = summarize(catalog, { singles: ['vk'], packs: ['banks'] })
  const promo = { code: 'БАНК10', subtotal: 1300, discount: 130, total: 1170 }
  const inquiry = prepareInquiry(catalog, cart, promo)
  assert.equal(new URL(inquiry.href).searchParams.get('text'), inquiry.text)
  assert.ok(inquiry.text.includes('Промокод БАНК10 · −' + money(130)))
  assert.ok(inquiry.text.includes('Итого ' + money(1170)))
  const smaller = summarize(catalog, { singles: [], packs: ['banks'] })
  assert.deepEqual(prepareInquiry(catalog, smaller, promo), prepareInquiry(catalog, smaller))
  assert.ok(prepareInquiry(catalog, smaller, { ...promo, subtotal: 800, discount: 800, total: 0 }).text.includes('Итого ' + money(0)))
})
