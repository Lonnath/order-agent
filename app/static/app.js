"use strict";
/* Customer chat simulator. Uses comun.js ($, el, api, pesos, enlace, NOMBRES_ESTADO). */

const estado = {
  asesores: [],
  asesorId: null,
  convId: null,
  convEstado: "agente",
  ocupado: false,
  ultimoN: -1,      // index of the last history message already displayed
  secuencia: 0,     // invalidates periodic requests that became stale
};
const CHECKLIST = ["productos", "nombre del cliente", "teléfono", "dirección de entrega"];
const ESTADOS_CONV = {
  agente: { texto: "● en línea", clase: "" },
  escalada: { texto: "⏳ esperando a una persona", clase: "espera" },
  humano: { texto: "👤 te atiende una persona", clase: "humano" },
};
const iniciales = (n) => n.slice(0, 1).toUpperCase();

function asesorActual() {
  return estado.asesores.find((a) => a.id === estado.asesorId);
}

/* ---------- advisors ---------- */
function pintarAsesores() {
  const cont = $("#asesores");
  cont.replaceChildren();
  for (const a of estado.asesores) {
    const b = el("button", "asesor-btn");
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", String(a.id === estado.asesorId));
    b.title = a.tono;
    b.append(el("span", `avatar c-${a.id}`, iniciales(a.nombre)), el("span", "", a.nombre));
    b.addEventListener("click", () => cambiarAsesor(a.id));
    cont.append(b);
  }
  const act = asesorActual();
  if (act) {
    const av = $("#avatar-activo");
    av.className = `avatar grande c-${act.id}`;
    av.textContent = iniciales(act.nombre);
    $("#nombre-activo").textContent = act.nombre;
    $("#tono-activo").textContent = act.tono;
  }
}

async function cambiarAsesor(id) {
  if (id === estado.asesorId || estado.ocupado) return;
  estado.asesorId = id;
  pintarAsesores();
  if (estado.convId) {
    await api("PUT", `/api/conversaciones/${estado.convId}/asesor`, { asesor_id: id });
    const a = asesorActual();
    aviso(`${a.nombre} tomó la conversación · estilo: ${a.tono.toLowerCase()}`);
  }
}

function pintarEstadoConversacion(valor) {
  estado.convEstado = valor;
  const e = ESTADOS_CONV[valor] || ESTADOS_CONV.agente;
  const span = $("#estado-conv");
  span.textContent = e.texto;
  span.className = "en-linea " + e.clase;
}

/* ---------- messages ---------- */
function bajar() {
  const m = $("#mensajes");
  m.scrollTop = m.scrollHeight;
}

function aviso(texto) {
  $("#mensajes").append(el("div", "aviso-sistema", texto));
  bajar();
}

function mensajeCliente(texto) {
  const fila = el("div", "fila cliente");
  fila.append(el("div", "burbuja", texto));
  $("#mensajes").append(fila);
  bajar();
}

function mensajeAgente(texto, herramientas = [], asesorId = estado.asesorId) {
  const a = estado.asesores.find((x) => x.id === asesorId) || { id: "", nombre: "Agente" };
  const fila = el("div", "fila agente");
  const cuerpo = el("div");
  cuerpo.append(el("p", "meta", a.nombre), el("div", "burbuja", texto));

  if (herramientas.length) {
    const chips = el("div", "herramientas");
    for (const h of herramientas) {
      chips.append(el("span", h.resultado.ok ? "chip" : "chip error", "⚙ " + h.nombre));
    }
    cuerpo.append(chips);
  }
  for (const h of herramientas.filter((x) => x.nombre === "buscar_en_google" && x.resultado.ok)) {
    const g = el("div", "google");
    g.append(el("strong", "", "Consulta en Google"), el("div", "", h.resultado.mensaje));
    for (const f of h.resultado.fuentes || []) g.append(enlace(f.url, "↗ " + (f.titulo || f.url)));
    cuerpo.append(g);
  }
  for (const h of herramientas.filter((x) => x.resultado.link_pago)) {
    const b = enlace(h.resultado.link_pago, "Pagar ahora (checkout simulado) ↗");
    b.className = "boton-pago";
    cuerpo.append(b);
  }
  fila.append(el("div", `avatar c-${a.id}`, iniciales(a.nombre)), cuerpo);
  $("#mensajes").append(fila);
  bajar();
}

/** Messages that do not come from the agent's turn: notices from the system or a team member. */
function mensajeExterno(m) {
  const humano = m.autor === "humano";
  const fila = el("div", "fila agente " + (humano ? "de-humano" : "de-sistema"));
  const cuerpo = el("div");
  cuerpo.append(el("p", "meta", humano ? "Equipo de la tienda" : "Aviso de la tienda"), el("div", "burbuja", m.content));
  fila.append(el("div", "avatar " + (humano ? "c-humano" : "c-sistema"), humano ? "👤" : "🔔"), cuerpo);
  $("#mensajes").append(fila);
  bajar();
}

function indicadorEscribiendo() {
  const fila = el("div", "fila agente");
  const b = el("div", "burbuja escribiendo");
  b.append(el("span"), el("span"), el("span"));
  fila.append(b);
  $("#mensajes").append(fila);
  bajar();
  return fila;
}

