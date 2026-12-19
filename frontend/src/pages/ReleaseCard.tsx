import { useState, type ReactNode } from 'react'
import type { OrderApp } from '../lib/installs'
import { serviceIcon } from './admin/releaseGuide'
import { resolveApp } from '../lib/appCatalog'
import { customerRelease } from '../lib/customerRelease'
import './RemoteGuide.css'

export function CopyButton({ text, label = 'Скопировать', className = '' }: { text: string; label?: string; className?: string }) {
  const [done, setDone] = useState(false)
  const [failed, setFailed] = useState(false)
  const copy = async () => {
    try { await navigator.clipboard.writeText(text) } catch {
      const el = document.createElement('textarea')
      el.value = text; el.style.position = 'fixed'; el.style.opacity = '0'
      document.body.appendChild(el); el.select()
      let copied = false
      try { copied = document.execCommand('copy') } catch { /* iOS may restrict clipboard access */ }
      el.remove()
      if (!copied) { setDone(false); setFailed(true); return }
    }
    setFailed(false)
    setDone(true)
    window.setTimeout(() => setDone(false), 1600)
  }
  return (
    <button type="button" onClick={copy} className={`shrink-0 rounded-xl px-3 py-2 text-sm font-medium transition ${done ? 'bg-emerald-100 text-emerald-800' : 'bg-gray-100 text-gray-900 hover:bg-gray-200'} ${className}`}>
      {done ? 'Скопировано' : failed ? 'Не удалось скопировать. Повторить' : label}
    </button>
  )
}

export function AppTile({ app, size = 44 }: { app: OrderApp; size?: number }) {
  const r = resolveApp({ name: app.purchase_name || app.name, bundle_id: app.bundle_id, icon: serviceIcon(app.store_id,app.name) || app.icon_url })
  const [broken, setBroken] = useState(false)
  const style = { width: size, height: size, borderRadius: Math.round(size * 0.24) }
  if (r.icon && !broken) return <img src={r.icon} alt="" width={size} height={size} style={style} className="shrink-0 bg-gray-100 object-cover" onError={() => setBroken(true)} />
  return <span aria-hidden="true" style={{ ...style, background: `hsl(${r.hue} 45% 40%)`, fontSize: Math.round(size * 0.42) }} className="flex shrink-0 items-center justify-center font-bold text-white">{r.letter}</span>
}


function RepeatDownload({original,secondary}:{original:string;secondary:boolean}) {
  return <details className="rx-redownload" data-secondary={secondary}>
    <summary>Как скачать повторно</summary>
    <p>1. Скопируйте точное название. Этот способ подойдёт, если вы уже скачивали этот выпуск со своего аккаунта.</p>
    <CopyButton text={original} label={'Скопировать «'+original+'»'} className="rx-copy"/>
    <p>2. В App Store нажмите фото → «Приложения и история покупок» → «Мои приложения» → «Не на этом iPhone» или «Не на этом iPad».</p>
    <p>3. Вставьте название в поиск и нажмите облако со стрелкой. Если облака нет, повторная загрузка может быть недоступна.</p>
    <a href="https://support.apple.com/ru-ru/108105" target="_blank" rel="noreferrer">Не нашли приложение? Помощь Apple ↗</a>
  </details>
}

// Shared with the read-only staff preview. Only a live order supplies the status button.
export function ReleaseCard({app,children}:{app:OrderApp;children?:ReactNode}) {
  const {direct,alternative,method,original,review,info,service,checked}=customerRelease(app)
  const web=alternative?.kind==='web'
  return <div className="rx-card" data-app={app.key}>
    <div className="rx-title"><AppTile app={app} size={54}/><div>
      <b>{service || original}</b>
      {service && <small>В App Store · {original}</small>}
      <small>{method}{app.store_id ? ' · ID '+app.store_id : ''}</small>
    </div></div>
    {checked && <small>Подпись проверил сотрудник TakeSmart. Сверьте разработчика с издателем до входа в приложение.</small>}
    {review && <div className="rx-alert">Принадлежность выпуска сервису не подтверждена. Сначала сверьте название, ID и разработчика с издателем.</div>}
    {app.status!=='installed' && <>
      {direct ? <>
        <a className="rx-open" href={direct} rel="noreferrer">Скачать в App Store ↗</a>
        <small>Проверьте разработчика и нажмите «Загрузить». Затем вернитесь на эту страницу.</small>
        <details><summary>Ссылка не открывается</summary>
          <p>Найдите это название в App Store и сверьте разработчика. Доступность зависит от региона и устройства.</p>
          <CopyButton text={original} label={'Скопировать «'+original+'»'} className="rx-copy"/>
          {info?.official && <div><a href={info.official} rel="noreferrer" target="_blank">Сайт издателя ↗</a></div>}
        </details>
      </> : <>
        {alternative ? <div className="rx-option" data-route={alternative.kind}>
          <p>{alternative.instruction}{web && ' В Safari нажмите «Поделиться» → «На экран Домой». Это ярлык веб-версии.'}</p>
          <a className={web?'rx-open rx-web':'rx-open'} href={alternative.url} rel="noreferrer" target="_blank">{alternative.button} ↗</a>
          <small>{new URL(alternative.url).hostname} · {web?'Установка приложения не требуется':'Условия определяет издатель'}</small>
        </div> : <p>Прямой ссылки на этот выпуск нет. Проверьте, предлагает ли App Store повторную загрузку.</p>}
        <RepeatDownload original={original} secondary={!!alternative}/>
        {!alternative && info?.official && <a className="rx-open rx-web" href={info.official} target="_blank" rel="noreferrer">Сайт издателя ↗</a>}
      </>}
    </>}
    {children}
  </div>
}
