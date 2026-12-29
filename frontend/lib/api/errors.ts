export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public detail?: unknown
  ) {
    super(message)
    this.name = "ApiError"
  }
}

export async function parseApiError(response: Response): Promise<string> {
  // Nunca mostrar detalles internos enviados por un servidor antiguo o un proxy.
  if (response.status >= 500) {
    return "No se pudo completar la operación. Intenta de nuevo o contacta al administrador."
  }
  try {
    const data = await response.json()
    if (typeof data.detail === "string") {
      return data.detail
    }
    if (Array.isArray(data.detail)) {
      const first = data.detail[0]
      if (first?.msg) return String(first.msg)
      return "Datos inválidos. Revisa el formulario."
    }
  } catch {
    // respuesta no JSON
  }

  if (response.status === 401) {
    return "Sesión expirada. Inicia sesión de nuevo."
  }
  if (response.status === 404) {
    return "Recurso no encontrado."
  }

  return "Ocurrió un error inesperado. Intenta de nuevo."
}