/* ---------- order ---------- */
function pintarPedido(p) {
  $("#pedido-id").textContent = "#" + p.id;
  $("#pedido-estado").replaceWith(Object.assign(etiquetaEstado(p.estado), { id: "pedido-estado" }));

  const ul = $("#lineas");
  ul.replaceChildren();
  if (!p.lineas.length) ul.append(el("li", "vacio", "El carrito está vacío por ahora"));
  for (const l of p.lineas) {
    const li = el("li");
    const izq = el("span");
    izq.append(el("span", "cant", `${l.cantidad}×`), document.createTextNode(l.nombre));
    li.append(izq, el("span", "", pesos(l.subtotal)));
    ul.append(li);
  }
  $("#total").textContent = pesos(p.total);
  $("#cli-nombre").textContent = p.cliente.nombre || "—";
  $("#cli-telefono").textContent = p.cliente.telefono || "—";
  $("#ent-direccion").textContent = p.entrega?.direccion || "—";
  $("#ent-ciudad").textContent = p.entrega?.ciudad || "—";
  $("#entrega-tipo").textContent = p.entrega
    ? (p.entrega.tipo === "local" ? "Repartidor local" : "Transportadora")
    : "";
  const d = p.despacho;
  $("#ent-programada").textContent = d ? `${d.fecha} · ${d.franja} · ${d.responsable}` : "—";
  $("#ent-guia").textContent = d?.guia || "—";

  const pago = $("#pago");
  pago.replaceChildren();
  if (!p.pago) {
    pago.append(el("p", "suave", p.estado === "borrador" ? "Se genera al confirmar el pedido." : "Sin link de pago."));
  } else {
    const fila = el("div", "pago-fila");
    fila.append(el("span", "pago-estado " + p.pago.estado, p.pago.estado), el("span", "mono", p.pago.referencia));
    pago.append(fila);
    if (p.pago.estado === "pendiente") {
      const b = enlace(p.pago.url, `Pagar ${pesos(p.pago.monto)} ↗`);
      b.className = "boton-pago";
      pago.append(b);
    }
  }

  const check = $("#checklist");
  check.replaceChildren();
  for (const item of CHECKLIST) {
    check.append(el("li", p.faltantes.includes(item) ? "" : "hecho", item[0].toUpperCase() + item.slice(1)));
  }
  $("#bloque-checklist").hidden = p.estado !== "borrador";
}

/* ---------- flow ---------- */
async function nuevaConversacion() {
  const c = await api("POST", "/api/conversaciones", { asesor_id: estado.asesorId });
  estado.convId = c.id;
  estado.ultimoN = c.ultimo_n;
  estado.secuencia++;
  $("#mensajes").replaceChildren();
  mensajeAgente(c.saludo, [], c.asesor_id);
  pintarPedido(c.pedido);
  pintarEstadoConversacion(c.estado);
}

async function enviar(texto) {
  if (estado.ocupado || !texto.trim()) return;
  estado.ocupado = true;
  estado.secuencia++;
  $("#enviar").disabled = true;
  mensajeCliente(texto);
  const escribiendo = estado.convEstado === "agente" ? indicadorEscribiendo() : null;
  try {
    const r = await api("POST", `/api/conversaciones/${estado.convId}/mensajes`, { texto });
    escribiendo?.remove();
    if (r.respuesta) mensajeAgente(r.respuesta, r.herramientas, r.asesor_id);
    estado.ultimoN = r.ultimo_n;
    pintarPedido(r.pedido);
    if (r.estado !== estado.convEstado && r.estado === "escalada") aviso("Conversación pasada a una persona del equipo");
    pintarEstadoConversacion(r.estado);
  } catch (e) {
    escribiendo?.remove();
    aviso("No se pudo responder: " + e.message);
  } finally {
    estado.ocupado = false;
    $("#enviar").disabled = false;
    $("#texto").focus();
  }
}

/** Fetches what arrived outside the turn: confirmed payments, delivery notices and team replies. */
async function sincronizar() {
  if (!estado.convId || estado.ocupado || document.hidden) return;
  const secuencia = estado.secuencia;
  const convId = estado.convId;
  try {
    const r = await api("GET", `/api/conversaciones/${convId}?desde=${estado.ultimoN + 1}`);
    if (secuencia !== estado.secuencia || convId !== estado.convId) return; // arrived late
    for (const m of r.mensajes) {
      if (m.n > estado.ultimoN && m.role === "assistant") mensajeExterno(m);
    }
    estado.ultimoN = Math.max(estado.ultimoN, r.ultimo_n);
    pintarPedido(r.pedido);
    pintarEstadoConversacion(r.estado);
  } catch {
    /* offline: retried on the next cycle */
  }
}

async function iniciar() {
  const [salud, asesores] = await Promise.all([api("GET", "/api/salud"), api("GET", "/api/asesores")]);
  for (const [id, etiqueta, valor, simulado] of [
    ["#badge-llm", "LLM", salud.llm, "fake"],
    ["#badge-busqueda", "Búsqueda", salud.busqueda, "fake"],
    ["#badge-pasarela", "Pagos", salud.pasarela, "simulada"],
  ]) {
    const b = $(id);
    b.textContent = `${etiqueta}: ${valor}`;
    b.classList.toggle("real", valor !== simulado);
  }

  estado.asesores = asesores;
  estado.asesorId = asesores[0]?.id;
  pintarAsesores();
  await nuevaConversacion();
  setInterval(sincronizar, 3000);
}

$("#form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const input = $("#texto");
  const texto = input.value;
  input.value = "";
  enviar(texto);
});
$("#sugerencias").addEventListener("click", (ev) => {
  if (ev.target.tagName === "BUTTON") enviar(ev.target.textContent);
});
$("#nueva").addEventListener("click", () => nuevaConversacion());

iniciar().catch((e) => aviso("No se pudo iniciar: " + e.message));
