// Solo huella y referencia: no persiste nombres, pagos, códigos de lote ni QR.
export async function operationId(key: string, payload: string): Promise<string> {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(payload))
  const fingerprint = Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, "0")).join("")
  const storageKey = `sgtqr:operation:${key}`
  let prior: { fingerprint: string; id: string } | null = null
  try { prior = JSON.parse(sessionStorage.getItem(storageKey) || "null") } catch { throw new Error("No se puede conservar la referencia del envío. Verifica el estado con el administrador antes de reintentar.") }
  if (prior?.fingerprint === fingerprint && typeof prior.id === "string") return prior.id
  const id = crypto.randomUUID()
  try { sessionStorage.setItem(storageKey, JSON.stringify({ fingerprint, id })) } catch { throw new Error("No se puede conservar la referencia del envío. No se realizó la operación.") }
  return id
}
export function completeOperation(key: string) {
  try { sessionStorage.removeItem(`sgtqr:operation:${key}`) } catch { throw new Error("No se puede conservar la referencia del envío. Verifica el estado con el administrador antes de reintentar.") }
}
