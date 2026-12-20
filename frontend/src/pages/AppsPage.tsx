import { useEffect, useRef, useState } from 'react'
import { BundleCover } from '../components/BundleCover'
import { Container } from '../components/ui/Layout'
import {
  ArrowRightIcon, CheckIcon, ChevronDownIcon, CloseIcon, GridIcon,
  PlusIcon, SearchIcon, SparklesIcon, TelegramIcon,
} from '../components/ui/Icons'
import {
  catalogUrl, emptyChoice, filterApps, iconUrl, itemsIn, money, prepareInquiry, summarize, toggleBundle, toggleId,
  draftMatches, promoPattern, type AppDraft, type Catalog, type Choice, type Summary, type PromoQuote,
} from '../lib/appDownloads'
import './AppsPage.css'

const pageSize = 24

function PhoneArtwork() {
  return (
    <div className="downloads-art" aria-hidden="true">
      <div className="downloads-phone">
        <div className="downloads-screen">
          <div className="downloads-island" />
          <div className="downloads-home">
            {['app_2gis', 'max1', 'au', 'ozon_fresh', 'sirius_ks', 'wildberries', 'slicingdices', 'pobeda', 'vk_video_nik', 'passazhiram_1', 'sibir', 'mts_link'].map(id =>
              <img key={id} src={iconUrl(id)} alt="" width="49" height="49" />
            )}
          </div>
        </div>
      </div>
      {['sber', 'alfa', 'tbank', 'vk'].map(id =>
        <img key={id} src={'/app-icons/' + id + '.png'} className={'downloads-orbit downloads-' + id} alt="" />
      )}
    </div>
  )
}

