"use client"

import { useEffect, useState } from "react"
import { Download, ExternalLink, Loader2, RotateCcw } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { availabilityFilename, type AvailabilityShare } from "../availability-share"
import { renderAvailabilityPoster } from "../availability-poster"
import { posterImageUrl, PosterBrowserError } from "../poster-browser"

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
    let releaseImage: (() => void) | undefined
    setImageUrl(null)
    setError("")
    renderAvailabilityPoster(data).then(posterImageUrl).then(image => {
      if (cancelled) { image.release(); return }
      releaseImage = image.release
      setImageUrl(image.url)
    }).catch(err => {
      if (!cancelled) setError(err instanceof PosterBrowserError ? err.message : "No se pudo crear la imagen completa. Reintenta la generación.")
    })
    return () => {
      cancelled = true
      releaseImage?.()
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
          <p className="text-xs text-muted-foreground">Las plazas para nuevas ventas descuentan abonos y lotes pendientes. Verde significa asiento físico sin asignar; puede tener un compromiso comercial. Puede cambiar después de descargarla.</p>
          {imageUrl && data && (
            <div className="flex flex-wrap gap-2">
              <Button asChild className="flex-1"><a href={imageUrl} download={availabilityFilename(data.destino)}><Download />Descargar PNG</a></Button>
              <Button asChild variant="outline"><a href={imageUrl} target="_blank" rel="noopener noreferrer"><ExternalLink />Abrir imagen</a></Button>
            </div>
          )}
          <p className="text-xs text-muted-foreground">En el celular también puedes abrir la imagen y mantenerla presionada para guardarla. Si el navegador de otra aplicación no lo permite, abre la página en tu navegador habitual.</p>
        </div>
      </DialogContent>
    </Dialog>
  )
}
