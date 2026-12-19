import { useEffect, useRef, useState } from 'react'
import type { CatalogApp, InstallAccount } from '../../lib/installs'
import { checkMac, installRequest, jobFor, matchesOwner, progressText, type Mac } from './cable'
import { readError, type Api } from './installsApi'

type Props = { api: Api; app: CatalogApp; accounts: InstallAccount[]; review: boolean }
type Pending = { before: Mac; at: number }
const active = new Map<string,Pending>()

export function CableInstall({ api, app, accounts, review }: Props) {
  const [macs,setMacs] = useState<Mac[]>()
  const [choice,setChoice] = useState('')
  const [verified,setVerified] = useState('')
  const [pending,setPending] = useState(()=>active.get(app.id))
  const [submitting,setSubmitting] = useState(false)
  const [error,setError] = useState('')
  const [offline,setOffline] = useState(false)
  const sending = useRef(false)
  const owner = accounts.find(a=>a.id === app.account_id)!
  const available = macs?.filter(m=>m.is_active && m.online) || []
  const mac = pending ? macs?.find(m=>m.id===pending.before.id) :
    choice ? available.find(m=>m.id===choice) : available.find(m=>matchesOwner(m,owner)) || available[0]
  const device = mac?.state.device
  const target = mac?.id + '/' + device?.udid
  const block = !macs ? 'Проверяем подключение…' : checkMac(mac,accounts,app)
  const job = mac && pending && jobFor(mac,app,pending.before.state.console?.session)
  const notice = mac?.state.console?.notice
  const failed = pending && !job && notice?.tone==='error' && notice.t !== pending.before.state.console?.notice?.t
  const done = !!job && ['installed','failed','not_owned','skipped'].includes(job.status)
  const timedOut = pending && !job && Date.now()-pending.at > 100000
  const finished = !!(done || failed || timedOut)
  useEffect(()=>{
    if (finished) { active.delete(app.id); return }
    let stopped = false
    let timer = 0
    const refresh = async () => {
      try {
        const res = await api('/stations')
        if (!res.ok) throw new Error()
        const list: Mac[] = await res.json()
        if (!stopped) { setMacs(list); setOffline(false) }
      } catch { if (!stopped) setOffline(true) }
      if (!stopped) timer = window.setTimeout(refresh,pending ? 2000 : 4000)
    }
    void refresh()
    return ()=>{ stopped = true; window.clearTimeout(timer) }
  },[api,pending,app.id,finished])
  async function start() {
    if (sending.current || !mac || block || pending || offline || (review && verified!==target)) return
    sending.current = true
    setSubmitting(true)
    setError('')
    let sent: Pending | undefined
    try {
      const res = await api('/stations')
      if (!res.ok) throw new Error()
      const latest: Mac[] = await res.json()
      const fresh = latest.find(m=>m.id===mac.id)
      setMacs(latest)
      if (!fresh || checkMac(fresh,accounts,app) || fresh.state.device?.udid!==device?.udid) {
        setError('Подключение изменилось. Проверь Mac и iPhone ещё раз.')
        setVerified('')
        return
      }
      sent = {before:fresh,at:Date.now()}
      active.set(app.id,sent)
      const response = await api('/stations/'+mac.id+'/commands',{
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(installRequest(app)),
      })
      if (!response.ok) { active.delete(app.id); setError(await readError(response)); return }
      setPending(sent)
    } catch {
      if (sent) setPending(sent)
      setError(sent ? 'Не получили ответ. Проверь журнал Mac перед повтором.' : 'Не удалось проверить подключение.')
    } finally { sending.current = false; setSubmitting(false) }
  }
  return <div className="ss-cable">
    {pending ? <div role="status">
      <b>{job ? progressText(job) : failed ? notice.message : timedOut ? 'Подтверждения нет. Проверь журнал на Mac.' : 'Ждём ответа от Mac…'}</b>
      {!finished && <small>Оставь iPhone подключённым. Закрытие окна не отменит запрос.</small>}
    </div> : <>
      {available.length>1 && <select aria-label="Выбрать Mac" className="ts-alt" value={mac?.id || ''} onChange={e=>setChoice(e.target.value)} disabled={submitting}>
        {!mac && <option value="">Выбери Mac</option>}
        {available.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
      </select>}
      <b>{mac?.name || 'Установка через Mac'}</b>
      {block ? <p role="status">{block}</p> : <>
        <span>{device?.name || device?.model || 'iPhone'} · {owner.label}</span>
        {review && <label className="ss-verify"><input type="checkbox" checked={verified===target} onChange={e=>setVerified(e.target.checked ? target : '')}/>Я сверил ID и разработчика с данными издателя</label>}
        <button className="ts-main" disabled={submitting || offline || (review && verified!==target)} onClick={start}>{submitting ? 'Отправляем…' : 'Установить на iPhone'}</button>
        <small>Только для устройства с правом на эту покупку. Доступность проверит Apple при загрузке.{mac?.state.console?.auto_logout && ' После установки помощник выйдет из Apple ID.'}</small>
      </>}
      {block && <a className="ts-link" href="http://127.0.0.1:8765/" target="_blank" rel="noreferrer">Открыть помощник на этом Mac</a>}
    </>}
    {offline && <p role="alert">Нет связи с сервером. Повторяем проверку…</p>}
    {error && <p role="alert">{error}</p>}
  </div>
}