function Selection({ catalog, cart, remove, clear, close, promo, onPromo }: {
  promo: PromoQuote | null
  onPromo: (value: PromoQuote | null) => void
  catalog: Catalog
  cart: Summary
  remove: (kind: keyof Choice, id: string) => void
  clear: () => void
  close: () => void
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const [copied, setCopied] = useState<{ number: string; text: string; manual: boolean }>()
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [issue, setIssue] = useState('')
  function drop(kind: keyof Choice, id: string) {
    setCopied(undefined)
    setIssue('')
    if (promo) setCode(promo.code)
    remove(kind, id)
  }
  async function apply() {
    if (busy) return
    if (!promoPattern.test(code.trim())) return setIssue('Проверьте промокод. Нужно от 3 до 32 символов без пробелов.')
    setBusy(true)
    setIssue('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 10000)
    try {
      const res = await fetch(catalogUrl + '/promo', {
        method: 'POST', credentials: 'omit', cache: 'no-store', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: code.trim(), packs: cart.packs.map(b => b.id), singles: cart.singles.map(a => a.id) }),
      })
      const result = await res.json()
      if (res.status === 429) return setIssue('Слишком много попыток. Подождите минуту.')
      if (res.status === 400 && typeof result.detail === 'string') return setIssue(result.detail)
      if (res.status === 409 || (res.ok && result.subtotal !== cart.total)) return setIssue('Каталог изменился. Обновите страницу.')
      if (!res.ok || result.code !== code.trim().toUpperCase() || !Number.isSafeInteger(result.discount)
        || result.discount <= 0 || result.total < 0 || result.total !== cart.total - result.discount) throw Error()
      if (ref.current?.open) {
        setCopied(undefined)
        onPromo(result)
      }
    } catch {
      setIssue('Не удалось проверить промокод. Попробуйте ещё раз.')
    } finally {
      window.clearTimeout(timeout)
      setBusy(false)
    }
  }
  useEffect(() => {
    const dialog = ref.current!
    const overflow = document.body.style.overflow
    dialog.showModal()
    closeButton.current?.focus({ preventScroll: true })
    document.body.style.overflow = 'hidden'
    return () => {
      dialog.close()
      document.body.style.overflow = overflow
    }
  }, [])
  async function checkout(action: 'telegram' | 'copy') {
    if (busy) return
    setCopied(undefined)
    if (!promo && code.trim()) return setIssue('Примените промокод или очистите поле.')
    setBusy(true)
    setIssue('')
    const controller = new AbortController()
    const timeout = window.setTimeout(() => controller.abort(), 12000)
    try {
      const res = await fetch(catalogUrl + '/drafts', {
        method: 'POST', credentials: 'omit', cache: 'no-store', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ packs: cart.packs.map(b => b.id), singles: cart.singles.map(a => a.id),
          promo: promo ? { code: promo.code } : null }),
      })
      if (!ref.current?.open) return
      if (res.status === 429) return setIssue('Слишком много попыток. Подождите минуту.')
      if (res.status === 409) return setIssue('Набор изменился. Обновите страницу.')
      if (res.status === 400 && promo) {
        onPromo(null)
        setCode(promo.code)
        return setIssue('Промокод больше не действует. Проверьте сумму заказа.')
      }
      if (!res.ok) throw Error()
      const draft: AppDraft = await res.json()
      if (!ref.current?.open) return
      if (!draftMatches(catalog, cart, promo, draft)) {
        return setIssue('Состав заказа или цена изменились. Обновите страницу и проверьте корзину.')
      }
      const inquiry = prepareInquiry(draft)
      if (action === 'telegram') {
        window.location.assign(inquiry.href)
      } else {
        try {
          await navigator.clipboard.writeText(inquiry.text)
          setCopied({ number: draft.number, text: inquiry.text, manual: false })
        } catch {
          setCopied({ number: draft.number, text: inquiry.text, manual: true })
        }
      }
    } catch {
      setIssue('Не удалось подтвердить заказ. Проверьте соединение и повторите попытку.')
    } finally {
      window.clearTimeout(timeout)
      setBusy(false)
    }
  }
  return (
    <dialog ref={ref} className="downloads-sheet" aria-labelledby="downloads-list"
      onCancel={close} onClick={e => { if (e.target === e.currentTarget) close() }}>
      <div className="downloads-sheet-content">
        <header>
          <h2 id="downloads-list">Корзина</h2>
          <button className="cart-clear" onClick={clear}>Очистить</button>
          <button ref={closeButton} onClick={close} aria-label="Закрыть корзину"><CloseIcon className="h-5 w-5" /></button>
        </header>
        <ul>
          {cart.packs.map(pack => (
            <li key={pack.id} className="cart-bundle">
              <div className="cart-line">
                <strong>Набор «{pack.name}»</strong><b>{money(pack.price)}</b>
                <button disabled={busy} onClick={() => drop('packs', pack.id)} aria-label={'Убрать набор ' + pack.name}><CloseIcon className="h-4 w-4" /></button>
              </div>
              {itemsIn(catalog, pack.app_ids).map(app =>
                <div className="cart-member" key={app.id}><img alt="" src={iconUrl(app.id)} width="24" height="24" />{app.name}</div>)}
            </li>
          ))}
          {cart.singles.map(app => (
            <li key={app.id} className="cart-line">
              <img alt="" src={iconUrl(app.id)} width="36" height="36" />
              <strong>{app.name}</strong><b>{money(catalog.unit_price)}</b>
              <button disabled={busy} onClick={() => drop('singles', app.id)} aria-label={'Убрать ' + app.name}><CloseIcon className="h-4 w-4" /></button>
            </li>
          ))}
        </ul>
        <footer>
          {promo ? <div className="cart-applied" role="status">
            <CheckIcon className="h-5 w-5 shrink-0" /><strong>{promo.code}</strong>
            <button disabled={busy} onClick={() => { setIssue(''); onPromo(null); setCode(''); setCopied(undefined) }}>Убрать</button>
          </div> : <form className="cart-code" onSubmit={e => { e.preventDefault(); void apply() }}>
            <input aria-label="Промокод" placeholder="Промокод" autoComplete="off" spellCheck={false}
              value={code} disabled={busy} maxLength={32} onChange={e => { setCode(e.target.value); setIssue(''); setCopied(undefined) }} />
            <button type="submit" disabled={!code.trim() || busy}>{busy ? 'Проверяем…' : 'Применить'}</button>
          </form>}
          {issue && <div role="alert" className="mt-2 text-sm text-red-700">{issue}</div>}
          <div className="cart-summary" aria-live="polite">
            {(cart.saved > 0 || promo) && <div>По отдельности <span>{money(cart.total + cart.saved)}</span></div>}
            {cart.saved > 0 && <div className="cart-saving">Скидка за {cart.packs.length === 1 ? 'набор' : 'наборы'} <span>−{money(cart.saved)}</span></div>}
            {promo && <div className="cart-saving">По промокоду <span>−{money(promo.discount)}</span></div>}
            <div className="cart-total">Итого <span>{money(promo?.total ?? cart.total)}</span></div>
          </div>
          <button className="downloads-primary" disabled={busy} onClick={() => checkout('telegram')}>
            <TelegramIcon /> {busy ? 'Проверяем заказ…' : 'Продолжить в Telegram'}
          </button>
          <button className="downloads-copy" disabled={busy} onClick={() => checkout('copy')} aria-live="polite">
            {copied && !copied.manual ? 'Заказ скопирован' : 'Скопировать заказ'}
          </button>
          {copied && <details className="pb-3 text-center text-sm" open={copied.manual}>
            <summary className="cursor-pointer">Заказ №<b className="select-all">{copied.number}</b> · Показать текст</summary>
            <textarea className="mt-2" rows={5} aria-label="Скопируйте заказ вручную" readOnly value={copied.text} onFocus={e => e.target.select()} />
          </details>}
        </footer>
      </div>
    </dialog>
  )
}

