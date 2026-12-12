import test from 'node:test'
import assert from 'node:assert/strict'
import { parseArchive } from '../src/pages/admin/purchaseArchive.ts'

test('preserves historical names and distinct IDs, discards Mac and keeps latest duplicate', () => {
  const result = parseArchive([
    '\ufeffСберБанк Онлайн — с Салютом: 492224193 iOS App 14.07.2019',
    'Desktop: 123 Mac App 01.01.2019',
    'New: Example: 123 iOS App 02.01.2020',
    'Older: 123 iOS App 31.12.2019',
    'New: Example: 124 iOS App 02.01.2020',
  ].join('\r\n'))
  assert.equal(result.mac, 1)
  assert.deepEqual(result.apps.map(a => a.store_id), [492224193, 123, 124])
  assert.equal(result.apps[1].name, 'New: Example')
  assert.equal(result.apps[0].date, '14.07.2019')
})

test('rejects the whole file for an invalid row or an unsafe ID', () => {
  for (const row of ['bad', 'Title: 0 iOS App 01.01.2022', 'Title: 9007199254740993 iOS App 01.01.2022'])
    assert.throws(() => parseArchive('Example: 456 iOS App 15.03.2021\n' + row))
  assert.throws(() => parseArchive('Only desktop: 789 Mac App 15.03.2021'))
})
