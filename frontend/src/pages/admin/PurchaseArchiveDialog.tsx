import { useState } from 'react'
import { resolveApp } from '../../lib/appCatalog'
import type { CatalogApp, InstallAccount } from '../../lib/installs'
import { toast } from '../../lib/toast'
import { INPUT, AppIcon, Modal } from './installsUi'
import { call, type Api } from './installsApi'
import { bankKeywords, normalizeAppQuery } from './installSearch'
import { parseArchive } from './purchaseArchive'

export function PurchaseArchiveDialog({ accounts, catalog, api, close, saved }: {
  accounts: InstallAccount[]; catalog: CatalogApp[]; api: Api
  close: () => void; saved: (id: string) => Promise<void>
}) {
  const [data, setData] = useState<(ReturnType<typeof parseArchive> & { filename: string; account: InstallAccount }) | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState(new Set<number>())
  const known = new Set(catalog.filter(a => a.account_id === data?.account.id && a.in_history !== false).map(a => a.store_id))
  const missing = data?.apps.filter(a => !known.has(a.store_id)) || []
  const chosen = missing.filter(a => selected.has(a.store_id))
  const needle = normalizeAppQuery(q)
  const visible = missing.filter(a => normalizeAppQuery(a.name + ' ' + bankKeywords(a.store_id)).includes(needle) || String(a.store_id).includes(needle))
  const all = visible.every(a => selected.has(a.store_id))
  const read = async (file: File) => {
    setData(null); setError(''); setQ(''); setSelected(new Set()); setBusy(true)
    try {
      const owners = accounts.filter(a => ('AppsListAccount_' + a.apple_id + '.txt').toLowerCase() === file.name.toLowerCase())
      if (owners.length !== 1 || !owners[0].is_active) throw new Error('Имя файла должно совпадать с одним активным Apple ID в настройках. Выберите исходный файл аккаунта.')
      if (file.size > 2_000_000) throw new Error('Файл больше 2 МБ. Выберите текстовый список покупок.')
      const parsed = parseArchive(await file.text())
      setData({ ...parsed, filename: file.name, account: owners[0] })
    } catch (e) { setError(e instanceof Error ? e.message : 'Не удалось прочитать список.') }
    finally { setBusy(false) }
  }
  const save = async () => {
    if (!data || !chosen.length || busy) return
    setBusy(true)
    try {
      const result = await call<{ created: number }>(api, '/accounts/' + data.account.id + '/archive', {
        method: 'POST', body: { filename: data.filename, apps: chosen.map(({ name, store_id }) => ({ name, store_id })) },
      })
      if (!result) return
      toast('Добавлено в закрытый каталог · ' + result.created, 'success')
      await saved(data.account.id)
    } finally { setBusy(false) }
  }
  return <Modal title="Покупки из IPA Downloader" onClose={() => { if (!busy) close() }}>
    <div className="space-y-4 text-sm text-slate-300">
      <p>В папке IPA Downloader откройте <b>Files</b> и выберите <b className="break-all">AppsListAccount_…txt</b>. Сверим покупки по App Store ID на этом устройстве.</p>
      <p className="rounded-xl bg-white/5 p-3">Файл содержит названия и ID приложений. Сами файлы .ipa сюда не загружаются. Возможность повторной загрузки проверяется на iPhone в App Store.</p>
      <label className="ts-alt relative cursor-pointer overflow-hidden focus-within:ring-2 focus-within:ring-yellow-400">
        {data ? 'Выбрать другой файл' : 'Выбрать файл покупок'}
        <input type="file" accept=".txt" aria-label="Файл покупок" disabled={busy} data-archive-file className="absolute inset-0 w-full cursor-pointer opacity-0"
          onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void read(file) }} />
      </label>
      {error && <p role="alert" className="text-red-300">{error}</p>}
      {data && <>
        <div className="rounded-xl border border-white/10 bg-white/5 p-3" data-archive-summary>
          <b className="break-all text-white">{data.account.label} · {data.account.apple_id}</b>
          <p className="mt-1">{data.apps.length} iOS · уже есть {data.apps.length - missing.length} · пропущено Mac {data.mac}</p>
          <p className="mt-1 font-semibold text-yellow-300">{missing.length ? 'Можно добавить · ' + missing.length : 'Все приложения iOS уже в каталоге аккаунта'}</p>
        </div>
        {!!missing.length && <>
          <input type="search" placeholder="Название или ID" aria-label="Поиск в файле" className={INPUT} value={q} onChange={e => setQ(e.target.value)} />
          <button type="button" className="text-yellow-300" data-archive-select disabled={!visible.length} onClick={() => {
            const next = new Set(selected)
            for (const item of visible) { if (all) next.delete(item.store_id); else next.add(item.store_id) }
            setSelected(next)
          }}>{!visible.length ? 'Совпадений нет' : (all ? 'Снять выбор' : 'Выбрать все') + ' · ' + visible.length}</button>
          <div className="max-h-[29vh] divide-y divide-white/10 overflow-y-auto">
            {visible.map(item => <label key={item.store_id} className="flex cursor-pointer items-center gap-3 py-2 pr-2">
              <AppIcon app={resolveApp({ name: item.name, bundle_id: '' })} size={36} />
              <span className="min-w-0 flex-1 break-words text-white">{item.name}<small className="block text-slate-400">ID {item.store_id} · {item.date}</small></span>
              <input type="checkbox" className="h-5 w-5 accent-yellow-400" checked={selected.has(item.store_id)} onChange={e => {
                const next = new Set(selected)
                if (e.target.checked) next.add(item.store_id); else next.delete(item.store_id)
                setSelected(next)
              }} />
            </label>)}
          </div>
          <p>Сотрудники увидят выбранные приложения. На сайт они не попадут. Доступность повторной загрузки проверьте на iPhone.</p>
          <button type="button" disabled={!chosen.length || busy} onClick={save} className="ts-main w-full" data-archive-save>{busy ? 'Сохраняем…' : 'Добавить в админку · ' + chosen.length}</button>
        </>}
      </>}
    </div>
  </Modal>
}
