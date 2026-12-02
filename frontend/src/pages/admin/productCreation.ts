const FIELD_LABELS: Record<string, string> = {
  name: 'Название',
  price: 'Цена',
  discount_price: 'Цена со скидкой',
  stock_quantity: 'Остаток',
  sku: 'Код модели',
  color: 'Цвет',
  description: 'Описание',
  short_description: 'Краткое описание',
  brand: 'Бренд',
  category_id: 'Категория',
  warranty_months: 'Гарантия',
  attributes: 'Характеристики',
}

export async function productSaveError(response: Response): Promise<string> {
  const body = await response.json().catch(() => null)
  if (typeof body?.detail === 'string') return body.detail
  // The API's validation handler returns details, while FastAPI defaults to detail.
  const issues = body?.details ?? body?.detail
  if (Array.isArray(issues)) {
    const messages = issues.flatMap(issue => {
      const message = issue?.message ?? issue?.msg
      if (typeof message !== 'string') return []
      const field = issue.field ?? issue.loc?.at(-1)
      return [typeof field === 'string' ? `${FIELD_LABELS[field] ?? field} — ${message}` : message]
    })
    if (messages.length) return messages.join('. ')
  }
  return typeof body?.error === 'string'
    ? `${body.error} (HTTP ${response.status})`
    : `Сервер вернул ошибку HTTP ${response.status}`
}

export function parseGroupPrice(input: string): number | null {
  const text = input.trim().replace(/\s*₽$/, '')
  if (!/^(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[.,]\d{1,2})?$/.test(text)) return null
  const price = Number(text.replace(/\s/g, '').replace(',', '.'))
  return price > 0 && price < 10_000_000_000 ? price : null
}
