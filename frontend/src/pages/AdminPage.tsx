import { useEffect, useEffectEvent, useMemo, useState, useRef } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { authFetch } from '../lib/adminSession'
import { API_BASE_URL } from '../lib/config'
import { formatPrice } from '../data/products'
import { toast } from '../lib/toast'
import { ToastHost } from '../lib/ToastHost'
import { confirmDialog } from '../lib/confirm'
import { ConfirmHost } from '../lib/ConfirmHost'
import { AnalyticsTab } from './admin/AnalyticsTab'
import { AdminShell, AdminShellSkeleton, SegmentedTabs, BTN_PRIMARY, BTN_SECONDARY } from './admin/AdminShell'
import { readLayoutMode, storeLayoutMode, type AdminLayoutMode } from './admin/adminLayout'
import { greetingByHour, timeAgo } from './admin/format'
import { parseProductPrice, productSaveError } from './admin/productCreation'
import { AdminIcon } from './admin/AdminIcons'
import { ADMIN_NAV, ADMIN_SECTION_META, CATEGORY_SEGMENTS, isAdminSection, type AdminSection } from './admin/adminNav'
import { CommandPalette, type PaletteItem } from './admin/CommandPalette'
import { OverviewTab } from './admin/OverviewTab'
import { PreorderSection } from './admin/PreorderSection'
import { InstallsSection } from './admin/InstallsSection'
import { Gta6Section } from './admin/Gta6Section'
import { AvitoBotSection } from './admin/AvitoBotSection'
import { PriceCommandBar } from '../components/PriceCommand'
import { OrderComments, LastCommentLine } from '../components/OrderComments'
import { commentsPreview, type OrderComment, type OrderCommentPreview } from '../components/orderCommentData'
import { rankSearch } from '../lib/searchRank'

// ============ TYPES ============

interface OrderItem {
  id: string
  product_id: string
  product_name: string
  product_sku: string | null
  unit_price: number
  total_price: number
  quantity: number
  /** Подарок к позиции на момент заказа */
  gift?: string | null
}

interface Order {
  id: string
  order_number: string
  customer_name: string
  customer_email: string
  customer_phone: string | null
  customer_note: string | null
  shipping_address: string
  shipping_city: string
  shipping_postal_code: string | null
  admin_note: string | null
  status: string
  payment_status: string
  /** В заказе есть товар по предзаказу — сотрудник не ищет его на складе */
  is_preorder?: boolean
  /** Подарок к заказу (например, «Grand Theft Auto VI»); пусто — подарка нет */
  gift?: string | null
  /** Откуда заказ: пусто — сайт, avito — заявка из чата Авито */
  source?: string | null
  total_amount: number
  items_count: number
  /** Комментарии сотрудников: сколько и последний — для списка */
  comments_count?: number
  last_comment?: OrderCommentPreview | null
  created_at: string
  updated_at: string
}

interface OrderDetail extends Order {
  items: OrderItem[]
  comments?: OrderComment[]
}

interface Category {
  id: string
  slug: string
  name: string
  description: string | null
  image_url: string | null
  is_active: boolean
  parent_id: string | null
  sort_order?: number
  quick_filters: QuickFilter[] | null
  product_fields: CategoryProductField[] | null
  created_at: string
  updated_at: string
}

interface QuickFilter {
  label: string
  query: string
  brand?: string | null
}

interface CategoryProductField {
  key: string
  label: string
  field_type: 'text' | 'number' | 'select' | 'boolean'
  placeholder: string
  options: string[]
  hint?: string | null
  is_required: boolean
  is_variant: boolean
}

// Честные геттеры без тихих фолбэков: показываем ровно то, что лежит в БД.
// Стартовые схемы теперь применяются ЯВНО — через пресеты в модалке категории
// (GET /api/categories/field-presets), а не подставляются молча.
function getCategoryProductFields(category?: Pick<Category, 'slug' | 'product_fields'> | null): CategoryProductField[] {
  return Array.isArray(category?.product_fields) ? category.product_fields : []
}

/**
 * Название товара группы, как его собирает мастер: «База значение1, значение2, …» и код
 * модели «(MJ2K4)» в конце. Если товар создали без какой-то оси (например, без процессора),
 * а потом вписали её в карточку, название само не меняется — витрина, поиск и заказы
 * показывают его без процессора. Возвращает предложение собрать название заново или null.
 */
function proposeVariantName(name: string, values: string[]): { missing: string[]; proposed: string } | null {
  const vals = values.map(v => v.trim()).filter(Boolean)
  if (vals.length === 0) return null
  const trimmed = name.trim()
  const codeMatch = trimmed.match(/\s*\([A-Z][A-Z0-9/-]{2,}\)$/)
  const code = codeMatch ? codeMatch[0].trim() : ''
  const body = codeMatch ? trimmed.slice(0, codeMatch.index).trim() : trimmed
  // Значение уже есть, если в названии есть оно целиком или его часть в скобках / через «/»
  // («Gray (Орехово-Серый)» при цвете «Hazel Gray (Орехово-Серый)» — не задваиваем)
  const present = (value: string) => {
    if (body.includes(value)) return true
    const parts = [...value.matchAll(/\(([^)]+)\)/g)].map(m => m[1].trim())
    if (value.includes('/')) parts.push(...value.split('/').map(part => part.trim()))
    return parts.some(part => part.length >= 3 && body.includes(part))
  }
  const missing = vals.filter(value => !present(value))
  if (missing.length === 0) return null
  const positions = vals.map(value => body.indexOf(value)).filter(index => index > 0)
  const base = (positions.length ? body.slice(0, Math.min(...positions)) : body).replace(/[\s,]+$/, '').trim()
  if (!base) return null
  const proposed = `${base} ${vals.join(', ')}${code ? ` ${code}` : ''}`.replace(/\s{2,}/g, ' ').trim()
  return proposed === trimmed ? null : { missing, proposed }
}

function getCategoryQuickFilters(category?: Pick<Category, 'slug' | 'quick_filters'> | null): QuickFilter[] {
  return Array.isArray(category?.quick_filters) ? category.quick_filters : []
}

// ── Пресеты полей категории (контракт GET /api/categories/field-presets) ──
// product_fields повторяет Pydantic-модель ProductField; на всякий случай
// допускаем null в необязательных полях и нормализуем перед применением.
interface PresetProductField {
  key: string
  label: string
  field_type: CategoryProductField['field_type']
  placeholder?: string | null
  options?: string[] | null
  hint?: string | null
  is_required?: boolean
  is_variant?: boolean
}

interface FieldPreset {
  id: string
  label: string
  description?: string | null
  product_fields: PresetProductField[]
  quick_filters?: QuickFilter[] | null
}

function normalizePresetField(field: PresetProductField): CategoryProductField {
  return {
    key: field.key,
    label: field.label,
    field_type: field.field_type,
    placeholder: field.placeholder ?? '',
    options: field.options ?? [],
    hint: field.hint ?? null,
    is_required: Boolean(field.is_required),
    is_variant: Boolean(field.is_variant),
  }
}

interface Brand {
  id: string
  name: string
  slug: string
  logo_url: string | null
  is_active: boolean
  products_count?: number
  created_at: string
  updated_at: string
}

interface TradeInOffer {
  id: string
  device_type: string
  device_label: string
  name: string
  min_price: number
  max_price: number
  sort_order: number
  is_active: boolean
  created_at: string
  updated_at: string
}

interface Product {
  id: string
  name: string
  slug: string
  description: string | null
  short_description: string | null
  price: number
  discount_price: number | null
  stock_quantity: number
  sku: string | null
  brand: string | null
  model: string | null
  color: string | null
  warranty_months: number | null
  main_image_url: string | null
  condition: string
  is_active: boolean
  is_featured: boolean
  is_preorder?: boolean
  preorder_note?: string | null
  preorder_expected_at?: string | null
  category_id: string | null
  group_id: string | null
  attributes?: Record<string, string | number | boolean | null> | null
  created_at: string
  updated_at: string
}

interface PaginatedResponse<T> {
  items: T[]
  total: number
  offset: number
  limit: number
  has_next: boolean
}

interface ProductVariant {
  id: string
  product_id: string
  name: string
  sku: string | null
  price: number | null
  discount_price: number | null
  stock_quantity: number
  color: string | null
  storage: string | null
  size: string | null
  image_url: string | null
  sort_order: number
  is_active: boolean
}

// ============ CONSTANTS ============

const STATUS_CONFIG: Record<string, { label: string; color: string; bg: string }> = {
  pending:    { label: 'Новый',       color: 'text-sky-300',     bg: 'bg-sky-400/15' },
  confirmed:  { label: 'Подтверждён', color: 'text-cyan-300',    bg: 'bg-cyan-400/15' },
  processing: { label: 'В обработке', color: 'text-amber-300',   bg: 'bg-amber-400/15' },
  shipped:    { label: 'Отправлен',   color: 'text-indigo-300',  bg: 'bg-indigo-400/15' },
  delivered:  { label: 'Доставлен',   color: 'text-emerald-300', bg: 'bg-emerald-400/15' },
  cancelled:  { label: 'Отменён',     color: 'text-rose-300',    bg: 'bg-rose-400/15' },
  refunded:   { label: 'Возврат',     color: 'text-slate-300',   bg: 'bg-white/10' },
}

/** Фиолетовый чип «Предзаказ» — один вид в товарах, заказах и модалках */
/** Метка «заявка из чата Авито» — бот оформил бронь, сотрудник подтверждает */
function AvitoChip({ className = '' }: { className?: string }) {
  return (
    <span title="Заявку оформил бот в чате Авито — свяжитесь с покупателем для подтверждения" className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full bg-violet-400/15 px-2 py-0.5 text-[11px] font-semibold text-violet-200 ring-1 ring-inset ring-violet-300/30 ${className}`}>
      Заявка с Авито
    </span>
  )
}

/** Метка «в заказе есть подарок» — сотрудник кладёт его вместе с товаром */
function GiftChip({ gift, className = '' }: { gift: string; className?: string }) {
  return (
    <span title={`К заказу положен подарок: ${gift}`} className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full bg-pink-400/15 px-2 py-0.5 text-[11px] font-semibold text-pink-200 ring-1 ring-inset ring-pink-300/30 ${className}`}>
      + {gift === 'Grand Theft Auto VI' ? 'GTA VI' : gift} в подарок
    </span>
  )
}

