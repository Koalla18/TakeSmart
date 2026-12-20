export const designs = {
  gold: { name: 'Золото', background: 'radial-gradient(ellipse at 54% 100%, #fff9b5, transparent 61%), linear-gradient(140deg,#ffe090,#ffad11 58%,#fa7020)' },
  ocean: { name: 'Океан', background: 'radial-gradient(ellipse at 55% 94%, #81ffee, transparent 57%), linear-gradient(135deg,#87edff,#3b9dff 54%,#4544dd)' },
  lilac: { name: 'Сирень', background: 'radial-gradient(ellipse at 48% 100%, #ffe0ef, transparent 60%), linear-gradient(125deg,#ffbdee,#aa73ff 54%,#724bf7)' },
}

// Center-crop in the browser and send only the bounded cover with the bundle.
export async function makeBanner(file: File) {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 12 * 1024 * 1024) {
    throw Error('Выберите JPG, PNG или WebP до 12 МБ.')
  }
  const url = URL.createObjectURL(file)
  try {
    const image = new Image()
    image.src = url
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = 960
    canvas.height = 400
    const ctx = canvas.getContext('2d')!
    const scale = Math.max(960 / image.width, 400 / image.height)
    const width = image.width * scale
    const height = image.height * scale
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, 960, 400)
    ctx.drawImage(image, (960 - width) / 2, (400 - height) / 2, width, height)
    for (const quality of [.88, .76, .58, .4]) {
      const data = canvas.toDataURL('image/jpeg', quality)
      if (data.startsWith('data:image/jpeg;base64,') && data.length <= 155000) return data
    }
    throw Error('Попробуйте менее детальную картинку.')
  } finally {
    URL.revokeObjectURL(url)
  }
}
