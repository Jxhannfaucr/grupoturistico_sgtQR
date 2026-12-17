"use client"

import { useEffect, useState } from "react"
import { Download, ExternalLink, Loader2, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { availabilityFilename, type AvailabilityShare } from "../availability-share"
import { renderAvailabilityPoster } from "../availability-poster"

type Props = {
  data: AvailabilityShare | null
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function AvailabilityShareDialog({ data, open, onOpenChange }: Props) {
  const [imageUrl, setImageUrl] = useState<string | null>(null)
  const [error, setError] = useState("")
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!open || !data) return
    let cancelled = false
    let objectUrl: string | undefined
    setImageUrl(null)
    setError("")
    renderAvailabilityPoster(data).then(blob => {
      if (cancelled) return
      objectUrl = URL.createObjectURL(blob)
      setImageUrl(objectUrl)
    }).catch(() => {
      if (!cancelled) setError("No se pudo crear la imagen completa. Reintenta la generación.")
    })
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [data, open, attempt])

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="grid h-[92dvh] max-h-[960px] grid-rows-[auto_minmax(0,1fr)_auto] gap-3 p-4 sm:max-w-2xl sm:p-6">
        <DialogHeader className="pr-6 text-left">
          <DialogTitle>Compartir disponibilidad</DialogTitle>
          <DialogDescription>
            Imagen para redes · 1080 × 1920 px. Incluye únicamente destino, fecha y asientos.
          </DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 items-center justify-center overflow-auto rounded-xl border bg-muted/60 p-2" aria-busy={!imageUrl && !error}>
          {error ? (
            <div role="alert" className="space-y-3 p-4 text-center">
              <p className="text-sm text-destructive">{error}</p>
              <Button variant="outline" onClick={() => setAttempt(value => value + 1)}><RotateCcw />Reintentar</Button>
            </div>
          ) : imageUrl && data ? (
            // El PNG de la vista previa es exactamente el archivo descargado.
            // eslint-disable-next-line @next/next/no-img-element
            <img src={imageUrl} alt={`Disponibilidad de ${data.destino}: ${data.disponibles} de ${data.total} asientos disponibles. ${data.fecha}.`} className="block max-h-full max-w-full object-contain shadow-md" />
          ) : (
            <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-5 animate-spin" />Preparando imagen completa…</div>
          )}
        </div>
        <div className="space-y-3">
          <p className="text-xs text-muted-foreground">Ocupación del mapa administrativo al abrir esta vista; no incluye bloqueos temporales de compra. Puede cambiar después de descargarla.</p>
          {imageUrl && data && (
            <div className="flex flex-wrap gap-2">
              <Button asChild className="flex-1"><a href={imageUrl} download={availabilityFilename(data.destino)}><Download />Descargar PNG</a></Button>
              <Button asChild variant="outline"><a href={imageUrl} target="_blank" rel="noopener noreferrer"><ExternalLink />Abrir imagen</a></Button>
            </div>
          )}
          <p className="text-xs text-muted-foreground">En iPhone también puedes abrir la imagen y mantenerla presionada para guardarla en Fotos.</p>
        </div>
      </DialogContent>
    </Dialog>
  )
}
