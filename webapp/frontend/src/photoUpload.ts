export const PHOTO_TYPES = ['image/png', 'image/jpeg', 'image/webp']
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024

type DecodedPhoto = { image: CanvasImageSource; width: number; height: number; close: () => void }

async function decodePhoto(file: File): Promise<DecodedPhoto> {
  if (typeof createImageBitmap === 'function') {
    try {
      const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
      return { image: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close() }
    } catch { /* Use the image element when bitmap decoding is unavailable for this file. */ }
  }
  const url = URL.createObjectURL(file)
  const image = new Image()
  try {
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve()
      image.onerror = () => reject(new Error('无法读取图片，请选择 JPG、PNG 或 WebP 文件。'))
      image.src = url
    })
    return { image, width: image.naturalWidth, height: image.naturalHeight, close: () => URL.revokeObjectURL(url) }
  } catch (error) {
    URL.revokeObjectURL(url)
    throw error
  }
}

const encode = (canvas: HTMLCanvasElement, type: string) =>
  new Promise<Blob | null>(resolve => canvas.toBlob(resolve, type, 0.86))

export async function preparePhoto(file: File, maxEdge: number): Promise<File> {
  const decoded = await decodePhoto(file)
  const canvas = document.createElement('canvas')
  try {
    const longest = Math.max(decoded.width, decoded.height)
    if (longest <= maxEdge && file.type !== 'image/png') return file
    const scale = Math.min(1, maxEdge / longest)
    canvas.width = Math.max(1, Math.round(decoded.width * scale))
    canvas.height = Math.max(1, Math.round(decoded.height * scale))
    const context = canvas.getContext('2d')
    if (!context) throw new Error('无法创建图片处理画布。')
    context.imageSmoothingQuality = 'high'
    context.drawImage(decoded.image, 0, 0, canvas.width, canvas.height)
  } finally {
    decoded.close()
  }

  let blob = await encode(canvas, 'image/webp')
  if (blob?.type !== 'image/webp') {
    if (file.type === 'image/png') {
      // Preserve transparency. The server converts this compatibility upload to WebP.
      if (blob?.type !== 'image/png') blob = await encode(canvas, 'image/png')
    } else {
      const context = canvas.getContext('2d')!
      context.globalCompositeOperation = 'destination-over'
      context.fillStyle = '#fff'
      context.fillRect(0, 0, canvas.width, canvas.height)
      blob = await encode(canvas, 'image/jpeg')
    }
  }
  if (!blob || !PHOTO_TYPES.includes(blob.type)) throw new Error('图片编码失败，请尝试另一张图片。')
  const extension = blob.type === 'image/webp' ? 'webp' : blob.type === 'image/jpeg' ? 'jpg' : 'png'
  return new File([blob], `${file.name.replace(/\.[^.]+$/, '')}.${extension}`, { type: blob.type })
}