export function AppsPage() {
  useEffect(() => {
    const robots = document.createElement('meta')
    robots.name = 'robots'
    robots.content = 'noindex, nofollow'
    document.head.appendChild(robots)
    return () => robots.remove()
  }, [])
  const [catalog, setCatalog] = useState<Catalog>()
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [category, setCategory] = useState('Все')
  const [limit, setLimit] = useState(pageSize)
  const [query, setQuery] = useState('')
  const [alphabetical, setAlphabetical] = useState(false)
  const [selected, setSelected] = useState(emptyChoice)
  const [promotion, setPromotion] = useState<{ selection: Choice; quote: PromoQuote } | null>(null)
  const promo = promotion?.selection === selected ? promotion.quote : null
  const [review, setReview] = useState(false)
  const search = useRef<HTMLInputElement>(null)
  const guide = useRef<HTMLElement>(null)
  useEffect(() => {
    const controller = new AbortController()
    fetch(catalogUrl, { signal: controller.signal, cache: 'no-store', credentials: 'omit' })
      .then(res => {
        if (!res.ok) throw Error()
        return res.json()
      })
      .then(value => { if (!controller.signal.aborted) setCatalog(value) })
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [attempt])

  if (!catalog) return <Container className="py-20 text-center">
    <div role="status">{failed ? 'Каталог временно недоступен' : 'Загружаем приложения…'}</div>
    {failed && <button className="downloads-primary mt-5" onClick={() => { setFailed(false); setAttempt(a => a + 1) }}>Повторить</button>}
  </Container>
  const filters = ['Все', ...new Set(catalog.apps.map(app => app.category))]
  const visible = filterApps(catalog.apps, category, query, alphabetical)
  const elsewhere = category !== 'Все' && !visible.length && filterApps(catalog.apps, 'Все', query).length > 0
  const cart = summarize(catalog, selected)
  const icons = [...cart.included, ...selected.singles].slice(0, 3)
  const remove = (kind: keyof Choice, id: string) => {
    if (selected.packs.length + selected.singles.length === 1) setReview(false)
    setSelected({ ...selected, [kind]: selected[kind].filter(i => i !== id) })
  }

  return (
    <div className="downloads">
      <Container>
        <section className="downloads-hero">
          <PhoneArtwork />
          <div className="downloads-intro">
            <h1>Приложения <br />для iPhone</h1>
            <p><b>{money(catalog.unit_price)} за приложение.</b> Выберите нужные, отправьте список и получите ссылку на установку.</p>
            <button onClick={() => { guide.current?.focus({ preventScroll: true }); guide.current?.scrollIntoView({ block: 'start' }) }}>
              Как это работает <ChevronDownIcon className="h-4 w-4" />
            </button>
          </div>
        </section>

        {catalog.bundles.length > 0 && <section className="mt-8" aria-label="Готовые наборы">
          <h2>Готовые наборы</h2>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {catalog.bundles.map(pack => {
              const active = selected.packs.includes(pack.id)
              const conflict = !active && pack.app_ids.some(id => cart.included.has(id))
              const apps = itemsIn(catalog, pack.app_ids)
              const regular = apps.length * catalog.unit_price
              return <article className="downloads-pack" key={pack.id} data-theme={pack.banner ? 'photo' : pack.theme || 'gold'}>
                {pack.banner && <img className="pack-light" alt="" src={pack.banner} />}
                <div className="pack-art"><BundleCover pack={pack} /></div>
                <div className="pack-details">
                  {regular > pack.price && <span className="pack-saving">
                    <SparklesIcon className="h-4 w-4" />Экономия {money(regular - pack.price)}
                  </span>}
                  <h3>{pack.name}</h3>
                  <p>{apps.map(app => app.name).join(' · ')}</p>
                  <div className="pack-buy">
                    <div className="pack-price">
                      <strong>{money(pack.price)}</strong>
                      {regular > pack.price && <s>{money(regular)}</s>}
                    </div>
                    <button className="downloads-primary" aria-pressed={active} onClick={() => {
                      if (conflict) setReview(true)
                      else setSelected(toggleBundle(catalog, selected, pack))
                    }}>
                      {active ? <CheckIcon /> : conflict ? <ArrowRightIcon /> : <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M5 7.5h14l1.25 11.2A2 2 0 0 1 18.26 21H5.74a2 2 0 0 1-1.99-2.3L5 7.5Z" />
                        <path d="M8.5 10V6a3.5 3.5 0 0 1 7 0v4" />
                      </svg>}
                      {active ? 'Убрать набор' : conflict ? 'Открыть корзину' : 'В корзину'}
                    </button>
                  </div>
                  {conflict && <small className="mt-3">Сначала уберите из корзины набор с теми же приложениями.</small>}
                </div>
              </article>
            })}
          </div>
        </section>}
        <section aria-labelledby="downloads-heading" className="downloads-catalog">
          <div className="downloads-toolbar">
            <h2 id="downloads-heading">Каталог <span aria-live="polite">{visible.length}</span></h2>
            <div className="downloads-search">
              <SearchIcon />
              <input ref={search} type="search" aria-label="Поиск приложений" placeholder="Поиск по названию"
                value={query} onChange={e => { setQuery(e.target.value); setLimit(pageSize) }} />
              {query && <button aria-label="Очистить поиск" onClick={() => { setQuery(''); search.current?.focus() }}>
                <CloseIcon className="h-4 w-4" />
              </button>}
            </div>
            <div className="downloads-sort">
              <select aria-label="Сортировка" value={alphabetical ? 'abc' : 'top'} onChange={e => setAlphabetical(e.target.value === 'abc')}>
                <option value="top">Популярные</option>
                <option value="abc">По алфавиту</option>
              </select>
              <ChevronDownIcon className="h-4 w-4" />
            </div>
          </div>
          <div className="downloads-filters scrollbar-hide" role="group" aria-label="Категория">
            {filters.map(filter => (
              <button key={filter} aria-pressed={filter === category} onClick={e => {
                setCategory(filter); setLimit(pageSize)
                e.currentTarget.scrollIntoView({ inline: 'nearest', block: 'nearest' })
              }}>
                {filter === 'Все' && <GridIcon className="h-4 w-4" />}{filter}
              </button>
            ))}
          </div>
          {visible.length ? (
            <div className="downloads-grid">
              {visible.slice(0, limit).map(app => {
                const packed = cart.included.has(app.id)
                const active = packed || selected.singles.includes(app.id)
                return (
                  <button key={app.id} className="downloads-card" aria-pressed={active} aria-label={app.name + (packed ? ' в наборе' : '')}
                    onClick={() => packed ? setReview(true) : setSelected({ ...selected, singles: toggleId(selected.singles, app.id) })}>
                    <img src={iconUrl(app.id)} width="60" height="60" alt="" loading="lazy" />
                    <span><strong>{app.name}</strong><small>{app.category}</small></span>
                    <i aria-hidden="true">{active ? <CheckIcon /> : <PlusIcon />}</i>
                    <span className="downloads-price">{money(catalog.unit_price)}
                      <span>{packed ? 'В наборе' : active ? 'В корзине' : 'В корзину'}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          ) : (
            <div className="downloads-empty">
              <strong>{elsewhere ? 'Есть в другой категории' : 'Ничего не нашли'}</strong>
              <button onClick={() => { setCategory('Все'); if (!elsewhere) setQuery(''); search.current?.focus() }}>
                {elsewhere ? 'Показать во всех категориях' : 'Сбросить поиск и фильтры'}
              </button>
            </div>
          )}
          {visible.length > limit && <button className="mx-auto mt-6 block rounded-xl bg-gray-100 px-6 py-3 font-semibold hover:bg-gray-200" onClick={() => setLimit(n => n + pageSize)}>Показать ещё {Math.min(pageSize, visible.length - limit)}</button>}
          <p className="downloads-help">Нет нужного приложения? <a href="https://t.me/takesmart_manager" target="_blank" rel="noopener noreferrer">Спросите в TakeSmart <ArrowRightIcon className="h-4 w-4" /></a></p>
        </section>

        <section className="downloads-guide" ref={guide} tabIndex={-1} aria-labelledby="downloads-how">
          <h2 id="downloads-how">Как это работает</h2>
          <ol>
            <li><strong>Выберите приложения</strong>Нажмите «+» на карточке. Чтобы убрать приложение из списка, нажмите ещё раз.</li>
            <li><strong>Подтвердите заказ</strong>Откройте корзину, проверьте сумму и отправьте список в Telegram. Менеджер подтвердит наличие и расскажет об оплате.</li>
            <li><strong>Получите инструкцию</strong>Менеджер пришлёт персональную ссылку AppDostup. Откройте её на iPhone и следуйте инструкции.</li>
          </ol>
        </section>
        <aside aria-labelledby="downloads-rights" className="mt-8 border-t border-gray-200 pt-5 text-sm leading-6 text-gray-600">
          <h3 id="downloads-rights" className="mb-1 font-semibold text-gray-800">Права на логотипы и товарные знаки</h3>
          <p>
            Исключительные права на логотипы, значки приложений и товарные знаки в каталоге принадлежат соответствующим правообладателям.
            TakeSmart не претендует на эти права и использует обозначения для идентификации приложений.
            Само по себе размещение этих обозначений не свидетельствует о партнёрстве с правообладателями или об одобрении ими услуг TakeSmart.
          </p>
        </aside>
        {cart.count > 0 && (
          <div className="downloads-dock">
            <button className="downloads-review" onClick={() => setReview(true)} aria-haspopup="dialog">
              <span className="downloads-stack" aria-hidden="true">
                {icons.map(id => <img alt="" key={id} width="36" height="36" src={iconUrl(id)} />)}
              </span>
              <span aria-live="polite">Итого <b>{money(promo?.total ?? cart.total)}</b></span>
              <span className="downloads-primary">Корзина · {cart.count} <ArrowRightIcon className="h-4 w-4" /></span>
            </button>
          </div>
        )}
        {review && <Selection promo={promo} onPromo={quote => setPromotion(quote ? { selection: selected, quote } : null)}
          catalog={catalog} cart={cart} close={() => setReview(false)}
          clear={() => { setSelected(emptyChoice); setReview(false) }} remove={remove} />}
      </Container>
    </div>
  )
}
