import { escapeHtml } from "../../lib/html"
import { test, expect } from "@playwright/test"
import { isSeatOccupied } from "../../features/viajes/seat-layout"
import { createAvailabilityShare } from "../../features/viajes/availability-share"
import { parseApiError } from "../../lib/api/errors"

test("mapa y póster respetan estados físicos y tiquetes vigentes", () => {
  expect(isSeatOccupied({ pasajero: null, estado_asiento: "reservado" })).toBe(true)
  expect(isSeatOccupied({ pasajero: {}, estado_asiento: "disponible" })).toBe(true)
  expect(isSeatOccupied({ pasajero: null, estado_asiento: "disponible" })).toBe(false)
  const data = createAvailabilityShare({ nombre: "Viaje simulado", fecha_salida: "2027-02-01" }, {
    capacidad_comercial: { disponibles_venta: 2, comprometidos: 2 },
    total_asientos: 4, tipo_plantilla: "2x2_estandar",
    mapa: [
      { numero: "5", pasajero: null, estado_asiento: "disponible" },
      { numero: "6", pasajero: null, estado_asiento: "disponible" },
      { numero: "7", pasajero: null, estado_asiento: "reservado" },
      { numero: "8", pasajero: { nombre: "PRIVADO" }, estado_asiento: "disponible" },
    ],
  })
  expect(data.disponibles).toBe(2)
  expect(JSON.stringify(data)).not.toContain("PRIVADO")
})

test("mensajes 5xx ocultan SQL incluso si responde un backend antiguo", async () => {
  expect(await parseApiError(new Response(JSON.stringify({ detail: "SQL-INTERNO-SIMULADO asiento_id=1666" }), { status: 500 })))
    .toBe("No se pudo completar la operación. Intenta de nuevo o contacta al administrador.")
  expect(await parseApiError(new Response(JSON.stringify({ detail: "El lote no tiene usos suficientes." }), { status: 409 })))
    .toBe("El lote no tiene usos suficientes.")
})

test("reserva pública reintenta la misma emisión y no muestra SQL", async ({ page }) => {
  const posts: Record<string, unknown>[] = []
  let held: string[] = []
  await page.route("**/api/**", async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() === "GET" && path === "/api/viajes/publico/913") return route.fulfill({ json: {
      id: 913, nombre: "Viaje simulado", fecha_salida: "2027-02-01T03:30:00", hora_salida: "03:30",
      lugar_abordaje: "Punto simulado", precio: 100, total_asientos: 4, asientos_ocupados: [], mis_asientos: held, tipo_plantilla: "2x2_estandar",
    } })
    if (req.method() === "POST" && path === "/api/viajes/913/bloquear-asiento") {
      held = ["1"]
      return route.fulfill({ json: { status: "success" } })
    }
    if (req.method() === "POST" && path === "/api/viajes/913/reservar") {
      posts.push(req.postDataJSON())
      return posts.length === 1
        ? route.fulfill({ status: 500, json: { detail: "UniqueViolation SQL-INTERNO-SIMULADO asiento_id=1666" } })
        : route.fulfill({ json: { status: "success", hashes: ["QR-SIMULADO"] } })
    }
    return route.abort()
  })
  await page.goto("/reservar/913-simulado")
  await page.getByRole("button", { name: "1", exact: true }).click()
  await page.getByRole("button", { name: "Sí, apartar →" }).click()
  await page.getByRole("button", { name: "Continuar", exact: false }).click()
  await page.getByPlaceholder("Ingrese su Token aquí...").fill("SIMULADO")
  await page.getByPlaceholder("Ej: Juan Pérez").fill("Pasajero simulado")
  await page.getByRole("button", { name: "Confirmar Reserva" }).click()
  await expect(page.getByText("No se pudo completar la operación. Intenta de nuevo o contacta al administrador.", { exact: true })).toBeVisible()
  await expect(page.locator("body")).not.toContainText("SQL-INTERNO-SIMULADO")
  await page.getByRole("button", { name: "OK", exact: true }).click()
  await page.getByRole("button", { name: "Confirmar Reserva" }).click()
  await expect.poll(() => posts.length).toBe(2)
  expect(posts[0].operacion_id).toBe(posts[1].operacion_id)
  expect(String(posts[0].operacion_id).length).toBeGreaterThanOrEqual(16)
})

