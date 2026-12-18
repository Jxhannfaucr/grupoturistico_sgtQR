// Mensajes controlados: nunca mostrar excepciones del navegador o datos del viaje.
export class PosterBrowserError extends Error {}

const SYSTEM_FONT = "Arial, sans-serif"

export async function posterFont(): Promise<string> {
  const family = getComputedStyle(document.body).getPropertyValue("--font-onest").trim()
  if (!family || !document.fonts?.load) return SYSTEM_FONT
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    const loaded = await Promise.race([
      document.fonts.load(`700 48px ${family}`).then(() => true),
      new Promise<false>(resolve => { timer = setTimeout(() => resolve(false), 2500) }),
    ])
    return loaded ? family : SYSTEM_FONT
  } catch {
    // Una fuente bloqueada/no disponible no debe impedir generar el PNG.
    return SYSTEM_FONT
  } finally {
    clearTimeout(timer)
  }
}

export function canvasPng(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise((resolve, reject) => {
    let settled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const finish = (blob?: Blob) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      canvas.width = 0
      canvas.height = 0
      if (blob) resolve(blob)
      else reject(new PosterBrowserError("Este navegador no pudo exportar la imagen. Abre la página directamente en Chrome, Safari o Firefox e intenta de nuevo."))
    }
    const fallback = () => {
      if (settled) return
      try {
        // WebViews sin toBlob, con errores o con callback nulo.
        const url = canvas.toDataURL("image/png")
        if (!url.startsWith("data:image/png;base64,")) return finish()
        const bytes = atob(url.slice(url.indexOf(",") + 1))
        const buffer = new Uint8Array(bytes.length)
        for (let i = 0; i < bytes.length; i++) buffer[i] = bytes.charCodeAt(i)
        finish(new Blob([buffer], { type: "image/png" }))
      } catch { finish() }
    }
    if (typeof canvas.toBlob !== "function") return fallback()
    timer = setTimeout(fallback, 4000)
    try {
      canvas.toBlob(blob => {
        if (settled) return
        if (blob) finish(blob)
        else fallback()
      }, "image/png")
    } catch { fallback() }
  })
}

export function posterImageUrl(blob: Blob): Promise<{ url: string; release: () => void }> {
  try {
    if (typeof URL.createObjectURL === "function") {
      const url = URL.createObjectURL(blob)
      return Promise.resolve({ url, release: () => URL.revokeObjectURL(url) })
    }
  } catch { /* Algunos navegadores integrados restringen URLs blob. */ }
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === "string") resolve({ url: reader.result, release: () => {} })
      else reject(new PosterBrowserError("No se pudo abrir la imagen en este navegador. Intenta abrir la página en Chrome, Safari o Firefox."))
    }
    reader.onerror = () => reject(new PosterBrowserError("No se pudo abrir la imagen en este navegador. Intenta abrir la página en Chrome, Safari o Firefox."))
    reader.readAsDataURL(blob)
  })
}
