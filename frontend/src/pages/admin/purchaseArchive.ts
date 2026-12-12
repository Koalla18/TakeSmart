export type ArchiveEntry = { name: string; store_id: number; date: string }

export function parseArchive(text: string) {
  const apps = new Map<number, ArchiveEntry>()
  let mac = 0
  for (const [i, line] of text.split(/\r\n?|\n/).entries()) {
    if (!line.trim()) continue
    // The title may contain colons. Only the last numeric suffix is the identifier.
    const match = /^(.+):\s+(\d+)\s+(iOS|Mac) App\s+(\d{2}\.\d{2}\.\d{4})$/.exec(line.trim())
    const name = match?.[1].trim(), id = Number(match?.[2])
    if (!match || !name || name.length > 200 || !Number.isSafeInteger(id) || id < 1 || name.includes('�'))
      throw new Error('Проверьте строку ' + (i + 1) + '. Нужен исходный файл истории в UTF-8.')
    if (match[3] === 'Mac') { mac++; continue }
    const date = match[4]
    const key = (d: string) => d.split('.').reverse().join('')
    const previous = apps.get(id)
    if (!previous || key(date) > key(previous.date)) apps.set(id, { name, store_id: id, date })
    if (apps.size > 3000) throw new Error('В файле больше 3 000 приложений iOS.')
  }
  if (!apps.size) throw new Error('В файле нет приложений iOS.')
  return { apps: [...apps.values()], mac }
}
