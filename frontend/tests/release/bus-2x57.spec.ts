import { test, expect } from "@playwright/test"
import { readFileSync } from "node:fs"

const API = "http://127.0.0.1:5009"
const fixture = JSON.parse(readFileSync(process.env.SGTQR_RELEASE_FIXTURE!, "utf8"))

test("2x57 integrado: registrar bus, crear viaje, seleccionar, emitir, recolocar y compartir", async ({ page, request }, testInfo) => {
  // HTTP real y PostgreSQL efímero del harness existente; nunca carga el .env.
  page.on("request", req => {
    if (req.url().includes("/api/")) expect(new URL(req.url()).origin).toBe(API)
  })
  await page.goto("/")
  await page.getByLabel("Usuario o Correo").fill("release-admin")
  await page.getByLabel("Contraseña", { exact: true }).fill(fixture.password)
  await page.getByRole("button", { name: "Iniciar Sesión", exact: true }).click()
  await expect(page).toHaveURL(/admin\/dashboard/)
  const jwt = await page.evaluate(() => localStorage.getItem("access_token"))
  const headers = { Authorization: `Bearer ${jwt}` }

  await page.goto("/admin/buses")
  await page.getByRole("button", { name: "Registrar bus", exact: true }).first().click()
  const busForm = page.getByRole("dialog", { name: "Registrar bus" })
  await busForm.getByLabel("Distribución").click()
  await page.getByRole("option", { name: "2x57", exact: true }).click()
  await expect(busForm.getByLabel("Nombre de la unidad")).toHaveValue("2x57")
  await expect(busForm.getByLabel("Capacidad", { exact: true })).toHaveValue("57")
  await expect(busForm.getByLabel("Capacidad", { exact: true })).toBeDisabled()
  const busCreated = page.waitForResponse(r => r.url().replace(/\/$/, "") === API + "/api/buses" && r.request().method() === "POST" && r.status() !== 307)
  await busForm.getByRole("button", { name: "Registrar bus", exact: true }).click()
  const busResponse = await busCreated
  expect(busResponse.status()).toBe(201)
  const bus = await busResponse.json()
  expect(bus).toMatchObject({ nombre: "2x57", tipo_plantilla: "2x57", capacidad_total: 57 })
  await page.getByRole("button", { name: "OK", exact: true }).click()

  await page.goto("/admin/viajes/crear")
  await page.getByLabel("Nombre del Viaje").fill(`Ensayo 2x57 ${testInfo.project.name}`)
  await page.getByLabel("Fecha de Salida").fill(new Date(Date.now() + 60 * 86400000).toISOString().slice(0, 10))
  await page.getByLabel("Hora de Salida").fill("03:30")
  await page.getByLabel("Lugar de Abordaje").fill("Punto simulado")
  await page.getByLabel("Precio", { exact: true }).fill("100")
  await page.getByLabel("Asignar Bus").click()
  await page.getByRole("option", { name: "2x57", exact: true }).last().click()
  const tripCreated = page.waitForResponse(r => r.url().replace(/\/$/, "") === API + "/api/viajes" && r.request().method() === "POST" && r.status() !== 307)
  await page.getByRole("button", { name: "Crear Viaje", exact: true }).click()
  const tripResponse = await tripCreated
  expect(tripResponse.status()).toBe(201)
  expect(tripResponse.request().postDataJSON().bus_id).toBe(bus.id)
  const vid = (await tripResponse.json()).viaje.id
  await page.getByRole("button", { name: "OK", exact: true }).click()
  const created = await request.post(API + "/api/tokens/", { headers, data: { viaje_id: vid, capacidad_total: 57, cliente: "Ensayo sin correo" } })
  expect(created.status()).toBe(201)
  const token = (await created.json()).token
  const extra = await request.post(API + "/api/tokens/", { headers, data: { viaje_id: vid, capacidad_total: 1 } })
  expect(extra.status()).toBe(409)

  await page.goto(`/reservar/${vid}-ensayo-2x57`)
  await expect(page.getByRole("button", { name: /^\d+$/ })).toHaveCount(57)
  for (const n of [53, 54, 57, 55, 56]) {
    const held = page.waitForResponse(r => r.url().endsWith(`/api/viajes/${vid}/bloquear-asiento`) && r.request().method() === "POST")
    await page.getByRole("button", { name: String(n), exact: true }).click()
    if (n === 53) await page.getByRole("button", { name: "Sí, apartar →" }).click()
    expect((await held).status()).toBe(200)
    // El refresco existente recupera mis_asientos cada cinco segundos.
    await expect(page.getByText(`#${n}`, { exact: true })).toBeVisible({ timeout: 10000 })
  }
  await page.getByRole("button", { name: "Continuar", exact: false }).click()
  await page.getByPlaceholder("Ingrese su Token aquí...").fill(token.codigo)
  const passengerNames = page.getByPlaceholder("Ej: Juan Pérez")
  await expect(passengerNames).toHaveCount(5)
  for (let i = 0; i < 5; i++) await passengerNames.nth(i).fill(`Pasajero simulado 2x57 ${i + 1}`)
  const issued = page.waitForResponse(r => r.url().endsWith(`/api/viajes/${vid}/reservar`) && r.request().method() === "POST")
  await page.getByRole("button", { name: "Confirmar Reserva" }).click()
  const issuedResponse = await issued
  expect(issuedResponse.status()).toBe(200)
  const issue = await issuedResponse.json()
  expect(issue.hashes).toHaveLength(5)
  const tickets = await (await request.get(API + `/api/tickets?viaje_id=${vid}`, { headers })).json()
  expect(tickets.map((t: any) => Number(t.numero_asiento)).sort((a: number, b: number) => a - b)).toEqual([53, 54, 55, 56, 57])
  const pdf = await request.post(API + `/api/viajes/${vid}/descargar-pdf`, { data: { hashes: issue.hashes } })
  expect(pdf.status()).toBe(200)
  expect((await pdf.body()).subarray(0, 4).toString()).toBe("%PDF")
  // Recolocar de 57 a 1 conserva el compromiso y el QR cancelado en el historial.
  const old = tickets.find((t: any) => t.numero_asiento === "57")
  expect((await request.patch(API + `/api/tickets/${old.id}/cancelar`, { headers })).status()).toBe(200)
  const reissued = await request.post(API + `/api/reservar/${token.codigo}`, { data: { operacion_id: crypto.randomUUID(), asientos: [{ numero_asiento: "1", nombre_pasajero: "Recolocación simulada" }] } })
  expect(reissued.status()).toBe(201)
  expect((await reissued.json()).tickets[0].qr_hash).not.toBe(old.qr_hash)
  const capacity = await (await request.get(API + `/api/viajes/${vid}/capacidad`, { headers })).json()
  expect(capacity).toMatchObject({ capacidad: 57, comprometidos: 57, vendidos: 5, disponibles: 0 })
  const history = await (await request.get(API + `/api/tickets?viaje_id=${vid}`, { headers })).json()
  expect(history).toHaveLength(6)
  expect(history.find((t: any) => t.id === old.id).estado).toBe("cancelado")

  await page.goto(`/admin/viajes/${vid}`)
  await expect(page.getByRole("button", { name: /^\d+$/ })).toHaveCount(57)
  const map = await (await request.get(API + `/api/viajes/${vid}/asientos-admin`, { headers })).json()
  expect(map.tipo_plantilla).toBe("2x57")
  expect(map.mapa.find((s: any) => s.numero === "57").estado_asiento).toBe("disponible")
  await page.getByRole("button", { name: "Compartir disponibilidad", exact: true }).click()
  const preview = page.getByRole("dialog").getByRole("img")
  await expect(preview).toBeVisible()
  expect(await preview.evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight])).toEqual([1080, 1920])
  const download = page.waitForEvent("download")
  await page.getByRole("link", { name: /Descargar PNG/ }).click()
  expect((await download).suggestedFilename()).toMatch(/\.png$/)
})
