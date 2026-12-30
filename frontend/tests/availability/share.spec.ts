import { test, expect } from "@playwright/test"
import { mkdir, readFile, writeFile } from "node:fs/promises"
import { createAvailabilityShare, availabilityFilename } from "../../features/viajes/availability-share"
import { buildSeatRows } from "../../features/viajes/seat-layout"

const trip = { nombre: "Escapada a Puerto Viejo", fecha_salida: "2027-02-14T00:00:00", precio: 25000, id: 913 }
function fixture(total: number, template: string, occupied = 17) {
  return {
    estado_viaje: "activo", capacidad_comercial: { disponibles_venta: total-occupied, comprometidos: occupied },
    viaje_id: 913, precio: 25000, total_asientos: total, tipo_plantilla: template,
    mapa: Array.from({ length: total }, (_, i) => ({
      numero: String(i + 1), estado_asiento: i < occupied ? "reservado" : "disponible",
      pasajero: i < occupied ? { nombre: "PASAJERO_PRIVADO", email: "privado@example.test", telefono: "TELEFONO_PRIVADO", token: "TOKEN_PRIVADO", estado_ticket: i % 2 ? "escaneado" : "valido" } : null,
    })),
  }
}

test("distribuciones existentes, numeración real, privacidad y fecha estable", () => {
  expect(buildSeatRows(Array.from({ length: 49 }, (_, i) => i + 1), "2x2_refuerzo").at(-1))
    .toEqual({ layout: "full_5", seats: [45, 46, 47, 48, 49] })
  expect(buildSeatRows([1, 2, 3, 4, 5, 6, 7], "3x2_ancho")).toEqual([
    { layout: "3+2", seats: [1, 2, 3, 4, 5] }, { layout: "3+2", seats: [6, 7] },
  ])
  const map = fixture(49, "2x2_refuerzo")
  const data = createAvailabilityShare(trip, map, new Date("2027-01-02T12:34:00Z"))
  expect(data.disponibles).toBe(32)
  expect(data.fecha).toContain("14 de febrero de 2027")
  expect(Object.keys(data).sort()).toEqual(["actualizado", "comprometidos", "destino", "disponibles", "fecha", "filas", "fisicamenteLibres", "total"])
  for (const seat of data.filas.flatMap(row => row.seats)) expect(Object.keys(seat).sort()).toEqual(["numero", "ocupado"])
  expect(JSON.stringify(data)).not.toMatch(/PRIVADO|example|precio|viaje_id|pasajero|email|telefono|token|913/)
  const actualNumbers = fixture(4, "2x2_estandar", 0)
  actualNumbers.mapa.forEach((s, i) => { s.numero = String(i + 20) })
  expect(createAvailabilityShare(trip, actualNumbers).filas[0].seats.map(s => s.numero)).toEqual(["20", "21", "22", "23"])
  expect(() => createAvailabilityShare(trip, { ...map, mapa: map.mapa.slice(1) })).toThrow(/incompleto/)
  expect(() => createAvailabilityShare(trip, { ...map, tipo_plantilla: "desconocida" })).toThrow(/distribución/)
  expect(availabilityFilename("../../Viaje / Caribe 🌴")).toBe("disponibilidad-viaje-caribe.png")
})

test("2x57: trece filas estándar y cinco plazas traseras individuales", () => {
  const numbers = Array.from({ length: 57 }, (_, i) => i + 1)
  const rows = buildSeatRows(numbers, "2x57")
  expect(rows).toHaveLength(14)
  expect(rows.slice(0, 13)).toEqual(Array.from({ length: 13 }, (_, i) => ({ layout: "2+2", seats: [1,2,3,4].map(n => n + i*4) })))
  expect(rows.at(-1)).toEqual({ layout: "full_5", seats: [53,54,57,55,56] })
  expect(new Set(rows.flatMap(r => r.seats)).size).toBe(57)
  expect(numbers).toEqual(Array.from({ length: 57 }, (_, i) => i + 1))
  expect(() => buildSeatRows(numbers.slice(1), "2x57")).toThrow(/57/)
  const invalid = fixture(57, "2x57", 0)
  invalid.mapa.forEach((s, i) => { s.numero = String(i + 20) })
  expect(() => createAvailabilityShare(trip, invalid)).toThrow(/1 al 57/)
})

