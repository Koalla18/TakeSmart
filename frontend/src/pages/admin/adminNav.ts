/**
 * Карта разделов админки v2.
 *
 * Идея версии: вместо девяти равнозначных вкладок в ряд — три смысловые группы
 * в боковой навигации (Продажи / Каталог / Витрина) и один раздел на экране.
 * «Поля и варианты» и «Модели» — это настройки категорий, поэтому в навигации
 * их нет: они живут вкладками внутри раздела «Категории» (navId ниже).
 * Разделы 'slides' и 'used' скрыты из меню, но по адресу ?tab= открываются.
 */
import type { AdminIconName } from './AdminIcons'

export type AdminSection =
  | 'overview' | 'orders' | 'visits' | 'analytics'
  | 'products' | 'preorder' | 'categories' | 'fields' | 'quickfilters' | 'brands'
  | 'banners' | 'tradein' | 'slides' | 'used' | 'installs' | 'gta6' | 'avito'

export const ADMIN_SECTIONS: readonly AdminSection[] = [
  'overview', 'orders', 'visits', 'analytics', 'products', 'preorder', 'categories', 'fields', 'quickfilters', 'brands', 'banners', 'tradein', 'slides', 'used', 'installs', 'gta6', 'avito',
]

export function isAdminSection(value: string | null | undefined): value is AdminSection {
  return Boolean(value) && (ADMIN_SECTIONS as readonly string[]).includes(value as string)
}

export interface AdminNavItem {
  id: AdminSection
  label: string
  icon: AdminIconName
  /** Короткая подсказка в палитре поиска и на мобильном меню */
  hint: string
}

export interface AdminNavGroup {
  /** null — группа без заголовка (Обзор) */
  label: string | null
  items: AdminNavItem[]
}

export const ADMIN_NAV: AdminNavGroup[] = [
  { label: null, items: [{ id: 'overview', label: 'Обзор', icon: 'home', hint: 'Что требует внимания сегодня' }] },
  {
    label: 'Продажи',
    items: [
      { id: 'orders', label: 'Заказы', icon: 'orders', hint: 'Новые, в работе, отправленные' },
      { id: 'visits', label: 'Заявки', icon: 'calendar', hint: 'Визиты клиентов, время приезда и оценка трейд-ина' },
      { id: 'analytics', label: 'Аналитика', icon: 'chart', hint: 'Выручка, визиты, конверсия' },
      { id: 'installs', label: 'Приложения', icon: 'zap', hint: 'Заказы на установку приложений на iPhone, каталог' },
      { id: 'avito', label: 'Авито-бот', icon: 'chat', hint: 'Ответы покупателям на Авито: диалоги, автоответы, настройки' },
    ],
  },
  {
    label: 'Каталог',
    items: [
      { id: 'products', label: 'Товары', icon: 'box', hint: 'Карточки, группы, цены, наличие' },
      { id: 'preorder', label: 'Предзаказ', icon: 'sparkle', hint: 'Новинки до старта продаж: состав, сроки, показ на сайте' },
      { id: 'categories', label: 'Категории', icon: 'folder', hint: 'Разделы, поля карточки, модели' },
      { id: 'brands', label: 'Бренды', icon: 'tag', hint: 'Справочник брендов и логотипы' },
    ],
  },
  {
    label: 'Витрина',
    items: [
      { id: 'banners', label: 'Баннеры', icon: 'image', hint: 'Слайдер на главной' },
      { id: 'tradein', label: 'Trade-in', icon: 'refresh', hint: 'Цены калькулятора оценки' },
      { id: 'gta6', label: 'GTA VI', icon: 'star', hint: 'Страница об игре: подборка PlayStation 5, подарок, показ на сайте' },
    ],
  },
]

export interface AdminSectionMeta {
  title: string
  /** Надпись над заголовком — к какой группе относится экран */
  eyebrow?: string
  description?: string
  /** Какой пункт бокового меню подсвечивать (для вкладок внутри раздела) */
  navId: AdminSection
}

export const ADMIN_SECTION_META: Record<AdminSection, AdminSectionMeta> = {
  overview: { title: 'Обзор', navId: 'overview' },
  orders: { title: 'Заказы', eyebrow: 'Продажи', description: 'Клик по строке открывает заказ: состав, адрес, смена статуса', navId: 'orders' },
  visits: { title: 'Заявки', eyebrow: 'Продажи', navId: 'visits' },
  analytics: { title: 'Аналитика', eyebrow: 'Продажи', navId: 'analytics' },
  installs: { title: 'Приложения на iPhone', eyebrow: 'Продажи', description: 'Ставим на iPhone покупателя приложения, которых больше нет в App Store: банки, маркетплейсы, сервисы. Оформите заказ, покажите покупателю QR — страница заказа проведёт по шагам.', navId: 'installs' },
  products: { title: 'Товары', eyebrow: 'Каталог', description: 'Карточки товаров, группы вариантов, цены и наличие', navId: 'products' },
  preorder: { title: 'Предзаказ', eyebrow: 'Каталог', description: 'Новинки, которые можно заказать до поступления: добавьте товары, задайте сроки и включите раздел на сайте. Когда товар приедет — одной кнопкой перенесите его в основной каталог', navId: 'preorder' },
  categories: { title: 'Категории', eyebrow: 'Каталог', description: 'Разделы каталога: название, адрес, картинка, порядок и видимость на сайте', navId: 'categories' },
  fields: { title: 'Категории', eyebrow: 'Каталог', description: 'Схема карточки товара для каждой категории: характеристики и оси вариантов (память, цвет)', navId: 'categories' },
  quickfilters: { title: 'Категории', eyebrow: 'Каталог', description: 'Кнопки моделей над товарами в каталоге — например, iPhone 16 или Galaxy S25. Пустой список скрывает кнопки', navId: 'categories' },
  brands: { title: 'Бренды', eyebrow: 'Каталог', description: 'Справочник брендов для товаров и быстрых кнопок каталога. Логотипы показываются в меню сайта', navId: 'brands' },
  banners: { title: 'Баннеры', eyebrow: 'Витрина', description: 'Большой слайдер вверху главной. Порядок — стрелками, показ — переключателем «Активен»', navId: 'banners' },
  tradein: { title: 'Trade-in', eyebrow: 'Витрина', description: 'Диапазоны оценки устройств в калькуляторе на странице Trade-in', navId: 'tradein' },
  avito: { title: 'Авито-бот', eyebrow: 'Продажи', description: 'Бот отвечает покупателям в чатах Авито: по вашим автоответам и, где их не хватает, своими словами по базе знаний и каталогу. Сложные вопросы передаёт вам.', navId: 'avito' },
  gta6: { title: 'GTA VI', eyebrow: 'Витрина', description: 'Страница /gta6: рассказ об игре и подборка PlayStation 5 с игрой в подарок. Добавьте сюда карточки консолей, задайте условия подарка и включите страницу — в меню сайта появится выделенный пункт.', navId: 'gta6' },
  slides: { title: 'Слайды «Товары недели»', eyebrow: 'Витрина', description: 'Блок «Товары недели» на главной странице', navId: 'banners' },
  used: { title: 'Б/У товары', eyebrow: 'Каталог', description: 'Товары с пробегом — отдельный раздел витрины', navId: 'products' },
}

/** Вкладки внутри раздела «Категории» */
export const CATEGORY_SEGMENTS: { id: AdminSection; label: string }[] = [
  { id: 'categories', label: 'Список' },
  { id: 'fields', label: 'Поля и варианты' },
  { id: 'quickfilters', label: 'Модели в каталоге' },
]
