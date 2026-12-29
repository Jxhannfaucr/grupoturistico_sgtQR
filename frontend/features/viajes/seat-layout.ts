export type SeatRow<T> = { layout: "full_5" | "3+2" | "2+2"; seats: T[] }

// Misma distribución usada por el mapa administrativo y la composición pública.
export function buildSeatRows<T>(seats: T[], template: string): SeatRow<T>[] {
  const rows: SeatRow<T>[] = []
  let i = 0
  while (i < seats.length) {
    const remaining = seats.length - i
    if (template === "2x2_refuerzo" && remaining === 5) {
      rows.push({ layout: "full_5", seats: seats.slice(i, i + 5) })
      i += 5
    } else if (template === "3x2_ancho") {
      rows.push({ layout: "3+2", seats: seats.slice(i, i + 5) })
      i += 5
    } else {
      rows.push({ layout: "2+2", seats: seats.slice(i, i + 4) })
      i += 4
    }
  }
  return rows
}

export function isSeatOccupied(seat?: { pasajero: unknown | null; estado_asiento?: string }): boolean {
  return !!seat?.pasajero || (!!seat?.estado_asiento && seat.estado_asiento !== "disponible")
}