for (const [template, total] of [["2x2_estandar", 48], ["2x2_refuerzo", 49], ["3x2_ancho", 60], ["2x57", 57]] as const) {
  test(`PNG completo, privacidad y descarga: ${template}`, async ({ page }, testInfo) => {
    const apiCalls: string[] = []
    const map = fixture(total, template)
    await page.addInitScript(() => {
      localStorage.setItem("access_token", "sesion-simulada-sin-acceso-real")
      const calls: { text: string; x: number; y: number; color: string }[] = []
      ;(window as any).posterText = calls
      const original = CanvasRenderingContext2D.prototype.fillText
      CanvasRenderingContext2D.prototype.fillText = function (text, x, y, maxWidth) {
        const point = this.getTransform().transformPoint({ x, y })
        calls.push({ text, x: point.x, y: point.y, color: String(this.fillStyle) })
        if (maxWidth === undefined) original.call(this, text, x, y)
        else original.call(this, text, x, y, maxWidth)
      }
    })
    // Fail closed: ninguna prueba puede llegar al backend real, ni siquiera un GET.
    await page.route("**/api/**", async route => {
      const req = route.request()
      apiCalls.push(`${req.method()} ${new URL(req.url()).pathname}`)
      if (req.method() !== "GET") return route.abort()
      const path = new URL(req.url()).pathname
      if (path === "/api/viajes/913/asientos-admin") return route.fulfill({ json: map })
      if (path === "/api/viajes/913") return route.fulfill({ json: trip })
      return route.abort()
    })
    await page.goto("/admin/viajes/913")
    const share = page.getByRole("button", { name: "Compartir disponibilidad", exact: true })
    await expect(share).toBeVisible()
    const adminSeats = page.locator('button').filter({ has: page.locator('span[style*="JetBrains"]') })
    await expect(adminSeats).toHaveCount(total)
    await share.click()
    const dialog = page.getByRole("dialog", { name: "Compartir disponibilidad" })
    const preview = dialog.getByRole("img")
    await expect(preview).toBeVisible()
    await expect(preview).toHaveAttribute("alt", new RegExp(`${total - 17} de ${total}`))
    const imageInfo = await preview.evaluate((img: HTMLImageElement) => ({ width: img.naturalWidth, height: img.naturalHeight }))
    expect(imageInfo).toEqual({ width: 1080, height: 1920 })
    const bounds = await preview.boundingBox()
    const dialogBounds = await dialog.boundingBox()
    expect(bounds!.x).toBeGreaterThanOrEqual(dialogBounds!.x)
    expect(bounds!.y).toBeGreaterThanOrEqual(dialogBounds!.y)
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(dialogBounds!.y + dialogBounds!.height)
    expect(bounds!.width / bounds!.height).toBeCloseTo(9 / 16, 2)
    const drawn = await page.evaluate(() => (window as any).posterText as { text: string; x: number; y: number; color: string }[])
    expect(drawn.map(d => d.text).join(" ")).not.toMatch(/PRIVADO|example|25[.,]?000|913/)
    expect(drawn.map(d => d.text)).toContain(trip.nombre)
    const seatLabels = drawn.filter(d => /^\d+$/.test(d.text) && d.y > 700 && d.y < 1610)
    const renderedSeats = buildSeatRows(map.mapa, template).flatMap(row => row.seats)
    expect(seatLabels.map(d => d.text)).toEqual(renderedSeats.map(s => s.numero))
    if (template === "2x57") {
      const rear = seatLabels.slice(-5)
      expect(rear.map(s => s.text)).toEqual(["53", "54", "57", "55", "56"])
      expect(new Set(rear.map(s => s.y)).size).toBe(1)
      expect(rear[2].x).toBeCloseTo(540, 1)
      expect(rear.map(s => s.x)).toEqual(rear.map(s => s.x).sort((a,b) => a-b))
    }
    expect(seatLabels.every(d => d.x > 70 && d.x < 1010 && d.y > 700 && d.y < 1610)).toBe(true)
    const pngBytes = await preview.evaluate(async (img: HTMLImageElement) => Array.from(new Uint8Array(await (await fetch(img.src)).arrayBuffer())))
    expect(Buffer.from(pngBytes).readUInt32BE(16)).toBe(1080)
    expect(Buffer.from(pngBytes).readUInt32BE(20)).toBe(1920)
    // Verifica los colores de cada asiento sobre los píxeles del PNG final.
    const pixels = await preview.evaluate((img: HTMLImageElement, labels) => {
      const c = document.createElement("canvas"); c.width = 1080; c.height = 1920
      const ctx = c.getContext("2d")!; ctx.drawImage(img, 0, 0)
      return labels.map(p => Array.from(ctx.getImageData(p.x - 28, p.y - 12, 1, 1).data).slice(0, 3))
    }, seatLabels)
    expect(pixels).toEqual(renderedSeats.map(s => s.pasajero ? [239, 68, 68] : [34, 197, 94]))
    await writeFile(testInfo.outputPath("poster.png"), Buffer.from(pngBytes))
    await testInfo.attach(`poster-${template}.png`, { body: Buffer.from(pngBytes), contentType: "image/png" })
    if (template === "2x57" && testInfo.project.name === "chromium-desktop") {
      await mkdir("test-results/2x57-preview", { recursive: true })
      await writeFile("test-results/2x57-preview/poster.png", Buffer.from(pngBytes))
    }
    await preview.screenshot({ path: testInfo.outputPath("preview.png") })
    // El scroll del panel no interviene en la descarga del PNG ya generado.
    await page.evaluate(() => window.scrollTo(0, 1200))
    const downloadPromise = page.waitForEvent("download")
    await dialog.getByRole("link", { name: "Descargar PNG" }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toBe("disponibilidad-escapada-a-puerto-viejo.png")
    expect(await readFile((await download.path())!)).toEqual(Buffer.from(pngBytes))
    expect(apiCalls).toEqual(["GET /api/viajes/913/asientos-admin", "GET /api/viajes/913", "GET /api/viajes/913/asientos-admin"])
    await dialog.getByRole("button", { name: "Close", exact: true }).click()
    await expect(adminSeats).toHaveCount(total)
    if (template === "2x57" && testInfo.project.name === "chromium-desktop") {
      await expect(dialog).toHaveCount(0)
      await page.locator(".ss-bus-inner").screenshot({ path: "test-results/2x57-preview/bus-admin.png" })
    }
    await adminSeats.first().click()
    await expect(page.getByText("PASAJERO_PRIVADO", { exact: false })).toBeVisible()
  })
}

test("errores de lectura y reintento del logo sin exportar una imagen parcial", async ({ page }) => {
  let failRead = true
  let failLogo = true
  await page.addInitScript(() => localStorage.setItem("access_token", "sesion-simulada"))
  await page.route("**/api/**", route => {
    if (route.request().method() !== "GET") return route.abort()
    const path = new URL(route.request().url()).pathname
    if (path.endsWith("asientos-admin")) return route.fulfill({ json: fixture(4, "2x2_estandar", 0) })
    if (path === "/api/viajes/913") return failRead ? route.fulfill({ status: 503 }) : route.fulfill({ json: trip })
    return route.abort()
  })
  await page.route("**/images/logo.jpeg", route => failLogo ? route.abort() : route.continue())
  await page.goto("/admin/viajes/913")
  await page.getByRole("button", { name: "Compartir disponibilidad", exact: true }).click()
  await expect(page.getByRole("alert").filter({ hasText: "No se pudo actualizar" })).toBeVisible()
  failRead = false
  await page.getByRole("button", { name: "Compartir disponibilidad", exact: true }).click()
  const dialog = page.getByRole("dialog")
  await expect(dialog.getByRole("alert")).toBeVisible()
  await expect(dialog.getByRole("link", { name: "Descargar PNG" })).toHaveCount(0)
  failLogo = false
  await dialog.getByRole("button", { name: "Reintentar" }).click()
  await expect(dialog.getByRole("img")).toBeVisible()
})

test("actualiza el mapa al compartir y cubre bus vacío, lleno y nombre largo", async ({ page }) => {
  let occupied = 0
  const longTrip = { ...trip, nombre: "Aventura por las playas y montañas de Costa Rica con Grupo Turístico" }
  await page.addInitScript(() => localStorage.setItem("access_token", "sesion-simulada"))
  await page.route("**/api/**", route => {
    if (route.request().method() !== "GET") return route.abort()
    const path = new URL(route.request().url()).pathname
    if (path.endsWith("asientos-admin")) return route.fulfill({ json: fixture(65, "3x2_ancho", occupied) })
    if (path === "/api/viajes/913") return route.fulfill({ json: longTrip })
    return route.abort()
  })
  await page.goto("/admin/viajes/913")
  const share = page.getByRole("button", { name: "Compartir disponibilidad", exact: true })
  await expect(share).toBeVisible()
  for (const count of [0, 64, 65]) {
    occupied = count
    await share.click()
    const dialog = page.getByRole("dialog")
    const preview = dialog.getByRole("img")
    await expect(preview).toHaveAttribute("alt", new RegExp(`${65 - count} de 65`))
    await expect(preview).toBeVisible()
    const colorCounts = await preview.evaluate((img: HTMLImageElement) => {
      const c = document.createElement("canvas"); c.width = 1080; c.height = 1920
      const ctx = c.getContext("2d")!; ctx.drawImage(img, 0, 0)
      const { data } = ctx.getImageData(200, 700, 680, 910)
      let red = 0, green = 0
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] === 239 && data[i + 1] === 68 && data[i + 2] === 68) red++
        if (data[i] === 34 && data[i + 1] === 197 && data[i + 2] === 94) green++
      }
      return { red, green }
    })
    if (count === 0) { expect(colorCounts.red).toBe(0); expect(colorCounts.green).toBeGreaterThan(0) }
    if (count === 65) { expect(colorCounts.green).toBe(0); expect(colorCounts.red).toBeGreaterThan(0) }
    await dialog.getByRole("button", { name: "Close", exact: true }).click()
  }
})

