export type SeatRow<T> = { layout: "full_5" | "3+2" | "2+2"; seats: T[] }

// Misma distribución usada por el mapa administrativo y la composición pública.
export function buildSeatRows<T>(seats: T[], template: string): SeatRow<T>[] {
  if (template === "2x57" && seats.length !== 57) {
    throw new Error("La distribución 2x57 requiere exactamente 57 asientos.")
  }
  const rows: SeatRow<T>[] = []
  let i = 0
  while (i < seats.length) {
    const remaining = seats.length - i
    if ((template === "2x2_refuerzo" || template === "2x57") && remaining === 5) {
      const rear = seats.slice(i, i + 5)
      rows.push({ layout: "full_5", seats: template === "2x57" ? [rear[0], rear[1], rear[4], rear[2], rear[3]] : rear })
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
