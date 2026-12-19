import { useState } from 'react'
import type { CatalogApp } from '../../lib/installs'
import { toast } from '../../lib/toast'
import { AdminIcon } from './AdminIcons'
import { readError, type Api } from './installsApi'
import { AppIcon, Modal } from './installsUi'
import type { Item } from './purchaseModel'

type Action = 'confirmed' | 'hidden' | 'reset'
type Props = { item: Item; api: Api; close: () => void; saved: (row: CatalogApp) => void; edit?: () => void }

export function PublisherReview({ item, api, close, saved, edit }: Props) {
  const { app, name, info, view, confirmed, hidden } = item
  const previous = app.publisher_review
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const { account_id, store_id, name: original, bundle_id, staff_label, title } = app

  async function save(action: Action) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const res = await api('/catalog/' + app.id + '/review', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action, previous_at: previous?.at ?? null, label: name,
          account_id, store_id, name: original, bundle_id, staff_label: staff_label ?? null, title: title ?? null,
        }),
      })
      if (!res.ok) { setError(await readError(res)); return }
      const row: CatalogApp = await res.json()
      if (row.id !== app.id || row.account_id !== account_id || row.store_id !== store_id ||
          (row.publisher_review?.status ?? 'reset') !== action) {
        setError('Не удалось проверить ответ. Обнови страницу.')
        return
      }
      saved(row)
      toast(action === 'confirmed' ? 'Проверка сохранена' : action === 'hidden' ? 'Приложение перенесено в «Скрытые»' :
        hidden ? 'Приложение возвращено на проверку' : 'Подтверждение снято', 'success')
    } catch {
      setError('Нет ответа от сервера. Обнови страницу и проверь отметку.')
    } finally { setBusy(false) }
  }

  const official = info?.service === name ? info.official : undefined
  return <Modal title={hidden ? 'Скрыто из подбора' : confirmed ? 'Проверено сотрудником' : 'Проверка названия'} onClose={() => { if (!busy) close() }}>
    <div className="ss-form">
      <div className="rd-identity">
        <AppIcon app={view} size={48}/>
        <div><small>В каталоге</small><b>{name}</b></div>
        {edit && !hidden && <button className="ss-pencil" disabled={busy} aria-label="Изменить название" onClick={edit}><AdminIcon name="edit"/></button>}
      </div>
      <div className="rd-original">
        <small>В истории покупок</small><b>{original}</b>
        <small>App Store ID</small><strong>{store_id || 'Нет данных'}</strong>
        {bundle_id && !bundle_id.startsWith('archive:') && <><small>Bundle ID</small><span>{bundle_id}</span></>}
      </div>
      {(confirmed || hidden) && previous ? <>
        <p>{hidden ? 'Карточка скрыта только в подборе для QR. История покупок сохранена.' : 'Эта отметка действует для всей команды. Доступность в App Store проверяется отдельно.'}</p>
        <small>{previous.by} · {new Date(previous.at).toLocaleString('ru-RU', {timeZone:'Europe/Moscow'})} МСК</small>
        <button className="ts-alt" disabled={busy} onClick={() => save('reset')}>{hidden ? 'Вернуть в подбор' : 'Снять подтверждение'}</button>
      </> : <>
        <p>Пока это предположение. Сверь название, разработчика и App Store ID с данными на сайте издателя или уточни их у его поддержки.</p>
        {official && <a className="ts-alt" href={official} target="_blank" rel="noreferrer">Сайт издателя <AdminIcon name="external"/></a>}
        {store_id ? <button className="ts-main" disabled={busy} onClick={() => save('confirmed')}>Я сверил, всё совпадает</button> :
          <small>Без App Store ID подтвердить совпадение нельзя. Обнови историю покупок.</small>}
        <button className="ts-alt" disabled={busy} onClick={() => save('hidden')}>Убрать из подбора</button>
        <small>Вернуть карточку можно в «Скрытых». Закрой окно, чтобы отложить проверку.</small>
      </>}
      {error && <p role="alert">{error}</p>}
    </div>
  </Modal>
}