function PreorderChip({ title, className = '' }: { title?: string; className?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1.5 rounded-full bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold text-sky-300 ring-1 ring-inset ring-sky-400/30 ${className}`}>
      <span className="h-1.5 w-1.5 rounded-full bg-sky-400" />Предзаказ
    </span>
  )
}

// Разделы админки описаны в ./admin/adminNav — там же группы бокового меню и заголовки
type TabType = AdminSection

function pluralRu(n: number, one: string, few: string, many: string): string {
  const mod10 = n % 10, mod100 = n % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 10 || mod100 >= 20)) return few
  return many
}
type CategorySettingsSection = 'filters' | 'fields' | null

// ============ HELPERS ============

interface WeeklySlide {
  id: string
  badge: string | null
  title: string
  description: string | null
  price: string | null
  image: string | null
  color: string | null
  tags: string[] | null
  link_url: string | null
  is_new: boolean
  sort_order: number
  is_active: boolean
}

interface HeroBanner {
  id: string
  badge: string | null
  title: string
  highlight: string | null
  description: string | null
  image: string | null
  cta_label: string | null
  cta_link: string | null
  secondary_label: string | null
  secondary_link: string | null
  sort_order: number
  is_active: boolean
}

function getImageUrl(url?: string | null): string {
  if (!url) return ''
  if (url.startsWith('http')) return url
  if (url.startsWith('/static') || url.startsWith('/uploads')) return `${API_BASE_URL}${url}`
  return url
}

/**
 * Ужимает изображение в браузере ПЕРЕД загрузкой: даунскейл до maxDim по большей
 * стороне и кодирование в WebP (сохраняет прозрачность) до размера < maxBytes.
 * Нужно, т.к. nginx на проде режет тело запроса > ~1 МБ (413 Request Entity Too Large),
 * а hero-баннеры/фото часто весят больше — из-за чего загрузка «висла». Если это не
 * растровое изображение или что-то пошло не так — возвращаем исходный файл без изменений.
 */
async function compressImageForUpload(file: File, maxDim = 1600, maxBytes = 900_000): Promise<File> {
  if (!file.type.startsWith('image/') || file.type === 'image/svg+xml') return file
  try {
    const dataUrl = await new Promise<string>((resolve, reject) => {
      const fr = new FileReader()
      fr.onload = () => resolve(fr.result as string)
      fr.onerror = () => reject(new Error('read failed'))
      fr.readAsDataURL(file)
    })
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const im = new Image()
      im.onload = () => resolve(im)
      im.onerror = () => reject(new Error('decode failed'))
      im.src = dataUrl
    })
    const scale = Math.min(1, maxDim / Math.max(img.width, img.height))
    // Уже маленькая и лёгкая — не трогаем.
    if (scale === 1 && file.size <= maxBytes) return file
    const w = Math.max(1, Math.round(img.width * scale))
    const h = Math.max(1, Math.round(img.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.drawImage(img, 0, 0, w, h)
    const toBlob = (q: number) => new Promise<Blob | null>(res => canvas.toBlob(res, 'image/webp', q))
    let quality = 0.92
    let blob = await toBlob(quality)
    while (blob && blob.size > maxBytes && quality > 0.4) {
      quality -= 0.12
      blob = await toBlob(quality)
    }
    if (!blob || blob.size >= file.size) return file // сжатие не помогло — оставляем оригинал
    const name = file.name.replace(/\.[^.]+$/, '') + '.webp'
    return new File([blob], name, { type: 'image/webp' })
  } catch {
    return file
  }
}

/** Module-level fetch wrapper that auto-logouts on 401/403 */
function makeAuthFetch(logoutFn: () => void) {
  return async (url: string, init?: RequestInit): Promise<Response> => {
    const res = await authFetch(url, init)
    if (res.status === 401) {
      logoutFn()
      throw new Error('Сессия истекла')
    }
    return res
  }
}

type AuthFetchFn = ReturnType<typeof makeAuthFetch>

// ============ MAIN COMPONENT ============

export function AdminPage() {
  const navigate = useNavigate()
  const { isAuthenticated, logout } = useAuth()
  const authFetch = useMemo(() => makeAuthFetch(logout), [logout])

  // Активный раздел живёт в адресе (?tab=…): обновление страницы и кнопка «назад»
  // возвращают туда же, а ссылку на раздел можно отправить коллеге
  const [searchParams, setSearchParams] = useSearchParams()
  const tabParam = searchParams.get('tab')
  const activeTab: TabType = isAdminSection(tabParam) ? tabParam : 'overview'
  const setActiveTab = (tab: TabType) => {
    if (tab === activeTab) return
    setSearchParams(tab === 'overview' ? {} : { tab })
    window.scrollTo({ top: 0, behavior: 'instant' })
  }
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [priceCommandOpen, setPriceCommandOpen] = useState(false)
  const [preorderAddOpen, setPreorderAddOpen] = useState(false)
  // Товар создаётся из раздела «GTA VI» — после сохранения сразу встаёт в подборку страницы
  const [gta6CreateMode, setGta6CreateMode] = useState(false)
  const [gta6ReloadKey, setGta6ReloadKey] = useState(0)
  const openGta6NewProduct = () => { setEditingProduct(null); setIsUsedProductMode(false); setGta6CreateMode(true); setIsProductModalOpen(true) }
  // Вид каркаса: «док» внизу или боковое меню — запоминается в браузере
  const [layout, setLayout] = useState<AdminLayoutMode>(readLayoutMode)
  const toggleLayout = () => setLayout(mode => { const next: AdminLayoutMode = mode === 'dock' ? 'sidebar' : 'dock'; storeLayoutMode(next); return next })
  const [orders, setOrders] = useState<Order[]>([])
  // Новые заказы отдельным списком: основной список зависит от фильтра статуса,
  // а бейдж в меню и «Обзор» должны показывать честное число всегда
  const [pendingOrders, setPendingOrders] = useState<Order[]>([])
  const [statusFilter, setStatusFilter] = useState('all')
  const [orderSearch, setOrderSearch] = useState('')
  const [orderPage, setOrderPage] = useState(1)
  const [selectedOrder, setSelectedOrder] = useState<OrderDetail | null>(null)
  const [products, setProducts] = useState<Product[]>([])
  const [editingProduct, setEditingProduct] = useState<Product | null>(null)
  const [isProductModalOpen, setIsProductModalOpen] = useState(false)
  const [isUsedProductMode, setIsUsedProductMode] = useState(false)
  const [categories, setCategories] = useState<Category[]>([])
  const [editingCategory, setEditingCategory] = useState<Category | null>(null)
  const [isCategoryModalOpen, setIsCategoryModalOpen] = useState(false)
  // Пресеты полей: null = ещё не загружали; грузим лениво при открытии модалки категории
  const [fieldPresets, setFieldPresets] = useState<FieldPreset[] | null>(null)
  const [categorySettingsSection, setCategorySettingsSection] = useState<CategorySettingsSection>(null)
  const [brands, setBrands] = useState<Brand[]>([])
  const [editingBrand, setEditingBrand] = useState<Brand | null>(null)
  const [isBrandModalOpen, setIsBrandModalOpen] = useState(false)
  const [tradeInOffers, setTradeInOffers] = useState<TradeInOffer[]>([])
  const [editingTradeInOffer, setEditingTradeInOffer] = useState<TradeInOffer | null>(null)
  const [isTradeInModalOpen, setIsTradeInModalOpen] = useState(false)
  const [slides, setSlides] = useState<WeeklySlide[]>([])
  const [editingSlide, setEditingSlide] = useState<WeeklySlide | null>(null)
  const [isSlideModalOpen, setIsSlideModalOpen] = useState(false)
  const [banners, setBanners] = useState<HeroBanner[]>([])
  const [editingBanner, setEditingBanner] = useState<HeroBanner | null>(null)
  const [isBannerModalOpen, setIsBannerModalOpen] = useState(false)
  const [isGroupModalOpen, setIsGroupModalOpen] = useState(false)
  const [isLoading, setIsLoading] = useState(true)
  const [updatingStatus, setUpdatingStatus] = useState(false)
  const [categoryFilter, setCategoryFilter] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')

  useEffect(() => {
    if (!isAuthenticated) navigate('/login', { replace: true })
  }, [isAuthenticated, navigate])

  // ⌘K / Ctrl+K — палитра поиска. По физической клавише (code), чтобы работало и в русской раскладке
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.code === 'KeyK') { e.preventDefault(); setPaletteOpen(open => !open) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Data loading — all list endpoints return PaginatedResponse
  const loadOrders = async () => {
    try {
      let url = `${API_BASE_URL}/api/orders?limit=100`
      if (statusFilter !== 'all') url += `&status=${statusFilter}`
      const res = await authFetch(url, { headers: { Accept: 'application/json' } })
      if (!res.ok) throw new Error('Ошибка')
      const data: PaginatedResponse<Order> = await res.json()
      setOrders(data.items)
    } catch (err) { console.error(err) }
  }

  const loadPendingOrders = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/orders?limit=100&status=pending`, { headers: { Accept: 'application/json' } })
      if (!res.ok) return
      const data: PaginatedResponse<Order> = await res.json()
      setPendingOrders(data.items)
    } catch (err) { console.error(err) }
  }

  const loadProducts = async () => {
    try {
      const chunkSize = 1000
      let offset = 0
      let allItems: Product[] = []
      while (true) {
        const res = await authFetch(`${API_BASE_URL}/api/products?limit=${chunkSize}&offset=${offset}&only_active=false`)
        if (!res.ok) break

        const data: PaginatedResponse<Product> | Product[] = await res.json()
        const items = Array.isArray(data) ? data : (data.items ?? [])
        allItems = allItems.concat(items)

        const hasNext = Array.isArray(data)
          ? items.length === chunkSize
          : Boolean(data.has_next)

        if (!hasNext || items.length === 0) break
        offset += items.length
      }
      setProducts(allItems)
    } catch (err) { console.error(err) }
  }

  const loadCategories = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/categories?limit=100&only_active=false`)
      if (res.ok) {
        const data: PaginatedResponse<Category> = await res.json()
        setCategories(data.items)
      }
    } catch (err) { console.error(err) }
  }

  // Лениво тянем готовые шаблоны полей (кэш живёт в стейте страницы —
  // повторные открытия модалки категории не ходят в сеть)
  const loadFieldPresets = async () => {
    if (fieldPresets !== null) return
    try {
      const res = await authFetch(`${API_BASE_URL}/api/categories/field-presets`)
      if (res.ok) {
        const data = await res.json()
        setFieldPresets(Array.isArray(data?.presets) ? data.presets : [])
      } else {
        setFieldPresets([])
      }
    } catch (err) { console.error(err); setFieldPresets([]) }
  }

  const loadSlides = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/weekly-slides/all`)
      if (res.ok) setSlides(await res.json())
    } catch (err) { console.error(err) }
  }

  const loadBanners = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/hero-banners/all`)
      if (res.ok) setBanners(await res.json())
    } catch (err) { console.error(err) }
  }

  const loadBrands = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/brands/all`)
      if (res.ok) setBrands(await res.json())
    } catch (err) { console.error(err) }
  }

  const loadTradeInOffers = async () => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/trade-in/all`)
      if (res.ok) setTradeInOffers(await res.json())
    } catch (err) { console.error(err) }
  }

  const loadAllData = async () => {
    setIsLoading(true)
    try {
      await Promise.all([loadOrders(), loadPendingOrders(), loadProducts(), loadCategories(), loadSlides(), loadBanners(), loadBrands(), loadTradeInOffers()])
    } catch (error) { console.error('Ошибка загрузки админки', error) }
    finally { setIsLoading(false) }
  }

  const loadOnSignIn = useEffectEvent(() => { void loadAllData() })
  const loadOrdersOnFilterChange = useEffectEvent(() => {
    if (isAuthenticated) void loadOrders()
  })

  useEffect(() => { if (isAuthenticated) loadOnSignIn() }, [isAuthenticated])
  useEffect(() => { loadOrdersOnFilterChange() }, [statusFilter])

  // Order actions
  const loadOrderDetail = async (orderId: string) => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/orders/${orderId}`)
      if (res.ok) {
        const detail: OrderDetail = await res.json()
        setSelectedOrder(detail)
      }
    } catch (err) { console.error(err) }
  }

  const updateStatus = async (orderId: string, newStatus: string) => {
    setUpdatingStatus(true)
    try {
      const res = await authFetch(`${API_BASE_URL}/api/orders/${orderId}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: newStatus })
      })
      if (!res.ok) throw new Error('Ошибка')
      setOrders(orders.map(o => o.id === orderId ? { ...o, status: newStatus } : o))
      if (selectedOrder?.id === orderId) setSelectedOrder({ ...selectedOrder, status: newStatus })
      loadPendingOrders()
    } catch { toast('Ошибка', 'error') }
    finally { setUpdatingStatus(false) }
  }

  // Лента комментариев изменилась в карточке — обновляем счётчик и превью в списках
  const onOrderCommentsChange = (orderId: string, comments: OrderComment[]) => {
    const preview = commentsPreview(comments)
    const patch = (list: Order[]) => list.map(o => (o.id === orderId ? { ...o, ...preview } : o))
    setOrders(patch)
    setPendingOrders(patch)
  }

  const deleteOrder = async (orderId: string) => {
    if (!(await confirmDialog({ title: 'Удалить заказ?', message: 'Заказ будет удалён без возможности восстановления.', confirmLabel: 'Удалить' }))) return
    try {
      await authFetch(`${API_BASE_URL}/api/orders/${orderId}`, { method: 'DELETE' })
      setOrders(orders.filter(o => o.id !== orderId))
      setSelectedOrder(null)
      loadPendingOrders()
    } catch { toast('Ошибка', 'error') }
  }

  // Product actions
  const saveProduct = async (productData: Record<string, unknown>, productId?: string): Promise<Product | null> => {
    const id = productId || editingProduct?.id
    const url = id
      ? `${API_BASE_URL}/api/products/${id}`
      : `${API_BASE_URL}/api/products`
    const res = await authFetch(url, {
      method: id ? 'PATCH' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(productData)
    })
    if (!res.ok) throw new Error(await productSaveError(res))
    const saved: Product = await res.json()
    // Каталог здесь не перезагружаем: форма товара после сохранения сама зовёт
    // onRefresh (= loadProducts). Раньше на каждое сохранение весь каталог
    // (~1000 товаров, мегабайты) скачивался дважды параллельно.
    if (!id && gta6CreateMode) {
      try {
        const added = await authFetch(`${API_BASE_URL}/api/gta6/products/${saved.id}`, { method: 'POST' })
        if (added.ok) { toast('Товар создан и добавлен на страницу GTA VI', 'success'); setGta6ReloadKey(k => k + 1) }
        else toast('Товар создан, но на страницу GTA VI не добавился — добавьте его в подборку вручную', 'error')
      } catch { toast('Товар создан, но на страницу GTA VI не добавился — добавьте его в подборку вручную', 'error') }
    }
    return saved
  }

  const deleteProduct = async (productId: string) => {
    if (!(await confirmDialog({ title: 'Удалить товар?', message: 'Товар будет удалён из каталога.', confirmLabel: 'Удалить' }))) return
    try {
      await authFetch(`${API_BASE_URL}/api/products/${productId}`, { method: 'DELETE' })
      loadProducts()
    } catch { toast('Ошибка', 'error') }
  }

  const toggleFeatured = async (product: Product) => {
    try {
      await authFetch(`${API_BASE_URL}/api/products/${product.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_featured: !product.is_featured })
      })
      loadProducts()
    } catch { toast('Ошибка', 'error') }
  }

  const toggleActive = async (product: Product) => {
    try {
      await authFetch(`${API_BASE_URL}/api/products/${product.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: !product.is_active })
      })
      loadProducts()
    } catch { toast('Ошибка', 'error') }
  }

  // Category actions
  const saveCategory = async (categoryData: Record<string, unknown>) => {
    try {
      const url = editingCategory?.id 
        ? `${API_BASE_URL}/api/categories/${editingCategory.id}`
        : `${API_BASE_URL}/api/categories`
      const res = await authFetch(url, {
        method: editingCategory?.id ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(categoryData)
      })
      if (!res.ok) {
        const err = await res.json()
        throw new Error(err.detail || 'Ошибка')
      }
      setIsCategoryModalOpen(false)
      setEditingCategory(null)
      setCategorySettingsSection(null)
      loadCategories()
    } catch (err) { toast(err instanceof Error ? err.message : 'Ошибка', 'error') }
  }

  const deleteCategory = async (categoryId: string) => {
    // Check how many products use this category
    const productsInCategory = products.filter(p => p.category_id === categoryId)
    const categoryName = categories.find(c => c.id === categoryId)?.name || 'Категория'

    const message = productsInCategory.length > 0
      ? `Удалить категорию «${categoryName}»?\n\n⚠️ В этой категории ${productsInCategory.length} товар(ов). Сначала переместите или удалите их, либо категория не удалится.`
      : `Удалить категорию «${categoryName}»?`

    if (!(await confirmDialog({ title: 'Удалить категорию?', message, confirmLabel: 'Удалить' }))) return
    try {
      const res = await authFetch(`${API_BASE_URL}/api/categories/${categoryId}`, { method: 'DELETE' })
      if (!res.ok) {
        const err = await res.json().catch(() => null)
        if (res.status === 409) {
          toast(`Невозможно удалить категорию «${categoryName}»: к ней привязаны товары.\n\nСначала переместите все товары в другую категорию или удалите их.`, 'error', 6000)
        } else {
          toast(err?.detail || `Ошибка ${res.status}`, 'error')
        }
        return
      }
      loadCategories()
      loadProducts()
    } catch { toast('Ошибка сети', 'error') }
  }

  // Порядок категорий. На проде sort_order у всех категорий = 0: обмен значениями
  // двух соседей не работал, а «позиционный» обмен отправлял категорию в конец
  // списка (единица после тринадцати нулей). Присваиваем позиции ВСЕМ категориям
  // по текущему порядку списка — как в moveBanner.
  const moveCategory = async (category: Category, dir: -1 | 1) => {
    const idx = categories.findIndex(c => c.id === category.id)
    const target = idx + dir
    if (idx < 0 || target < 0 || target >= categories.length) return
    const reordered = [...categories]
    ;[reordered[idx], reordered[target]] = [reordered[target], reordered[idx]]
    try {
      await Promise.all(reordered.map((c, position) => c.sort_order === position
        ? Promise.resolve(null)
        : authFetch(`${API_BASE_URL}/api/categories/${c.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sort_order: position }) })))
      loadCategories()
    } catch { toast('Не удалось изменить порядок', 'error') }
  }

  // Brand actions
  const saveBrand = async (data: Record<string, unknown>) => {
    // Переименование бренда каскадно обновляет название у всех его товаров на бэке —
    // честно сообщаем об этом и перезагружаем список товаров
    const renamed = Boolean(editingBrand && typeof data.name === 'string' && data.name !== editingBrand.name)
    try {
      const url = editingBrand ? `${API_BASE_URL}/api/brands/${editingBrand.id}` : `${API_BASE_URL}/api/brands`
      const res = await authFetch(url, {
        method: editingBrand ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || 'Не удалось сохранить бренд')
      }
      setIsBrandModalOpen(false)
      setEditingBrand(null)
      loadBrands()
      if (renamed) {
        toast('Название обновлено у всех товаров бренда', 'success')
        loadProducts()
      }
    } catch (err) { toast(err instanceof Error ? err.message : 'Ошибка', 'error') }
  }

  const deleteBrand = async (brand: Brand) => {
    if (!(await confirmDialog({ title: 'Удалить бренд?', message: `Удалить бренд «${brand.name}»?`, confirmLabel: 'Удалить' }))) return
    try {
      const res = await authFetch(`${API_BASE_URL}/api/brands/${brand.id}`, { method: 'DELETE' })
      if (res.status === 409) {
        // Бренд привязан к товарам — сервер объясняет, чем грозит удаление; спрашиваем ещё раз
        const err = await res.json().catch(() => null)
        const detail = typeof err?.detail === 'string' ? err.detail : `К бренду «${brand.name}» привязаны товары.`
        if (!(await confirmDialog({ title: 'Бренд используется', message: `${detail}\n\nУдалить всё равно?`, confirmLabel: 'Удалить всё равно' }))) return
        const forceRes = await authFetch(`${API_BASE_URL}/api/brands/${brand.id}?force=true`, { method: 'DELETE' })
        if (!forceRes.ok) {
          const forceErr = await forceRes.json().catch(() => null)
          toast(typeof forceErr?.detail === 'string' ? forceErr.detail : 'Не удалось удалить бренд', 'error')
          return
        }
        loadBrands()
        loadProducts()
        return
      }
      if (!res.ok) {
        const err = await res.json().catch(() => null)
        toast(typeof err?.detail === 'string' ? err.detail : 'Не удалось удалить бренд', 'error')
        return
      }
      loadBrands()
    } catch { toast('Не удалось удалить бренд', 'error') }
  }

  // Trade-in actions
  const saveTradeInOffer = async (data: Record<string, unknown>) => {
    try {
      const url = editingTradeInOffer
        ? `${API_BASE_URL}/api/trade-in/${editingTradeInOffer.id}`
        : `${API_BASE_URL}/api/trade-in`
      const res = await authFetch(url, {
        method: editingTradeInOffer ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || 'Не удалось сохранить цену trade-in')
      }
      setIsTradeInModalOpen(false)
      setEditingTradeInOffer(null)
      loadTradeInOffers()
    } catch (err) { toast(err instanceof Error ? err.message : 'Ошибка', 'error') }
  }

  const deleteTradeInOffer = async (offer: TradeInOffer) => {
    if (!(await confirmDialog({ title: 'Удалить позицию trade-in?', message: `«${offer.name}» пропадёт из калькулятора оценки.`, confirmLabel: 'Удалить' }))) return
    try {
      const res = await authFetch(`${API_BASE_URL}/api/trade-in/${offer.id}`, { method: 'DELETE' })
      if (!res.ok) throw new Error('Ошибка')
      loadTradeInOffers()
    } catch { toast('Не удалось удалить позицию trade-in', 'error') }
  }

  // Weekly slides actions
  const saveSlide = async (data: Record<string, unknown>, slideId?: string): Promise<string | null> => {
    try {
      const url = slideId
        ? `${API_BASE_URL}/api/weekly-slides/${slideId}`
        : `${API_BASE_URL}/api/weekly-slides`
      const res = await authFetch(url, {
        method: slideId ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      })
      if (!res.ok) { const e = await res.json(); throw new Error(e.detail || 'Ошибка') }
      const saved = await res.json()
      loadSlides()
      return saved.id as string
    } catch (err) { toast(err instanceof Error ? err.message : 'Ошибка', 'error'); return null }
  }

  const deleteSlide = async (slideId: string) => {
    if (!(await confirmDialog({ title: 'Удалить слайд?', message: 'Слайд «Товары недели» будет удалён.', confirmLabel: 'Удалить' }))) return
    try {
      await authFetch(`${API_BASE_URL}/api/weekly-slides/${slideId}`, { method: 'DELETE' })
      loadSlides()
    } catch { toast('Ошибка', 'error') }
  }

  const toggleSlideActive = async (slide: WeeklySlide) => {
    try {
      await authFetch(`${API_BASE_URL}/api/weekly-slides/${slide.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: !slide.is_active }),
      })
      loadSlides()
    } catch { toast('Ошибка', 'error') }
  }

  // Hero banners actions
  const saveBanner = async (data: Record<string, unknown>, bannerId?: string): Promise<string | null> => {
    try {
      const url = bannerId ? `${API_BASE_URL}/api/hero-banners/${bannerId}` : `${API_BASE_URL}/api/hero-banners`
      const res = await authFetch(url, {
        method: bannerId ? 'PATCH' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      })
      if (!res.ok) { const e = await res.json(); throw new Error(e.detail || 'Ошибка') }
      const saved = await res.json()
      loadBanners()
      return saved.id as string
    } catch (err) { toast(err instanceof Error ? err.message : 'Ошибка', 'error'); return null }
  }

  const deleteBanner = async (bannerId: string) => {
    if (!(await confirmDialog({ title: 'Удалить баннер?', message: 'Баннер главной страницы будет удалён.', confirmLabel: 'Удалить' }))) return
    try {
      await authFetch(`${API_BASE_URL}/api/hero-banners/${bannerId}`, { method: 'DELETE' })
      loadBanners()
    } catch { toast('Ошибка', 'error') }
  }

  const toggleBannerActive = async (banner: HeroBanner) => {
    try {
      await authFetch(`${API_BASE_URL}/api/hero-banners/${banner.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: !banner.is_active }),
      })
      loadBanners()
    } catch { toast('Ошибка', 'error') }
  }

  // Порядок баннеров. У старых записей sort_order совпадает (на проде четыре нуля):
  // обмен значениями двух нулей ничего не менял, а после перезагрузки список
  // пересортировывался как попало. Поэтому сортируем со стабильным вторым ключом,
  // а при перестановке присваиваем ВСЕМ баннерам позиции по списку.
  const sortBanners = (list: HeroBanner[]) => [...list].sort((a, b) => a.sort_order - b.sort_order || a.id.localeCompare(b.id))
  const moveBanner = async (banner: HeroBanner, dir: -1 | 1) => {
    const sorted = sortBanners(banners)
    const idx = sorted.findIndex(b => b.id === banner.id)
    const target = idx + dir
    if (idx < 0 || target < 0 || target >= sorted.length) return
    const reordered = [...sorted]
    ;[reordered[idx], reordered[target]] = [reordered[target], reordered[idx]]
    try {
      await Promise.all(reordered.map((b, position) => b.sort_order === position
        ? Promise.resolve(null)
        : authFetch(`${API_BASE_URL}/api/hero-banners/${b.id}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sort_order: position }) })))
      loadBanners()
    } catch { toast('Не удалось изменить порядок', 'error') }
  }

  // Filtering
  const filterProducts = (list: Product[]) => {
    const byCategory = categoryFilter === null ? list : list.filter(p => p.category_id === categoryFilter)
    if (!searchQuery.trim()) return byCategory
    // Токены по началу слов + ранжирование: «watch se» не тащит каждый ремешок из-за «se» в «Case»
    return rankSearch(byCategory, searchQuery, p => `${p.name} ${p.brand ?? ''} ${p.sku ?? ''} ${p.model ?? ''}`)
  }

  const quickFiltersCount = categories.reduce((total, category) => total + getCategoryQuickFilters(category).length, 0)
  const configuredFieldsCount = categories.reduce((total, category) => total + getCategoryProductFields(category).length, 0)
  const openCategorySettings = (category: Category | null, section: CategorySettingsSection = null) => {
    setEditingCategory(category)
    setCategorySettingsSection(section)
    setIsCategoryModalOpen(true)
  }

  if (!isAuthenticated) return null

  if (isLoading) return <AdminShellSkeleton />

  const ORDERS_PER_PAGE = 15
  const filteredOrders = orders.filter(o => {
    if (statusFilter !== 'all' && o.status !== statusFilter) return false
    const q = orderSearch.trim().toLowerCase()
    if (!q) return true
    return [o.order_number, o.customer_name, o.customer_phone, o.customer_email, o.shipping_city, o.shipping_address]
      .some(v => String(v ?? '').toLowerCase().includes(q))
  })
  const orderPageCount = Math.max(1, Math.ceil(filteredOrders.length / ORDERS_PER_PAGE))
  const safeOrderPage = Math.min(orderPage, orderPageCount)
  const pagedOrders = filteredOrders.slice((safeOrderPage - 1) * ORDERS_PER_PAGE, safeOrderPage * ORDERS_PER_PAGE)

  const newProductsCount = products.filter(p => (p.condition || 'new') === 'new').length
  const preorderCount = products.filter(p => p.is_preorder).length
  const preorderWithoutDate = products.filter(p => p.is_preorder && !p.preorder_expected_at && !(p.preorder_note || '').trim()).length
  const categoriesWithoutSchema = categories.filter(category => getCategoryProductFields(category).length === 0).length
  const meta = ADMIN_SECTION_META[activeTab]
  const todayLabel = new Date().toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' })
  const hiddenCount = products.filter(p => (p.condition || 'new') === 'new' && !p.is_active).length
  const outOfStockCount = products.filter(p => (p.condition || 'new') === 'new' && p.is_active && p.stock_quantity <= 0).length
  const lastPendingAt = pendingOrders.reduce<string | null>((latest, o) => (!latest || o.created_at > latest ? o.created_at : latest), null)
  const recentOrders = [...orders].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0)).slice(0, 8)
  // Строка под заголовком — живой статус раздела, а не справка
  const pageDescription = activeTab === 'overview'
    ? `${greetingByHour()}! ${todayLabel} · вот что требует внимания`
    : activeTab === 'orders'
      ? (pendingOrders.length
          ? `${pendingOrders.length} ${pluralRu(pendingOrders.length, 'новый заказ ждёт', 'новых заказа ждут', 'новых заказов ждут')} подтверждения · последний ${timeAgo(lastPendingAt)}`
          : 'Новых заказов нет · клик по строке открывает состав, адрес и смену статуса')
      : activeTab === 'products'
        ? `${newProductsCount} ${pluralRu(newProductsCount, 'товар', 'товара', 'товаров')} в каталоге · скрыто ${hiddenCount} · без остатка ${outOfStockCount}`
        : activeTab === 'preorder'
          ? (preorderCount
              ? `${preorderCount} ${pluralRu(preorderCount, 'товар', 'товара', 'товаров')} по предзаказу${preorderWithoutDate ? ` · без даты ${preorderWithoutDate}` : ''} · когда товар приедет, отметьте его и перенесите в каталог одной кнопкой`
              : meta.description)
          : meta.description
  const pageLive = pendingOrders.length > 0 && (activeTab === 'orders' || activeTab === 'overview')

  // Главное действие раздела живёт в шапке, а не внутри списка — одна точка входа на экране
  const pageActions = (() => {
    switch (activeTab) {
      case 'products':
        return (
          <>
            <button type="button" onClick={() => setPriceCommandOpen(open => !open)} aria-pressed={priceCommandOpen} className={priceCommandOpen ? BTN_PRIMARY : BTN_SECONDARY} title="Изменить цены одной фразой: «наушники apple +2000»"><AdminIcon name="ruble" className="h-4 w-4" />Цены командой</button>
            <button type="button" onClick={() => setIsGroupModalOpen(true)} className={BTN_SECONDARY}><AdminIcon name="layers" className="h-4 w-4" />Создать группу</button>
            <button type="button" onClick={() => { setEditingProduct(null); setIsUsedProductMode(false); setIsProductModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Добавить товар</button>
          </>
        )
      case 'preorder':
        return <button type="button" onClick={() => setPreorderAddOpen(true)} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Добавить товары</button>
      case 'gta6':
        return <button type="button" onClick={openGta6NewProduct} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Создать товар для страницы</button>
      case 'used':
        return <button type="button" onClick={() => { setEditingProduct(null); setIsUsedProductMode(true); setIsProductModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Добавить Б/У товар</button>
      case 'categories':
      case 'fields':
      case 'quickfilters':
        return <button type="button" onClick={() => openCategorySettings(null)} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Новая категория</button>
      case 'banners':
        return <button type="button" onClick={() => { setEditingBanner(null); setIsBannerModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Новый баннер</button>
      case 'brands':
        return <button type="button" onClick={() => { setEditingBrand(null); setIsBrandModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Новый бренд</button>
      case 'tradein':
        return <button type="button" onClick={() => { setEditingTradeInOffer(null); setIsTradeInModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Устройство</button>
      case 'slides':
        return <button type="button" onClick={() => { setEditingSlide(null); setIsSlideModalOpen(true) }} className={BTN_PRIMARY}><AdminIcon name="plus" className="h-4 w-4" />Новый слайд</button>
      case 'orders':
        return <button type="button" onClick={() => { loadOrders(); loadPendingOrders() }} className={BTN_SECONDARY}><AdminIcon name="refresh" className="h-4 w-4" />Обновить</button>
      default:
        return null
    }
  })()

  // Палитра ⌘K ищет по тому, что уже загружено на странице
  const paletteSearch = (query: string): PaletteItem[] => {
    const q = query.trim().toLowerCase()
    const sections: PaletteItem[] = ADMIN_NAV.flatMap(group => group.items).map(item => ({
      id: `section-${item.id}`, group: 'Разделы', title: item.label, subtitle: item.hint, icon: item.icon, onSelect: () => setActiveTab(item.id),
    }))
    if (!q) return sections
    const has = (...values: (string | null | undefined)[]) => values.some(v => typeof v === 'string' && v.toLowerCase().includes(q))
    const items: PaletteItem[] = sections.filter(item => has(item.title, item.subtitle))
    const seenOrders = new Set<string>()
    for (const order of [...pendingOrders, ...orders]) {
      if (seenOrders.has(order.id)) continue
      seenOrders.add(order.id)
      if (!has(order.order_number, order.customer_name, order.customer_phone, order.customer_email, order.shipping_city)) continue
      items.push({
        id: `order-${order.id}`, group: 'Заказы', icon: 'orders',
        title: `${order.order_number} · ${order.customer_name}`,
        subtitle: `${formatPrice(Number(order.total_amount) || 0)} · ${STATUS_CONFIG[order.status]?.label ?? order.status}`,
        onSelect: () => { setActiveTab('orders'); loadOrderDetail(order.id) },
      })
      if (items.length > 40) break
    }
    for (const product of rankSearch(products, query, p => `${p.name} ${p.brand ?? ''} ${p.sku ?? ''} ${p.model ?? ''}`).slice(0, 8)) {
      items.push({
        id: `product-${product.id}`, group: 'Товары', icon: 'box',
        title: product.name,
        subtitle: [product.brand, formatPrice(product.discount_price ?? product.price), product.is_active ? null : 'скрыт из каталога'].filter(Boolean).join(' · '),
        onSelect: () => { setActiveTab(product.condition === 'used' ? 'used' : 'products'); setEditingProduct(product); setIsUsedProductMode(product.condition === 'used'); setIsProductModalOpen(true) },
      })
    }
    for (const category of categories) {
      if (!has(category.name, category.slug)) continue
      items.push({ id: `category-${category.id}`, group: 'Категории', icon: 'folder', title: category.name, subtitle: `/${category.slug}`, onSelect: () => { setActiveTab('categories'); openCategorySettings(category) } })
    }
    for (const brand of brands) {
      if (!has(brand.name, brand.slug)) continue
      items.push({ id: `brand-${brand.id}`, group: 'Бренды', icon: 'tag', title: brand.name, subtitle: `/${brand.slug}`, onSelect: () => { setActiveTab('brands'); setEditingBrand(brand); setIsBrandModalOpen(true) } })
    }
    return items
  }

  return (
    <>
      <ToastHost />
      <ConfirmHost />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} search={paletteSearch} />
      <AdminShell
        active={meta.navId}
        onNavigate={setActiveTab}
        counts={{ products: newProductsCount, preorder: preorderCount, categories: categories.length, brands: brands.length, banners: banners.length, tradein: tradeInOffers.length }}
        attention={{ orders: pendingOrders.length }}
        title={meta.title}
        eyebrow={meta.eyebrow}
        description={pageDescription}
        live={pageLive}
        actions={pageActions}
        layout={layout}
        onToggleLayout={toggleLayout}
        onOpenSearch={() => setPaletteOpen(true)}
        onLogout={() => { logout(); navigate('/login') }}
      >
        {activeTab === 'visits' && (
          <iframe
            title="Заявки на визит"
            src="/api/v1/admin/visits/embedded"
            className={`block w-full border-0 ${layout === 'dock'
              ? 'h-[calc(100dvh-10.75rem-env(safe-area-inset-bottom))] sm:h-[calc(100dvh-11.75rem-env(safe-area-inset-bottom))]'
              : 'h-[calc(100dvh-5rem)] lg:h-[calc(100dvh-1.5rem)]'}`}
          />
        )}
        {/* ============ OVERVIEW ============ */}
        {activeTab === 'overview' && (
          <OverviewTab
            authFetch={authFetch}
            products={products}
            categoriesWithoutSchema={categoriesWithoutSchema}
            pendingOrders={pendingOrders}
            recentOrders={recentOrders}
            statusMeta={STATUS_CONFIG}
            onOpenOrder={loadOrderDetail}
            onGoTo={(section, opts) => {
              if (opts?.orderStatus) { setStatusFilter(opts.orderStatus); setOrderPage(1) }
              setActiveTab(section)
            }}
            onEditProduct={product => { setEditingProduct(product); setIsUsedProductMode(product.condition === 'used'); setIsProductModalOpen(true) }}
            onNewProduct={() => { setEditingProduct(null); setIsUsedProductMode(false); setIsProductModalOpen(true) }}
            onNewGroup={() => setIsGroupModalOpen(true)}
            onNewCategory={() => openCategorySettings(null)}
            onNewBanner={() => { setEditingBanner(null); setIsBannerModalOpen(true) }}
            imageUrl={getImageUrl}
          />
        )}

        {/* Вкладки внутри «Категорий»: список, схема полей, кнопки моделей */}
        {(activeTab === 'categories' || activeTab === 'fields' || activeTab === 'quickfilters') && (
          <SegmentedTabs
            items={CATEGORY_SEGMENTS.map(segment => ({
              ...segment,
              count: segment.id === 'categories' ? categories.length : segment.id === 'fields' ? configuredFieldsCount : quickFiltersCount,
            }))}
            value={activeTab}
            onChange={setActiveTab}
          />
        )}

        {/* ============ ANALYTICS TAB ============ */}
        {activeTab === 'analytics' && <AnalyticsTab authFetch={authFetch} embedded />}

        {/* ============ ORDERS TAB ============ */}
        {activeTab === 'orders' && (
          <>
            {/* Фильтры */}
            <div className="mb-4 flex flex-wrap gap-2">
              {[
                { id: 'all', label: 'Все', count: orders.length },
                { id: 'pending', label: 'Новые', count: pendingOrders.length },
                { id: 'confirmed', label: 'Подтверждённые', count: orders.filter(o => o.status === 'confirmed').length },
                { id: 'processing', label: 'В работе', count: orders.filter(o => o.status === 'processing').length },
                { id: 'shipped', label: 'Отправлены', count: orders.filter(o => o.status === 'shipped').length },
                { id: 'delivered', label: 'Доставлены', count: orders.filter(o => o.status === 'delivered').length },
              ].map(f => (
                <button
                  key={f.id}
                  onClick={() => { setStatusFilter(f.id); setOrderPage(1) }}
                  className={`flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium transition ${
                    statusFilter === f.id ? 'bg-white text-slate-950' : 'bg-white/[0.06] text-slate-300 hover:bg-white/10 hover:text-white'
                  }`}
                >
                  {f.label}
                  {f.count > 0 && (
                    <span className={`rounded-full px-1.5 text-xs font-bold ${
                      statusFilter === f.id ? 'bg-black/10 text-slate-700' : 'bg-white/10 text-slate-400'
                    }`}>{f.count}</span>
                  )}
                </button>
              ))}
            </div>

            {/* Поиск по заказам */}
            <div className="relative mb-4 max-w-md">
              <AdminIcon name="search" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
              <input
                value={orderSearch}
                onChange={e => { setOrderSearch(e.target.value); setOrderPage(1) }}
                placeholder="Поиск: номер, имя, телефон, email, город…"
                className="w-full rounded-xl border border-white/10 bg-white/5 py-2.5 pl-9 pr-9 text-sm text-white placeholder-slate-500 outline-none focus:border-yellow-400/50"
              />
              {orderSearch && (
                <button onClick={() => { setOrderSearch(''); setOrderPage(1) }} className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-500 hover:text-white" aria-label="Очистить">✕</button>
              )}
            </div>

            {orders.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center">
                <div className="text-5xl mb-4">📭</div>
                <div className="text-xl font-semibold text-white">Заказов нет</div>
              </div>
            ) : filteredOrders.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-12 text-center">
                <div className="text-4xl mb-3">🔍</div>
                <div className="text-lg font-semibold text-white">Ничего не найдено</div>
                <div className="mt-1 text-sm text-slate-400">Измените запрос или фильтр статуса</div>
              </div>
            ) : (
              <>
                <div className="hidden overflow-x-auto rounded-2xl border border-white/10 md:block">
                  <div className="min-w-[900px]">
                    {/* Шапка */}
                    <div className="grid grid-cols-[140px_1fr_1fr_140px_120px_140px] bg-white/5 px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-widest border-b border-white/10">
                      <span>Номер</span>
                      <span>Клиент</span>
                      <span>Город / Адрес</span>
                      <span>Дата</span>
                      <span className="text-right">Сумма</span>
                      <span className="text-right">Статус</span>
                    </div>
                    {/* Строки */}
                    {pagedOrders.map((order, idx) => {
                      const cfg = STATUS_CONFIG[order.status]
                      return (
                        <div
                          key={order.id}
                          onClick={() => loadOrderDetail(order.id)}
                          className={`grid grid-cols-[140px_1fr_1fr_140px_120px_140px] items-center px-5 py-4 cursor-pointer transition-colors hover:bg-white/8 ${
                            idx !== pagedOrders.length - 1 ? 'border-b border-white/5' : ''
                          }`}
                        >
                          <div className="flex flex-col items-start gap-1">
                            <span className="font-mono text-sm font-bold text-yellow-400">{order.order_number}</span>
                            {order.source === 'avito' && <AvitoChip />}{order.is_preorder && <PreorderChip />}{order.gift && <GiftChip gift={order.gift} />}
                          </div>

                          <div className="pr-4 min-w-0">
                            <div className="text-sm font-semibold text-white truncate">{order.customer_name}</div>
                            <div className="text-xs text-slate-500 truncate mt-0.5">{order.customer_phone || order.customer_email}</div>
                          </div>

                          <div className="pr-4 min-w-0">
                            <div className="text-sm text-slate-300 truncate">{order.shipping_city}</div>
                            <div className="text-xs text-slate-500 truncate mt-0.5">{order.shipping_address}</div>
                          </div>

                          <div className="text-xs text-slate-400">
                            {new Date(order.created_at).toLocaleString('ru-RU', {
                              day: '2-digit', month: '2-digit', year: '2-digit',
                              hour: '2-digit', minute: '2-digit'
                            })}
                          </div>

                          <div className="text-right text-sm font-bold text-yellow-400">
                            {formatPrice(order.total_amount || 0)}
                          </div>

                          <div className="flex justify-end">
                            <span className={`inline-flex items-center gap-1 rounded-lg px-3 py-1 text-xs font-semibold ${cfg?.bg || 'bg-white/10'} ${cfg?.color || 'text-slate-300'}`}>
                              <span className="h-1.5 w-1.5 rounded-full bg-current" />{cfg?.label || order.status}
                            </span>
                          </div>

                          {/* Последний комментарий сотрудников — второй строкой под клиентом и адресом */}
                          <LastCommentLine
                            preview={order.last_comment}
                            count={order.comments_count}
                            className="col-start-2 col-end-4 mt-2 pr-4"
                          />
                        </div>
                      )
                    })}
                  </div>
                </div>

                {/* Мобильные карточки заказов (вместо таблицы на узких экранах) */}
                <div className="space-y-3 md:hidden">
                  {pagedOrders.map(order => {
                    const cfg = STATUS_CONFIG[order.status]
                    return (
                      <div
                        key={order.id}
                        onClick={() => loadOrderDetail(order.id)}
                        className="cursor-pointer rounded-2xl border border-white/10 bg-white/5 p-4 transition-colors hover:bg-white/10"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex items-center gap-2 font-mono text-sm font-bold text-yellow-400">{order.order_number}{order.source === 'avito' && <AvitoChip />}{order.is_preorder && <PreorderChip />}{order.gift && <GiftChip gift={order.gift} />}</span>
                          <span className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold ${cfg?.bg || 'bg-white/10'} ${cfg?.color || 'text-slate-300'}`}>
                            <span className="h-1.5 w-1.5 rounded-full bg-current" />{cfg?.label || order.status}
                          </span>
                        </div>
                        <div className="mt-2 text-sm font-semibold text-white">{order.customer_name}</div>
                        <div className="text-xs text-slate-500">{order.customer_phone || order.customer_email}</div>
                        <div className="mt-1 text-xs text-slate-400">{order.shipping_city}{order.shipping_address ? `, ${order.shipping_address}` : ''}</div>
                        <div className="mt-2 flex items-center justify-between">
                          <span className="text-xs text-slate-500">
                            {new Date(order.created_at).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' })}
                          </span>
                          <span className="text-sm font-bold text-yellow-400">{formatPrice(order.total_amount || 0)}</span>
                        </div>
                        <LastCommentLine preview={order.last_comment} count={order.comments_count} className="mt-2 border-t border-white/5 pt-2" />
                      </div>
                    )
                  })}
                </div>

                {orderPageCount > 1 && (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm text-slate-400">
                    <span>Показаны {(safeOrderPage - 1) * ORDERS_PER_PAGE + 1}–{Math.min(safeOrderPage * ORDERS_PER_PAGE, filteredOrders.length)} из {filteredOrders.length}</span>
                    <div className="flex items-center gap-2">
                      <button onClick={() => setOrderPage(p => Math.max(1, p - 1))} disabled={safeOrderPage <= 1} className="rounded-lg bg-white/10 px-3 py-1.5 font-medium text-white transition hover:bg-white/20 disabled:opacity-40">← Назад</button>
                      <span className="px-1 text-white">{safeOrderPage} / {orderPageCount}</span>
                      <button onClick={() => setOrderPage(p => Math.min(orderPageCount, p + 1))} disabled={safeOrderPage >= orderPageCount} className="rounded-lg bg-white/10 px-3 py-1.5 font-medium text-white transition hover:bg-white/20 disabled:opacity-40">Вперёд →</button>
                    </div>
                  </div>
                )}
              </>
            )}
          </>
        )}

        {/* ============ PRODUCTS TAB ============ */}
        {activeTab === 'products' && priceCommandOpen && (
          <div className="mb-4"><PriceCommandBar onApplied={loadProducts} autoFocus /></div>
        )}
        {activeTab === 'products' && (
          <ProductsSection
            products={filterProducts(products).filter(p => (p.condition || 'new') === 'new')}
            categories={categories}
            categoryFilter={categoryFilter}
            setCategoryFilter={setCategoryFilter}
            searchQuery={searchQuery}
            setSearchQuery={setSearchQuery}
            onEdit={(p) => { setEditingProduct(p); setIsUsedProductMode(false); setIsProductModalOpen(true) }}
            onNew={() => { setEditingProduct(null); setIsUsedProductMode(false); setIsProductModalOpen(true) }}
            onDelete={deleteProduct}
            onToggleFeatured={toggleFeatured}
            onToggleActive={toggleActive}
            onRefresh={loadProducts}
            authFetch={authFetch}
            onCreateGroup={() => setIsGroupModalOpen(true)}
            hideActions
          />
        )}

        {/* ============ PREORDER TAB ============ */}
        {activeTab === 'preorder' && (
          <PreorderSection
            products={products}
            categories={categories}
            authFetch={authFetch}
            imageUrl={getImageUrl}
            onEdit={(p) => { setEditingProduct(p); setIsUsedProductMode(false); setIsProductModalOpen(true) }}
            onRefresh={loadProducts}
            addOpen={preorderAddOpen}
            setAddOpen={setPreorderAddOpen}
          />
        )}

        {activeTab === 'installs' && <InstallsSection authFetch={authFetch} />}

        {activeTab === 'avito' && <AvitoBotSection authFetch={authFetch} />}

        {activeTab === 'gta6' && (
          <Gta6Section
            products={products}
            authFetch={authFetch}
            imageUrl={getImageUrl}
            compressImage={compressImageForUpload}
            reloadKey={gta6ReloadKey}
            onCreate={openGta6NewProduct}
            onEdit={(p) => { setEditingProduct(p); setIsUsedProductMode(false); setIsProductModalOpen(true) }}
          />
        )}

        {/* ============ USED PRODUCTS TAB ============ */}
        {activeTab === 'used' && (
          <ProductsSection
            products={filterProducts(products).filter(p => p.condition === 'used')}
            categories={categories}
            categoryFilter={categoryFilter}
            setCategoryFilter={setCategoryFilter}
            searchQuery={searchQuery}
            setSearchQuery={setSearchQuery}
            onEdit={(p) => { setEditingProduct(p); setIsUsedProductMode(true); setIsProductModalOpen(true) }}
            onNew={() => { setEditingProduct(null); setIsUsedProductMode(true); setIsProductModalOpen(true) }}
            onDelete={deleteProduct}
            onToggleFeatured={toggleFeatured}
            onToggleActive={toggleActive}
            onRefresh={loadProducts}
            isUsedMode
            authFetch={authFetch}
            hideActions
          />
        )}

        {/* ============ PRODUCT FIELDS TAB ============ */}
        {activeTab === 'fields' && (
          <>
            <div className="grid gap-3 lg:grid-cols-2">
              {categories.map(category => {
                const fields = getCategoryProductFields(category)
                const variants = fields.filter(field => field.is_variant)
                return <div key={category.id} className="rounded-2xl border border-white/10 bg-white/5 p-5"><div className="flex items-start justify-between gap-3"><div><h3 className="font-semibold text-white">{category.name}</h3><p className="mt-1 text-xs text-slate-500">{fields.length ? `${fields.length} полей · ${variants.length} в вариантах` : 'Схема ещё не настроена'}</p></div><button onClick={() => openCategorySettings(category, 'fields')} className="rounded-xl bg-yellow-400 px-3 py-2 text-xs font-semibold text-gray-900 hover:bg-yellow-300">Настроить</button></div><div className="mt-4 flex flex-wrap gap-1.5">{fields.length ? fields.map(field => <span key={field.key} className={`rounded-lg px-2 py-1 text-xs ${field.is_variant ? 'bg-yellow-400/15 text-yellow-300' : 'bg-white/10 text-slate-300'}`}>{field.label}{field.is_variant ? ' · вариант' : ''}</span>) : <span className="text-sm text-slate-500">Полей пока нет. Нажмите «Настроить» — добавьте характеристики вручную или примените готовый шаблон.</span>}</div></div>
              })}
            </div>
          </>
        )}

        {/* ============ QUICK CATALOG MODELS TAB ============ */}
        {activeTab === 'quickfilters' && (
          <>
            <div className="grid gap-3 lg:grid-cols-2">
              {categories.map(category => { const filters = getCategoryQuickFilters(category); return <div key={category.id} className="rounded-2xl border border-white/10 bg-white/5 p-5"><div className="flex items-start justify-between gap-3"><div><h3 className="font-semibold text-white">{category.name}</h3><p className="mt-1 text-xs text-slate-500">{filters.length ? `${filters.length} кнопок отображается` : 'Кнопки ещё не настроены'}</p></div><button onClick={() => openCategorySettings(category, 'filters')} className="rounded-xl bg-yellow-400 px-3 py-2 text-xs font-semibold text-gray-900 hover:bg-yellow-300">Настроить</button></div><div className="mt-4 flex flex-wrap gap-1.5">{filters.length ? filters.map((filter, index) => <span key={`${filter.label}-${index}`} className="rounded-full bg-white/10 px-2.5 py-1 text-xs text-white">{filter.label}</span>) : <span className="text-sm text-slate-500">Добавьте первую быструю модель для этой категории.</span>}</div></div> })}
            </div>
          </>
        )}

        {/* ============ CATEGORIES TAB ============ */}
        {activeTab === 'categories' && (
          <>
            {categories.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center">
                <div className="text-6xl mb-4">📁</div>
                <div className="text-xl font-semibold text-white mb-2">Категорий пока нет</div>
                <p className="text-slate-400 mb-6">Создайте первую категорию для организации товаров</p>
                <button
                  onClick={() => openCategorySettings(null)}
                  className="rounded-xl bg-yellow-400 px-6 py-3 font-semibold text-gray-900 hover:bg-yellow-300"
                >
                  + Создать категорию
                </button>
              </div>
            ) : (
              <div className="space-y-3">
                {categories.map((category, catIdx) => {
                  const productCount = products.filter(p => p.category_id === category.id).length
                  return (
                    <div key={category.id} className="group rounded-2xl bg-white/5 hover:bg-white/[0.08] transition-colors overflow-hidden">
                      <div className="flex flex-wrap items-center gap-4 p-4">
                        {/* Image */}
                        <div className="flex h-16 w-16 flex-shrink-0 items-center justify-center rounded-2xl bg-white/10 overflow-hidden">
                          {category.image_url ? (
                            <img src={getImageUrl(category.image_url)} alt="" className="h-full w-full object-cover" />
                          ) : (
                            <AdminIcon name="folder" className="h-6 w-6 text-slate-500" />
                          )}
                        </div>

                        {/* Info */}
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center gap-2">
                            <div className="font-semibold text-white truncate">{category.name}</div>
                            {!category.is_active && (
                              <span className="flex-shrink-0 rounded-full bg-red-900/50 px-2 py-0.5 text-[10px] font-bold text-red-400 uppercase">Скрыта</span>
                            )}
                          </div>
                          <div className="text-sm text-slate-500">/{category.slug}</div>
                          {category.description && (
                            <p className="mt-1 text-xs text-slate-400 line-clamp-1">{category.description}</p>
                          )}
                        </div>

                        {/* Product count */}
                        <div className="flex-shrink-0 text-center px-3">
                          <div className="text-lg font-bold text-white">{productCount}</div>
                          <div className="text-[10px] text-slate-500 uppercase">товаров</div>
                        </div>

                        {/* Actions */}
                        <div className="flex w-full flex-shrink-0 flex-wrap justify-end gap-2 sm:w-auto">
                          <button
                            onClick={() => moveCategory(category, -1)}
                            disabled={catIdx === 0}
                            className="rounded-xl bg-white/10 px-2.5 py-2 text-sm text-white hover:bg-white/20 disabled:opacity-30 transition-colors"
                            title="Выше"
                          >
                            <AdminIcon name="arrowUp" className="h-4 w-4" />
                          </button>
                          <button
                            onClick={() => moveCategory(category, 1)}
                            disabled={catIdx === categories.length - 1}
                            className="rounded-xl bg-white/10 px-2.5 py-2 text-sm text-white hover:bg-white/20 disabled:opacity-30 transition-colors"
                            title="Ниже"
                          >
                            <AdminIcon name="arrowDown" className="h-4 w-4" />
                          </button>
                          <button
                            onClick={() => openCategorySettings(category)}
                            className="inline-flex items-center gap-1.5 rounded-xl bg-white/10 px-3 py-2 text-sm text-white hover:bg-white/20 transition-colors"
                            title="Название, картинка, поля и модели"
                          >
                            <AdminIcon name="settings" className="h-4 w-4" />Настроить
                          </button>
                          <button
                            onClick={() => deleteCategory(category.id)}
                            className="rounded-xl bg-rose-400/10 px-3 py-2 text-sm text-red-400 hover:bg-rose-400/25 transition-colors"
                            title="Удалить"
                           aria-label="Удалить">
                            <AdminIcon name="trash" className="h-4 w-4" />
                          </button>
                        </div>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </>
        )}

        {/* ============ BANNERS TAB ============ */}
        {activeTab === 'banners' && (
          <>
            {banners.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center">
                <div className="text-5xl mb-4">🖼</div>
                <div className="text-xl font-semibold text-white">Баннеров нет</div>
                <div className="mt-2 text-slate-400">Создайте первый баннер для главной страницы</div>
              </div>
            ) : (
              <div className="space-y-4">
                {sortBanners(banners).map((banner, i, arr) => (
                  <div key={banner.id} className={`overflow-hidden rounded-2xl border bg-white/5 ${banner.is_active ? 'border-white/10' : 'border-white/5 opacity-60'}`}>
                    <div className="flex flex-col gap-4 p-4 lg:flex-row lg:items-center">
                      {/* Мини-превью — как на сайте */}
                      <div className="flex min-w-0 flex-1 items-center gap-4 rounded-xl bg-gradient-to-br from-gray-50 via-white to-gray-100 p-4">
                        <div className="min-w-0 flex-1">
                          {banner.badge && (
                            <span className="inline-flex items-center gap-1 rounded-full border border-gray-200 bg-white px-2 py-0.5 text-[10px] font-medium text-gray-700">
                              <span className="h-1.5 w-1.5 rounded-full bg-yellow-400" />{banner.badge}
                            </span>
                          )}
                          <div className="mt-1 text-lg font-bold leading-tight text-gray-900">
                            {banner.title} {banner.highlight && <span className="text-yellow-500">{banner.highlight}</span>}
                          </div>
                          {banner.description && <div className="mt-0.5 line-clamp-1 text-xs text-gray-500">{banner.description}</div>}
                          <div className="mt-2 flex flex-wrap gap-1.5">
                            {banner.cta_label && <span className="rounded-md bg-gray-900 px-2 py-0.5 text-[10px] font-semibold text-white">{banner.cta_label}</span>}
                            {banner.secondary_label && <span className="rounded-md border border-gray-300 px-2 py-0.5 text-[10px] font-semibold text-gray-700">{banner.secondary_label}</span>}
                          </div>
                        </div>
                        {banner.image
                          ? <img src={getImageUrl(banner.image)} alt="" className="h-16 w-16 flex-shrink-0 rounded-lg object-contain" />
                          : <div className="flex h-16 w-16 flex-shrink-0 items-center justify-center rounded-lg bg-gray-100 text-2xl">🖼</div>}
                      </div>

                      {/* Управление */}
                      <div className="flex items-center justify-between gap-2 lg:flex-col lg:items-end">
                        <div className="flex items-center gap-1.5">
                          <span className={`rounded-full px-2 py-0.5 text-[11px] ${banner.is_active ? 'bg-green-400/20 text-green-300' : 'bg-red-400/20 text-red-300'}`}>{banner.is_active ? 'Активен' : 'Скрыт'}</span>
                          <span className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-slate-400">#{i + 1}</span>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          <button onClick={() => moveBanner(banner, -1)} disabled={i === 0} className="rounded-lg bg-white/10 px-2.5 py-2 text-xs text-white hover:bg-white/20 disabled:opacity-30" title="Выше"><AdminIcon name="arrowUp" className="h-3.5 w-3.5" /></button>
                          <button onClick={() => moveBanner(banner, 1)} disabled={i === arr.length - 1} className="rounded-lg bg-white/10 px-2.5 py-2 text-xs text-white hover:bg-white/20 disabled:opacity-30" title="Ниже"><AdminIcon name="arrowDown" className="h-3.5 w-3.5" /></button>
                          <button onClick={() => toggleBannerActive(banner)} className="inline-flex items-center gap-1.5 rounded-lg bg-white/10 px-3 py-2 text-xs text-slate-300 hover:bg-white/20"><AdminIcon name={banner.is_active ? 'eyeOff' : 'eye'} className="h-3.5 w-3.5" />{banner.is_active ? 'Скрыть' : 'Показать'}</button>
                          <button onClick={() => { setEditingBanner(banner); setIsBannerModalOpen(true) }} className="inline-flex items-center gap-1.5 rounded-lg bg-white/10 px-3 py-2 text-xs text-white hover:bg-white/20"><AdminIcon name="edit" className="h-3.5 w-3.5" />Изменить</button>
                          <button onClick={() => deleteBanner(banner.id)} className="rounded-lg bg-rose-400/10 px-3 py-2 text-xs text-red-400 hover:bg-rose-400/25" aria-label="Удалить"><AdminIcon name="trash" className="h-4 w-4" /></button>
                        </div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {/* ============ BRANDS TAB ============ */}
        {activeTab === 'brands' && (
          <>
            {brands.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center text-slate-400">Добавьте первый бренд — он появится в форме товара.</div>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {brands.map(brand => (
                  <div key={brand.id} className="flex items-center gap-3 rounded-2xl bg-white/5 p-4 transition hover:bg-white/10">
                    <div className="flex h-11 w-11 items-center justify-center overflow-hidden rounded-xl bg-white/10 text-xl">
                      {brand.logo_url ? <img src={getImageUrl(brand.logo_url)} alt="" className="h-full w-full object-contain p-1" /> : <AdminIcon name="tag" className="h-5 w-5 text-slate-500" />}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-semibold text-white">{brand.name}</div>
                      <div className="text-xs text-slate-500">
                        /{brand.slug}
                        {typeof brand.products_count === 'number' && <span className="text-slate-400"> · {brand.products_count} товар(ов)</span>}
                      </div>
                      {!brand.is_active && <span className="text-xs text-red-400">Скрыт</span>}
                    </div>
                    <div className="flex gap-1">
                      <button onClick={() => { setEditingBrand(brand); setIsBrandModalOpen(true) }} className="rounded-lg bg-white/10 px-2.5 py-2 text-sm hover:bg-white/20" aria-label="Изменить"><AdminIcon name="edit" className="h-4 w-4" /></button>
                      <button onClick={() => deleteBrand(brand)} className="rounded-lg bg-rose-400/10 px-2.5 py-2 text-sm text-red-400 hover:bg-rose-400/25" aria-label="Удалить"><AdminIcon name="trash" className="h-4 w-4" /></button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}

        {/* ============ TRADE-IN TAB ============ */}
        {activeTab === 'tradein' && (
          <>
            {tradeInOffers.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center text-slate-400">Добавьте устройства и диапазоны оценки. После публикации они появятся в калькуляторе.</div>
            ) : (
              <div className="overflow-x-auto rounded-2xl border border-white/10">
                <div className="grid min-w-[680px] grid-cols-[1fr_1.4fr_0.8fr_0.8fr_90px_110px] gap-3 bg-white/5 px-4 py-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <span>Группа</span><span>Модель</span><span>От</span><span>До</span><span>Статус</span><span className="text-right">Действия</span>
                </div>
                {tradeInOffers.map(offer => (
                  <div key={offer.id} className="grid min-w-[680px] grid-cols-[1fr_1.4fr_0.8fr_0.8fr_90px_110px] items-center gap-3 border-t border-white/5 px-4 py-3 text-sm">
                    <div><div className="font-medium text-white">{offer.device_label}</div><div className="text-xs text-slate-500">{offer.device_type}</div></div>
                    <span className="truncate text-slate-200">{offer.name}</span>
                    <span className="font-medium text-yellow-300">{formatPrice(Number(offer.min_price))}</span>
                    <span className="font-medium text-yellow-300">{formatPrice(Number(offer.max_price))}</span>
                    <span className={offer.is_active ? 'text-green-400' : 'text-red-400'}>{offer.is_active ? 'Активна' : 'Скрыта'}</span>
                    <div className="flex justify-end gap-1"><button onClick={() => { setEditingTradeInOffer(offer); setIsTradeInModalOpen(true) }} className="rounded-lg bg-white/10 px-2.5 py-2 hover:bg-white/20" aria-label="Изменить"><AdminIcon name="edit" className="h-4 w-4" /></button><button onClick={() => deleteTradeInOffer(offer)} className="rounded-lg bg-rose-400/10 px-2.5 py-2 text-red-400 hover:bg-rose-400/25" aria-label="Удалить"><AdminIcon name="trash" className="h-4 w-4" /></button></div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
        {/* ============ SLIDES TAB ============ */}
        {activeTab === 'slides' && (
          <>
            {slides.length === 0 ? (
              <div className="rounded-2xl bg-white/5 p-16 text-center">
                <div className="text-5xl mb-4">🏞</div>
                <div className="text-xl font-semibold text-white">Слайдов нет</div>
                <div className="mt-2 text-slate-400">Создайте первый слайд для главной страницы</div>
              </div>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {slides.sort((a, b) => a.sort_order - b.sort_order).map(slide => (
                  <div key={slide.id} className="group relative rounded-2xl bg-white/5 overflow-hidden hover:bg-white/10 transition">
                    {/* Colored preview band */}
                    <div className={`h-2 ${slide.color?.includes('from-') ? slide.color : 'bg-gradient-to-r from-yellow-400 to-orange-400'}`} />

                    <div className="p-5">
                      {/* Badges row */}
                      <div className="mb-2 flex flex-wrap gap-1">
                        {slide.badge && <span className="rounded-full bg-yellow-400/20 px-2 py-0.5 text-xs text-yellow-300">{slide.badge}</span>}
                        {slide.is_new && <span className="rounded-full bg-green-400/20 px-2 py-0.5 text-xs text-green-300">Новинка</span>}
                        <span className={`rounded-full px-2 py-0.5 text-xs ${slide.is_active ? 'bg-green-400/20 text-green-300' : 'bg-red-400/20 text-red-300'}`}>
                          {slide.is_active ? 'Активен' : 'Скрыт'}
                        </span>
                        <span className="rounded-full bg-white/10 px-2 py-0.5 text-xs text-slate-400">#{slide.sort_order + 1}</span>
                      </div>

                      {/* Title */}
                      <div className="mb-1 text-base font-bold text-white leading-snug">{slide.title}</div>
                      {slide.description && <div className="mb-2 text-sm text-slate-400 line-clamp-2">{slide.description}</div>}
                      {slide.price && <div className="text-lg font-bold text-yellow-400">{slide.price} ₽</div>}

                      {/* Tags */}
                      {slide.tags && slide.tags.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1">
                          {slide.tags.map((t, i) => <span key={i} className="rounded bg-white/10 px-1.5 py-0.5 text-[11px] text-slate-300">{t}</span>)}
                        </div>
                      )}

                      {/* Actions */}
                      <div className="mt-4 flex gap-2">
                        <button
                          onClick={() => toggleSlideActive(slide)}
                          className={`flex-1 rounded-lg px-3 py-2 text-xs font-medium transition ${
                            slide.is_active ? 'bg-white/10 text-slate-300 hover:bg-red-900/40 hover:text-red-300' : 'bg-white/10 text-slate-300 hover:bg-green-900/40 hover:text-green-300'
                          }`}
                        >
                          {slide.is_active ? 'Скрыть' : 'Показать'}
                        </button>
                        <button
                          onClick={() => { setEditingSlide(slide); setIsSlideModalOpen(true) }}
                          className="rounded-lg bg-white/10 px-3 py-2 text-xs text-white hover:bg-white/20"
                        >Редактировать</button>
                        <button
                          onClick={() => deleteSlide(slide.id)}
                          className="rounded-lg bg-rose-400/10 px-3 py-2 text-xs text-red-400 hover:bg-rose-400/25"
                         aria-label="Удалить"><AdminIcon name="trash" className="h-4 w-4" /></button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </AdminShell>

      {/* ============ ORDER MODAL ============ */}
      {selectedOrder && (
        <OrderModal
          order={selectedOrder}
          onClose={() => setSelectedOrder(null)}
          onUpdateStatus={updateStatus}
          onDelete={deleteOrder}
          updatingStatus={updatingStatus}
          authFetch={authFetch}
          onCommentsChange={onOrderCommentsChange}
        />
      )}

      {/* ============ PRODUCT MODAL ============ */}
      {isProductModalOpen && (
        <ProductModal
          product={editingProduct}
          categories={categories}
          brands={brands}
          onSave={saveProduct}
          onRefresh={loadProducts}
          onClose={() => { setIsProductModalOpen(false); setEditingProduct(null); setIsUsedProductMode(false); setGta6CreateMode(false) }}
          isUsedMode={isUsedProductMode}
          authFetch={authFetch}
        />
      )}

      {/* ============ GROUP CREATION MODAL ============ */}
      {isGroupModalOpen && (
        <GroupCreationModal
          categories={categories}
          brands={brands}
          onClose={() => setIsGroupModalOpen(false)}
          onCreated={() => { setIsGroupModalOpen(false); loadProducts() }}
          onConfigureCategory={cat => openCategorySettings(cat, 'fields')}
          authFetch={authFetch}
        />
      )}

      {/* ============ CATEGORY MODAL ============ */}
      {/* Рендерится ПОСЛЕ мастера группы: при открытии «Настроить категорию» из мастера
          модалка категории должна оказаться поверх него */}
      {isCategoryModalOpen && (
        <CategoryModal
          category={editingCategory}
          brands={brands}
          categories={categories}
          initialSection={categorySettingsSection}
          fieldPresets={fieldPresets}
          onLoadPresets={loadFieldPresets}
          authFetch={authFetch}
          onRefresh={loadCategories}
          onSave={saveCategory}
          onClose={() => { setIsCategoryModalOpen(false); setEditingCategory(null); setCategorySettingsSection(null) }}
        />
      )}

      {/* ============ SLIDE MODAL ============ */}
      {isSlideModalOpen && (
        <SlideModal
          slide={editingSlide}
          onSave={saveSlide}
          onClose={() => { setIsSlideModalOpen(false); setEditingSlide(null) }}
          authFetch={authFetch}
        />
      )}

      {isBannerModalOpen && (
        <BannerModal
          banner={editingBanner}
          onSave={saveBanner}
          onClose={() => { setIsBannerModalOpen(false); setEditingBanner(null) }}
          authFetch={authFetch}
        />
      )}

      {isBrandModalOpen && (
        <BrandModal
          brand={editingBrand}
          authFetch={authFetch}
          onRefresh={loadBrands}
          onSave={saveBrand}
          onClose={() => { setIsBrandModalOpen(false); setEditingBrand(null) }}
        />
      )}

      {isTradeInModalOpen && (
        <TradeInOfferModal
          offer={editingTradeInOffer}
          onSave={saveTradeInOffer}
          onClose={() => { setIsTradeInModalOpen(false); setEditingTradeInOffer(null) }}
        />
      )}
    </>
  )
}

// ============ PRODUCTS SECTION COMPONENT ============

function ProductsSection({
  products, categories, categoryFilter, setCategoryFilter, searchQuery, setSearchQuery,
  onEdit, onNew, onDelete, onToggleFeatured, onToggleActive, isUsedMode, onRefresh, authFetch, onCreateGroup, hideActions
}: {
  products: Product[]
  categories: Category[]
  categoryFilter: string | null
  setCategoryFilter: (id: string | null) => void
  searchQuery: string
  setSearchQuery: (q: string) => void
  onEdit: (p: Product) => void
  onNew: () => void
  onDelete: (id: string) => void
  onToggleFeatured: (p: Product) => void
  onToggleActive: (p: Product) => void
  isUsedMode?: boolean
  onRefresh?: () => void
  authFetch: AuthFetchFn
  onCreateGroup?: () => void
  /** Кнопки «Создать группу»/«Добавить товар» рендерит шапка раздела */
  hideActions?: boolean
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [merging, setMerging] = useState(false)

  const toggleSelect = (id: string) => {
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }
  const toggleAll = () => {
    if (selected.size === products.length) setSelected(new Set())
    else setSelected(new Set(products.map(p => p.id)))
  }

  const mergeSelected = async () => {
    if (selected.size < 2) return
    setMerging(true)
    try {
      const res = await authFetch(`${API_BASE_URL}/api/product-groups/merge`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ product_ids: [...selected] }),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        toast(`Ошибка: ${err.detail || res.status}`, 'error')
        return
      }
      setSelected(new Set())
      onRefresh?.()
    } catch { toast('Ошибка при объединении', 'error') }
    finally { setMerging(false) }
  }

  const unlinkSelected = async () => {
    if (selected.size === 0) return
    setMerging(true)
    try {
      await authFetch(`${API_BASE_URL}/api/product-groups/unlink`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ product_ids: [...selected] }),
      })
      setSelected(new Set())
      onRefresh?.()
    } catch { toast('Ошибка при разъединении', 'error') }
    finally { setMerging(false) }
  }

  const deleteSelected = async () => {
    if (selected.size === 0) return
    if (!(await confirmDialog({ title: `Удалить ${selected.size} товаров?`, message: 'Это действие нельзя отменить.', confirmLabel: `Удалить ${selected.size}` }))) return
    setMerging(true)
    let deleted = 0
    for (const id of selected) {
      try {
        await authFetch(`${API_BASE_URL}/api/products/${id}`, { method: 'DELETE' })
        deleted++
      } catch { /* skip */ }
    }
    setSelected(new Set())
    onRefresh?.()
    setMerging(false)
    if (deleted > 0 && deleted < selected.size) toast(`Удалено ${deleted} из ${selected.size}`, 'info')
  }

  // Группируем товары по group_id для визуального отображения
  const groupColors: Record<string, string> = {}
  const groupMembers: Record<string, string[]> = {}
  products.forEach(p => {
    if (p.group_id) {
      if (!groupMembers[p.group_id]) groupMembers[p.group_id] = []
      groupMembers[p.group_id].push(p.color || p.name)
    }
  })
  const palette = ['bg-blue-500/20 text-blue-400', 'bg-purple-500/20 text-purple-400', 'bg-emerald-500/20 text-emerald-400', 'bg-orange-500/20 text-orange-400', 'bg-pink-500/20 text-pink-400', 'bg-cyan-500/20 text-cyan-400']
  let colorIdx = 0
  products.forEach(p => {
    if (p.group_id && !groupColors[p.group_id]) {
      groupColors[p.group_id] = palette[colorIdx % palette.length]
      colorIdx++
    }
  })

  const anySelected = selected.size > 0
  const anySelectedHasGroup = [...selected].some(id => products.find(p => p.id === id)?.group_id)

  return (
    <>
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-wrap gap-2">
          {/* Category filter */}
          <select
            value={categoryFilter ?? ''}
            onChange={(e) => setCategoryFilter(e.target.value || null)}
            className="rounded-xl border border-white/[0.08] bg-white/[0.05] px-3.5 py-2 text-sm text-white outline-none focus:border-yellow-400/40"
          >
            <option value="">Все категории</option>
            {categories.map(cat => (
              <option key={cat.id} value={cat.id}>{cat.name}</option>
            ))}
          </select>
          
          {/* Search */}
          <input
            type="text"
            placeholder="Поиск по названию или бренду"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="w-64 max-w-full rounded-xl border border-white/[0.08] bg-white/[0.05] px-3.5 py-2 text-sm text-white placeholder-slate-500 outline-none focus:border-yellow-400/40"
          />
        </div>
        
        {!hideActions && <div className="flex gap-2">
          {onCreateGroup && !isUsedMode && (
            <button
              onClick={onCreateGroup}
              className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-500"
            >
              🔗 Создать группу
            </button>
          )}
          <button
            onClick={onNew}
            className="rounded-lg bg-yellow-400 px-4 py-2 text-sm font-semibold text-gray-900 hover:bg-yellow-300"
          >
            + {isUsedMode ? 'Добавить Б/У товар' : 'Добавить товар'}
          </button>
        </div>}
      </div>

      {/* ── Тулбар выбранных товаров ── */}
      {anySelected && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-2xl bg-white/10 px-5 py-3 border border-white/10">
          <span className="text-sm text-slate-300">Выбрано: <b className="text-white">{selected.size}</b></span>
          {selected.size >= 2 && (
            <button
              onClick={mergeSelected}
              disabled={merging}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
            >
              <AdminIcon name="link" className="h-4 w-4" />Объединить в группу
            </button>
          )}
          {anySelectedHasGroup && (
            <button
              onClick={unlinkSelected}
              disabled={merging}
              className="rounded-lg bg-red-600/30 px-4 py-2 text-sm font-semibold text-red-400 hover:bg-red-600/50 disabled:opacity-40"
            >
              Убрать из группы
            </button>
          )}
          <button
            onClick={deleteSelected}
            disabled={merging}
            className="inline-flex items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-semibold text-white hover:bg-red-500 disabled:opacity-40"
          >
            <AdminIcon name="trash" className="h-4 w-4" />Удалить ({selected.size})
          </button>
          <button
            onClick={() => setSelected(new Set())}
            className="ml-auto rounded-lg bg-white/5 px-3 py-2 text-sm text-slate-400 hover:text-white hover:bg-white/10"
          >
            Снять выделение
          </button>
        </div>
      )}

      {products.length === 0 ? (
        <div className="rounded-2xl bg-white/5 p-16 text-center">
          <div className="text-5xl mb-4">{isUsedMode ? '♻️' : '📦'}</div>
          <div className="text-xl font-semibold text-white mb-4">{isUsedMode ? 'Б/У товаров нет' : 'Товаров нет'}</div>
          {isUsedMode && <div className="text-slate-400 text-sm">Добавьте первый б/у товар через кнопку выше</div>}
        </div>
      ) : (
        <>
        {/* Десктоп: таблица (на мобиле — карточки ниже) */}
        <div className="hidden overflow-x-auto rounded-2xl bg-white/5 md:block">
          <table className="w-full min-w-[760px]">
            <thead>
              <tr className="border-b border-white/10 text-left text-sm text-slate-400">
                <th className="p-4 w-10">
                  <input
                    type="checkbox"
                    checked={selected.size === products.length && products.length > 0}
                    onChange={toggleAll}
                    className="h-4 w-4 rounded accent-yellow-400"
                  />
                </th>
                <th className="p-4">Товар</th>
                <th className="p-4">Категория</th>
                <th className="p-4">Цена</th>
                <th className="p-4">Наличие</th>
                <th className="p-4">Действия</th>
              </tr>
            </thead>
            <tbody>
              {products.map(product => {
                const imgUrl = getImageUrl(product.main_image_url)
                const isChecked = selected.has(product.id)
                const gColor = product.group_id ? groupColors[product.group_id] : null
                return (
                <tr key={product.id} className={`border-b border-white/5 hover:bg-white/5 ${isChecked ? 'bg-white/[0.03]' : ''}`}>
                  <td className="p-4">
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={() => toggleSelect(product.id)}
                      className="h-4 w-4 rounded accent-yellow-400"
                    />
                  </td>
                  <td className="p-4">
                    <div className="flex items-center gap-3">
                      {imgUrl ? (
                        <img src={imgUrl} alt="" className="h-12 w-12 rounded-xl object-cover bg-white/10" />
                      ) : (
                        <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-white/10 text-slate-500"><AdminIcon name="box" className="h-5 w-5" /></div>
                      )}
                      <div>
                        <div className="font-semibold text-white flex items-center gap-2">
                          {(() => {
                            const m = product.name.match(/\(([A-Z][A-Z0-9]{3,})\)$/)
                            return m
                              ? <>{product.name.replace(/\s*\([A-Z][A-Z0-9]{3,}\)$/, '')} <span className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-xs text-slate-400">{m[1]}</span></>
                              : <>{product.name}</>         
                          })()}
                          {product.is_featured && <span className="text-yellow-400" title="Хит продаж"><AdminIcon name="star" className="h-3.5 w-3.5" /></span>}
                          {product.is_preorder && <PreorderChip title={product.preorder_note || (product.preorder_expected_at ? `Ожидается ${product.preorder_expected_at}` : 'Скоро в продаже')} />}
                          {!product.is_active && <span className="text-red-400 text-xs">(скрыт)</span>}
                        </div>
                        <div className="flex items-center gap-2 mt-0.5">
                          <span className="text-sm text-slate-400">{product.brand || product.sku || '—'}</span>
                          {gColor && product.group_id && (() => {
                            const siblings = groupMembers[product.group_id] || []
                            return (
                              <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${gColor}`} title={`Группа: ${siblings.join(', ')}`}>
                                <AdminIcon name="link" className="h-3 w-3" />{siblings.length} {siblings.length === 1 ? 'товар' : siblings.length < 5 ? 'товара' : 'товаров'}
                              </span>
                            )
                          })()}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="p-4 text-slate-300">
                    {categories.find(c => c.id === product.category_id)?.name || '—'}
                  </td>
                  <td className="p-4">
                    <div className="font-semibold text-yellow-400">{formatPrice(product.price)}</div>
                    {product.discount_price && <div className="text-sm text-green-400">{formatPrice(product.discount_price)} со скидкой</div>}
                  </td>
                  <td className="p-4">
                    <span className={`rounded px-2 py-1 text-xs ${
                      product.stock_quantity > 0 
                        ? 'bg-emerald-400/15 text-emerald-300' 
                        : product.is_preorder
                          ? 'bg-sky-500/15 text-sky-300'
                          : 'bg-rose-400/15 text-rose-300'
                    }`}>
                      {product.stock_quantity > 0 ? `✓ ${product.stock_quantity} шт.` : product.is_preorder ? '◷ Предзаказ' : '✗ Нет'}
                    </span>
                  </td>
                  <td className="p-4">
                    <div className="flex gap-1">
                      <button onClick={() => onEdit(product)} className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white hover:bg-white/20" title="Редактировать" aria-label="Изменить"><AdminIcon name="edit" className="h-4 w-4" /></button>
                      <button 
                        onClick={() => onToggleFeatured(product)} 
                        className={`rounded-lg px-3 py-2 text-sm transition ${product.is_featured ? 'bg-yellow-500/30 text-yellow-400' : 'bg-white/10 text-white hover:bg-white/20'}`}
                        title="Хит продаж"
                      >
                        <AdminIcon name="star" className="h-4 w-4" />
                      </button>
                      <button 
                        onClick={() => onToggleActive(product)}
                        className={`rounded-lg px-3 py-2 text-sm transition ${product.is_active ? 'bg-emerald-400/15 text-emerald-300' : 'bg-rose-400/15 text-rose-300 hover:bg-rose-400/25'}`}
                        title={product.is_active ? 'Скрыть' : 'Показать'}
                      >
                        <AdminIcon name={product.is_active ? 'eye' : 'eyeOff'} className="h-4 w-4" />
                      </button>
                      <button onClick={() => onDelete(product.id)} className="rounded-lg bg-red-900/50 px-3 py-2 text-sm text-red-400 hover:bg-red-900" title="Удалить" aria-label="Удалить"><AdminIcon name="trash" className="h-4 w-4" /></button>
                    </div>
                  </td>
                </tr>
              )})}
            </tbody>
          </table>
        </div>

        {/* Мобильные карточки (вместо таблицы на узких экранах) */}
        <div className="space-y-3 md:hidden">
          {products.map(product => {
            const imgUrl = getImageUrl(product.main_image_url)
            const isChecked = selected.has(product.id)
            return (
              <div key={product.id} className={`rounded-2xl border border-white/10 bg-white/5 p-4 ${isChecked ? 'ring-1 ring-yellow-400/40' : ''}`}>
                <div className="flex gap-3">
                  <input
                    type="checkbox"
                    checked={isChecked}
                    onChange={() => toggleSelect(product.id)}
                    className="mt-1 h-4 w-4 flex-shrink-0 rounded accent-yellow-400"
                  />
                  {imgUrl ? (
                    <img src={imgUrl} alt="" className="h-14 w-14 flex-shrink-0 rounded-xl bg-white/10 object-cover" />
                  ) : (
                    <div className="flex h-14 w-14 flex-shrink-0 items-center justify-center rounded-xl bg-white/10 text-slate-500"><AdminIcon name="box" className="h-5 w-5" /></div>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start gap-2">
                      <div className="font-semibold text-white">{product.name}</div>
                      {product.is_featured && <span className="text-yellow-400" title="Хит продаж"><AdminIcon name="star" className="h-3.5 w-3.5" /></span>}
                      {product.is_preorder && <PreorderChip />}
                      {!product.is_active && <span className="text-xs text-red-400">(скрыт)</span>}
                    </div>
                    <div className="mt-0.5 text-sm text-slate-400">
                      {product.brand || product.sku || '—'} · {categories.find(c => c.id === product.category_id)?.name || '—'}
                    </div>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-yellow-400">{formatPrice(product.price)}</span>
                      <span className={`rounded px-2 py-0.5 text-xs ${product.stock_quantity > 0 ? 'bg-emerald-400/15 text-emerald-300' : product.is_preorder ? 'bg-sky-500/15 text-sky-300' : 'bg-rose-400/15 text-rose-300'}`}>
                        {product.stock_quantity > 0 ? `✓ ${product.stock_quantity} шт.` : product.is_preorder ? '◷ Предзаказ' : '✗ Нет'}
                      </span>
                    </div>
                  </div>
                </div>
                <div className="mt-3 flex justify-end gap-1.5">
                  <button onClick={() => onEdit(product)} aria-label="Редактировать" className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white hover:bg-white/20"><AdminIcon name="edit" className="h-4 w-4" /></button>
                  <button onClick={() => onToggleFeatured(product)} aria-label="Хит продаж" className={`rounded-lg px-3 py-2 text-sm ${product.is_featured ? 'bg-yellow-500/30 text-yellow-400' : 'bg-white/10 text-white hover:bg-white/20'}`}><AdminIcon name="star" className="h-4 w-4" /></button>
                  <button onClick={() => onToggleActive(product)} aria-label={product.is_active ? 'Скрыть' : 'Показать'} className={`rounded-lg px-3 py-2 text-sm ${product.is_active ? 'bg-emerald-400/15 text-emerald-300' : 'bg-rose-400/15 text-rose-300'}`}><AdminIcon name={product.is_active ? 'eye' : 'eyeOff'} className="h-4 w-4" /></button>
                  <button onClick={() => onDelete(product.id)} aria-label="Удалить" className="rounded-lg bg-red-900/50 px-3 py-2 text-sm text-red-400 hover:bg-red-900"><AdminIcon name="trash" className="h-4 w-4" /></button>
                </div>
              </div>
            )
          })}
        </div>
        </>
      )}
    </>
  )
}

// ============ ORDER MODAL COMPONENT ============

function OrderModal({
  order, onClose, onUpdateStatus, onDelete, updatingStatus, authFetch, onCommentsChange
}: {
  order: OrderDetail
  onClose: () => void
  onUpdateStatus: (id: string, status: string) => void
  onDelete: (id: string) => void
  updatingStatus: boolean
  authFetch: AuthFetchFn
  onCommentsChange: (orderId: string, comments: OrderComment[]) => void
}) {
  const cfg = STATUS_CONFIG[order.status]
  // Подгружаем фото товаров по product_id
  const [productImages, setProductImages] = useState<Record<string, string>>({})
  useEffect(() => {
    if (!order.items?.length) return
    order.items.forEach(async (item) => {
      if (!item.product_id) return
      try {
        const res = await fetch(`${API_BASE_URL}/api/products/${item.product_id}`)
        if (!res.ok) return
        const p = await res.json()
        if (p.main_image_url) {
          setProductImages(prev => ({ ...prev, [item.product_id!]: p.main_image_url }))
        }
      } catch { /* нет фото */ }
    })
  }, [order.items])

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/80 backdrop-blur-sm p-4 pt-8 overflow-y-auto" onClick={onClose}>
      <div className="w-full max-w-3xl rounded-3xl bg-slate-900 border border-white/10 shadow-2xl" onClick={e => e.stopPropagation()}>

        {/* ── Шапка ── */}
        <div className="flex items-start justify-between p-6 border-b border-white/10">
          <div className="flex items-center gap-4">
            <div className="flex flex-col">
              <span className="font-mono text-lg font-bold text-yellow-400">{order.order_number}</span>
              <span className="text-xs text-slate-500">{new Date(order.created_at).toLocaleString('ru-RU')}</span>
            </div>
            <span className={`inline-flex items-center gap-2 rounded-xl px-3 py-1.5 text-sm font-semibold ${cfg?.bg || 'bg-white/10'} ${cfg?.color || 'text-slate-300'}`}>
              <span className="h-1.5 w-1.5 rounded-full bg-current" />{cfg?.label || order.status}
            </span>
            {order.is_preorder && <PreorderChip title="Есть товары по предзаказу — они ещё не поступили" className="text-xs" />}
            {order.source === 'avito' && <AvitoChip className="text-xs" />}
            {order.gift && <GiftChip gift={order.gift} className="text-xs" />}
          </div>
          <button onClick={onClose} className="flex h-9 w-9 items-center justify-center rounded-full bg-white/5 text-slate-400 hover:bg-white/10 hover:text-white text-xl transition">×</button>
        </div>

        <div className="p-6 space-y-5">

          {/* ── Клиент + Доставка ── */}
          <div className="grid sm:grid-cols-2 gap-4">
            <div className="rounded-2xl bg-white/5 p-4 space-y-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-400 uppercase tracking-wider">
                <span>👤</span> Клиент
              </div>
              <div className="font-bold text-white text-base">{order.customer_name}</div>
              {order.customer_phone && (
                <a href={`tel:${order.customer_phone}`} className="flex items-center gap-2 text-sm text-sky-400 hover:text-sky-300 transition">
                  <span>📞</span> {order.customer_phone}
                </a>
              )}
              {order.customer_email && (
                <a href={`mailto:${order.customer_email}`} className="flex items-center gap-2 text-sm text-sky-400 hover:text-sky-300 transition">
                  <span>📧</span> {order.customer_email}
                </a>
              )}
            </div>
            <div className="rounded-2xl bg-white/5 p-4 space-y-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-400 uppercase tracking-wider">
                <span>🚚</span> Доставка
              </div>
              <div className="font-bold text-white text-base">{order.shipping_city}</div>
              <div className="text-sm text-slate-400 leading-relaxed">{order.shipping_address}</div>
              {order.shipping_postal_code && (
                <div className="inline-block rounded-lg bg-white/5 px-2 py-0.5 text-xs text-slate-400">Индекс: {order.shipping_postal_code}</div>
              )}
            </div>
          </div>

          {/* ── Примечание ── */}
          {order.customer_note && (
            <div className="rounded-2xl bg-blue-500/10 border border-blue-500/20 p-4">
              <div className="text-xs font-semibold text-blue-400 uppercase tracking-wider mb-1">💬 Примечание</div>
              <div className="text-sm text-slate-300 whitespace-pre-line">{order.customer_note}</div>
            </div>
          )}
          {/* ── Комментарии сотрудников (старая «Заметка» переехала сюда первым комментарием) ── */}
          <OrderComments
            key={order.id}
            orderId={order.id}
            initial={order.comments}
            request={authFetch}
            onChange={comments => onCommentsChange(order.id, comments)}
          />

          {/* ── Товары ── */}
          {order.items && order.items.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-3">📦 Состав заказа — {order.items.length} поз.</div>
              <div className="space-y-2">
                {order.items.map((item, i) => {
                  const imgUrl = item.product_id ? productImages[item.product_id] : undefined
                  const isExternal = imgUrl?.startsWith('http')
                  const fullImg = imgUrl ? (isExternal ? imgUrl : `${API_BASE_URL}${imgUrl}`) : null
                  return (
                    <div key={i} className="flex items-center gap-3 rounded-xl bg-white/5 hover:bg-white/8 transition p-3">
                      {/* Фото */}
                      <div className="flex-shrink-0 h-16 w-16 rounded-xl bg-white/10 overflow-hidden flex items-center justify-center">
                        {fullImg
                          ? <img src={fullImg} alt={item.product_name} className="h-full w-full object-contain p-1" />
                          : <span className="text-2xl">📦</span>
                        }
                      </div>
                      {/* Инфо */}
                      <div className="flex-1 min-w-0">
                        <div className="font-semibold text-white text-sm truncate">{item.product_name}</div>
                        <div className="flex items-center gap-3 mt-0.5 flex-wrap">
                          {item.product_sku && (
                            <span className="inline-flex items-center gap-1 rounded bg-white/10 px-2 py-0.5 font-mono text-xs text-slate-400">
                              SKU: {item.product_sku}
                            </span>
                          )}
                          <span className="text-xs text-slate-400">{item.quantity} шт. × {formatPrice(item.unit_price)}</span>
                        </div>
                        {item.gift && <div className="mt-1 text-xs font-semibold text-pink-200" data-item-gift>+ {item.gift}{item.quantity > 1 ? ` × ${item.quantity}` : ''} в подарок — положить к заказу</div>}
                      </div>
                      {/* Сумма */}
                      <div className="flex-shrink-0 text-right">
                        <div className="font-bold text-yellow-400">{formatPrice(item.total_price)}</div>
                        {item.quantity > 1 && <div className="text-xs text-slate-500">за {item.quantity} шт.</div>}
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          )}

          {/* ── Итого ── */}
          <div className="rounded-2xl bg-gradient-to-r from-yellow-500/20 to-amber-500/10 border border-yellow-500/20 flex items-center justify-between px-5 py-4">
            <div>
              <div className="text-sm text-slate-400">{order.items?.length || 0} позиций</div>
              <div className="text-base font-semibold text-white">Итого к оплате</div>
            </div>
            <div className="text-3xl font-bold text-yellow-400">{formatPrice(order.total_amount || 0)}</div>
          </div>

          {/* ── Смена статуса ── */}
          <div>
            <div className="text-xs font-semibold text-slate-400 uppercase tracking-wider mb-3">Изменить статус</div>
            <div className="flex flex-wrap gap-2">
              {Object.entries(STATUS_CONFIG).map(([status, config]) => (
                <button
                  key={status}
                  onClick={() => onUpdateStatus(order.id, status)}
                  disabled={updatingStatus || order.status === status}
                  className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-semibold transition ${
                    order.status === status
                      ? `${config.bg} ${config.color} ring-2 ring-offset-2 ring-offset-slate-900 ring-current`
                      : 'bg-white/10 text-slate-300 hover:bg-white/20 hover:text-white'
                  } disabled:opacity-40`}
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-current" />{config.label}
                </button>
              ))}
            </div>
          </div>

          {/* ── Удалить ── */}
          <button
            onClick={() => onDelete(order.id)}
            className="w-full rounded-xl border border-red-500/20 bg-red-500/10 py-3 text-sm font-medium text-red-400 hover:bg-red-500/20 hover:text-red-300 transition"
          >
            🗑️ Удалить заказ
          </button>
        </div>
      </div>
    </div>
  )
}

const MAX_DESC = 3000

interface ImageRecord {
  id: string
  url: string
  file_path: string
  sort_order: number
  is_main: boolean
  original_filename: string
  variant_color?: string | null
}

// ============ PRODUCT MODAL COMPONENT ============

// ─── Category-specific variant axes ─────────────────────────────────────────
// Each axis maps to one DB column (color/storage/size) but gets a custom label
interface VariantAxis {
  field: 'color' | 'storage' | 'size'
  label: string
  placeholder: string
}

const DEFAULT_VARIANT_AXES: VariantAxis[] = [
  { field: 'storage', label: 'Вариант 1', placeholder: 'Значение…' },
  { field: 'size', label: 'Вариант 2', placeholder: 'Значение…' },
]

function resolveVariantAxes(category?: Category): VariantAxis[] {
  // The legacy SKU matrix has only two database columns. Configured categories
  // use the universal group creator below, which supports any number of axes.
  // `null` means an intentionally empty schema: do not fall back to unrelated
  // legacy fields. `undefined` is only the compatibility path for an old API.
  return category?.product_fields !== undefined ? [] : DEFAULT_VARIANT_AXES
}

function ProductModal({
  product, categories, brands, onSave, onRefresh, onClose, isUsedMode, authFetch
}: {
  product: Product | null
  categories: Category[]
  brands: Brand[]
  onSave: (data: Record<string, unknown>, productId?: string) => Promise<Product | null>
  onRefresh: () => void
  onClose: () => void
  isUsedMode?: boolean
  authFetch: AuthFetchFn
}) {
  // ─── Form state (strings to avoid leading-zero issues) ───────────────────
  const [name, setName] = useState(product?.name || '')
  const [brand, setBrand] = useState(product?.brand || '')
  const [brandMode, setBrandMode] = useState<'select' | 'custom'>(
    product?.brand && !brands.some(b => b.name === product.brand) ? 'custom' : 'select'
  )
  const [model, setModel] = useState(product?.model || '')
  const [categoryId, setCategoryId] = useState(product?.category_id || '')
  const [condition, setCondition] = useState(product?.condition || (isUsedMode ? 'used' : 'new'))

  const [priceStr, setPriceStr] = useState(product?.price ? String(product.price) : '')
  const [discountStr, setDiscountStr] = useState(product?.discount_price ? String(product.discount_price) : '')
  const [stockStr, setStockStr] = useState(product?.stock_quantity != null ? String(product.stock_quantity) : '')
  const [warrantyStr, setWarrantyStr] = useState(product?.warranty_months ? String(product.warranty_months) : '')

  const [sku, setSku] = useState(product?.sku || '')
  // Код модели в скобках в конце названия читают витрина и PWA — добавляем явной кнопкой, без магии
  const appendSkuToName = () => {
    const code = sku.trim()
    if (!code) return
    const base = name.replace(/\s*\([A-Z][A-Z0-9/-]{2,}\)$/, '').trim()
    setName(`${base} (${code})`)
  }
  const [color, setColor] = useState(product?.color || '')
  const [shortDesc, setShortDesc] = useState(product?.short_description || '')
  const [description, setDescription] = useState(product?.description || '')
  const [attributes, setAttributes] = useState<Record<string, string | number | boolean | null>>(
    product?.attributes ?? {}
  )
  const [isActive, setIsActive] = useState(product?.is_active ?? true)
  const [isFeatured, setIsFeatured] = useState(product?.is_featured ?? false)
  const [isPreorder, setIsPreorder] = useState(product?.is_preorder ?? false)
  const [preorderNote, setPreorderNote] = useState(product?.preorder_note || '')
  const [preorderDate, setPreorderDate] = useState(product?.preorder_expected_at || '')

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [savedProductId, setSavedProductId] = useState<string | null>(product?.id || null)



  // ─── Images state ─────────────────────────────────────────────────────────
  const [images, setImages] = useState<ImageRecord[]>([])
  const [loadingImages, setLoadingImages] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [uploadForColor, setUploadForColor] = useState<string>('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  // Load images on mount if product already exists
  const loadSavedImages = useEffectEvent((productId: string) => { void loadImages(productId) })
  useEffect(() => {
    if (savedProductId) loadSavedImages(savedProductId)
  }, [savedProductId])

  const loadImages = async (productId: string) => {
    setLoadingImages(true)
    try {
      const res = await authFetch(`${API_BASE_URL}/api/products/${productId}/images`)
      if (res.ok) {
        const data: ImageRecord[] = await res.json()
        setImages(data.sort((a, b) => a.sort_order - b.sort_order))
      }
    } catch (error) { console.error('Не удалось загрузить изображения', error) }
    finally { setLoadingImages(false) }
  }

  // ─── Form submit ──────────────────────────────────────────────────────────
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaveError(null)

    const price = parseProductPrice(priceStr)
    if (price === null || price === 0) {
      setSaveError('Введите корректную цену больше нуля, например 91 990,50')
      return
    }
    const discountPrice = discountStr.trim() ? parseProductPrice(discountStr) : 0
    if (discountPrice === null) {
      setSaveError('Введите корректную цену со скидкой, например 89 990,50')
      return
    }
    if (discountPrice >= price) {
      setSaveError('Цена со скидкой должна быть меньше основной цены')
      return
    }

    const categoryFields = getCategoryProductFields(categories.find(category => category.id === categoryId))
    const missingRequired = categoryFields.find(field => {
      const value = field.key === 'color' ? color : attributes[field.key]
      return field.is_required && (value === undefined || value === null || value === '')
    })
    if (missingRequired) {
      setSaveError(`Заполните обязательное поле «${missingRequired.label}»`)
      return
    }

    const fieldsByKey = new Map(categoryFields.map(field => [field.key, field]))
    const cleanAttributes = Object.fromEntries(
      Object.entries(attributes)
        .filter(([key, value]) => key !== 'color' && value !== '' && value !== null && value !== undefined)
        .map(([key, value]) => {
          const field = fieldsByKey.get(key)
          const typedValue = field?.field_type === 'number' && typeof value === 'string' && value !== '' && Number.isFinite(Number(value))
            ? Number(value)
            : value
          return [key, typedValue]
        })
    )
    // Мастер групп кладёт цвет и в attributes (по нему витрина отличает
    // мастерские группы от легаси). При редактировании не теряем этот маркер
    // и синхронизируем его с полем «Цвет товара». Легаси-товары (без color
    // в attributes) не трогаем.
    if (attributes.color !== undefined && attributes.color !== null && color.trim()) {
      cleanAttributes.color = color.trim()
    }

    const payload: Record<string, unknown> = {
      name: name.trim(),
      price,
      discount_price: discountPrice || null,
      stock_quantity: parseInt(stockStr) || 0,
      is_active: isActive,
      is_featured: isFeatured,
      is_preorder: isPreorder,
      preorder_note: isPreorder ? (preorderNote.trim() || null) : null,
      preorder_expected_at: isPreorder ? (preorderDate || null) : null,
      condition,
      description: description ? description.slice(0, MAX_DESC) : null,
      short_description: shortDesc || null,
      sku: sku.trim() || null,
      brand: brand.trim() || null,
      model: model.trim() || null,
      color: color.trim() || null,
      category_id: categoryId || null,
      attributes: Object.keys(cleanAttributes).length > 0 ? cleanAttributes : null,
    }
    if (warrantyStr) {
      const w = parseInt(warrantyStr)
      payload.warranty_months = (!isNaN(w) && w > 0) ? w : null
    } else {
      payload.warranty_months = null
    }

    setSaving(true)
    try {
      const saved = await onSave(payload, savedProductId || undefined)
      if (saved) {
        setSavedProductId(saved.id)
        // Save variants if dirty
        if (variantsDirty) {
          await saveVariantsToBackend(saved.id)
        }
        onRefresh()
        setSaving(false)
        onClose()
        return
      } else {
        setSaving(false)
      }
    } catch (err) {
      setSaving(false)
      setSaveError(err instanceof Error ? err.message : 'Не удалось сохранить товар. Проверьте данные и повторите.')
    }
  }

  // ─── Image upload ─────────────────────────────────────────────────────────
  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    if (!files.length || !savedProductId) return
    setUploading(true)
    for (const raw of files) {
      // Сжимаем до загрузки — уложиться в лимит nginx (~1 МБ) и грузить быстро.
      const file = await compressImageForUpload(raw)
      const controller = new AbortController()
      const timeoutId = window.setTimeout(() => controller.abort(), 45_000)
      try {
        const fd = new FormData()
        fd.append('file', file)
        if (uploadForColor) fd.append('variant_color', uploadForColor)
        let url = `${API_BASE_URL}/api/products/${savedProductId}/images`
        if (uploadForColor) url += `?variant_color=${encodeURIComponent(uploadForColor)}`
        const res = await authFetch(url, {
          method: 'POST',
          body: fd,
          signal: controller.signal,
        })
        if (!res.ok) {
          const err = await res.json().catch(() => ({}))
          toast(`Ошибка загрузки «${raw.name}»: ${err.detail || res.status}`, 'error')
        }
      } catch (e) {
        if (e instanceof DOMException && e.name === 'AbortError') toast(`«${raw.name}»: загрузка не ответила за 45 сек`, 'error')
        else toast(`Ошибка загрузки «${raw.name}»`, 'error')
      } finally {
        window.clearTimeout(timeoutId)
      }
    }
    setUploading(false)
    if (fileInputRef.current) fileInputRef.current.value = ''
    await loadImages(savedProductId)
    onRefresh()
  }

  const handleSetImageColor = async (imageId: string, variantColor: string | null) => {
    if (!savedProductId) return
    try {
      const res = await authFetch(`${API_BASE_URL}/api/products/${savedProductId}/images/${imageId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ variant_color: variantColor }),
      })
      if (!res.ok) throw new Error(await productSaveError(res))
      await loadImages(savedProductId)
    } catch (error) {
      toast(error instanceof Error ? error.message : 'Не удалось изменить цвет фото', 'error')
    }
  }

  const handleDeleteImage = async (imageId: string) => {
    if (!savedProductId) return
    if (!(await confirmDialog({ title: 'Удалить изображение?', message: 'Изображение товара будет удалено.', confirmLabel: 'Удалить' }))) return
    await authFetch(`${API_BASE_URL}/api/products/${savedProductId}/images/${imageId}`, { method: 'DELETE' })
    await loadImages(savedProductId)
    onRefresh()
  }

  const handleSetMain = async (imageId: string) => {
    if (!savedProductId) return
    await authFetch(`${API_BASE_URL}/api/products/${savedProductId}/images/${imageId}/set-main`, { method: 'PATCH' })
    await loadImages(savedProductId)
    onRefresh()
  }

  const moveImage = async (idx: number, dir: -1 | 1) => {
    const newOrder = [...images]
    const target = idx + dir
    if (target < 0 || target >= newOrder.length) return
    ;[newOrder[idx], newOrder[target]] = [newOrder[target], newOrder[idx]]
    setImages(newOrder)
    if (!savedProductId) return
    try {
      await authFetch(`${API_BASE_URL}/api/products/${savedProductId}/images/reorder`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ordered_ids: newOrder.map(i => i.id) }),
      })
      await loadImages(savedProductId)
    } catch (error) { console.error('Не удалось сохранить порядок изображений', error) }
  }

  // ─── Variants state (LOCAL-FIRST) ───────────────────────────────────────
  // Local variant type with temp IDs for unsaved variants
  interface LocalVariant {
    id: string            // real UUID or temp_xxx for new ones
    name: string
    sku: string | null
    price: number | null
    discount_price: number | null
    stock_quantity: number
    color: string | null
    storage: string | null
    size: string | null
    sort_order: number
    is_active: boolean
    _isNew?: boolean      // true if not yet saved to backend
    _isDeleted?: boolean  // marked for deletion
    _isDirty?: boolean    // locally edited
  }

  const [variants, setVariants] = useState<LocalVariant[]>([])
  const [, setVariantsLoaded] = useState(false)
  // Attribute constructor
  const [attrStorages, setAttrStorages] = useState<string[]>([])
  const [attrSizes, setAttrSizes] = useState<string[]>([])
  const [newStorageInput, setNewStorageInput] = useState('')
  const [newSizeInput, setNewSizeInput] = useState('')

  // Inline edit for single variant
  const [editingVariantId, setEditingVariantId] = useState<string | null>(null)
  const [editPrice, setEditPrice] = useState('')
  const [editDiscount, setEditDiscount] = useState('')
  const [editStock, setEditStock] = useState('')
  const [editSku, setEditSku] = useState('')
  // Bulk selection
  const [selectedVariantIds, setSelectedVariantIds] = useState<Set<string>>(new Set())
  // Dirty tracking
  const [variantsDirty, setVariantsDirty] = useState(false)

  const loadSavedVariants = useEffectEvent((productId: string) => { void loadVariants(productId) })
  useEffect(() => {
    if (savedProductId) loadSavedVariants(savedProductId)
  }, [savedProductId])

  const syncAttrsFromVariants = (vs: LocalVariant[]) => {
    const activeVs = vs.filter(v => !v._isDeleted)
    setAttrStorages([...new Set(activeVs.filter(v => v.storage).map(v => v.storage!))])
    setAttrSizes([...new Set(activeVs.filter(v => v.size).map(v => v.size!))])
  }

  const loadVariants = async (productId: string) => {
    try {
      const res = await authFetch(`${API_BASE_URL}/api/products/${productId}/variants?only_active=false`)
      if (res.ok) {
        const data: ProductVariant[] = await res.json()
        const local: LocalVariant[] = data.map(v => ({
          id: v.id,
          name: v.name,
          sku: v.sku,
          price: v.price,
          discount_price: v.discount_price,
          stock_quantity: v.stock_quantity,
          color: v.color,
          storage: v.storage,
          size: v.size,
          sort_order: v.sort_order,
          is_active: v.is_active,
        }))
        setVariants(local)
        setVariantsLoaded(true)
        syncAttrsFromVariants(local)
      }
    } catch (error) { console.error('Не удалось загрузить варианты', error) }
  }

  // Generate matrix LOCALLY — no API call until Save
  const generateMatrix = () => {
    if (attrStorages.length === 0 && attrSizes.length === 0) return

    const axStorages: (string | null)[] = attrStorages.length > 0 ? attrStorages : [null]
    const axSizes: (string | null)[] = attrSizes.length > 0 ? attrSizes : [null]

    // Build existing combos
    const existingCombos = new Set(
      variants.filter(v => !v._isDeleted).map(v => `${v.storage || ''}|${v.size || ''}`)
    )

    let sortIdx = variants.length
    const newVars: LocalVariant[] = []

    for (const stor of axStorages) {
      for (const sz of axSizes) {
        const key = `${stor || ''}|${sz || ''}`
        if (existingCombos.has(key)) continue

        const nameParts = [stor, sz].filter(Boolean) as string[]
        const autoName = nameParts.length > 0 ? nameParts.join(' / ') : name

        newVars.push({
          id: `temp_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
          name: autoName,
          sku: null,
          price: null,
          discount_price: null,
          stock_quantity: 0,
          color: null,
          storage: stor,
          size: sz,
          sort_order: sortIdx++,
          is_active: true,
          _isNew: true,
        })
      }
    }

    if (newVars.length > 0) {
      setVariants(prev => [...prev, ...newVars])
      setVariantsDirty(true)
    }
  }

  // LOCAL inline save: update variant in local state only
  const saveInlineVariant = (variantId: string) => {
    setVariants(prev => prev.map(v => {
      if (v.id !== variantId) return v
      return {
        ...v,
        price: editPrice ? parseFloat(editPrice) || null : v.price,
        discount_price: editDiscount ? parseFloat(editDiscount) || null : v.discount_price,
        stock_quantity: editStock !== '' ? parseInt(editStock) || 0 : v.stock_quantity,
        sku: editSku.trim() || v.sku,
        _isDirty: true,
      }
    }))
    setEditingVariantId(null)
    setVariantsDirty(true)
  }

  // LOCAL toggle variant active state
  const toggleVariantActive = (v: LocalVariant) => {
    setVariants(prev => prev.map(vr => 
      vr.id === v.id ? { ...vr, is_active: !vr.is_active, _isDirty: true } : vr
    ))
    setVariantsDirty(true)
  }

  // LOCAL delete variant (mark for deletion)
  const deleteVariant = (variantId: string) => {
    setVariants(prev => {
      const v = prev.find(vr => vr.id === variantId)
      if (!v) return prev
      if (v._isNew) {
        // New unsaved variant — just remove from list
        return prev.filter(vr => vr.id !== variantId)
      }
      // Existing variant — mark for deletion
      return prev.map(vr => vr.id === variantId ? { ...vr, _isDeleted: true } : vr)
    })
    setSelectedVariantIds(prev => { const n = new Set(prev); n.delete(variantId); return n })
    setVariantsDirty(true)
  }

  // BULK delete selected variants
  const bulkDeleteSelected = () => {
    if (selectedVariantIds.size === 0) return
    setVariants(prev => prev.map(v => {
      if (!selectedVariantIds.has(v.id)) return v
      if (v._isNew) return { ...v, _isDeleted: true } // will be filtered
      return { ...v, _isDeleted: true }
    }).filter(v => !(v._isNew && v._isDeleted)))
    setSelectedVariantIds(new Set())
    setVariantsDirty(true)
  }

  // BULK delete ALL variants
  const bulkDeleteAll = async () => {
    if (!(await confirmDialog({ title: 'Удалить ВСЕ варианты?', message: 'Это действие нельзя отменить.', confirmLabel: 'Удалить все' }))) return
    setVariants(prev => prev.map(v => {
      if (v._isNew) return { ...v, _isDeleted: true }
      return { ...v, _isDeleted: true }
    }).filter(v => !(v._isNew && v._isDeleted)))
    setSelectedVariantIds(new Set())
    setVariantsDirty(true)
  }

  // Toggle selection
  const toggleVariantSelection = (id: string) => {
    setSelectedVariantIds(prev => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id)
      else n.add(id)
      return n
    })
  }

  const toggleSelectAll = () => {
    const visible = variants.filter(v => !v._isDeleted)
    if (selectedVariantIds.size === visible.length) {
      setSelectedVariantIds(new Set())
    } else {
      setSelectedVariantIds(new Set(visible.map(v => v.id)))
    }
  }

  // SAVE variants to backend (called from main Save button)
  const saveVariantsToBackend = async (productId: string) => {
    // 1. Delete marked variants (batch)
    const toDelete = variants.filter(v => v._isDeleted && !v._isNew)
    if (toDelete.length > 0) {
      const idsParam = toDelete.map(v => `variant_ids=${v.id}`).join('&')
      await authFetch(`${API_BASE_URL}/api/products/${productId}/variants?${idsParam}`, {
        method: 'DELETE',
      })
    }

    // 2. Create new variants
    const toCreate = variants.filter(v => v._isNew && !v._isDeleted)
    for (const v of toCreate) {
      await authFetch(`${API_BASE_URL}/api/products/${productId}/variants`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: v.name,
          sku: v.sku,
          price: v.price,
          discount_price: v.discount_price,
          stock_quantity: v.stock_quantity,
          color: v.color,
          storage: v.storage,
          size: v.size,
          sort_order: v.sort_order,
          is_active: v.is_active,
        }),
      })
    }

    // 3. Update dirty existing variants
    const toUpdate = variants.filter(v => v._isDirty && !v._isNew && !v._isDeleted)
    for (const v of toUpdate) {
      await authFetch(`${API_BASE_URL}/api/products/${productId}/variants/${v.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          price: v.price,
          discount_price: v.discount_price,
          stock_quantity: v.stock_quantity,
          sku: v.sku,
          is_active: v.is_active,
        }),
      })
    }

    setVariantsDirty(false)
  }

  // Start inline editing for a variant
  const startInlineEdit = (v: LocalVariant) => {
    setEditingVariantId(v.id)
    setEditPrice(v.price ? String(v.price) : '')
    setEditDiscount(v.discount_price ? String(v.discount_price) : '')
    setEditStock(String(v.stock_quantity))
    setEditSku(v.sku || '')
  }



  // ─── Render ──────────────────────────────────────────────────────────────
  const descPct = description.length / MAX_DESC
  const descColor = descPct >= 1 ? 'text-red-400' : descPct >= 0.9 ? 'text-yellow-400' : 'text-slate-400'

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-3xl bg-slate-800 p-6" onClick={e => e.stopPropagation()}>

        {/* Header */}
        <div className="mb-4 flex items-start justify-between">
          <h2 className="text-2xl font-bold text-white">
            {product?.id ? 'Редактировать товар' : (savedProductId ? 'Товар создан ✓' : 'Новый товар')}
          </h2>
          <button onClick={onClose} className="text-2xl text-slate-400 hover:text-white">×</button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Name */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Название *</label>
            <input
              type="text"
              required
              value={name}
              onChange={e => setName(e.target.value)}
              className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
            />
            {(() => {
              // Только товары мастера групп (маркер — цвет в attributes): у легаси названия
              // собраны по-своему, подсказка там была бы шумом
              if (attributes.color === undefined || attributes.color === null || attributes.color === '') return null
              const variantFields = getCategoryProductFields(categories.find(category => category.id === categoryId)).filter(field => field.is_variant)
              const values = variantFields.map(field => {
                const value = field.key === 'color' ? (color.trim() || attributes.color) : attributes[field.key]
                return value === undefined || value === null || typeof value === 'boolean' ? '' : String(value)
              })
              const fix = proposeVariantName(name, values)
              if (!fix) return null
              return (
                <div className="mt-2 rounded-xl border border-yellow-400/30 bg-yellow-400/10 px-3 py-2.5 text-xs text-yellow-100" data-name-fix>
                  <div>В названии нет: <b>{fix.missing.join(', ')}</b> — покупатель его не увидит в каталоге, поиске и заказе.</div>
                  <div className="mt-1 text-slate-300">Будет: <span className="text-white">{fix.proposed}</span></div>
                  <button type="button" onClick={() => setName(fix.proposed)} className="mt-2 rounded-lg bg-yellow-400 px-3 py-1.5 text-xs font-semibold text-gray-900 hover:bg-yellow-300">Собрать название</button>
                </div>
              )
            })()}
          </div>

          {/* Brand + Model + Category */}
          <div className="grid gap-4 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-sm text-slate-400">Бренд</label>
              {brandMode === 'select' ? (
                <select
                  value={brand}
                  onChange={e => {
                    if (e.target.value === '__custom__') { setBrandMode('custom'); setBrand('') }
                    else setBrand(e.target.value)
                  }}
                  className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
                >
                  <option value="">— не указан —</option>
                  {brand && !brands.some(b => b.name === brand) && <option value={brand}>{brand}</option>}
                  {brands.filter(b => b.is_active).map(b => <option key={b.id} value={b.name}>{b.name}</option>)}
                  <option value="__custom__">Другой…</option>
                </select>
              ) : (
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={brand}
                    onChange={e => setBrand(e.target.value)}
                    placeholder="Введите бренд"
                    className="min-w-0 flex-1 rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
                  />
                  <button type="button" onClick={() => { setBrandMode('select'); setBrand('') }} className="rounded-xl bg-white/10 px-3 text-slate-400 hover:text-white">✕</button>
                </div>
              )}
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Модель</label>
              <input
                type="text"
                value={model}
                onChange={e => setModel(e.target.value)}
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Категория</label>
              <select
                value={categoryId}
                onChange={e => setCategoryId(e.target.value)}
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
              >
                <option value="">Без категории</option>
                {categories.map(cat => <option key={cat.id} value={cat.id}>{cat.name}</option>)}
              </select>
            </div>
          </div>

          {/* Color */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">🎨 Цвет товара</label>
            <input
              type="text"
              value={color}
              onChange={e => setColor(e.target.value)}
              placeholder="Чёрный титан, Белый, Голубой…"
              className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"
            />
            <p className="mt-1 text-xs text-slate-500">Цвет для карточки. Товары разных цветов объединяйте через галочки в списке.</p>
          </div>

          {/* Dynamic category fields */}
          {(() => {
            const categoryFields = getCategoryProductFields(categories.find(category => category.id === categoryId))
            if (categoryFields.length === 0) return null
            const setFieldValue = (field: CategoryProductField, value: string | number | boolean | null) => {
              if (field.key === 'color') setColor(String(value || ''))
              else setAttributes(prev => ({ ...prev, [field.key]: value }))
            }
            const getFieldValue = (field: CategoryProductField) => field.key === 'color' ? color : attributes[field.key]
            return (
              <div className="rounded-2xl border border-yellow-400/20 bg-yellow-400/[0.03] p-4">
                <div className="mb-1 text-sm font-semibold text-yellow-200">Характеристики категории</div>
                <p className="mb-4 text-xs text-slate-400">Набор полей задаётся в настройках категории и сохраняется в карточке товара.</p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {categoryFields.map(field => {
                    const value = getFieldValue(field)
                    const label = <label className="mb-1 block text-xs text-slate-400">{field.label}{field.is_required && <span className="text-yellow-300"> *</span>}</label>
                    if (field.field_type === 'boolean') {
                      return <label key={field.key} className="flex cursor-pointer items-center gap-3 rounded-xl bg-white/5 px-3 py-3"><input type="checkbox" checked={Boolean(value)} onChange={e => setFieldValue(field, e.target.checked)} className="h-4 w-4 accent-yellow-400" /><span className="text-sm text-white">{field.label}</span>{field.hint && <span className="text-xs text-slate-500">{field.hint}</span>}</label>
                    }
                    if (field.field_type === 'select') {
                      return <div key={field.key}>{label}<select value={String(value ?? '')} onChange={e => setFieldValue(field, e.target.value)} className="w-full rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none"><option value="">Выберите…</option>{field.options.map(option => <option key={option} value={option}>{option}</option>)}</select>{field.hint && <p className="mt-1 text-[10px] text-slate-500">{field.hint}</p>}</div>
                    }
                    return <div key={field.key}>{label}<input type={field.field_type === 'number' ? 'number' : 'text'} inputMode={field.field_type === 'number' ? 'decimal' : undefined} value={String(value ?? '')} onChange={e => setFieldValue(field, e.target.value)} placeholder={field.placeholder} className="w-full rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />{field.hint && <p className="mt-1 text-[10px] text-slate-500">{field.hint}</p>}</div>
                  })}
                </div>
              </div>
            )
          })()}

          {/* Price + Discount + Stock */}
          <div className="grid gap-4 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-sm text-slate-400">Цена *</label>
              <input
                type="text"
                inputMode="decimal"
                required
                value={priceStr}
                onFocus={e => { if (e.target.value === '0') setPriceStr('') }}
                onChange={e => setPriceStr(e.target.value)}
                placeholder="0"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Цена со скидкой</label>
              <input
                type="text"
                inputMode="decimal"
                value={discountStr}
                onFocus={e => { if (e.target.value === '0') setDiscountStr('') }}
                onChange={e => setDiscountStr(e.target.value)}
                placeholder="—"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"
              />
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Кол-во на складе</label>
              <input
                type="text"
                inputMode="numeric"
                value={stockStr}
                onFocus={e => { if (e.target.value === '0') setStockStr('') }}
                onChange={e => setStockStr(e.target.value.replace(/\D/g, ''))}
                placeholder="0"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"
              />
            </div>
          </div>

          {/* SKU + Warranty */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-sm text-slate-400">Код модели / артикул (SKU)</label>
              <div className="flex gap-2">
                <input type="text" value={sku} onChange={e => setSku(e.target.value)} placeholder="MDHE4" className="min-w-0 flex-1 rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none" />
                <button type="button" onClick={appendSkuToName} disabled={!sku.trim() || name.trimEnd().endsWith(`(${sku.trim()})`)} title="Добавить код в скобках в конец названия" className="shrink-0 rounded-xl bg-white/10 px-3 text-xs font-medium text-slate-300 hover:bg-white/20 hover:text-white disabled:opacity-40">В название</button>
              </div>
              <p className="mt-1 text-[11px] text-slate-500">Код в скобках в конце названия каталог показывает бейджем: «… Серебристый (Silver) (MDHE4)».</p>
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Гарантия (мес.)</label>
              <input
                type="text"
                inputMode="numeric"
                value={warrantyStr}
                onFocus={e => { if (e.target.value === '0') setWarrantyStr('') }}
                onChange={e => setWarrantyStr(e.target.value.replace(/\D/g, ''))}
                placeholder="—"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"
              />
            </div>
          </div>

          {/* Short description */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Краткое описание (до 500 симв.)</label>
            <input type="text" maxLength={500} value={shortDesc} onChange={e => setShortDesc(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" />
          </div>

          {/* Full description with counter */}
          <div>
            <div className="mb-1 flex items-center justify-between">
              <label className="text-sm text-slate-400">Полное описание</label>
              <span className={`text-xs ${descColor}`}>{description.length} / {MAX_DESC}</span>
            </div>
            <textarea
              value={description}
              onChange={e => setDescription(e.target.value.slice(0, MAX_DESC))}
              rows={5}
              className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
            />
          </div>

          {/* Checkboxes + Condition */}
          <div className="flex flex-wrap items-center gap-6 rounded-xl bg-white/5 p-4">
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isActive} onChange={e => setIsActive(e.target.checked)} className="h-5 w-5 rounded" />
              <span>👁 Активен</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isFeatured} onChange={e => setIsFeatured(e.target.checked)} className="h-5 w-5 rounded" />
              <span>⭐ Хит продаж</span>
            </label>
            <div className="ml-auto flex items-center gap-2">
              <span className="text-sm text-slate-400">Состояние:</span>
              <select
                value={condition}
                onChange={e => setCondition(e.target.value)}
                className="rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white focus:outline-none"
              >
                <option value="new">🆕 Новый</option>
                <option value="used">♻️ Б/У</option>
              </select>
            </div>
          </div>

          {/* Предзаказ */}
          <div className={`rounded-xl border p-4 transition-colors ${isPreorder ? 'border-sky-400/30 bg-sky-500/10' : 'border-white/5 bg-white/5'}`} data-preorder-form>
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isPreorder} onChange={e => setIsPreorder(e.target.checked)} className="h-5 w-5 rounded" />
              <span>◷ Предзаказ</span>
              <span className="text-sm text-slate-400">— можно заказать до поступления, остаток не проверяется</span>
            </label>
            {isPreorder && (
              <div className="mt-3 grid gap-3 sm:grid-cols-[180px_1fr]">
                <label className="text-sm text-slate-400">Ожидается
                  <input type="date" value={preorderDate} onChange={e => setPreorderDate(e.target.value)} className="mt-1 w-full rounded-lg bg-white/10 px-3 py-2 text-white focus:bg-white/20 focus:outline-none" />
                </label>
                <label className="text-sm text-slate-400">Подпись на сайте
                  <input value={preorderNote} onChange={e => setPreorderNote(e.target.value.slice(0, 200))} placeholder={preorderDate ? 'Пусто — покажем дату' : 'Например: Старт продаж 26 сентября'} className="mt-1 w-full rounded-lg bg-white/10 px-3 py-2 text-white placeholder:text-slate-500 focus:bg-white/20 focus:outline-none" />
                </label>
              </div>
            )}
          </div>

          {/* ── PHOTOS ── */}
          {savedProductId && (() => {
            // Unique colors from images
            const imageColors = [...new Set(images.filter(i => i.variant_color).map(i => i.variant_color!))].sort()

            return (
            <div>
              <div className="mb-2 flex items-center justify-between">
                <label className="text-sm text-slate-400">📷 Фото товара {images.length > 0 ? `(${images.length})` : ''}</label>
                {images.length > 0 && <span className="text-xs text-slate-500">Нажмите на фото чтобы выбрать обложку</span>}
              </div>

              {/* Color-aware upload */}
              <div className="mb-3 space-y-2">
                {color && (
                  <div className="flex items-center gap-2">
                    <span className="text-xs text-slate-500">Загрузить фото для цвета:</span>
                    <div className="flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => setUploadForColor('')}
                        className={`rounded-lg px-2.5 py-1 text-xs transition ${
                          !uploadForColor ? 'bg-yellow-400 text-gray-900 font-semibold' : 'bg-white/10 text-slate-400 hover:text-white'
                        }`}
                      >
                        Общие
                      </button>
                      <button
                        type="button"
                        onClick={() => setUploadForColor(color)}
                        className={`rounded-lg px-2.5 py-1 text-xs transition ${
                          uploadForColor === color ? 'bg-yellow-400 text-gray-900 font-semibold' : 'bg-white/10 text-slate-400 hover:text-white'
                        }`}
                      >
                        🎨 {color}
                      </button>
                    </div>
                  </div>
                )}

                {/* Upload dropzone */}
                <input ref={fileInputRef} type="file" accept="image/*" multiple className="hidden" onChange={handleFileChange} />
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading}
                  className="w-full rounded-xl border-2 border-dashed border-white/15 py-4 text-center text-sm text-slate-400 transition hover:border-yellow-400/60 hover:text-yellow-400 disabled:opacity-40"
                >
                  {uploading ? '⏳ Загружаю…' : `+ Добавить фото${uploadForColor ? ` (${uploadForColor})` : ''} (можно несколько)`}
                </button>
              </div>

              {/* Photo grid — grouped by color */}
              {loadingImages ? (
                <div className="text-center text-sm text-slate-500">Загружаю…</div>
              ) : images.length > 0 ? (
                <div className="space-y-4">
                  {/* Show color groups if we have colored photos */}
                  {imageColors.length > 0 && (
                    <>
                      {imageColors.map(vc => {
                        const colorImgs = images.filter(i => i.variant_color === vc)
                        return (
                          <div key={vc}>
                            <div className="mb-1.5 flex items-center gap-2">
                              <span className="text-xs font-semibold text-slate-300">🎨 {vc}</span>
                              <span className="text-[10px] text-slate-600">({colorImgs.length} фото)</span>
                            </div>
                            <div className="grid grid-cols-3 gap-3 sm:grid-cols-4">
                              {colorImgs.map((img, idx) => {
                                const src = img.url.startsWith('/') ? `${API_BASE_URL}${img.url}` : img.url
                                return renderImageCard(img, src, idx)
                              })}
                            </div>
                          </div>
                        )
                      })}
                      {/* Uncolored photos */}
                      {images.filter(i => !i.variant_color).length > 0 && (
                        <div>
                          <div className="mb-1.5 text-xs font-semibold text-slate-300">📷 Общие фото</div>
                          <div className="grid grid-cols-3 gap-3 sm:grid-cols-4">
                            {images.filter(i => !i.variant_color).map((img, idx) => {
                              const src = img.url.startsWith('/') ? `${API_BASE_URL}${img.url}` : img.url
                              return renderImageCard(img, src, idx)
                            })}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                  {/* No color grouping — flat grid */}
                  {imageColors.length === 0 && (
                    <div className="grid grid-cols-3 gap-3 sm:grid-cols-4">
                      {images.map((img, idx) => {
                        const src = img.url.startsWith('/') ? `${API_BASE_URL}${img.url}` : img.url
                        return renderImageCard(img, src, idx)
                      })}
                    </div>
                  )}
                </div>
              ) : null}
            </div>
            )

            function renderImageCard(img: ImageRecord, src: string, idx: number) {
              return (
                <div
                  key={img.id}
                  title={img.is_main ? 'Обложка' : 'Нажмите чтобы сделать обложкой'}
                  className={`group relative cursor-pointer rounded-xl overflow-hidden transition ${
                    img.is_main ? 'ring-2 ring-yellow-400 ring-offset-2 ring-offset-slate-800' : 'hover:ring-1 hover:ring-white/30'
                  }`}
                  onClick={() => !img.is_main && handleSetMain(img.id)}
                >
                  <div className="aspect-square bg-white/5">
                    <img src={src} alt="" className="h-full w-full object-cover" />
                  </div>
                  {img.is_main && (
                    <div className="absolute left-1.5 top-1.5 rounded-md bg-yellow-400 px-1.5 py-0.5 text-[10px] font-bold text-gray-900">★ Обложка</div>
                  )}
                  {img.variant_color && (
                    <div className="absolute left-1.5 bottom-6 rounded-md bg-blue-500/80 px-1.5 py-0.5 text-[9px] font-medium text-white">
                      🎨 {img.variant_color}
                    </div>
                  )}
                  {/* Reorder */}
                  <div className="absolute bottom-0 left-0 right-0 flex items-center justify-between gap-0.5 bg-black/60 px-1 py-0.5 opacity-0 transition group-hover:opacity-100">
                    <button type="button" onClick={e => { e.stopPropagation(); moveImage(idx, -1) }} disabled={idx === 0} className="flex-1 rounded text-xs text-white disabled:opacity-30 hover:text-yellow-300">←</button>
                    <span className="text-[10px] text-slate-400">{idx + 1}</span>
                    <button type="button" onClick={e => { e.stopPropagation(); moveImage(idx, 1) }} disabled={idx === images.length - 1} className="flex-1 rounded text-xs text-white disabled:opacity-30 hover:text-yellow-300">→</button>
                  </div>
                  {/* Delete */}
                  <button
                    type="button"
                    onClick={e => { e.stopPropagation(); handleDeleteImage(img.id) }}
                    className="absolute right-1 top-1 hidden items-center justify-center rounded-full bg-black/70 p-0.5 text-red-400 hover:bg-red-900 group-hover:flex"
                  >
                    <svg className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.5" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12"/></svg>
                  </button>
                  {/* Set color button */}
                  {color && !img.variant_color && (
                    <button
                      type="button"
                      onClick={e => { e.stopPropagation(); handleSetImageColor(img.id, color) }}
                      title={`Привязать к цвету «${color}»`}
                      className="absolute left-1 top-1 hidden items-center justify-center rounded-full bg-blue-600/80 p-1 text-[9px] text-white hover:bg-blue-500 group-hover:flex"
                    >
                      🎨
                    </button>
                  )}
                  {img.variant_color && (
                    <button
                      type="button"
                      onClick={e => { e.stopPropagation(); handleSetImageColor(img.id, null) }}
                      title="Отвязать от цвета"
                      className="absolute left-1 top-1 hidden items-center justify-center rounded-full bg-red-600/80 p-1 text-[9px] text-white hover:bg-red-500 group-hover:flex"
                    >
                      ✕
                    </button>
                  )}
                </div>
              )
            }
          })()}

          {/* ── VARIANT CONSTRUCTOR — shown when product saved ── */}
          {savedProductId && (() => {
            // ─── Resolve axes for current category ───
            const selectedCat = categories.find(c => c.id === categoryId)
            const axes = resolveVariantAxes(selectedCat)
            const hasStorageAxis = axes.some(a => a.field === 'storage')
            const hasSizeAxis = axes.some(a => a.field === 'size')

            // If no axes for this category, don't show constructor
            if (axes.length === 0) return null

            // How many combos would be generated
            const totalCombos =
              Math.max(hasStorageAxis ? attrStorages.length : 0, 1) *
              Math.max(hasSizeAxis ? attrSizes.length : 0, 1)
            const existingCount = variants.filter(v => !v._isDeleted).length
            const newCombos = Math.max(0, totalCombos - existingCount)
            const visibleVariants = variants.filter(v => !v._isDeleted)

            // helper to add attr tag
            const addAttr = (
              list: string[],
              setList: React.Dispatch<React.SetStateAction<string[]>>,
              input: string,
              setInput: React.Dispatch<React.SetStateAction<string>>,
            ) => {
              const val = input.trim()
              if (!val || list.includes(val)) return
              setList([...list, val])
              setInput('')
            }

            const removeAttr = (
              list: string[],
              setList: React.Dispatch<React.SetStateAction<string[]>>,
              val: string,
            ) => {
              setList(list.filter(v => v !== val))
            }

            // Combo description
            const comboDesc = axes.map(a => {
              const count = a.field === 'storage' ? attrStorages.length : attrSizes.length
              return count > 0 ? `${count} ${a.label.toLowerCase()}` : '—'
            }).join(' × ')

            return (
              <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 space-y-5">
                {/* ─── HEADER ─── */}
                <div>
                  <div className="text-sm font-bold text-white">Конструктор вариантов</div>
                  <div className="mt-0.5 text-xs text-slate-500">
                    {selectedCat
                      ? axes.length > 0
                        ? <>{selectedCat.name}: {axes.map(a => a.label).join(' → ')}. Добавьте значения и нажмите «Сгенерировать».</>
                        : <>{selectedCat.name}: у этой категории нет осей вариантов.</>
                      : 'Выберите категорию выше чтобы увидеть нужные атрибуты'
                    }
                  </div>
                </div>

                {/* ─── ATTRIBUTE AXES (dynamic per category) ─── */}
                <div className="space-y-4">
                  {axes.map((axis, axIdx) => {
                    const list = axis.field === 'storage' ? attrStorages : attrSizes
                    const setList = axis.field === 'storage' ? setAttrStorages : setAttrSizes
                    const inputVal = axis.field === 'storage' ? newStorageInput : newSizeInput
                    const setInputVal = axis.field === 'storage' ? setNewStorageInput : setNewSizeInput

                    return (
                      <div key={axis.field} className="rounded-xl border border-white/10 p-3.5">
                        <div className="mb-2.5 text-xs font-bold uppercase tracking-wider text-slate-400">
                          {axIdx + 1}. {axis.label}
                        </div>
                        <div className="flex flex-wrap gap-2 mb-2.5">
                          {list.map(val => (
                            <div key={val} className="group flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5">
                              <span className="text-sm font-medium text-white">{val}</span>
                              {/* Remove */}
                              <button
                                type="button"
                                onClick={() => removeAttr(list, setList, val)}
                                className="text-red-500/60 hover:text-red-400 text-xs opacity-0 group-hover:opacity-100 transition-opacity"
                              >✕</button>
                            </div>
                          ))}
                          {list.length === 0 && (
                            <span className="text-xs text-slate-600 italic py-1">нет значений</span>
                          )}
                        </div>
                        <div className="flex gap-2">
                          <input
                            type="text"
                            value={inputVal}
                            onChange={e => setInputVal(e.target.value)}
                            onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addAttr(list, setList, inputVal, setInputVal) } }}
                            placeholder={axis.placeholder}
                            className="flex-1 rounded-lg border border-white/10 bg-white/10 px-3 py-2 text-sm text-white placeholder-slate-500 focus:border-yellow-400/50 focus:outline-none transition-colors"
                          />
                          <button
                            type="button"
                            onClick={() => addAttr(list, setList, inputVal, setInputVal)}
                            className="rounded-lg bg-white/10 px-3 py-2 text-sm font-semibold text-yellow-300 hover:bg-white/15 transition-colors"
                          >+</button>
                        </div>
                      </div>
                    )
                  })}
                </div>

                {/* ─── GENERATE BUTTON ─── */}
                <div className="flex items-center gap-3 rounded-xl border border-yellow-400/20 bg-yellow-400/5 px-4 py-3">
                  <div className="flex-1">
                    <div className="text-sm font-semibold text-yellow-300">
                      {totalCombos} {totalCombos === 1 ? 'комбинация' : totalCombos < 5 ? 'комбинации' : 'комбинаций'}
                      {newCombos > 0 && (
                        <span className="ml-1.5 text-slate-400 font-normal">
                          ({newCombos} {newCombos === 1 ? 'новая' : 'новых'})
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-500">{comboDesc}</div>
                  </div>
                  <button
                    type="button"
                    onClick={generateMatrix}
                    disabled={attrStorages.length === 0 && attrSizes.length === 0}
                    className="rounded-xl bg-yellow-400 px-5 py-2.5 text-sm font-bold text-gray-900 hover:bg-yellow-300 disabled:opacity-40 transition-colors"
                  >
                    ⚡ Сгенерировать
                  </button>
                </div>

                {/* ─── VARIANT MATRIX TABLE ─── */}
                {visibleVariants.length > 0 && (
                  <div>
                    <div className="mb-2 flex items-center justify-between">
                      <div className="text-xs font-bold uppercase tracking-wider text-slate-400">
                        Матрица вариантов ({visibleVariants.length})
                        {variantsDirty && <span className="ml-2 text-yellow-400 normal-case font-normal">● несохранённые изменения</span>}
                      </div>
                      <div className="flex gap-2">
                        {selectedVariantIds.size > 0 && (
                          <button
                            type="button"
                            onClick={bulkDeleteSelected}
                            className="rounded-lg bg-rose-400/10 border border-red-500/20 px-3 py-1.5 text-xs font-medium text-red-400 hover:bg-red-900/50 transition-colors"
                          >
                            🗑 Удалить выбранные ({selectedVariantIds.size})
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={bulkDeleteAll}
                          className="rounded-lg bg-red-900/20 border border-red-500/10 px-3 py-1.5 text-xs text-red-400/70 hover:bg-red-900/40 hover:text-red-400 transition-colors"
                        >
                          🗑 Удалить все
                        </button>
                      </div>
                    </div>
                    <div className="overflow-x-auto overflow-hidden rounded-xl border border-white/10">
                      {/* Table header — dynamic columns */}
                      <div className={`hidden sm:grid gap-2 bg-white/5 px-4 py-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500`}
                        style={{ gridTemplateColumns: `28px ${axes.map(() => '1fr').join(' ')} 100px 80px 60px 80px` }}>
                        <div className="flex justify-center">
                          <input
                            type="checkbox"
                            checked={selectedVariantIds.size === visibleVariants.length && visibleVariants.length > 0}
                            onChange={toggleSelectAll}
                            className="h-3.5 w-3.5 rounded accent-yellow-400 cursor-pointer"
                          />
                        </div>
                        {axes.map(a => <div key={a.field}>{a.label}</div>)}
                        <div>Цена ₽</div>
                        <div>Остаток</div>
                        <div className="text-center">☑</div>
                        <div></div>
                      </div>
                      {/* Rows */}
                      {[...visibleVariants].sort((a, b) => {
                        const si = attrStorages.indexOf(a.storage || ''); const sj = attrStorages.indexOf(b.storage || '')
                        if (si !== sj) return (si === -1 ? 999 : si) - (sj === -1 ? 999 : sj)
                        return a.sort_order - b.sort_order
                      }).map(v => {
                        const isEditing = editingVariantId === v.id
                        const isSelected = selectedVariantIds.has(v.id)
                        return (
                          <div
                            key={v.id}
                            className={`grid items-center gap-2 border-t border-white/5 px-4 py-2 text-sm transition-colors ${
                              isSelected ? 'bg-yellow-400/5' : ''
                            } ${
                              !v.is_active ? 'bg-red-900/10 opacity-60' : 'hover:bg-white/[0.02]'
                            } ${v._isNew ? 'border-l-2 border-l-green-400/50' : ''}`}
                            style={{ gridTemplateColumns: `28px ${axes.map(() => '1fr').join(' ')} 100px 80px 60px 80px` }}
                          >
                            {/* Checkbox */}
                            <div className="flex justify-center">
                              <input
                                type="checkbox"
                                checked={isSelected}
                                onChange={() => toggleVariantSelection(v.id)}
                                className="h-3.5 w-3.5 rounded accent-yellow-400 cursor-pointer"
                              />
                            </div>
                            {/* Dynamic axis columns */}
                            {axes.map(a => {
                              const val = a.field === 'storage' ? v.storage : v.size
                              return (
                                <div key={a.field} className="text-slate-300 truncate">
                                  {val || '—'}
                                </div>
                              )
                            })}
                            {/* Price */}
                            <div>
                              {isEditing ? (
                                <input type="text" inputMode="decimal" value={editPrice}
                                  onChange={e => setEditPrice(e.target.value.replace(/[^\d.]/g, ''))}
                                  placeholder="—"
                                  className="w-full rounded border border-yellow-400/30 bg-yellow-400/10 px-2 py-1 text-xs text-white focus:outline-none"
                                  autoFocus />
                              ) : (
                                <span className={`text-xs font-semibold ${v.price ? 'text-yellow-400' : 'text-slate-600'}`}>
                                  {v.price ? formatPrice(v.price) : '—'}
                                </span>
                              )}
                            </div>
                            {/* Stock */}
                            <div>
                              {isEditing ? (
                                <input type="text" inputMode="numeric" value={editStock}
                                  onChange={e => setEditStock(e.target.value.replace(/\D/g, ''))}
                                  className="w-full rounded border border-yellow-400/30 bg-yellow-400/10 px-2 py-1 text-xs text-white focus:outline-none" />
                              ) : (
                                <span className={`text-xs ${v.stock_quantity > 0 ? 'text-green-400' : 'text-red-400'}`}>
                                  {v.stock_quantity} шт.
                                </span>
                              )}
                            </div>
                            {/* Active toggle */}
                            <div className="flex justify-center">
                              <input
                                type="checkbox"
                                checked={v.is_active}
                                onChange={() => toggleVariantActive(v)}
                                className="h-4 w-4 rounded accent-yellow-400 cursor-pointer"
                              />
                            </div>
                            {/* Actions */}
                            <div className="flex gap-1 justify-end">
                              {isEditing ? (
                                <>
                                  <button type="button"
                                    onClick={() => saveInlineVariant(v.id)}
                                    className="rounded bg-yellow-400 px-2 py-0.5 text-[11px] font-bold text-gray-900 hover:bg-yellow-300">
                                    ✓
                                  </button>
                                  <button type="button"
                                    onClick={() => setEditingVariantId(null)}
                                    className="rounded bg-white/10 px-2 py-0.5 text-[11px] text-slate-400 hover:text-white">
                                    ✕
                                  </button>
                                </>
                              ) : (
                                <>
                                  <button type="button" onClick={() => startInlineEdit(v)}
                                    className="rounded bg-white/5 border border-white/10 px-2 py-0.5 text-[11px] text-slate-400 hover:text-white hover:bg-white/10 transition-colors">
                                    ✎
                                  </button>
                                  <button type="button" onClick={() => deleteVariant(v.id)}
                                    className="rounded bg-red-900/20 border border-red-500/20 px-2 py-0.5 text-[11px] text-red-400 hover:bg-red-900/40 transition-colors">
                                    ✕
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )}

                {/* Empty state */}
                {visibleVariants.length === 0 && (
                  <div className="rounded-xl border-2 border-dashed border-white/10 py-8 text-center">
                    <div className="mb-1 text-2xl">📦</div>
                    <div className="text-sm font-medium text-slate-400">Вариантов пока нет</div>
                    <div className="mt-1 text-xs text-slate-600">
                      Добавьте значения в оси выше, затем нажмите «Сгенерировать»
                    </div>
                  </div>
                )}
              </div>
            )
          })()}

          {saveError && (
            <div role="alert" className="rounded-xl bg-red-900/40 border border-red-500/40 p-3 text-sm text-red-300">
              {saveError}
            </div>
          )}

          {/* Buttons */}
          <div className="flex gap-4 pt-2">
            <button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 text-white hover:bg-white/20">Закрыть</button>
            <button type="submit" disabled={saving} className="flex-1 rounded-xl bg-yellow-400 py-3 font-semibold text-gray-900 hover:bg-yellow-300 disabled:opacity-50">
              {saving ? 'Сохранение…' : (savedProductId ? 'Сохранить' : 'Создать товар')}
            </button>
          </div>
        </form>

      </div>
    </div>
  )
}

// ============ SLIDE MODAL COMPONENT ============

function BannerModal({
  banner, onSave, onClose, authFetch
}: {
  banner: HeroBanner | null
  onSave: (data: Record<string, unknown>, id?: string) => Promise<string | null>
  onClose: () => void
  authFetch: AuthFetchFn
}) {
  const [badge, setBadge] = useState(banner?.badge || '')
  const [title, setTitle] = useState(banner?.title || '')
  const [highlight, setHighlight] = useState(banner?.highlight || '')
  const [description, setDescription] = useState(banner?.description || '')
  const [image, setImage] = useState(banner?.image || '')
  const [ctaLabel, setCtaLabel] = useState(banner?.cta_label || '')
  const [ctaLink, setCtaLink] = useState(banner?.cta_link || '')
  const [secondaryLabel, setSecondaryLabel] = useState(banner?.secondary_label || '')
  const [secondaryLink, setSecondaryLink] = useState(banner?.secondary_link || '')
  const [sortOrder, setSortOrder] = useState(String(banner?.sort_order ?? 0))
  const [isActive, setIsActive] = useState(banner?.is_active ?? true)
  const [uploading, setUploading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [createdId, setCreatedId] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const buildPayload = (): Record<string, unknown> => ({
    badge: badge.trim() || null,
    title: title.trim(),
    highlight: highlight.trim() || null,
    description: description.trim() || null,
    image: image.trim() || null,
    cta_label: ctaLabel.trim() || null,
    cta_link: ctaLink.trim() || null,
    secondary_label: secondaryLabel.trim() || null,
    secondary_link: secondaryLink.trim() || null,
    sort_order: parseInt(sortOrder) || 0,
    is_active: isActive,
  })

  const uploadImage = async (bannerId: string, file: File) => {
    // Клиентская защита: фото > 5 МБ бэкенд не примет — отсекаем сразу с понятной ошибкой.
    if (file.size > 5 * 1024 * 1024) {
      toast(`Фото ${(file.size / 1024 / 1024).toFixed(1)} МБ — слишком большое. Максимум 5 МБ.`, 'error')
      return
    }
    setUploading(true)
    // Таймаут, чтобы загрузка не могла «висеть вечно», если сервер не отвечает.
    const controller = new AbortController()
    const timeoutId = window.setTimeout(() => controller.abort(), 45_000)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await authFetch(`${API_BASE_URL}/api/hero-banners/${bannerId}/image`, { method: 'POST', body: fd, signal: controller.signal })
      if (res.ok) { const data = await res.json(); setImage(data.url) }
      else { const err = await res.json().catch(() => ({})); toast(`Ошибка загрузки (${res.status}): ${err.detail || 'проверьте формат и размер фото'}`, 'error') }
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') {
        toast('Загрузка не ответила за 45 сек. Попробуйте фото меньшего размера или ещё раз.', 'error')
      } else {
        toast('Не удалось загрузить фото. Проверьте соединение и попробуйте снова.', 'error')
      }
    } finally {
      window.clearTimeout(timeoutId)
      setUploading(false)
    }
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.files?.[0]
    if (!raw) return
    // Сжимаем до загрузки, чтобы уложиться в лимит nginx (~1 МБ) и грузить быстро.
    const file = await compressImageForUpload(raw)
    const existingId = banner?.id || createdId
    if (existingId) {
      await uploadImage(existingId, file)
    } else {
      // Новый баннер — сначала сохраняем (нужен id), потом грузим фото
      setSaving(true)
      const savedId = await onSave({ ...buildPayload(), title: title.trim() || 'Новый баннер' })
      setSaving(false)
      if (savedId) { setCreatedId(savedId); await uploadImage(savedId, file) }
    }
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    await onSave(buildPayload(), banner?.id || createdId || undefined)
    setSaving(false)
    onClose()
  }

  const inputCls = "w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/20 focus:outline-none"

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-3xl bg-slate-800 p-6" onClick={e => e.stopPropagation()}>
        <div className="mb-4 flex items-start justify-between">
          <h2 className="text-2xl font-bold text-white">{banner?.id ? 'Редактировать баннер' : 'Новый баннер'}</h2>
          <button onClick={onClose} className="text-2xl text-slate-400 hover:text-white">×</button>
        </div>

        {/* Живой предпросмотр — как будет выглядеть на сайте */}
        <div className="mb-5">
          <div className="mb-1.5 text-xs font-medium uppercase tracking-wider text-slate-500">Предпросмотр</div>
          <div className="overflow-hidden rounded-2xl bg-gradient-to-br from-gray-50 via-white to-gray-100 p-5 ring-1 ring-black/5">
            <div className="grid items-center gap-4 sm:grid-cols-2">
              <div className="min-w-0">
                {badge && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-gray-200 bg-white px-3 py-1 text-xs font-medium text-gray-700">
                    <span className="h-1.5 w-1.5 rounded-full bg-yellow-400" />{badge}
                  </span>
                )}
                <div className="mt-2 text-2xl font-bold leading-tight text-gray-900">
                  {title || <span className="text-gray-400">Заголовок</span>}{highlight ? ' ' : ''}
                  {highlight && <span className="text-yellow-500">{highlight}</span>}
                </div>
                {description && <div className="mt-1.5 line-clamp-2 text-sm text-gray-500">{description}</div>}
                <div className="mt-3 flex flex-wrap gap-2">
                  {ctaLabel && <span className="rounded-lg bg-gray-900 px-3 py-1.5 text-xs font-semibold text-white">{ctaLabel}</span>}
                  {secondaryLabel && <span className="rounded-lg border border-gray-300 px-3 py-1.5 text-xs font-semibold text-gray-700">{secondaryLabel}</span>}
                </div>
              </div>
              <div className="flex items-center justify-center">
                {image
                  ? <img src={getImageUrl(image)} alt="" className="h-28 w-auto object-contain drop-shadow-xl" />
                  : <div className="flex h-28 w-28 items-center justify-center rounded-xl bg-gray-100 text-4xl text-gray-300">🖼</div>}
              </div>
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="mb-1 block text-sm text-slate-400">Плашка сверху (badge)</label>
            <input type="text" value={badge} onChange={e => setBadge(e.target.value)} className={inputCls} placeholder="Новая коллекция 2026" />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-sm text-slate-400">Заголовок * (чёрный)</label>
              <input type="text" required value={title} onChange={e => setTitle(e.target.value)} className={inputCls} placeholder="Умная техника" />
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Вторая строка (жёлтая)</label>
              <input type="text" value={highlight} onChange={e => setHighlight(e.target.value)} className={inputCls} placeholder="будущего" />
            </div>
          </div>
          <div>
            <label className="mb-1 block text-sm text-slate-400">Описание</label>
            <textarea rows={2} value={description} onChange={e => setDescription(e.target.value)} className={inputCls} placeholder="Короткий текст под заголовком" />
          </div>

          {/* Изображение */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Изображение (PNG без фона — лучше всего)</label>
            <div className="flex flex-wrap items-center gap-3">
              <button type="button" onClick={() => fileInputRef.current?.click()} disabled={uploading || saving}
                className="rounded-xl bg-yellow-400 px-4 py-2 text-sm font-semibold text-gray-900 hover:bg-yellow-300 disabled:opacity-50">
                {uploading ? '⏳ Загрузка…' : '📁 Загрузить фото'}
              </button>
              <input ref={fileInputRef} type="file" accept="image/*" className="hidden" onChange={handleFileChange} />
              {image && <button type="button" onClick={() => setImage('')} className="text-xs text-red-400 hover:text-red-300">Убрать фото</button>}
            </div>
            <input type="text" value={image} onChange={e => setImage(e.target.value)} className={`${inputCls} mt-2 text-sm`} placeholder="или путь/URL: /iphone-17-pro.png" />
          </div>

          {/* Кнопки баннера */}
          <div className="rounded-xl bg-white/5 p-4">
            <div className="mb-3 text-sm font-medium text-white">Основная кнопка</div>
            <div className="grid gap-3 sm:grid-cols-2">
              <input type="text" value={ctaLabel} onChange={e => setCtaLabel(e.target.value)} className={inputCls} placeholder="Текст: Смотреть каталог" />
              <input type="text" value={ctaLink} onChange={e => setCtaLink(e.target.value)} className={inputCls} placeholder="Ссылка: /catalog" />
            </div>
            <div className="mb-3 mt-4 text-sm font-medium text-white">Вторая кнопка (необязательно)</div>
            <div className="grid gap-3 sm:grid-cols-2">
              <input type="text" value={secondaryLabel} onChange={e => setSecondaryLabel(e.target.value)} className={inputCls} placeholder="Текст: В каталог" />
              <input type="text" value={secondaryLink} onChange={e => setSecondaryLink(e.target.value)} className={inputCls} placeholder="Ссылка: /catalog или https://t.me/…" />
            </div>
            <p className="mt-2 text-[11px] text-slate-500">Ссылка с http(s):// открывается как внешняя, остальные — как страницы сайта (напр. /catalog, /trade-in).</p>
          </div>

          {/* Порядок + активность */}
          <div className="flex flex-wrap items-center gap-6 rounded-xl bg-white/5 p-4">
            <div className="flex items-center gap-2">
              <label className="text-sm text-slate-400">Порядок:</label>
              <input type="text" inputMode="numeric" value={sortOrder} onChange={e => setSortOrder(e.target.value.replace(/\D/g, ''))} className="w-16 rounded-lg bg-white/10 px-3 py-2 text-center text-white focus:bg-white/20 focus:outline-none" />
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isActive} onChange={e => setIsActive(e.target.checked)} className="h-5 w-5 rounded" />
              <span>👁 Показывать на сайте</span>
            </label>
          </div>

          <div className="flex gap-4 pt-1">
            <button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 text-white hover:bg-white/20">Отмена</button>
            <button type="submit" disabled={saving || uploading} className="flex-1 rounded-xl bg-yellow-400 py-3 font-semibold text-gray-900 hover:bg-yellow-300 disabled:opacity-50">
              {saving ? '⏳ Сохранение…' : banner?.id ? 'Сохранить' : 'Создать'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

function SlideModal({
  slide, onSave, onClose, authFetch
}: {
  slide: WeeklySlide | null
  onSave: (data: Record<string, unknown>, id?: string) => Promise<string | null>
  onClose: () => void
  authFetch: AuthFetchFn
}) {
  const [title, setTitle] = useState(slide?.title || '')
  const [badge, setBadge] = useState(slide?.badge || '')
  const [description, setDescription] = useState(slide?.description || '')
  const [price, setPrice] = useState(slide?.price || '')
  const [image, setImage] = useState(slide?.image || '')
  const [color, setColor] = useState(slide?.color || '')
  const [tagsStr, setTagsStr] = useState(slide?.tags?.join(', ') || '')
  const [linkUrl, setLinkUrl] = useState(slide?.link_url || '')
  const [sortOrder, setSortOrder] = useState(String(slide?.sort_order ?? 0))
  const [isNew, setIsNew] = useState(slide?.is_new ?? false)
  const [isActive, setIsActive] = useState(slide?.is_active ?? true)
  const [uploading, setUploading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [createdSlideId, setCreatedSlideId] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const COLOR_PRESETS = [
    { label: 'Серый (дефолт)', value: 'bg-gradient-to-br from-gray-50 via-white to-gray-100' },
    { label: 'Жёлтый', value: 'bg-gradient-to-br from-amber-50 via-yellow-50 to-orange-50' },
    { label: 'Синий', value: 'bg-gradient-to-br from-blue-50 via-indigo-50 to-violet-50' },
    { label: 'Зелёный', value: 'bg-gradient-to-br from-green-50 via-emerald-50 to-teal-50' },
    { label: 'Розовый', value: 'bg-gradient-to-br from-pink-50 via-rose-50 to-red-50' },
    { label: 'Тёмный', value: 'bg-gradient-to-br from-gray-900 via-slate-800 to-gray-900' },
  ]

  const uploadImage = async (slideId: string, file: File) => {
    setUploading(true)
    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await authFetch(`${API_BASE_URL}/api/weekly-slides/${slideId}/image`, {
        method: 'POST',
        body: fd,
      })
      if (res.ok) {
        const data = await res.json()
        setImage(data.url)
      } else {
        const err = await res.json().catch(() => ({}))
        toast(`Ошибка загрузки: ${err.detail || res.status}`, 'error')
      }
    } catch { toast('Ошибка загрузки изображения', 'error') }
    finally { setUploading(false) }
  }

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    if (slide?.id) {
      // Existing slide — upload directly
      await uploadImage(slide.id, file)
    } else {
      // New slide — save first, then upload
      setSaving(true)
      const payload: Record<string, unknown> = {
        title: title.trim() || 'Новый слайд',
        is_active: isActive,
        is_new: isNew,
        sort_order: parseInt(sortOrder) || 0,
      }
      const savedId = await onSave(payload)
      setSaving(false)
      if (savedId) {
        setCreatedSlideId(savedId)
        await uploadImage(savedId, file)
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const payload: Record<string, unknown> = {
      title: title.trim(),
      is_active: isActive,
      is_new: isNew,
      sort_order: parseInt(sortOrder) || 0,
    }
    if (badge.trim()) payload.badge = badge.trim()
    if (description.trim()) payload.description = description.trim()
    if (price.trim()) payload.price = price.trim()
    if (image.trim()) payload.image = image.trim()
    if (color.trim()) payload.color = color.trim()
    if (linkUrl.trim()) payload.link_url = linkUrl.trim()
    const tagsArr = tagsStr.split(',').map(t => t.trim()).filter(Boolean)
    if (tagsArr.length) payload.tags = tagsArr

    setSaving(true)
    const effectiveId = slide?.id || createdSlideId || undefined
    await onSave(payload, effectiveId)
    setSaving(false)
    onClose()
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-3xl bg-slate-800 p-6" onClick={e => e.stopPropagation()}>
        <div className="mb-5 flex items-start justify-between">
          <h2 className="text-2xl font-bold text-white">{slide?.id ? 'Редактировать слайд' : 'Новый слайд'}</h2>
          <button onClick={onClose} className="text-2xl text-slate-400 hover:text-white">×</button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Title */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Заголовок *</label>
            <input type="text" required value={title} onChange={e => setTitle(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" placeholder="iPhone 17 Pro" />
          </div>

          {/* Badge + Price */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-sm text-slate-400">Бейдж (маленький текст вверху)</label>
              <input type="text" value={badge} onChange={e => setBadge(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" placeholder="Новинка 2025" />
            </div>
            <div>
              <label className="mb-1 block text-sm text-slate-400">Цена (текст)</label>
              <input type="text" value={price} onChange={e => setPrice(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" placeholder="от 94 000" />
            </div>
          </div>

          {/* Description */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Описание</label>
            <textarea rows={3} value={description} onChange={e => setDescription(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" />
          </div>

          {/* Image upload + Link */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Изображение</label>
            <div className="space-y-2">
              {/* File upload button */}
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading || saving}
                  className="rounded-xl bg-yellow-400 px-4 py-2 text-sm font-semibold text-gray-900 hover:bg-yellow-300 disabled:opacity-50"
                >
                  {uploading ? '⏳ Загрузка…' : '📁 Загрузить фото'}
                </button>
                <input ref={fileInputRef} type="file" accept="image/*" className="hidden" onChange={handleFileChange} />
                {image && (
                  <span className="text-xs text-green-400 truncate max-w-[200px]">✓ {image.split('/').pop()}</span>
                )}
              </div>
              {/* Preview */}
              {image && (
                <div className="flex items-center gap-3">
                  <img src={image.startsWith('/static') || image.startsWith('/uploads') ? `${API_BASE_URL}${image}` : image} alt="preview" className="h-16 w-16 rounded-lg object-cover bg-white/10" />
                  <button type="button" onClick={() => setImage('')} className="text-xs text-red-400 hover:text-red-300">Удалить</button>
                </div>
              )}
              {/* URL fallback */}
              <input type="text" value={image} onChange={e => setImage(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-2 text-sm text-white focus:bg-white/20 focus:outline-none" placeholder="или URL вручную: /static/..." />
            </div>
          </div>

          {/* Link */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Ссылка (link_url)</label>
            <input type="text" value={linkUrl} onChange={e => setLinkUrl(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" placeholder="/catalog?..." />
          </div>

          {/* Background color */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Фон карточки</label>
            <select
              value={color}
              onChange={e => setColor(e.target.value)}
              className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none"
            >
              <option value="">— выберите пресет —</option>
              {COLOR_PRESETS.map(p => <option key={p.value} value={p.value}>{p.label}</option>)}
            </select>
            {color && <div className="mt-1 text-xs text-slate-500 break-all">{color}</div>}
          </div>

          {/* Tags */}
          <div>
            <label className="mb-1 block text-sm text-slate-400">Теги (через запятую)</label>
            <input type="text" value={tagsStr} onChange={e => setTagsStr(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/20 focus:outline-none" placeholder="trade-in, гарантия 12 мес., новинка" />
          </div>

          {/* Sort order + Checkboxes */}
          <div className="flex flex-wrap items-center gap-6 rounded-xl bg-white/5 p-4">
            <div className="flex items-center gap-2">
              <label className="text-sm text-slate-400">Порядок:</label>
              <input type="text" inputMode="numeric" value={sortOrder} onChange={e => setSortOrder(e.target.value.replace(/\D/g, ''))} className="w-16 rounded-lg bg-white/10 px-3 py-2 text-center text-white focus:bg-white/20 focus:outline-none" />
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isActive} onChange={e => setIsActive(e.target.checked)} className="h-5 w-5 rounded" />
              <span>👁 Активен</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-white">
              <input type="checkbox" checked={isNew} onChange={e => setIsNew(e.target.checked)} className="h-5 w-5 rounded" />
              <span>🆕 Новинка</span>
            </label>
          </div>

          {/* Buttons */}
          <div className="flex gap-4 pt-2">
            <button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 text-white hover:bg-white/20">Отмена</button>
            <button type="submit" disabled={saving || uploading} className="flex-1 rounded-xl bg-yellow-400 py-3 font-semibold text-gray-900 hover:bg-yellow-300 disabled:opacity-50">
              {saving ? '⏳ Сохранение…' : slide?.id ? 'Сохранить' : 'Создать'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

// ============ CATEGORY MODAL COMPONENT ============

function CategoryModal({
  category, brands, categories, initialSection, fieldPresets, onLoadPresets, authFetch, onRefresh, onSave, onClose
}: {
  category: Category | null
  brands: Brand[]
  categories: Category[]
  initialSection: Exclude<CategorySettingsSection, null> | null
  fieldPresets: FieldPreset[] | null
  onLoadPresets: () => void
  authFetch: AuthFetchFn
  onRefresh: () => void
  onSave: (data: Record<string, unknown>) => void
  onClose: () => void
}) {
  const [formData, setFormData] = useState({
    name: category?.name || '',
    slug: category?.slug || '',
    description: category?.description || '',
    image_url: category?.image_url || '',
    is_active: category?.is_active ?? true,
  })
  const [quickFilters, setQuickFilters] = useState<QuickFilter[]>(getCategoryQuickFilters(category))
  const [newFilterLabel, setNewFilterLabel] = useState('')
  const [newFilterQuery, setNewFilterQuery] = useState('')
  const [newFilterBrand, setNewFilterBrand] = useState('')
  const [productFields, setProductFields] = useState<CategoryProductField[]>(getCategoryProductFields(category))
  const [newField, setNewField] = useState<CategoryProductField>({
    key: '', label: '', field_type: 'text', placeholder: '', options: [], hint: '', is_required: false, is_variant: false,
  })
  const [editingProductFieldKey, setEditingProductFieldKey] = useState<string | null>(null)

  // ── Шаблоны и копирование схемы ──
  const [selectedPresetId, setSelectedPresetId] = useState('')
  const [addPresetFilters, setAddPresetFilters] = useState(false)
  const [copySourceId, setCopySourceId] = useState('')
  const [starterOpen, setStarterOpen] = useState(false)

  // ── Загрузка картинки категории ──
  const [uploadingImage, setUploadingImage] = useState(false)
  const imageInputRef = useRef<HTMLInputElement>(null)

  // Пресеты нужны в секции полей и при создании категории — грузим лениво при открытии
  useEffect(() => { onLoadPresets() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const selectedPreset = (fieldPresets ?? []).find(p => p.id === selectedPresetId)
  // «Скопировать из категории» — только категории с реально настроенной схемой
  const copySources = categories.filter(c => c.id !== category?.id && Array.isArray(c.product_fields) && c.product_fields.length > 0)

  const applyPreset = async () => {
    if (!selectedPreset) return
    if (productFields.length > 0 && !(await confirmDialog({
      title: 'Заменить поля шаблоном?',
      message: 'Текущие поля в редакторе будут заменены. Изменения применятся только после кнопки «Сохранить».',
      confirmLabel: 'Заменить',
      danger: false,
    }))) return
    setProductFields(selectedPreset.product_fields.map(normalizePresetField))
    if (addPresetFilters && (selectedPreset.quick_filters?.length ?? 0) > 0 && quickFilters.length === 0) {
      setQuickFilters((selectedPreset.quick_filters ?? []).map(f => ({ label: f.label, query: f.query, brand: f.brand ?? null })))
    }
    toast(`Шаблон «${selectedPreset.label}» применён — проверьте поля и нажмите «Сохранить»`, 'info')
  }

  const copyFromCategory = async () => {
    const source = copySources.find(c => c.id === copySourceId)
    const sourceFields = getCategoryProductFields(source)
    if (!source || sourceFields.length === 0) return
    if (productFields.length > 0 && !(await confirmDialog({
      title: 'Заменить поля копией?',
      message: `Текущие поля в редакторе будут заменены схемой категории «${source.name}». Изменения применятся только после кнопки «Сохранить».`,
      confirmLabel: 'Заменить',
      danger: false,
    }))) return
    setProductFields(sourceFields.map(field => ({ ...field, options: [...(field.options ?? [])] })))
    toast(`Схема скопирована из «${source.name}» — не забудьте сохранить`, 'info')
  }

  const handleImageUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !category) return
    setUploadingImage(true)
    try {
      const compressed = await compressImageForUpload(file)
      const fd = new FormData()
      fd.append('file', compressed)
      const res = await authFetch(`${API_BASE_URL}/api/categories/${category.id}/image`, { method: 'POST', body: fd })
      if (!res.ok) {
        const err = await res.json().catch(() => null)
        throw new Error(typeof err?.detail === 'string' ? err.detail : 'Не удалось загрузить изображение')
      }
      const updated = await res.json().catch(() => null)
      if (typeof updated?.image_url === 'string' && updated.image_url) {
        setFormData(prev => ({ ...prev, image_url: updated.image_url }))
      }
      onRefresh() // обновляем превью в списке категорий
      toast('Изображение категории обновлено', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Ошибка загрузки изображения', 'error')
    } finally {
      setUploadingImage(false)
      if (imageInputRef.current) imageInputRef.current.value = ''
    }
  }

  const generateSlug = (name: string) => {
    const map: Record<string, string> = {
      'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo', 'ж': 'zh', 'з': 'z', 
      'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 
      'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
      'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya'
    }
    return name.toLowerCase().replace(/[^a-zа-яё0-9\s]/g, '').replace(/\s+/g, '-')
      .replace(/[а-яё]/g, (char) => map[char] || char)
  }

  const addFilter = () => {
    const label = newFilterLabel.trim()
    if (!label) return
    const query = newFilterQuery.trim() || label
    setQuickFilters(prev => [...prev, { label, query, brand: newFilterBrand || null }])
    setNewFilterLabel('')
    setNewFilterQuery('')
    setNewFilterBrand('')
  }

  const removeFilter = (index: number) => {
    setQuickFilters(prev => prev.filter((_, i) => i !== index))
  }

  const moveFilter = (index: number, direction: -1 | 1) => {
    const newIndex = index + direction
    if (newIndex < 0 || newIndex >= quickFilters.length) return
    const arr = [...quickFilters]
    ;[arr[index], arr[newIndex]] = [arr[newIndex], arr[index]]
    setQuickFilters(arr)
  }

  const keyFromLabel = (label: string) => label
    .toLowerCase()
    .trim()
    .replace(/[а-яё]/g, char => ({ а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'yo', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya' } as Record<string, string>)[char] || char)
    .replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 50)

  const addProductField = () => {
    const label = newField.label.trim()
    const key = (newField.key.trim() || keyFromLabel(label)).replace(/[^a-z0-9_]/g, '')
    const options = newField.options.map(option => option.trim()).filter(Boolean)
    if (!label || !key || productFields.some(field => field.key === key)) return
    if (newField.field_type === 'select' && options.length === 0) return
    setProductFields(prev => [...prev, { ...newField, key, label, options, placeholder: newField.placeholder.trim(), hint: newField.hint?.trim() || null }])
    setNewField({ key: '', label: '', field_type: 'text', placeholder: '', options: [], hint: '', is_required: false, is_variant: false })
  }

  const removeProductField = (key: string) => {
    setProductFields(prev => prev.filter(field => field.key !== key))
    if (editingProductFieldKey === key) setEditingProductFieldKey(null)
  }

  const updateProductField = (key: string, patch: Partial<CategoryProductField>) => {
    setProductFields(prev => prev.map(field => field.key === key ? { ...field, ...patch } : field))
  }

  const moveProductField = (index: number, direction: -1 | 1) => {
    const next = index + direction
    if (next < 0 || next >= productFields.length) return
    const fields = [...productFields]
    ;[fields[index], fields[next]] = [fields[next], fields[index]]
    setProductFields(fields)
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const payload: Record<string, unknown> = {
      name: formData.name,
      slug: formData.slug,
      is_active: formData.is_active,
      quick_filters: quickFilters,
      product_fields: productFields,
    }
    if (formData.description) payload.description = formData.description
    if (formData.image_url) payload.image_url = formData.image_url
    onSave(payload)
  }

  // Блок «Начать с шаблона»: применяет пресет/копию схемы в ЛОКАЛЬНЫЙ редактор
  // (ничего не автосохраняет). Развёрнут, когда полей нет; при заполненной схеме —
  // свёрнут, чтобы не мешать.
  const starterExpanded = productFields.length === 0 || starterOpen
  const templateStarter = (
    <div className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm font-semibold text-white">🧩 Начать с шаблона</div>
          <p className="mt-0.5 text-xs text-slate-500">Готовый набор полей заполнит редактор — сохранится только после кнопки «{category ? 'Сохранить' : 'Создать'}».</p>
        </div>
        {productFields.length > 0 && (
          <button type="button" onClick={() => setStarterOpen(open => !open)} className="flex-shrink-0 rounded-lg bg-white/10 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-white/20">
            {starterExpanded ? 'Свернуть' : 'Развернуть'}
          </button>
        )}
      </div>
      {starterExpanded && (
        <div className="mt-3 space-y-3">
          {fieldPresets === null ? (
            <div className="text-xs text-slate-500">⏳ Загружаем шаблоны…</div>
          ) : fieldPresets.length === 0 ? (
            <div className="text-xs text-slate-500">Шаблоны недоступны — добавьте поля вручную.</div>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={selectedPresetId}
                  onChange={e => { setSelectedPresetId(e.target.value); setAddPresetFilters(false) }}
                  className="min-w-0 flex-1 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none"
                >
                  <option value="">Выберите шаблон…</option>
                  {fieldPresets.map(preset => <option key={preset.id} value={preset.id}>{preset.label}</option>)}
                </select>
                <button type="button" onClick={applyPreset} disabled={!selectedPreset} className="flex-shrink-0 rounded-xl bg-yellow-400/20 px-4 py-2.5 text-sm font-medium text-yellow-300 hover:bg-yellow-400/30 disabled:opacity-40 transition-colors">
                  Применить
                </button>
              </div>
              {selectedPreset?.description && <p className="text-xs text-slate-500">{selectedPreset.description}</p>}
              {selectedPreset && (selectedPreset.quick_filters?.length ?? 0) > 0 && quickFilters.length === 0 && (
                <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={addPresetFilters} onChange={e => setAddPresetFilters(e.target.checked)} className="accent-yellow-400" />
                  Добавить и модели каталога из шаблона ({selectedPreset.quick_filters?.length})
                </label>
              )}
            </>
          )}
          {copySources.length > 0 && (
            <div className="border-t border-white/10 pt-3">
              <div className="mb-1.5 text-xs font-semibold text-slate-400">Скопировать из категории</div>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  value={copySourceId}
                  onChange={e => setCopySourceId(e.target.value)}
                  className="min-w-0 flex-1 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none"
                >
                  <option value="">Выберите категорию…</option>
                  {copySources.map(source => <option key={source.id} value={source.id}>{source.name} ({getCategoryProductFields(source).length} полей)</option>)}
                </select>
                <button type="button" onClick={copyFromCategory} disabled={!copySourceId} className="flex-shrink-0 rounded-xl bg-white/10 px-4 py-2.5 text-sm font-medium text-slate-200 hover:bg-white/20 disabled:opacity-40 transition-colors">
                  Скопировать
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-3xl bg-slate-800 p-6 sm:p-8" onClick={e => e.stopPropagation()}>
        <div className="mb-6 flex items-center justify-between">
          <div>
            <h2 className="text-xl font-bold text-white">{initialSection === 'fields' ? `⚙️ Поля и варианты: ${category?.name}` : initialSection === 'filters' ? `⚡ Модели в каталоге: ${category?.name}` : `${category ? '✏️ Редактировать' : '📂 Новая'} категория`}</h2>
            <p className="mt-1 text-sm text-slate-400">{initialSection === 'fields' ? 'Только характеристики карточки и варианты создаваемой группы.' : initialSection === 'filters' ? 'Только быстрые кнопки над товарами этой категории.' : 'Название, адрес, изображение и видимость категории на сайте.'}</p>
          </div>
          <button onClick={onClose} className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/10 text-slate-400 hover:bg-white/20 hover:text-white transition-colors">×</button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          {initialSection === null && (<>
          {/* Name + Slug row */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-400 uppercase tracking-wider">Название *</label>
              <input
                type="text"
                required
                value={formData.name}
                onChange={(e) => {
                  const name = e.target.value
                  setFormData(prev => ({
                    ...prev,
                    name,
                    ...(!category ? { slug: generateSlug(name) } : {}),
                  }))
                }}
                placeholder="Смартфоны"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-400 uppercase tracking-wider">Slug *</label>
              <input
                type="text"
                required
                value={formData.slug}
                onChange={(e) => setFormData({ ...formData, slug: e.target.value })}
                placeholder="smartphones"
                className="w-full rounded-xl bg-white/10 px-4 py-3 text-white font-mono text-sm placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50"
              />
            </div>
          </div>

          {/* Изображение категории: превью + загрузка файла (для существующей) + URL как запасной вариант */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-400 uppercase tracking-wider">Изображение</label>
            <div className="flex items-center gap-3 rounded-xl bg-white/5 p-3">
              <div className="flex h-16 w-16 flex-shrink-0 items-center justify-center overflow-hidden rounded-xl bg-white/10">
                {formData.image_url
                  ? <img src={getImageUrl(formData.image_url)} alt="" className="h-full w-full object-cover" onError={(e) => { (e.target as HTMLElement).style.display = 'none' }} />
                  : <span className="text-2xl">📁</span>}
              </div>
              <div className="min-w-0 flex-1">
                {category ? (
                  <>
                    <input ref={imageInputRef} type="file" accept="image/*" className="hidden" onChange={handleImageUpload} disabled={uploadingImage} />
                    <button
                      type="button"
                      onClick={() => imageInputRef.current?.click()}
                      disabled={uploadingImage}
                      className="rounded-xl bg-white/10 px-4 py-2 text-sm font-medium text-white hover:bg-white/20 disabled:opacity-50 transition-colors"
                    >
                      {uploadingImage ? '⏳ Загружаю…' : '📸 Загрузить файл'}
                    </button>
                    <p className="mt-1 text-[11px] text-slate-500">Файл сожмётся и загрузится сразу — либо укажите URL ниже.</p>
                  </>
                ) : (
                  <p className="text-xs text-slate-500">Сохраните категорию, затем загрузите фото файлом. Пока можно указать URL ниже.</p>
                )}
              </div>
            </div>
            <input
              type="text"
              value={formData.image_url}
              onChange={(e) => setFormData({ ...formData, image_url: e.target.value })}
              placeholder="https://example.com/image.png (запасной вариант)"
              className="mt-2 w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-400 uppercase tracking-wider">Описание</label>
            <textarea
              value={formData.description}
              onChange={(e) => setFormData({ ...formData, description: e.target.value })}
              rows={2}
              placeholder="Краткое описание категории..."
              className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50 resize-none"
            />
          </div>

          <label className="flex items-center gap-3 rounded-xl bg-white/5 p-3 cursor-pointer hover:bg-white/10 transition-colors">
            <input type="checkbox" checked={formData.is_active} onChange={(e) => setFormData({ ...formData, is_active: e.target.checked })} className="h-5 w-5 rounded accent-yellow-400" />
            <div>
              <div className="text-sm font-medium text-white">Активна</div>
              <div className="text-xs text-slate-400">Категория видна на сайте</div>
            </div>
          </label>

          {/* При создании категории поля пустые — предлагаем стартовать с шаблона.
              Полный редактор полей живёт в секции «Поля и варианты» после сохранения. */}
          {!category && (
            <>
              {templateStarter}
              {productFields.length > 0 && (
                <div className="rounded-xl bg-white/5 p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-400">Будет создано полей: {productFields.length}</span>
                    <button type="button" onClick={() => { setProductFields([]); setQuickFilters([]) }} className="text-xs text-red-400 hover:text-red-300">Очистить</button>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {productFields.map(field => (
                      <span key={field.key} className={`rounded-lg px-2 py-1 text-xs ${field.is_variant ? 'bg-yellow-400/15 text-yellow-300' : 'bg-white/10 text-slate-300'}`}>
                        {field.label}{field.is_variant ? ' · вариант' : ''}
                      </span>
                    ))}
                  </div>
                  {quickFilters.length > 0 && <p className="mt-2 text-[11px] text-slate-500">+ {quickFilters.length} моделей каталога из шаблона</p>}
                  <p className="mt-2 text-[11px] text-slate-500">Отредактировать схему можно после создания — вкладка «Поля и варианты».</p>
                </div>
              )}
            </>
          )}
          </>)}

          {/* Quick Filters */}
          {initialSection === 'filters' && (<div>
            <label className="mb-1.5 block text-xs font-semibold text-slate-400 uppercase tracking-wider">Быстрые фильтры (теги)</label>
            <p className="mb-2 text-xs text-slate-500">Кнопки над товарами этой категории — например, «iPhone 16» и «Galaxy S25». Меняйте порядок стрелками; пустой список скроет кнопки.</p>
            
            {quickFilters.length > 0 && (
              <div className="mb-3 space-y-1.5">
                {quickFilters.map((qf, i) => (
                  <div key={i} className="flex items-center gap-2 rounded-lg bg-white/5 px-3 py-2">
                    <span className="flex-1 text-sm text-white truncate">{qf.label}</span>
                    {qf.label !== qf.query && (
                      <span className="text-xs text-slate-500 truncate max-w-[120px]">→ {qf.query}</span>
                    )}
                    {qf.brand && <span className="rounded bg-blue-400/10 px-1.5 py-0.5 text-[10px] text-blue-300">{qf.brand}</span>}
                    <div className="flex items-center gap-1 ml-auto flex-shrink-0">
                      <button type="button" onClick={() => moveFilter(i, -1)} disabled={i === 0} className="text-slate-500 hover:text-white disabled:opacity-30 text-xs px-1">↑</button>
                      <button type="button" onClick={() => moveFilter(i, 1)} disabled={i === quickFilters.length - 1} className="text-slate-500 hover:text-white disabled:opacity-30 text-xs px-1">↓</button>
                      <button type="button" onClick={() => removeFilter(i)} className="text-red-400 hover:text-red-300 text-sm px-1">×</button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div className="flex gap-2">
              <input
                type="text"
                value={newFilterLabel}
                onChange={(e) => setNewFilterLabel(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addFilter() } }}
                placeholder="Название тега"
                className="flex-1 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50"
              />
              <input
                type="text"
                value={newFilterQuery}
                onChange={(e) => setNewFilterQuery(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addFilter() } }}
                placeholder="Поиск (опц.)"
                className="w-28 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none focus:ring-1 focus:ring-yellow-400/50"
              />
              <select
                value={newFilterBrand}
                onChange={(e) => setNewFilterBrand(e.target.value)}
                className="w-28 rounded-xl bg-white/10 px-2 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none"
              >
                <option value="">Все бренды</option>
                {brands.filter(brand => brand.is_active).map(brand => <option key={brand.id} value={brand.name.toLowerCase()}>{brand.name}</option>)}
              </select>
              <button type="button" onClick={addFilter} className="rounded-xl bg-yellow-400/20 px-4 py-2.5 text-sm font-medium text-yellow-400 hover:bg-yellow-400/30 transition-colors flex-shrink-0">+</button>
            </div>
          </div>)}

          {/* Category-specific product fields */}
          {initialSection === 'fields' && (<>
          {templateStarter}
          <div className="rounded-2xl border border-yellow-400/15 bg-yellow-400/[0.03] p-4">
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Конструктор карточки товара</label>
            <p className="mb-3 text-xs text-slate-500">Добавляйте только характеристики этой категории. Поля с отметкой «Использовать в вариантах» попадут в создание группы; остальные будут общими для всех её товаров. Так у моноблоков не появятся поля от телефонов, а у очков — ОЗУ, если вы его не добавите. Порядок полей — это порядок значений в названии, которое соберёт мастер группы: у ноутбуков «процессор, ОЗУ, память, цвет», у телефонов «цвет, память, связь». Переставляйте стрелками ↑↓.</p>
            {productFields.length > 0 && (
              <div className="mb-3 space-y-1.5">
                {productFields.map((field, index) => (
                  <div key={field.key} className="rounded-lg bg-white/5 px-3 py-2">
                    <div className="flex items-center gap-2">
                      <span className="w-20 truncate font-mono text-[10px] text-yellow-300">{field.key}</span>
                      <span className="min-w-0 flex-1 truncate text-sm text-white">{field.label}</span>
                      <span className="hidden rounded bg-white/10 px-1.5 py-0.5 text-[10px] text-slate-400 sm:block">{field.field_type}</span>
                      {field.is_required && <span className="text-[10px] text-red-300">обяз.</span>}
                      {field.is_variant && <span className="text-[10px] text-blue-300">вариант</span>}
                      <button type="button" onClick={() => setEditingProductFieldKey(editingProductFieldKey === field.key ? null : field.key)} className="px-1 text-xs text-slate-400 hover:text-white" aria-label="Изменить"><AdminIcon name="edit" className="h-4 w-4" /></button>
                      <button type="button" onClick={() => moveProductField(index, -1)} disabled={index === 0} className="px-1 text-xs text-slate-500 hover:text-white disabled:opacity-30">↑</button>
                      <button type="button" onClick={() => moveProductField(index, 1)} disabled={index === productFields.length - 1} className="px-1 text-xs text-slate-500 hover:text-white disabled:opacity-30">↓</button>
                      <button type="button" onClick={() => removeProductField(field.key)} className="px-1 text-sm text-red-400 hover:text-red-300">×</button>
                    </div>
                    {editingProductFieldKey === field.key && (
                      <div className="mt-3 grid gap-2 border-t border-white/10 pt-3 sm:grid-cols-2">
                        <input value={field.label} onChange={e => updateProductField(field.key, { label: e.target.value })} placeholder="Название" className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white focus:bg-white/15 focus:outline-none" />
                        <select value={field.field_type} onChange={e => updateProductField(field.key, { field_type: e.target.value as CategoryProductField['field_type'], options: e.target.value === 'select' ? field.options : [] })} className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white focus:bg-white/15 focus:outline-none"><option value="text">Текст</option><option value="number">Число</option><option value="select">Список вариантов</option><option value="boolean">Да / нет</option></select>
                        <input value={field.placeholder} onChange={e => updateProductField(field.key, { placeholder: e.target.value })} placeholder="Пример значения" className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white focus:bg-white/15 focus:outline-none" />
                        <input value={field.hint || ''} onChange={e => updateProductField(field.key, { hint: e.target.value || null })} placeholder="Подсказка" className="rounded-lg bg-white/10 px-3 py-2 text-sm text-white focus:bg-white/15 focus:outline-none" />
                        {field.field_type === 'select' && <input value={field.options.join(', ')} onChange={e => updateProductField(field.key, { options: e.target.value.split(',').map(option => option.trim()).filter(Boolean) })} placeholder="Варианты через запятую" className="sm:col-span-2 rounded-lg bg-white/10 px-3 py-2 text-sm text-white focus:bg-white/15 focus:outline-none" />}
                        <div className="sm:col-span-2 flex gap-4 text-xs text-slate-300"><label className="flex cursor-pointer items-center gap-2"><input type="checkbox" checked={field.is_required} onChange={e => updateProductField(field.key, { is_required: e.target.checked })} className="accent-yellow-400" />Обязательное</label><label className="flex cursor-pointer items-center gap-2"><input type="checkbox" checked={field.is_variant} onChange={e => updateProductField(field.key, { is_variant: e.target.checked })} className="accent-yellow-400" />Использовать в вариантах</label></div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
            <div className="grid gap-2 sm:grid-cols-2">
              <input value={newField.label} onChange={e => setNewField(prev => ({ ...prev, label: e.target.value, key: prev.key || keyFromLabel(e.target.value) }))} placeholder="Название: Диагональ" className="rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
              <input value={newField.key} onChange={e => setNewField(prev => ({ ...prev, key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '') }))} placeholder="Ключ: screen_size" className="rounded-xl bg-white/10 px-3 py-2.5 font-mono text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
              <select value={newField.field_type} onChange={e => setNewField(prev => ({ ...prev, field_type: e.target.value as CategoryProductField['field_type'], options: e.target.value === 'select' ? prev.options : [] }))} className="rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none">
                <option value="text">Текст</option><option value="number">Число</option><option value="select">Список вариантов</option><option value="boolean">Да / нет</option>
              </select>
              <input value={newField.placeholder} onChange={e => setNewField(prev => ({ ...prev, placeholder: e.target.value }))} placeholder="Пример значения" className="rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
              {newField.field_type === 'select' && <input value={newField.options.join(', ')} onChange={e => setNewField(prev => ({ ...prev, options: e.target.value.split(',') }))} placeholder="Варианты через запятую" className="sm:col-span-2 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />}
              <input value={newField.hint || ''} onChange={e => setNewField(prev => ({ ...prev, hint: e.target.value }))} placeholder="Подсказка (необязательно)" className="sm:col-span-2 rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
            </div>
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-300"><label className="flex cursor-pointer items-center gap-2"><input type="checkbox" checked={newField.is_required} onChange={e => setNewField(prev => ({ ...prev, is_required: e.target.checked }))} className="accent-yellow-400" />Обязательное</label><label className="flex cursor-pointer items-center gap-2"><input type="checkbox" checked={newField.is_variant} onChange={e => setNewField(prev => ({ ...prev, is_variant: e.target.checked }))} className="accent-yellow-400" />Использовать в вариантах</label></div>
            <button type="button" onClick={addProductField} className="mt-3 rounded-xl bg-white/10 px-4 py-2 text-sm font-medium text-yellow-300 hover:bg-white/15">+ Добавить поле</button>
          </div>
          </>)}

          <div className="flex gap-3 pt-2">
            <button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 font-medium text-white hover:bg-white/20 transition-colors">Отмена</button>
            <button type="submit" className="flex-1 rounded-xl bg-yellow-400 py-3 font-bold text-gray-900 hover:bg-yellow-300 transition-colors">
              {category ? 'Сохранить' : 'Создать'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

function BrandModal({ brand, authFetch, onRefresh, onSave, onClose }: {
  brand: Brand | null
  authFetch: AuthFetchFn
  onRefresh: () => void
  onSave: (data: Record<string, unknown>) => void
  onClose: () => void
}) {
  const [name, setName] = useState(brand?.name || '')
  const [logoUrl, setLogoUrl] = useState(brand?.logo_url || '')
  const [isActive, setIsActive] = useState(brand?.is_active ?? true)
  const [uploadingLogo, setUploadingLogo] = useState(false)
  const logoInputRef = useRef<HTMLInputElement>(null)

  const handleLogoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !brand) return
    setUploadingLogo(true)
    try {
      const compressed = await compressImageForUpload(file, 600)
      const fd = new FormData()
      fd.append('file', compressed)
      const res = await authFetch(`${API_BASE_URL}/api/brands/${brand.id}/logo`, { method: 'POST', body: fd })
      if (!res.ok) {
        const err = await res.json().catch(() => null)
        throw new Error(typeof err?.detail === 'string' ? err.detail : 'Не удалось загрузить логотип')
      }
      const updated = await res.json().catch(() => null)
      if (typeof updated?.logo_url === 'string' && updated.logo_url) setLogoUrl(updated.logo_url)
      onRefresh() // обновляем логотип в таблице брендов
      toast('Логотип обновлён', 'success')
    } catch (err) {
      toast(err instanceof Error ? err.message : 'Ошибка загрузки логотипа', 'error')
    } finally {
      setUploadingLogo(false)
      if (logoInputRef.current) logoInputRef.current.value = ''
    }
  }

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    onSave({ name: name.trim(), logo_url: logoUrl.trim() || null, is_active: isActive })
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="w-full max-w-md rounded-3xl bg-slate-800 p-6 sm:p-8" onClick={e => e.stopPropagation()}>
        <div className="mb-6 flex items-start justify-between"><div><h2 className="text-xl font-bold text-white">{brand ? 'Редактировать бренд' : 'Новый бренд'}</h2><p className="mt-1 text-sm text-slate-400">Бренд появится в выборе товара и быстрых тегах.</p></div><button onClick={onClose} className="text-2xl text-slate-400 hover:text-white">×</button></div>
        <form onSubmit={submit} className="space-y-4">
          <div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Название *</label><input required value={name} onChange={e => setName(e.target.value)} placeholder="Apple" className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
            {brand && name.trim() !== brand.name && <p className="mt-1 text-[11px] text-yellow-300/80">После сохранения название обновится у всех товаров бренда.</p>}
          </div>
          {/* Логотип: превью + загрузка файла (для сохранённого бренда) + URL как запасной вариант */}
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Логотип</label>
            <div className="flex items-center gap-3 rounded-xl bg-white/5 p-3">
              <div className="flex h-14 w-14 flex-shrink-0 items-center justify-center overflow-hidden rounded-xl bg-white/10 text-xl">
                {logoUrl ? <img src={getImageUrl(logoUrl)} alt="" className="h-full w-full object-contain p-1" onError={(e) => { (e.target as HTMLElement).style.display = 'none' }} /> : <AdminIcon name="tag" className="h-5 w-5 text-slate-500" />}
              </div>
              <div className="min-w-0 flex-1">
                {brand ? (
                  <>
                    <input ref={logoInputRef} type="file" accept="image/*" className="hidden" onChange={handleLogoUpload} disabled={uploadingLogo} />
                    <button
                      type="button"
                      onClick={() => logoInputRef.current?.click()}
                      disabled={uploadingLogo}
                      className="rounded-xl bg-white/10 px-4 py-2 text-sm font-medium text-white hover:bg-white/20 disabled:opacity-50 transition-colors"
                    >
                      {uploadingLogo ? '⏳ Загружаю…' : '📸 Загрузить файл'}
                    </button>
                    <p className="mt-1 text-[11px] text-slate-500">Логотип загрузится сразу — либо укажите URL ниже.</p>
                  </>
                ) : (
                  <p className="text-xs text-slate-500">Сохраните бренд, затем загрузите логотип файлом. Пока можно указать URL ниже.</p>
                )}
              </div>
            </div>
            <input value={logoUrl} onChange={e => setLogoUrl(e.target.value)} placeholder="https://… (запасной вариант)" className="mt-2 w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
          </div>
          <label className="flex cursor-pointer items-center gap-3 rounded-xl bg-white/5 p-3"><input type="checkbox" checked={isActive} onChange={e => setIsActive(e.target.checked)} className="h-5 w-5 accent-yellow-400" /><span className="text-sm text-white">Бренд активен</span></label>
          <div className="flex gap-3 pt-2"><button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 font-medium text-white hover:bg-white/20">Отмена</button><button className="flex-1 rounded-xl bg-yellow-400 py-3 font-bold text-gray-900 hover:bg-yellow-300">Сохранить</button></div>
        </form>
      </div>
    </div>
  )
}

function TradeInOfferModal({ offer, onSave, onClose }: {
  offer: TradeInOffer | null
  onSave: (data: Record<string, unknown>) => void
  onClose: () => void
}) {
  const [deviceType, setDeviceType] = useState(offer?.device_type || '')
  const [deviceLabel, setDeviceLabel] = useState(offer?.device_label || '')
  const [name, setName] = useState(offer?.name || '')
  const [minPrice, setMinPrice] = useState(offer ? String(offer.min_price) : '')
  const [maxPrice, setMaxPrice] = useState(offer ? String(offer.max_price) : '')
  const [sortOrder, setSortOrder] = useState(offer ? String(offer.sort_order) : '0')
  const [isActive, setIsActive] = useState(offer?.is_active ?? true)
  const [error, setError] = useState('')

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const min = Number(minPrice)
    const max = Number(maxPrice)
    if (!deviceType.trim() || !deviceLabel.trim() || !name.trim() || !Number.isFinite(min) || !Number.isFinite(max) || min < 0 || max <= 0 || min > max) {
      setError('Заполните данные и укажите корректный диапазон цен.')
      return
    }
    onSave({ device_type: deviceType.trim(), device_label: deviceLabel.trim(), name: name.trim(), min_price: min, max_price: max, sort_order: Number(sortOrder) || 0, is_active: isActive })
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={onClose}>
      <div className="w-full max-w-lg rounded-3xl bg-slate-800 p-6 sm:p-8" onClick={e => e.stopPropagation()}>
        <div className="mb-6 flex items-start justify-between"><div><h2 className="text-xl font-bold text-white">{offer ? 'Редактировать цену trade-in' : 'Новое устройство trade-in'}</h2><p className="mt-1 text-sm text-slate-400">Группа объединяет модели в калькуляторе.</p></div><button onClick={onClose} className="text-2xl text-slate-400 hover:text-white">×</button></div>
        <form onSubmit={submit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2"><div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Ключ группы *</label><input required value={deviceType} onChange={e => setDeviceType(e.target.value.replace(/\s+/g, '-').toLowerCase())} placeholder="iphone" className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" /></div><div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Название группы *</label><input required value={deviceLabel} onChange={e => setDeviceLabel(e.target.value)} placeholder="iPhone" className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" /></div></div>
          <div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Модель *</label><input required value={name} onChange={e => setName(e.target.value)} placeholder="iPhone 16 Pro" className="w-full rounded-xl bg-white/10 px-4 py-3 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" /></div>
          <div className="grid gap-3 sm:grid-cols-3"><div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">От, ₽ *</label><input required inputMode="numeric" value={minPrice} onChange={e => setMinPrice(e.target.value.replace(/\D/g, ''))} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/15 focus:outline-none" /></div><div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">До, ₽ *</label><input required inputMode="numeric" value={maxPrice} onChange={e => setMaxPrice(e.target.value.replace(/\D/g, ''))} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/15 focus:outline-none" /></div><div><label className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-slate-400">Порядок</label><input inputMode="numeric" value={sortOrder} onChange={e => setSortOrder(e.target.value.replace(/\D/g, ''))} className="w-full rounded-xl bg-white/10 px-4 py-3 text-white focus:bg-white/15 focus:outline-none" /></div></div>
          <label className="flex cursor-pointer items-center gap-3 rounded-xl bg-white/5 p-3"><input type="checkbox" checked={isActive} onChange={e => setIsActive(e.target.checked)} className="h-5 w-5 accent-yellow-400" /><span className="text-sm text-white">Показывать в калькуляторе</span></label>
          {error && <div className="rounded-xl border border-red-500/40 bg-rose-400/10 p-3 text-sm text-red-300">{error}</div>}
          <div className="flex gap-3 pt-2"><button type="button" onClick={onClose} className="flex-1 rounded-xl bg-white/10 py-3 font-medium text-white hover:bg-white/20">Отмена</button><button className="flex-1 rounded-xl bg-yellow-400 py-3 font-bold text-gray-900 hover:bg-yellow-300">Сохранить</button></div>
        </form>
      </div>
    </div>
  )
}

// ============ GROUP CREATION MODAL ============
// Полноценное создание группы товаров с загрузкой фото прямо при создании.
// Шаг 1: Заполняешь основу + варианты → жмёшь «Создать» → товары создаются.
// Шаг 2: Сразу после создания — загружай фото на каждый цвет/товар из той же модалки.

interface GroupProductRow {
  name: string
  color: string
  attributes: Record<string, string | number | boolean>
  key: string
  price: string
  stock: string
  enabled: boolean
  /** Код модели (артикул производителя, у Apple — MDHE4): в конец названия и в SKU */
  modelCode: string
}

interface CreatedProduct {
  id: string
  name: string
  color: string
  sku: string | null
  images: { id: string; url: string; variant_color: string | null; is_main: boolean }[]
}

function GroupCreationModal({
  categories, brands, onClose, onCreated, onConfigureCategory, authFetch
}: {
  categories: Category[]
  brands: Brand[]
  onClose: () => void
  onCreated: () => void
  onConfigureCategory?: (category: Category) => void
  authFetch: AuthFetchFn
}) {
  // ── Step tracking ──
  const [step, setStep] = useState<'configure' | 'photos'>('configure')

  // ── Step 1: Configuration ──
  const [baseName, setBaseName] = useState('')
  const [brand, setBrand] = useState('')
  const [categoryId, setCategoryId] = useState('')
  const [basePriceStr, setBasePriceStr] = useState('')
  const [description, setDescription] = useState('')
  const [warranty, setWarranty] = useState('')

  const [axisValues, setAxisValues] = useState<Record<string, string[]>>({})
  const [newInputs, setNewInputs] = useState<Record<string, string>>({})
  const [sharedFieldValues, setSharedFieldValues] = useState<Record<string, string | boolean>>({})
  const [overrides, setOverrides] = useState<Record<string, { price: string; stock: string; enabled: boolean; modelCode: string }>>({})

  const [creating, setCreating] = useState(false)
  const [progress, setProgress] = useState('')
  const [createdCount, setCreatedCount] = useState(0)
  const [creationErrors, setCreationErrors] = useState<string[]>([])
  const [photoErrors, setPhotoErrors] = useState<string[]>([])

  // ── Step 2: Photo upload ──
  const [createdProducts, setCreatedProducts] = useState<CreatedProduct[]>([])
  const [activeProductIdx, setActiveProductIdx] = useState(0)
  const [uploading, setUploading] = useState(false)
  // Код модели можно задать или поправить уже после создания — прямо рядом с фото
  const [modelCodes, setModelCodes] = useState<Record<string, string>>({})
  const [savingCode, setSavingCode] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  // Category
  const selectedCat = categories.find(c => c.id === categoryId)
  const selectedCategoryFields = getCategoryProductFields(selectedCat)
  const axesDef = selectedCategoryFields.filter(field => field.is_variant)
  const sharedFields = selectedCategoryFields.filter(field => !field.is_variant)

  // Matrix
  const buildMatrix = (): GroupProductRow[] => {
    const dimensions = axesDef.map(field => ({
      field,
      values: axisValues[field.key]?.length ? axisValues[field.key] : [''],
    }))
    const combinations = dimensions.reduce<Record<string, string>[]>(
      (rows, dimension) => rows.flatMap(row => dimension.values.map(value => ({ ...row, [dimension.field.key]: value }))),
      [{}],
    )
    return combinations.map(variantAttributes => {
      const typedSharedAttributes = Object.fromEntries(sharedFields.map(field => [
        field.key,
        field.field_type === 'number' && typeof sharedFieldValues[field.key] === 'string' && sharedFieldValues[field.key] !== ''
          ? Number(sharedFieldValues[field.key])
          : sharedFieldValues[field.key],
      ]).filter(([, value]) => value !== undefined && value !== '')) as Record<string, string | number | boolean>
      // Пустые оси в attributes не пишем — иначе в товаре копятся strap_size: ""
      // и подобный мусор, который путает витрину.
      const typedVariantAttributes = Object.fromEntries(axesDef.map(field => [
        field.key,
        field.field_type === 'boolean'
          ? variantAttributes[field.key] === 'Да'
          : field.field_type === 'number' && variantAttributes[field.key] !== ''
            ? Number(variantAttributes[field.key])
          : variantAttributes[field.key],
      ]).filter(([, value]) => value !== undefined && value !== '')) as Record<string, string | number | boolean>
      const attributes = { ...typedSharedAttributes, ...typedVariantAttributes }
      // В названии — только значения, без «Метка: » и без внешних скобок
      // (решение владельца: «Samsung Galaxy S26 FE Синий (Blueberry), 256Гб,
      // 2Sim+eSim»). Скобки внутри значений — часть самого значения.
      const labels = axesDef
        .map(field => variantAttributes[field.key] ? String(variantAttributes[field.key]) : '')
        .filter(Boolean)
      const key = axesDef.map(field => attributes[field.key] || '').join('|') || 'base'
      const ov = overrides[key]
      const plainName = labels.length ? `${baseName} ${labels.join(', ')}`.replace(/\s{2,}/g, ' ').trim() : baseName
      // Код модели (артикул производителя, у Apple — MDHE4) — в скобках в самом конце:
      // так его читают витрина (бейдж рядом с названием), PWA «Цены» и поиск
      const modelCode = (ov?.modelCode || '').trim()
      return {
        key,
        name: modelCode ? `${plainName} (${modelCode})` : plainName,
        modelCode,
        color: String(attributes.color || ''),
        attributes,
        price: ov?.price.trim() || basePriceStr,
        stock: ov?.stock || '0',
        enabled: ov?.enabled !== false,
      }
    })
  }

  const matrix = buildMatrix()
  const enabledCount = matrix.filter(m => m.enabled).length

  const addAxisValue = (field: string) => {
    const val = newInputs[field]?.trim()
    if (!val || axisValues[field]?.includes(val)) return
    setAxisValues(prev => ({ ...prev, [field]: [...(prev[field] || []), val] }))
    setNewInputs(prev => ({ ...prev, [field]: '' }))
  }

  const addPresetAxisValue = (field: string, value: string) => {
    if (!value || axisValues[field]?.includes(value)) return
    setAxisValues(prev => ({ ...prev, [field]: [...(prev[field] || []), value] }))
  }

  const removeAxisValue = (field: string, val: string) => {
    setAxisValues(prev => ({ ...prev, [field]: (prev[field] || []).filter(v => v !== val) }))
  }

  const updateOverride = (key: string, field: 'price' | 'stock' | 'enabled' | 'modelCode', value: string | boolean) => {
    setOverrides(prev => ({
      ...prev,
      [key]: {
        price: prev[key]?.price || '', stock: prev[key]?.stock || '', modelCode: prev[key]?.modelCode || '',
        enabled: prev[key]?.enabled !== false, [field]: value,
      },
    }))
  }

  // ── Create products ──
  const handleCreate = async () => {
    if (creating) return
    setCreationErrors([])
    const unaddedAxis = axesDef.find(field => {
      const value = newInputs[field.key]?.trim()
      return value && !axisValues[field.key]?.includes(value)
    })
    if (unaddedAxis) {
      setCreationErrors([`Нажмите «+» рядом с полем «${unaddedAxis.label}», чтобы введённое значение попало в товары.`])
      return
    }
    const missingRequired = selectedCategoryFields.find(field =>
      field.is_required && (field.is_variant
        ? !(axisValues[field.key]?.length)
        : sharedFieldValues[field.key] === undefined || sharedFieldValues[field.key] === '')
    )
    if (missingRequired) {
      setCreationErrors([`Заполните обязательное поле «${missingRequired.label}».`])
      return
    }
    const toCreate = matrix.filter(m => m.enabled).map(item => ({ ...item, price: parseProductPrice(item.price) }))
    if (toCreate.length === 0) return
    const invalidPrices = toCreate.filter(item => item.price === null || item.price === 0)
    if (invalidPrices.length) {
      setCreationErrors(invalidPrices.map(item => `${item.name} — укажите цену больше нуля, например 91 990 или 91 990,50.`))
      return
    }
    setCreating(true)
    setCreatedCount(0)

    const created: CreatedProduct[] = []
    const failures: string[] = []
    let operation = 'Создание товаров'

    try {
      for (let i = 0; i < toCreate.length; i++) {
        const item = toCreate[i]
        operation = item.name
        setProgress(`${i + 1}/${toCreate.length} — ${item.name}`)

        const payload: Record<string, unknown> = {
          name: item.name.trim(), price: item.price,
          stock_quantity: parseInt(item.stock) || 0,
          is_active: true, condition: 'new',
          brand: brand || null, category_id: categoryId || null,
          description: description || null, color: item.color || null,
          warranty_months: warranty ? Number(warranty) : null,
          attributes: Object.keys(item.attributes).length > 0 ? item.attributes : null,
          sku: item.modelCode || null,
        }

        const res = await authFetch(`${API_BASE_URL}/api/products`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        })

        if (res.ok) {
          const saved = await res.json()
          created.push({ id: saved.id, name: item.name, color: item.color, sku: item.modelCode || null, images: [] })
          setCreatedCount(created.length)
        } else {
          failures.push(`${item.name} — ${await productSaveError(res)}`)
        }
      }

      if (created.length >= 2) {
        operation = 'Объединение созданных товаров'
        setProgress('Объединяю в группу…')
        const res = await authFetch(`${API_BASE_URL}/api/product-groups/merge`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ product_ids: created.map(p => p.id) }),
        })
        if (!res.ok) failures.push(`${operation} — ${await productSaveError(res)}`)
      }
    } catch (err) {
      failures.push(`${operation} — ${err instanceof Error ? err.message : 'Не удалось получить ответ сервера'}. Проверьте результат в списке товаров перед повтором.`)
    } finally {
      setCreationErrors(failures)
      if (created.length) {
        setCreatedProducts(created)
        setActiveProductIdx(0)
        setStep('photos')
      }
      setProgress('')
      setCreating(false)
    }
  }

  // ── Photo upload for step 2 ──
  const activeProduct = createdProducts[activeProductIdx]

  const saveModelCode = async (product: CreatedProduct) => {
    const code = (modelCodes[product.id] ?? product.sku ?? '').trim()
    const baseName = product.name.replace(/\s*\([A-Z][A-Z0-9/-]{2,}\)$/, '').trim()
    const newName = code ? `${baseName} (${code})` : baseName
    setSavingCode(product.id)
    try {
      const res = await authFetch(`${API_BASE_URL}/api/products/${product.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newName, sku: code || null }),
      })
      if (!res.ok) { toast('Не удалось сохранить код модели', 'error'); return }
      setCreatedProducts(prev => prev.map(p => p.id === product.id ? { ...p, name: newName, sku: code || null } : p))
      toast(code ? `Код ${code} сохранён — он в названии и в SKU` : 'Код модели убран из названия', 'success')
    } catch {
      toast('Не удалось сохранить код модели', 'error')
    } finally {
      setSavingCode(null)
    }
  }

  const handleUploadPhotos = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || [])
    if (!files.length || !activeProduct || uploading) return
    setUploading(true)
    setPhotoErrors([])
    const failures: string[] = []
    const imagesUrl = `${API_BASE_URL}/api/products/${activeProduct.id}/images`

    for (const raw of files) {
      try {
        const file = await compressImageForUpload(raw)
        const fd = new FormData()
        fd.append('file', file)
        if (activeProduct.color) fd.append('variant_color', activeProduct.color)
        const res = await authFetch(imagesUrl, { method: 'POST', body: fd })
        if (!res.ok) failures.push(`${raw.name} — ${await productSaveError(res)}`)
      } catch {
        failures.push(`${raw.name} — не удалось получить ответ при загрузке фото`)
      }
    }

    try {
      const res = await authFetch(imagesUrl)
      if (!res.ok) throw new Error(await productSaveError(res))
      const images: CreatedProduct['images'] = await res.json()
      setCreatedProducts(prev => prev.map(p => p.id === activeProduct.id ? { ...p, images } : p))
    } catch (error) {
      failures.push(`Не удалось обновить список фото${error instanceof Error ? ` — ${error.message}` : ''}`)
    }

    setPhotoErrors(failures)
    setUploading(false)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const deleteImage = async (imageId: string) => {
    if (!activeProduct) return
    try {
      await authFetch(`${API_BASE_URL}/api/products/${activeProduct.id}/images/${imageId}`, { method: 'DELETE' })
      setCreatedProducts(prev => prev.map((p, i) =>
        i === activeProductIdx ? { ...p, images: p.images.filter(img => img.id !== imageId) } : p
      ))
    } catch { /* skip */ }
  }

  const setMainImage = async (imageId: string) => {
    if (!activeProduct) return
    try {
      await authFetch(`${API_BASE_URL}/api/products/${activeProduct.id}/images/${imageId}/set-main`, {
        method: 'PATCH',
      })
      setCreatedProducts(prev => prev.map((p, i) =>
        i === activeProductIdx
          ? { ...p, images: p.images.map(img => ({ ...img, is_main: img.id === imageId })) }
          : p
      ))
    } catch { /* skip */ }
  }

  const hasAnyValues = Object.values(axisValues).some(v => v.length > 0)
  const errors = [...creationErrors, ...photoErrors]

  // ── Unique colors for step 2 sidebar grouping ──
  const colorGroups = createdProducts.reduce<Record<string, CreatedProduct[]>>((acc, p) => {
    const key = p.color || 'Без цвета'
    if (!acc[key]) acc[key] = []
    acc[key].push(p)
    return acc
  }, {})

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={async () => {
      const msg = step === 'configure'
        ? 'Вы уверены, что хотите выйти? Введённые данные не сохранятся.'
        : 'Выйти? Товары уже созданы, фото можно добавить позже через редактирование.'
      if (await confirmDialog({ title: 'Выйти из мастера?', message: msg, confirmLabel: 'Выйти', cancelLabel: 'Остаться' })) onClose()
    }}>
      <div className="flex max-h-[92vh] w-full max-w-6xl flex-col overflow-hidden rounded-3xl bg-slate-800" onClick={e => e.stopPropagation()}>

        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/10 px-6 py-4">
          <div className="flex items-center gap-4">
            <h2 className="text-lg font-bold text-white">
              {step === 'configure' ? 'Создать группу товаров' : 'Загрузить фото'}
            </h2>
            {/* Step indicator */}
            <div className="flex items-center gap-1.5">
              <div className={`flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold ${
                step === 'configure' ? 'bg-yellow-400 text-gray-900' : 'bg-green-500 text-white'
              }`}>{step === 'configure' ? '1' : '✓'}</div>
              <div className="h-px w-4 bg-white/20"/>
              <div className={`flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold ${
                step === 'photos' ? 'bg-yellow-400 text-gray-900' : 'bg-white/10 text-slate-500'
              }`}>2</div>
            </div>
          </div>
          <button
            onClick={async () => {
              const msg = step === 'configure'
                ? 'Вы уверены, что хотите выйти? Введённые данные не сохранятся.'
                : 'Выйти? Товары уже созданы, фото можно добавить позже через редактирование.'
              if (!(await confirmDialog({ title: 'Выйти из мастера?', message: msg, confirmLabel: 'Выйти', cancelLabel: 'Остаться' }))) return
              onClose()
            }}
            className="text-xl text-slate-400 hover:text-white"
          >×</button>
        </div>

        {errors.length > 0 && (
          <div role="alert" className="mx-6 mt-3 max-h-32 shrink-0 overflow-y-auto rounded-xl border border-red-400/30 bg-red-500/10 p-3 text-sm text-red-200">
            <ul className="list-disc space-y-1 pl-4">
              {errors.map((error, index) => <li key={index}>{error}</li>)}
            </ul>
          </div>
        )}

        {/* ═══════════════════ STEP 1: CONFIGURE ═══════════════════ */}
        {step === 'configure' && (
          <>
            <div className="flex-1 overflow-y-auto px-6 py-5 space-y-6">

              {/* Base info */}
              <div className="space-y-4">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">Основная информация</h3>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-xs text-slate-400">Базовое название *</label>
                    <input type="text" value={baseName} onChange={e => setBaseName(e.target.value)}
                      placeholder="Apple iPhone 17 Pro Max"
                      className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
                    <p className="mt-1 text-[10px] text-slate-600">Название вариантов будет собрано из полей, отмеченных в настройках выбранной категории</p>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-slate-400">Бренд</label>
                    <select value={brand} onChange={e => setBrand(e.target.value)} className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white focus:bg-white/15 focus:outline-none">
                      <option value="">—</option>
                      {brands.filter(b => b.is_active).map(b => <option key={b.id} value={b.name}>{b.name}</option>)}
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-slate-400">Категория</label>
                    <select value={categoryId} onChange={e => {
                      setCategoryId(e.target.value)
                      setAxisValues({})
                      setNewInputs({})
                      setSharedFieldValues({})
                      setOverrides({})
                    }} className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white focus:bg-white/15 focus:outline-none">
                      <option value="">—</option>
                      {categories.map(cat => <option key={cat.id} value={cat.id}>{cat.name}</option>)}
                    </select>
                    {selectedCat && selectedCategoryFields.length > 0 && (
                      <p className="mt-1 text-[10px] text-green-400">
                        {`Схема категории: ${selectedCategoryFields.length} полей, ${axesDef.length} в вариантах`}
                      </p>
                    )}
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-slate-400">Базовая цена * ₽</label>
                    <input type="text" inputMode="decimal" value={basePriceStr}
                      onChange={e => setBasePriceStr(e.target.value)}
                      placeholder="145990"
                      className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-slate-400">Гарантия (мес.)</label>
                    <input type="text" inputMode="numeric" value={warranty}
                      onChange={e => setWarranty(e.target.value.replace(/\D/g, ''))}
                      placeholder="12"
                      className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-xs text-slate-400">Описание</label>
                    <textarea value={description} onChange={e => setDescription(e.target.value)} rows={2}
                      placeholder="Общее описание для всех товаров группы"
                      className="w-full rounded-xl bg-white/10 px-4 py-2.5 text-white placeholder-slate-500 focus:bg-white/15 focus:outline-none" />
                  </div>
                </div>
              </div>

              {/* У категории нет схемы полей — честно предупреждаем и ведём в настройку.
                  Создать одиночный товар без осей при этом можно. */}
              {selectedCat && selectedCategoryFields.length === 0 && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-orange-400/30 bg-orange-400/10 p-4">
                  <div className="flex min-w-0 items-start gap-3">
                    <span className="text-xl">⚠️</span>
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-orange-200">У категории «{selectedCat.name}» не настроены поля и варианты</div>
                      <p className="mt-0.5 text-xs text-orange-200/70">Осей (цвет, память и т.п.) не будет — создастся один товар. Настройте схему категории, и варианты появятся прямо здесь.</p>
                    </div>
                  </div>
                  {onConfigureCategory && (
                    <button
                      type="button"
                      onClick={() => onConfigureCategory(selectedCat)}
                      className="flex-shrink-0 rounded-xl bg-orange-400/20 px-4 py-2 text-sm font-semibold text-orange-200 hover:bg-orange-400/30 transition-colors"
                    >
                      ⚙️ Настроить категорию
                    </button>
                  )}
                </div>
              )}

              {sharedFields.length > 0 && (
                <div className="space-y-3">
                  <div><h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">Общие характеристики</h3><p className="mt-1 text-[10px] text-slate-600">Эти значения применятся ко всем товарам создаваемой группы.</p></div>
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {sharedFields.map(field => {
                      const value = sharedFieldValues[field.key]
                      if (field.field_type === 'boolean') return <label key={field.key} className="flex cursor-pointer items-center gap-2 rounded-xl border border-white/10 bg-white/[0.02] px-3 py-2.5 text-sm text-white"><input type="checkbox" checked={Boolean(value)} onChange={e => setSharedFieldValues(prev => ({ ...prev, [field.key]: e.target.checked }))} className="accent-yellow-400" />{field.label}{field.is_required && <span className="text-yellow-300">*</span>}</label>
                      if (field.field_type === 'select') return <div key={field.key}><label className="mb-1 block text-xs text-slate-400">{field.label}{field.is_required && <span className="text-yellow-300"> *</span>}</label><select value={String(value ?? '')} onChange={e => setSharedFieldValues(prev => ({ ...prev, [field.key]: e.target.value }))} className="w-full rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white focus:bg-white/15 focus:outline-none"><option value="">Выберите…</option>{field.options.map(option => <option key={option} value={option}>{option}</option>)}</select></div>
                      return <div key={field.key}><label className="mb-1 block text-xs text-slate-400">{field.label}{field.is_required && <span className="text-yellow-300"> *</span>}</label><input type={field.field_type === 'number' ? 'number' : 'text'} value={String(value ?? '')} onChange={e => setSharedFieldValues(prev => ({ ...prev, [field.key]: e.target.value }))} placeholder={field.placeholder} className="w-full rounded-xl bg-white/10 px-3 py-2.5 text-sm text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none" /></div>
                    })}
                  </div>
                </div>
              )}

              {/* Axes */}
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">Варианты</h3>
                  {selectedCat && <span className="text-[10px] text-slate-600">{selectedCat.name}</span>}
                </div>
                {axesDef.length === 0 && (
                  <p className="text-xs text-slate-500">Осей вариантов нет — будет создан один товар с базовым названием и ценой.</p>
                )}
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                  {axesDef.map(axisDef => {
                    const vals = axisValues[axisDef.key] || []
                    const input = newInputs[axisDef.key] || ''
                    return (
                      <div key={axisDef.key} className="rounded-xl border border-white/10 bg-white/[0.02] p-3 space-y-2.5">
                        <div>
                          <div className="text-sm font-semibold text-white">{axisDef.label}</div>
                          {axisDef.hint && <div className="text-[10px] text-slate-500">{axisDef.hint}</div>}
                        </div>
                        <div className="flex flex-wrap gap-1.5 min-h-[28px]">
                          {vals.map(val => (
                            <span key={val} className="group inline-flex items-center gap-1 rounded-lg bg-yellow-400/10 border border-yellow-400/20 px-2 py-0.5 text-xs font-medium text-yellow-300">
                              {val}
                              <button onClick={() => removeAxisValue(axisDef.key, val)} className="text-yellow-400/60 hover:text-red-400">×</button>
                            </span>
                          ))}
                          {vals.length === 0 && <span className="text-[10px] text-slate-600 italic">пусто</span>}
                        </div>
                        {axisDef.field_type === 'boolean' ? (
                          <div className="flex gap-2"><button type="button" onClick={() => addPresetAxisValue(axisDef.key, 'Да')} className="flex-1 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white hover:bg-white/15">Да</button><button type="button" onClick={() => addPresetAxisValue(axisDef.key, 'Нет')} className="flex-1 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white hover:bg-white/15">Нет</button></div>
                        ) : (
                          <div className="flex gap-1.5">
                            {axisDef.field_type === 'select' ? <select value={input} onChange={e => setNewInputs(prev => ({ ...prev, [axisDef.key]: e.target.value }))} className="min-w-0 flex-1 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white focus:bg-white/15 focus:outline-none"><option value="">Выберите…</option>{axisDef.options.map(option => <option key={option} value={option}>{option}</option>)}</select> : <input type={axisDef.field_type === 'number' ? 'number' : 'text'} value={input}
                              onChange={e => setNewInputs(prev => ({ ...prev, [axisDef.key]: e.target.value }))}
                              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addAxisValue(axisDef.key) } }}
                              placeholder={axisDef.placeholder}
                              className="flex-1 rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none" />}
                            <button type="button" onClick={() => addAxisValue(axisDef.key)}
                              className="rounded-lg bg-yellow-400/20 px-3 py-1.5 text-sm font-bold text-yellow-300 hover:bg-yellow-400/30">+</button>
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              </div>

              {/* Preview table */}
              {hasAnyValues && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">
                      Товары ({enabledCount} из {matrix.length})
                    </h3>
                    <div className="text-[10px] text-slate-600">
                      {axesDef.map(a => {
                        const count = (axisValues[a.key] || []).length
                        return count > 0 ? `${count} ${a.label.toLowerCase()}` : null
                      }).filter(Boolean).join(' × ')}
                    </div>
                  </div>
                  <p className="text-[10px] text-slate-500">Код модели — артикул производителя (у Apple: MDHE4, MW2U3). Он встанет в скобках в самом конце названия и в поле SKU, а в каталоге покажется бейджем рядом с названием.</p>
                  <div className="overflow-x-auto rounded-xl border border-white/10">
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b border-white/10 bg-white/5 text-left text-[10px] text-slate-500 uppercase tracking-wider">
                          <th className="p-2 w-8">
                            <input type="checkbox" checked={enabledCount === matrix.length} onChange={() => {
                              const allEnabled = enabledCount === matrix.length
                              matrix.forEach(m => {
                                updateOverride(m.key, 'enabled', !allEnabled)
                              })
                            }} className="h-3.5 w-3.5 rounded accent-yellow-400 cursor-pointer" />
                          </th>
                          <th className="p-2">Название</th>
                          <th className="p-2 w-28">Цена ₽</th>
                          <th className="p-2 w-20">Склад</th>
                          <th className="p-2 w-28" title="Артикул производителя, у Apple — например MDHE4. Попадёт в конец названия в скобках и в поле SKU">Код модели</th>
                        </tr>
                      </thead>
                      <tbody>
                        {matrix.map((item, i) => {
                          const key = item.key
                          return (
                            <tr key={i} className={`border-t border-white/5 ${item.enabled ? 'hover:bg-white/[0.02]' : 'opacity-35'}`}>
                              <td className="p-2">
                                <input type="checkbox" checked={item.enabled}
                                  onChange={() => updateOverride(key, 'enabled', !item.enabled)}
                                  className="h-3.5 w-3.5 rounded accent-yellow-400 cursor-pointer" />
                              </td>
                              <td className="p-2">
                                <div className="font-medium text-white text-xs">{item.name}</div>
                                <div className="text-[10px] text-slate-600">{axesDef.map(field => item.attributes[field.key] ? `${field.label}: ${item.attributes[field.key]}` : '').filter(Boolean).join(' · ')}</div>
                              </td>
                              <td className="p-2">
                                <input type="text" inputMode="decimal"
                                  value={overrides[key]?.price ?? ''}
                                  onChange={e => updateOverride(key, 'price', e.target.value)}
                                  placeholder={basePriceStr || '—'}
                                  className="w-full rounded-lg bg-white/10 px-2 py-1 text-xs text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none" />
                              </td>
                              <td className="p-2">
                                <input type="text" inputMode="numeric"
                                  value={overrides[key]?.stock ?? ''}
                                  onChange={e => updateOverride(key, 'stock', e.target.value.replace(/\D/g, ''))}
                                  placeholder="0"
                                  className="w-full rounded-lg bg-white/10 px-2 py-1 text-xs text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none" />
                              </td>
                              <td className="p-2">
                                <input type="text" autoCapitalize="characters"
                                  value={overrides[key]?.modelCode ?? ''}
                                  onChange={e => updateOverride(key, 'modelCode', e.target.value.toUpperCase().replace(/[^A-Z0-9/-]/g, ''))}
                                  placeholder="MDHE4"
                                  className="w-full rounded-lg bg-white/10 px-2 py-1 font-mono text-xs text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none" />
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>

            {/* Footer step 1 */}
            <div className="border-t border-white/10 px-6 py-4">
              {progress && (
                <div className="mb-3 rounded-xl bg-blue-500/10 border border-blue-500/20 p-2.5 text-sm text-blue-300">
                  ⏳ {progress} {createdCount > 0 && `(${createdCount} создано)`}
                </div>
              )}
              <div className="flex items-center justify-between">
                <button onClick={async () => { if (await confirmDialog({ title: 'Выйти из мастера?', message: 'Вы уверены, что хотите выйти? Введённые данные не сохранятся.', confirmLabel: 'Выйти', cancelLabel: 'Остаться' })) onClose() }} disabled={creating} className="rounded-xl bg-white/10 px-5 py-2.5 text-sm text-white hover:bg-white/20 disabled:opacity-40">Отмена</button>
                <button onClick={handleCreate}
                  disabled={creating || enabledCount === 0 || !baseName.trim() || !basePriceStr.trim()}
                  className="rounded-xl bg-green-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-green-500 disabled:opacity-40 transition-colors">
                  {creating ? `⏳ Создаю…` : `Создать ${enabledCount} товаров → далее фото`}
                </button>
              </div>
            </div>
          </>
        )}

        {/* ═══════════════════ STEP 2: PHOTO UPLOAD ═══════════════════ */}
        {step === 'photos' && (
          <>
            <div className="flex flex-1 overflow-hidden">
              {/* Sidebar — product list */}
              <div className="w-56 shrink-0 border-r border-white/10 overflow-y-auto bg-white/[0.02]">
                <div className="px-3 py-3 text-[10px] font-bold uppercase tracking-wider text-slate-500">
                  {createdProducts.length} товаров создано
                </div>
                {Object.entries(colorGroups).map(([color, products]) => (
                  <div key={color}>
                    {/* Color header */}
                    <div className="flex items-center gap-2 px-3 py-1.5 bg-white/[0.03]">
                      {color !== 'Без цвета' && (
                        <div className="h-3 w-3 rounded-full ring-1 ring-white/20"
                          style={{ backgroundColor: CSS_COLOR_MAP_GROUP[color.toLowerCase()] || '#888' }} />
                      )}
                      <span className="text-[10px] font-semibold text-slate-400 uppercase">{color}</span>
                    </div>
                    {products.map((p) => {
                      const idx = createdProducts.indexOf(p)
                      const isActive = idx === activeProductIdx
                      const hasPhotos = p.images.length > 0
                      return (
                        <button key={p.id} onClick={() => setActiveProductIdx(idx)}
                          className={`w-full text-left px-3 py-2.5 border-l-2 transition-colors ${
                            isActive
                              ? 'border-l-yellow-400 bg-white/[0.06]'
                              : 'border-l-transparent hover:bg-white/[0.03]'
                          }`}>
                          <div className={`text-xs font-medium truncate ${isActive ? 'text-white' : 'text-slate-300'}`}>
                            {p.name}
                          </div>
                          <div className="flex items-center gap-1.5 mt-0.5">
                            {p.sku && <span className="rounded bg-white/10 px-1 font-mono text-[10px] text-slate-400">{p.sku}</span>}
                            {hasPhotos ? (
                              <span className="text-[10px] text-green-400">✓ {p.images.length} фото</span>
                            ) : (
                              <span className="text-[10px] text-slate-600">нет фото</span>
                            )}
                          </div>
                        </button>
                      )
                    })}
                  </div>
                ))}
              </div>

              {/* Main — photo upload area */}
              <div className="flex-1 overflow-y-auto p-5">
                {activeProduct && (
                  <div className="space-y-4">
                    {/* Product header */}
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="text-base font-bold text-white">{activeProduct.name}</h3>
                        {activeProduct.color && (
                          <span className="text-xs text-slate-400">Цвет: {activeProduct.color}</span>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <button onClick={() => setActiveProductIdx(Math.max(0, activeProductIdx - 1))}
                          disabled={activeProductIdx === 0}
                          className="rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white hover:bg-white/20 disabled:opacity-30">
                          ←
                        </button>
                        <span className="text-xs text-slate-500">{activeProductIdx + 1} / {createdProducts.length}</span>
                        <button onClick={() => setActiveProductIdx(Math.min(createdProducts.length - 1, activeProductIdx + 1))}
                          disabled={activeProductIdx === createdProducts.length - 1}
                          className="rounded-lg bg-white/10 px-3 py-1.5 text-sm text-white hover:bg-white/20 disabled:opacity-30">
                          →
                        </button>
                      </div>
                    </div>

                    {/* Код модели — артикул производителя, в конец названия и в SKU */}
                    <div className="rounded-xl border border-white/10 bg-white/[0.03] p-3">
                      <div className="text-xs font-semibold uppercase tracking-wider text-slate-400">Код модели (SKU)</div>
                      <div className="mt-0.5 text-[10px] text-slate-500">Артикул производителя, у Apple — например MDHE4. Встанет в скобках в конец названия, попадёт в поле SKU и покажется бейджем в каталоге.</div>
                      <div className="mt-2 flex gap-2">
                        <input
                          type="text"
                          autoCapitalize="characters"
                          value={modelCodes[activeProduct.id] ?? activeProduct.sku ?? ''}
                          onChange={e => setModelCodes(prev => ({ ...prev, [activeProduct.id]: e.target.value.toUpperCase().replace(/[^A-Z0-9/-]/g, '') }))}
                          onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void saveModelCode(activeProduct) } }}
                          placeholder="MDHE4"
                          className="flex-1 rounded-lg bg-white/10 px-3 py-2 font-mono text-sm text-white placeholder-slate-600 focus:bg-white/15 focus:outline-none"
                        />
                        <button
                          type="button"
                          disabled={savingCode === activeProduct.id}
                          onClick={() => void saveModelCode(activeProduct)}
                          className="rounded-lg bg-yellow-400/20 px-4 py-2 text-sm font-semibold text-yellow-300 hover:bg-yellow-400/30 disabled:opacity-40"
                        >
                          {savingCode === activeProduct.id ? '…' : 'Сохранить'}
                        </button>
                      </div>
                    </div>

                    {/* Drop zone */}
                    <div
                      onClick={() => fileInputRef.current?.click()}
                      className="flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed border-white/15 bg-white/[0.02] py-8 transition-colors hover:border-yellow-400/40 hover:bg-white/[0.04]"
                    >
                      <div className="text-3xl mb-2">📸</div>
                      <div className="text-sm font-medium text-white">
                        {uploading ? 'Загружаю…' : 'Нажмите, чтобы загрузить фото'}
                      </div>
                      <div className="text-[10px] text-slate-500 mt-1">
                        Можно выбрать несколько файлов сразу
                        {activeProduct.color && ` • Автоматически привяжутся к цвету «${activeProduct.color}»`}
                      </div>
                      <input ref={fileInputRef} type="file" accept="image/*" multiple className="hidden"
                        onChange={handleUploadPhotos} disabled={uploading} />
                    </div>

                    {/* Photos grid */}
                    {activeProduct.images.length > 0 && (
                      <div className="grid grid-cols-3 sm:grid-cols-4 lg:grid-cols-5 gap-3">
                        {activeProduct.images.map((img, imgIdx) => (
                          <div key={img.id} className="group relative aspect-square overflow-hidden rounded-xl bg-white/5 border border-white/10">
                            <img src={getImageUrl(img.url)} alt="" className="h-full w-full object-cover" />
                            {/* Main badge */}
                            {img.is_main && (
                              <div className="absolute top-1.5 left-1.5 rounded-md bg-yellow-400 px-1.5 py-0.5 text-[9px] font-bold text-gray-900">
                                ОБЛОЖКА
                              </div>
                            )}
                            {/* Color badge */}
                            {img.variant_color && (
                              <div className="absolute top-1.5 right-1.5 rounded-md bg-black/60 px-1.5 py-0.5 text-[9px] text-white">
                                {img.variant_color}
                              </div>
                            )}
                            {/* Hover actions */}
                            <div className="absolute inset-x-0 bottom-0 flex gap-1 bg-gradient-to-t from-black/80 to-transparent p-2 opacity-0 group-hover:opacity-100 transition-opacity">
                              {!img.is_main && (
                                <button onClick={() => setMainImage(img.id)}
                                  className="flex-1 rounded-md bg-yellow-400/20 py-1 text-[10px] font-semibold text-yellow-300 hover:bg-yellow-400/40">
                                  ★ Обложка
                                </button>
                              )}
                              <button onClick={() => deleteImage(img.id)}
                                className="rounded-md bg-red-500/20 px-2 py-1 text-[10px] text-red-400 hover:bg-red-500/40">
                                ✕
                              </button>
                            </div>
                            {/* Number */}
                            <div className="absolute bottom-1.5 right-1.5 rounded bg-black/50 px-1 text-[9px] text-white/60 opacity-0 group-hover:opacity-100">
                              {imgIdx + 1}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}

                    {activeProduct.images.length === 0 && (
                      <div className="rounded-xl bg-white/[0.02] border border-white/5 p-6 text-center">
                        <div className="text-slate-600 text-sm">Фото пока не загружены</div>
                        <div className="text-slate-700 text-xs mt-1">
                          Загрузите фото для этого товара выше, или перейдите к следующему
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* Footer step 2 */}
            <div className="border-t border-white/10 px-6 py-3 flex items-center justify-between">
              <div className="text-sm text-slate-400">
                {createdProducts.filter(p => p.images.length > 0).length} из {createdProducts.length} товаров с фото
              </div>
              <div className="flex gap-2">
                <button onClick={() => { onCreated() }}
                  className="rounded-xl bg-white/10 px-5 py-2.5 text-sm text-white hover:bg-white/20">
                  Пропустить фото
                </button>
                <button onClick={() => { onCreated() }}
                  className="rounded-xl bg-green-600 px-6 py-2.5 text-sm font-semibold text-white hover:bg-green-500">
                  Готово ✓
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  )
}

// Color map for sidebar dots in group modal (same as ProductPage)
const CSS_COLOR_MAP_GROUP: Record<string, string> = {
  'черный': '#1c1c1e', 'black': '#1c1c1e', 'чёрный': '#1c1c1e',
  'белый': '#f5f5f7', 'white': '#f5f5f7',
  'серый': '#8e8e93', 'gray': '#8e8e93', 'серебристый': '#c7c7cc',
  'синий': '#0071e3', 'blue': '#0071e3', 'голубой': '#5ac8fa',
  'красный': '#ff3b30', 'red': '#ff3b30',
  'зеленый': '#34c759', 'зелёный': '#34c759', 'green': '#34c759',
  'желтый': '#ffd60a', 'жёлтый': '#ffd60a',
  'оранжевый': '#ff9f0a', 'orange': '#ff9f0a', 'cosmic orange': '#e8651a',
  'розовый': '#ff2d55', 'pink': '#ff2d55',
  'фиолетовый': '#bf5af2', 'purple': '#bf5af2',
  'золотой': '#f5c518', 'gold': '#f5c518',
  'титан': '#8e8e93', 'titanium': '#8e8e93',
  'space black': '#1c1c1e', 'space gray': '#4a4a4a',
  'natural': '#e8d5b7', 'starlight': '#f5f5ea',
  'midnight': '#1c1c2e', 'deep blue': '#0a1930',
}