test("cancelación definitiva de un abono completado exige y envía motivo", async ({ page }) => {
  let cancelled: Record<string, unknown> | null = null
  await page.addInitScript(() => localStorage.setItem("access_token", "sesion-simulada"))
  await page.route("**/api/**", async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() === "GET" && path.replace(/\/$/, "") === "/api/abonos") return route.fulfill({ json: [{
      id: 1, viaje_id: 913, cliente_nombre: "Cliente simulado", telefono: null, cantidad_asientos_proyectados: 2,
      precio_total: 100, estado: "completado", total_abonado: 100, saldo_pendiente: 0, porcentaje_completado: 100,
      token_id: 1, token_codigo: "SIMULADO", creado_en: "2026-12-01", viaje: { id: 913, nombre: "Viaje simulado" }, movimientos: [],
    }] })
    if (req.method() === "GET" && path.replace(/\/$/, "") === "/api/viajes") return route.fulfill({ json: [] })
    if (req.method() === "PATCH" && path === "/api/abonos/1/cancelar") {
      cancelled = req.postDataJSON()
      return route.fulfill({ json: { message: "Cancelado" } })
    }
    return route.abort()
  })
  await page.goto("/admin/abonos")
  await page.getByRole("button", { name: "Acciones", exact: true }).click()
  await page.getByRole("menuitem", { name: "Cancelar abono" }).click()
  await page.getByRole("button", { name: "Sí, cancelar", exact: true }).click()
  expect(cancelled).toBeNull()
  await page.locator("textarea.swal2-textarea").fill("Cancelación confirmada por administrador")
  await page.getByRole("button", { name: "Sí, cancelar", exact: true }).click()
  await expect.poll(() => cancelled).toEqual({ motivo: "Cancelación confirmada por administrador" })
})

test("plazas físicas libres no se promocionan si están comprometidas", () => {
  const data = createAvailabilityShare({ nombre: "Viaje simulado", fecha_salida: "2027-02-01" }, {
    total_asientos: 4, tipo_plantilla: "2x2_estandar", estado_viaje: "activo",
    capacidad_comercial: { disponibles_venta: 0, comprometidos: 6 },
    mapa: [1,2,3,4].map(n => ({ numero: String(n), pasajero: null, estado_asiento: "disponible" })),
  })
  expect(data.disponibles).toBe(0)
  expect(data.fisicamenteLibres).toBe(4)
  expect(data.comprometidos).toBe(6)
  expect(() => createAvailabilityShare({ nombre: "Viaje", fecha_salida: "2027-02-01" }, {
    total_asientos: 4, tipo_plantilla: "2x2_estandar", mapa: [1,2,3,4].map(n => ({ numero: String(n), pasajero: null })),
  })).toThrow(/comercial/)
})

test("referencia de pago sobrevive recarga sin persistir datos personales", async ({ page }) => {
  const { readFile } = await import("node:fs/promises")
  const ts = await import("typescript")
  const source = await readFile("lib/api/operation.ts", "utf8")
  const js = ts.transpile(source.replace(/export /g, ""), { target: ts.ScriptTarget.ES2022 })
  await page.route("**/api/**", route => route.abort())
  await page.goto("/")
  const run = () => page.evaluate(async code => {
    const fn = new Function(`${code}; return operationId` )()
    return fn("prueba-aislada", "NOMBRE-PRIVADO-SIMULADO")
  }, js)
  const one = await run()
  await page.reload()
  expect(await run()).toBe(one)
  expect(await page.evaluate(() => sessionStorage.getItem("sgtqr:operation:prueba-aislada"))).not.toContain("NOMBRE-PRIVADO")
})

test("los campos HTML administrativos se codifican", async () => {
  expect(escapeHtml(`<img src=x onerror="alert('x')">`)).toBe("&lt;img src=x onerror=&quot;alert(&#39;x&#39;)&quot;&gt;")
})

test("cancelar viaje conserva historial y exige motivo", async ({ page }) => {
  let body: Record<string, unknown> | null = null
  await page.addInitScript(() => localStorage.setItem("access_token", "sesion-simulada"))
  await page.route("**/api/**", route => {
    const req=route.request(), path=new URL(req.url()).pathname.replace(/\/$/, "")
    if (req.method()==="GET" && path==="/api/viajes") return route.fulfill({ json: [{
      id:913,nombre:"Viaje simulado",fecha_salida:"2027-02-01",hora_salida:"03:30",lugar_abordaje:"Punto",
      precio:100,bus_id:1,bus:{id:1,nombre:"Bus simulado",capacidad_total:65},creado_por:1,creado_en:"2026-12-01",
      tokens_count:1,asientos_count:65,asientos_vendidos_count:0,estado:"activo",
    }] })
    if (req.method()==="DELETE" && path==="/api/viajes/913") {
      body=req.postDataJSON();return route.fulfill({json:{message:"Viaje cancelado; historial conservado."}})
    }
    return route.abort()
  })
  await page.goto("/admin/viajes")
  await page.getByRole("button", {name:"Acciones"}).click()
  await page.getByRole("menuitem", {name:"Cancelar viaje",exact:true}).click()
  await expect(page.getByText(/Se conservarán reservas, pagos e historial/)).toBeVisible()
  await page.getByRole("button", {name:"Cancelar viaje",exact:true}).click()
  expect(body).toBeNull()
  await page.locator("textarea.swal2-textarea").fill("Cancelación confirmada por el administrador")
  await page.getByRole("button", {name:"Cancelar viaje",exact:true}).click()
  await expect.poll(()=>body).toEqual({motivo:"Cancelación confirmada por el administrador"})
})
