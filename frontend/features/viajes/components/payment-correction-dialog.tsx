"use client"

import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Checkbox } from "@/components/ui/checkbox"
import { apiClient } from "@/lib/api/client"
import { operationId, completeOperation } from "@/lib/api/operation"

type Correction = { id: number; monto_anterior: number; monto_nuevo: number; motivo: string; actor_id: number | null; fecha: string }
export type RegisteredPayment = { id: number; monto: number; monto_original?: number; fecha: string | null; correcciones?: Correction[] }
type Plan = { id: number; cliente_nombre: string; movimientos: RegisteredPayment[] }
const money = (n: number) => new Intl.NumberFormat("es-CR", { style: "currency", currency: "CRC", maximumFractionDigits: 2 }).format(n)
const date = (s: string | null) => !s ? "Fecha no disponible" : new Date(/Z$|[+-]\d\d:\d\d$/.test(s) ? s : s+"Z").toLocaleString("es-CR",{timeZone:"America/Costa_Rica"})

export function PaymentCorrectionDialog({ plan, onClose, onCorrected }: { plan: Plan | null; onClose: () => void; onCorrected: () => void }) {
  const [paymentId, setPaymentId] = useState("")
  const [amount, setAmount] = useState("")
  const [reason, setReason] = useState("")
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => {
    setPaymentId(String(plan?.movimientos[0]?.id ?? ""))
    setAmount(String(plan?.movimientos[0]?.monto ?? "")); setReason(""); setConfirmed(false); setError("")
  }, [plan])
  const payment=plan?.movimientos.find(m=>String(m.id)===paymentId)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!plan || !payment || busy) return
    if (!confirmed || reason.trim().length<10 || !Number.isFinite(Number(amount)) || Number(amount)<0) { setError("Confirma la corrección e indica importe válido y motivo de al menos 10 caracteres."); return }
    setBusy(true);setError("")
    try {
      const body={monto_anterior:payment.monto,monto_nuevo:Number(amount),motivo:reason.trim(),confirmado:true}
      const key=`correccion:${plan.id}:${payment.id}`
      const id=await operationId(key,JSON.stringify(body))
      await apiClient(`/api/abonos/${plan.id}/pagos/${payment.id}/correcciones`,{method:"POST",body:{...body,operacion_id:id}})
      completeOperation(key);onCorrected();onClose()
    } catch(e) { setError(e instanceof Error ? e.message : "No se pudo corregir el pago.") }
    finally { setBusy(false) }
  }
  return <Dialog open={!!plan} onOpenChange={open=>{if(!open&&!busy)onClose()}}>
    <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg">
      <DialogHeader>
        <DialogTitle>Corregir pago registrado</DialogTitle>
        <DialogDescription>{plan?.cliente_nombre}. Conserva el importe original y su historial. No registra una devolución ni cancela tiquetes.</DialogDescription>
      </DialogHeader>
      <form onSubmit={submit} className="space-y-4">
        <div className="space-y-2"><Label htmlFor="correction-payment">Pago a corregir</Label>
          <select id="correction-payment" className="h-11 w-full rounded-md border bg-background px-3 text-sm" value={paymentId} disabled={busy} onChange={e=>{setPaymentId(e.target.value);setAmount(String(plan?.movimientos.find(m=>String(m.id)===e.target.value)?.monto??""));setConfirmed(false);setError("")}}>
            {plan?.movimientos.map(m=><option key={m.id} value={m.id}>Pago #{m.id} · {date(m.fecha)} · {money(m.monto)}</option>)}
          </select>
        </div>
        {payment && <div className="rounded-lg border bg-muted/30 p-3 text-sm space-y-2">
          <p>Importe original: <strong>{money(payment.monto_original??payment.monto)}</strong></p>
          <p>Importe vigente: <strong>{money(payment.monto)}</strong></p>
          {!!payment.correcciones?.length && <ul aria-label="Historial de ajustes" className="space-y-2 border-t pt-2">
            {payment.correcciones.map(c=><li key={c.id} className="break-words">{money(c.monto_anterior)} → {money(c.monto_nuevo)} · {date(c.fecha)} · {c.actor_id ? `Responsable #${c.actor_id}` : "Responsable no disponible"}<p>{c.motivo}</p></li>)}
          </ul>}
        </div>}
        <div className="space-y-2"><Label htmlFor="correction-amount">Importe correcto</Label><Input id="correction-amount" type="number" inputMode="decimal" min="0" step="0.01" required value={amount} onChange={e=>setAmount(e.target.value)} disabled={busy}/></div>
        <div className="space-y-2"><Label htmlFor="correction-reason">Motivo del ajuste</Label><Textarea id="correction-reason" minLength={10} maxLength={500} required value={reason} onChange={e=>setReason(e.target.value)} disabled={busy}/></div>
        <label className="flex items-start gap-3 text-sm"><Checkbox checked={confirmed} onCheckedChange={value=>setConfirmed(value===true)} disabled={busy}/><span>Confirmo que corrijo un error de registro. No es una devolución. No se cancelarán tiquetes ni se liberarán sus cupos.</span></label>
        {error && <p role="alert" className="rounded-lg bg-destructive/10 p-3 text-sm text-destructive">{error}</p>}
        <div className="flex gap-2"><Button className="flex-1" type="button" variant="outline" onClick={onClose} disabled={busy}>Volver</Button><Button className="flex-1" type="submit" disabled={busy||!confirmed}>{busy?"Guardando…":"Confirmar corrección"}</Button></div>
      </form>
    </DialogContent>
  </Dialog>
}
