import type { AvailabilityShare } from "./availability-share"
import { canvasPng, posterFont, PosterBrowserError } from "./poster-browser"

export const POSTER_WIDTH = 1080
export const POSTER_HEIGHT = 1920
const colors = {
  ink: "#163d38", teal: "#267d79", cream: "#faf7ee", gold: "#dfb65c",
  orange: "#ed7738", green: "#22c55e", red: "#ef4444", muted: "#5b736e",
}

function loadLogo(): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image()
    const timer = setTimeout(() => {
      image.onload = null
      image.onerror = null
      reject(new PosterBrowserError("No se pudo cargar el logo. Revisa tu conexión e intenta de nuevo."))
    }, 15000)
    image.crossOrigin = "anonymous"
    image.onload = () => { clearTimeout(timer); resolve(image) }
    image.onerror = () => {
      clearTimeout(timer)
      reject(new PosterBrowserError("No se pudo cargar el logo. Revisa tu conexión e intenta de nuevo."))
    }
    image.src = "/images/logo.jpeg"
  })
}

// Canvas fijo, sin capturar el DOM ni depender de scroll, viewport o pixel ratio.
// Solo usa APIs 2D estándar; no usa foreignObject ni CSS rasterizado en Safari.
export async function renderAvailabilityPoster(data: AvailabilityShare): Promise<Blob> {
  const [logo, font] = await Promise.all([loadLogo(), posterFont()])
  const canvas = document.createElement("canvas")
  canvas.width = POSTER_WIDTH
  canvas.height = POSTER_HEIGHT
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new PosterBrowserError("Este navegador no permite crear imágenes. Abre la página directamente en Chrome, Safari o Firefox.")
  ctx.imageSmoothingEnabled = true
  ctx.imageSmoothingQuality = "high"

  function box(x: number, y: number, w: number, h: number, r: number, fill: string) {
    ctx!.beginPath()
    // arcTo evita depender de roundRect en versiones antiguas de Safari.
    ctx!.moveTo(x + r, y)
    ctx!.arcTo(x + w, y, x + w, y + h, r)
    ctx!.arcTo(x + w, y + h, x, y + h, r)
    ctx!.arcTo(x, y + h, x, y, r)
    ctx!.arcTo(x, y, x + w, y, r)
    ctx!.closePath()
    ctx!.fillStyle = fill
    ctx!.fill()
  }
  function text(value: string, x: number, y: number, size: number, color = colors.ink, weight = 500, align: CanvasTextAlign = "left") {
    ctx!.font = `${weight} ${size}px ${font}`
    ctx!.fillStyle = color
    ctx!.textAlign = align
    ctx!.textBaseline = "alphabetic"
    ctx!.fillText(value, x, y)
  }
  function circle(x: number, y: number, r: number, fill: string) {
    ctx!.beginPath(); ctx!.arc(x, y, r, 0, Math.PI * 2); ctx!.fillStyle = fill; ctx!.fill()
  }
  function wrapTitle(value: string, size: number): string[] {
    ctx!.font = `800 ${size}px ${font}`
    const lines: string[] = []
    let line = ""
    // Divide también palabras largas sin recortar ni deformar el destino.
    for (const char of value.replace(/\s+/g, " ")) {
      if (ctx!.measureText(line + char).width > 900) {
        const space = line.lastIndexOf(" ")
        if (space > 0) {
          lines.push(line.slice(0, space))
          line = line.slice(space + 1) + char
        } else { lines.push(line); line = char }
      } else { line += char }
    }
    if (line) lines.push(line.trim())
    return lines
  }

  ctx.fillStyle = colors.cream
  ctx.fillRect(0, 0, POSTER_WIDTH, POSTER_HEIGHT)
  const sky = ctx.createLinearGradient(0, 0, 1080, 480)
  sky.addColorStop(0, colors.ink); sky.addColorStop(1, colors.teal)
  ctx.fillStyle = sky; ctx.fillRect(0, 0, 1080, 450)
  circle(990, 80, 210, "#ffffff08")
  circle(980, 80, 142, "#ffffff08")
  circle(990, 375, 72, colors.orange)
  ctx.beginPath(); ctx.moveTo(0, 421); ctx.bezierCurveTo(330, 390, 700, 493, 1080, 411)
  ctx.lineTo(1080, 470); ctx.lineTo(0, 470); ctx.closePath(); ctx.fillStyle = colors.cream; ctx.fill()

  ctx.save()
  ctx.beginPath(); ctx.arc(127, 103, 57, 0, Math.PI * 2); ctx.clip()
  ctx.drawImage(logo, 70, 46, 114, 114)
  ctx.restore()
  text("GRUPO TURÍSTICO", 210, 95, 32, "#ffffff", 800)
  text("Tu próxima aventura empieza aquí", 210, 132, 23, "#d6eae4")
  text("ELIGE TU PRÓXIMO DESTINO", 74, 207, 21, "#f2c97b", 700)
  let titleSize = 66
  let titleLines = wrapTitle(data.destino, titleSize)
  while (titleLines.length > 2 && titleSize > 24) titleLines = wrapTitle(data.destino, --titleSize)
  if (titleLines.length > 3) throw new Error("El nombre del destino es demasiado largo para la imagen.")
  titleLines.forEach((line, i) => text(line, 74, 282 + i * (titleSize + 6), titleSize, "#ffffff", 800))
  text(data.fecha, 74, 391, 28, "#ffffff", 500)

  const occupied = data.total - data.fisicamenteLibres
  const percentage = Math.round(occupied / data.total * 100)
  text(String(data.disponibles).padStart(2, "0"), 74, 568, 110, colors.ink, 800)
  text(data.disponibles === 1 ? "PLAZA PARA NUEVA VENTA" : "PLAZAS PARA NUEVAS VENTAS", 78, 608, 21, colors.teal, 700)
  text(`${occupied} de ${data.total} asignados`, 1006, 506, 27, colors.ink, 700, "right")
  text(`${data.comprometidos} plazas comprometidas`, 1006, 546, 23, colors.muted, 500, "right")
  box(640, 570, 366, 12, 6, "#e2e6dc")
  if (occupied) box(640, 570, Math.max(12, 366 * occupied / data.total), 12, 6, colors.orange)
  text("Verde: sin asignar; puede estar comprometido", 540, 674, 26, colors.ink, 600, "center")

  // Escala uniforme calculada con TODAS las filas: siempre cabe el bus completo.
  const isWide = data.filas.some(row => row.layout === "3+2")
  const busW = isWide ? 650 : 560
  const busH = 112 + data.filas.length * 68
  const scale = Math.min(1.48, 900 / busH, 780 / busW)
  const top = 705 + (900 - busH * scale) / 2
  const left = (POSTER_WIDTH - busW * scale) / 2
  ctx.save(); ctx.translate(left, top); ctx.scale(scale, scale)
  box(-3, -3, busW + 6, busH + 6, 44, "#cbdad1")
  box(0, 0, busW, busH, 42, "#ffffff")
  box(20, 18, busW - 40, 55, 25, "#edf4f0")
  text("FRENTE DEL BUS", busW / 2, 52, 17, colors.teal, 700, "center")
  const aisle = isWide ? 354 : busW / 2 - 17
  box(aisle, 87, 34, Math.max(20, busH - 108), 16, "#f1f4ee")
  data.filas.forEach((row, rowIndex) => {
    row.seats.forEach((seat, index) => {
      const split = row.layout === "3+2" ? 3 : 2
      const rightGroupCount = row.seats.length - split
      const x = row.layout === "full_5"
        ? (busW - (row.seats.length * 84 + (row.seats.length - 1) * 12)) / 2 + index * 96
        : index < split ? 28 + index * 96 : busW - 28 - rightGroupCount * 96 + 12 + (index - split) * 96
      const y = 90 + rowIndex * 68
      box(x, y, 84, 54, 12, seat.ocupado ? colors.red : colors.green)
      box(x + 5, y + 4, 74, 9, 4, seat.ocupado ? "#b91c1c" : "#15803d")
      text(seat.numero, x + 42, y + 41, 28, "#ffffff", 800, "center")
    })
  })
  ctx.restore()

  box(184, 1628, 28, 28, 8, colors.green)
  text("Sin asignar", 227, 1650, 25, colors.ink, 600)
  box(607, 1628, 28, 28, 8, colors.red)
  text("Asignado", 650, 1650, 25, colors.ink, 600)
  box(74, 1706, 932, 103, 28, colors.ink)
  text(data.disponibles ? "¡Reserva tu espacio!" : "Sin plazas para nuevas ventas", 540, 1771, 34, "#ffffff", 800, "center")
  text(data.disponibles ? "Contáctanos y acompáñanos en esta aventura." : "Gracias por ser parte de esta aventura.", 540, 1850, 24, colors.teal, 500, "center")
  text(`Disponibilidad al ${data.actualizado} · Costa Rica`, 540, 1890, 18, colors.muted, 500, "center")

  return canvasPng(canvas)
}