for (const mode of ["font-rejected", "font-unavailable", "font-stalled", "toBlob-missing", "toBlob-null", "toBlob-throws", "toBlob-stalled", "embedded-browser"] as const) {
  test(`compatibilidad de exportación: ${mode}`, async ({ page }) => {
    await page.addInitScript(mode => {
      localStorage.setItem("access_token", "sesion-simulada")
      if (mode === "font-rejected" || mode === "embedded-browser") {
        document.fonts.load = () => Promise.reject(new DOMException("Fuente no disponible", "NetworkError"))
      }
      if (mode === "font-unavailable") Object.defineProperty(document, "fonts", { value: undefined })
      if (mode === "font-stalled") document.fonts.load = () => new Promise(() => {})
      if (mode === "toBlob-missing") Object.defineProperty(HTMLCanvasElement.prototype, "toBlob", { value: undefined })
      if (mode === "toBlob-null" || mode === "embedded-browser") HTMLCanvasElement.prototype.toBlob = cb => cb(null)
      if (mode === "toBlob-throws") HTMLCanvasElement.prototype.toBlob = () => { throw new DOMException("No permitido", "NotSupportedError") }
      if (mode === "toBlob-stalled") HTMLCanvasElement.prototype.toBlob = () => {}
      if (mode === "embedded-browser") URL.createObjectURL = () => { throw new DOMException("URL bloqueada", "NotSupportedError") }
    }, mode)
    await page.route("**/api/**", route => {
      if (route.request().method() !== "GET") return route.abort()
      const path = new URL(route.request().url()).pathname
      if (path.endsWith("asientos-admin")) return route.fulfill({ json: fixture(65, "3x2_ancho", 40) })
      if (path === "/api/viajes/913") return route.fulfill({ json: trip })
      return route.abort()
    })
    await page.goto("/admin/viajes/913")
    await page.getByRole("button", { name: "Compartir disponibilidad", exact: true }).click()
    const dialog = page.getByRole("dialog")
    const preview = dialog.getByRole("img")
    await expect(preview).toBeVisible({ timeout: 12000 })
    const dimensions = await preview.evaluate((img: HTMLImageElement) => ({ w: img.naturalWidth, h: img.naturalHeight }))
    expect(dimensions).toEqual({ w: 1080, h: 1920 })
    await expect(preview).toHaveAttribute("alt", /25 de 65/)
    await expect(dialog.getByRole("link", { name: "Descargar PNG" })).toBeVisible()
    if (mode === "embedded-browser") await expect(preview).toHaveAttribute("src", /^data:image\/png;base64,/)
    await dialog.getByRole("button", { name: "Close", exact: true }).click()
  })
}
