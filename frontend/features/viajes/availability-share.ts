import { buildSeatRows, isSeatOccupied, type SeatRow } from "./seat-layout"

export type PublicSeat = { numero: string; ocupado: boolean }
export type AvailabilityShare = {
  destino: string
  fecha: string
  actualizado: string
  filas: SeatRow<PublicSeat>[]
  fisicamenteLibres: number
  comprometidos: number
  disponibles: number
  total: number
}

// Allowlist explícita: ningún objeto administrativo llega al renderizador.
export function createAvailabilityShare(
  trip: { nombre: string; fecha_salida: string },
  map: {
    estado_viaje?: string
    capacidad_comercial?: { disponibles_venta: number; comprometidos: number }
    total_asientos: number
    tipo_plantilla: string
    mapa: { numero: string; pasajero: unknown | null; estado_asiento?: string }[]
  },
  capturedAt = new Date()
): AvailabilityShare {
  if (!["2x2_estandar", "2x2_refuerzo", "3x2_ancho", "2x57"].includes(map.tipo_plantilla)) {
    throw new Error("La distribución de este bus no está disponible para compartir.")
  }
  const seats = map.mapa.map(seat => ({ numero: seat.numero, ocupado: isSeatOccupied(seat) }))
    .sort((a, b) => a.numero.localeCompare(b.numero, "es", { numeric: true }))
  if (!seats.length || seats.length !== map.total_asientos ||
    new Set(seats.map(s => s.numero)).size !== seats.length ||
    seats.some(s => !/^\d+$/.test(s.numero))) {
    throw new Error("El mapa está incompleto o tiene numeración inválida. Actualiza el viaje antes de compartir.")
  }
  const inventory = map.capacidad_comercial
  if (map.tipo_plantilla === "2x57" && (seats.length !== 57 || seats.some((s, i) => s.numero !== String(i + 1)))) {
    throw new Error("El mapa 2x57 debe contener los asientos 1 al 57.")
  }
  if (!inventory || !Number.isInteger(inventory.disponibles_venta) || inventory.disponibles_venta < 0 ||
      !Number.isInteger(inventory.comprometidos) || inventory.comprometidos < 0 ||
      inventory.disponibles_venta > seats.filter(s => !s.ocupado).length ||
      inventory.disponibles_venta > Math.max(map.total_asientos - inventory.comprometidos, 0) ||
      map.estado_viaje === "cancelado") {
    throw new Error("Se necesita la capacidad comercial vigente de un viaje activo para compartir.")
  }
  // Las fechas del viaje son hora local sin zona. Conservar el día del viaje,
  // independientemente de la zona horaria del dispositivo que exporta.
  const dateOnly = trip.fecha_salida?.slice(0, 10)
  const date = new Date(`${dateOnly}T12:00:00Z`)
  if (!trip.nombre?.trim() || !/^\d{4}-\d{2}-\d{2}$/.test(dateOnly) || Number.isNaN(date.getTime())) {
    throw new Error("Faltan el destino o la fecha del viaje para compartir.")
  }
  return {
    destino: trip.nombre.trim(),
    fecha: new Intl.DateTimeFormat("es-CR", {
      day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
    }).format(date),
    actualizado: new Intl.DateTimeFormat("es-CR", {
      day: "2-digit", month: "2-digit", year: "numeric",
      hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "America/Costa_Rica",
    }).format(capturedAt),
    filas: buildSeatRows(seats, map.tipo_plantilla),
    fisicamenteLibres: seats.filter(s => !s.ocupado).length,
    comprometidos: inventory.comprometidos,
    disponibles: inventory.disponibles_venta,
    total: seats.length,
  }
}

export function availabilityFilename(destino: string): string {
  const slug = destino.normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 70)
  return `disponibilidad-${slug || "viaje"}.png`
}
