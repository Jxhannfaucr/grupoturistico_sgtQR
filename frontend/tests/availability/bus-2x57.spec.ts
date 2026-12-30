import { test, expect, type Page } from "@playwright/test"
import { mkdir } from "node:fs/promises"

async function geometry(page: Page) {
  const seats=page.getByRole("button",{name:/^\d+$/})
  await expect(seats).toHaveCount(57)
  const bus=await page.locator(".ss-bus-inner").boundingBox()
  expect(bus!.x).toBeGreaterThanOrEqual(0)
  expect(bus!.x+bus!.width).toBeLessThanOrEqual(page.viewportSize()!.width+1)
  const all=await seats.evaluateAll(nodes=>nodes.map(node=>{const b=node.getBoundingClientRect();return {n:Number(node.textContent!.trim()),x:b.x,y:b.y,w:b.width,h:b.height}}))
  expect(new Set(all.map(s=>s.n)).size).toBe(57)
  expect(all.slice(-5).map(s=>s.n)).toEqual([53,54,57,55,56])
  for(let row=0;row<13;row++){
    const group=all.slice(row*4,row*4+4)
    expect(group.map(s=>s.n)).toEqual([1,2,3,4].map(n=>n+row*4))
    expect(Math.max(...group.map(s=>s.y))-Math.min(...group.map(s=>s.y))).toBeLessThan(1)
    expect(group.map(s=>s.x)).toEqual(group.map(s=>s.x).sort((a,b)=>a-b))
  }
  const rear=all.slice(-5)
  expect(rear[2].x+rear[2].w/2).toBeCloseTo(bus!.x+bus!.width/2,0)
  for(const seat of all){expect(seat.x).toBeGreaterThanOrEqual(bus!.x);expect(seat.x+seat.w).toBeLessThanOrEqual(bus!.x+bus!.width+1)}
}

test("2x57: mapa administrativo completo también en 320 px",async({page},testInfo)=>{
  await page.addInitScript(()=>localStorage.setItem("access_token","sesion-simulada"))
  await page.route("**/api/**",route=>{
    const p=new URL(route.request().url()).pathname
    if(p.endsWith("/asientos-admin"))return route.fulfill({json:{total_asientos:57,tipo_plantilla:"2x57",estado_viaje:"activo",capacidad_comercial:{total:57,comprometidos:0,disponibles_venta:57},mapa:Array.from({length:57},(_,i)=>({numero:String(i+1),estado_asiento:"disponible",pasajero:null}))}})
    if(p==="/api/viajes/913")return route.fulfill({json:{id:913,nombre:"Vista previa 2x57",fecha_salida:"2027-03-01",precio:100}})
    return route.abort()
  })
  await page.goto("/admin/viajes/913")
  await geometry(page)
  if(testInfo.project.name==="chromium-desktop"){
    await mkdir("test-results/2x57-preview",{recursive:true})
    await page.locator(".ss-bus-inner").screenshot({path:"test-results/2x57-preview/bus-2x57.png"})
  }
  await page.setViewportSize({width:320,height:740})
  await geometry(page)
  for(const n of [53,54,57,55,56]){
    await page.getByRole("button",{name:String(n),exact:true}).click()
    await expect(page.getByText(`Asiento #${n}`,{exact:true})).toBeVisible()
    await page.getByRole("button",{name:"OK",exact:true}).click()
  }
})

test("2x57: pasajero selecciona y libera cada plaza trasera por separado",async({page})=>{
  let held:string[]=[];const selected:string[]=[]
  await page.route("**/api/**",route=>{
    const req=route.request(),p=new URL(req.url()).pathname
    if(req.method()==="GET"&&p==="/api/viajes/publico/913")return route.fulfill({json:{id:913,nombre:"Vista previa 2x57",fecha_salida:"2027-03-01T03:30:00",hora_salida:"03:30",precio:100,lugar_abordaje:"Punto simulado",total_asientos:57,tipo_plantilla:"2x57",asientos_ocupados:[],mis_asientos:held}})
    if(req.method()==="POST"&&p.endsWith("/bloquear-asiento")){
      const n=req.postDataJSON().numero_asiento;held.push(n);selected.push(n);return route.fulfill({json:{status:"success"}})
    }
    if(req.method()==="DELETE"&&p.endsWith("/liberar-asiento")){
      held=held.filter(n=>n!==req.postDataJSON().numero_asiento);return route.fulfill({json:{status:"success"}})
    }
    return route.abort()
  })
  await page.goto("/reservar/913-simulado")
  // Esperar la animación antes de comprobar posiciones físicas.
  await expect(page.getByRole("button",{name:"57",exact:true})).toBeVisible()
  await page.waitForTimeout(1000)
  await geometry(page)
  await page.setViewportSize({width:320,height:740})
  await geometry(page)
  for(const n of [53,54,57,55,56]){
    await page.getByRole("button",{name:String(n),exact:true}).click()
    if(n===53)await page.getByRole("button",{name:"Sí, apartar →"}).click()
    await expect.poll(()=>held.includes(String(n))).toBe(true)
  }
  expect(selected).toEqual(["53","54","57","55","56"])
  await page.getByRole("button",{name:"57",exact:true}).click()
  await expect.poll(()=>held).toEqual(["53","54","55","56"])
})
