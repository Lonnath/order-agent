"use strict";
/* Team panel. Uses comun.js ($, el, api, pesos, etiquetaEstado, fechaHora, NOMBRES_ESTADO). */

const panel = {
  seccion: "pedidos",          // pedidos | conversaciones
  filtro: "pagado",            // state filtered in the current section ("" = all)
  seleccion: null,             // id of the open order or conversation
  ultimoDetalle: null,         // data of the already rendered detail (to avoid re-rendering if unchanged)
  repartidores: { repartidores: [], transportadoras: [] },
  asesores: {},                // id → { nombre, genero } (for "Con la agente: Camila")
  permisos: new Set(),         // permissions of the session's role (the server checks them again)
};

const FILTROS = {
  pedidos: [["pagado", "Por agendar"], ["agendado", "Agendados"], ["en_camino", "En camino"],
            ["pendiente_pago", "Pendientes de pago"], ["entregado", "Entregados"], ["cancelado", "Cancelados"], ["", "Todos"]],
  conversaciones: [["escalada", "Esperando persona"], ["humano", "Atendidas"], ["agente", "Con el agente"], ["", "Todas"]],
};
const ESTADOS_CONV = { agente: "Con el agente", escalada: "Esperando persona", humano: "Atendida por persona" };

/**
 * Label for a conversation's state. With the agent, it shows which advisor is handling it, with their
 * color and the article matching the gender declared in asesores.json ("Con la agente: Camila",
 * "Con el agente: Andrés"); if not declared, "el agente".
 */
function etiquetaConversacion(c) {
  if (c.estado === "agente" && c.asesor_id) {
    const a = panel.asesores[c.asesor_id] || { nombre: c.asesor_id, genero: "" };
    const articulo = a.genero === "femenino" ? "la" : "el";
    return el("span", `estado conv-agente asesor asesor-${c.asesor_id}`, `Con ${articulo} agente: ${a.nombre}`);
  }
  return el("span", "estado conv-" + c.estado, ESTADOS_CONV[c.estado]);
}
const FRANJAS = ["Mañana (8–12)", "Tarde (14–18)"];

/* ---------- utilities ---------- */
const NOMBRES_ROL = { administrador: "Administrador", logistica: "Logística", atencion: "Atención" };
const puede = (permiso) => panel.permisos.has(permiso);

let temporizadorToast;
function toast(texto, error = false) {
  const t = $("#toast");
  t.textContent = texto;
  t.className = "toast" + (error ? " error" : "");
  t.hidden = false;
  clearTimeout(temporizadorToast);
  temporizadorToast = setTimeout(() => (t.hidden = true), 3500);
}

async function accion(fn, exito) {
  try {
    await fn();
    if (exito) toast(exito);
    await refrescar();
  } catch (e) {
    if (e.status === 401) return mostrarAcceso(e.message);
    toast(e.message, true);
  }
}

function fila(etiqueta, valor) {
  const f = el("div", "dato");
  f.append(el("span", "suave", etiqueta), el("span", "", valor || "—"));
  return f;
}

function bloque(titulo, ...hijos) {
  const b = el("div", "bloque");
  b.append(el("h3", "", titulo), ...hijos);
  return b;
}

function hoyISO() {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

/* ---------- tabs and filters ---------- */
/** Switches section. With `id`, opens that item and shows all states so it appears in the list. */
function cambiarSeccion(seccion, id = null) {
  panel.seccion = seccion;
  panel.filtro = id ? "" : FILTROS[seccion][0][0];
  panel.seleccion = id;
  panel.ultimoDetalle = null;
  $("#tab-pedidos").setAttribute("aria-selected", String(seccion === "pedidos"));
  $("#tab-conversaciones").setAttribute("aria-selected", String(seccion === "conversaciones"));
  $("#detalle").replaceChildren(el("p", "suave centro", "Elige un pedido o una conversación de la lista para ver el detalle."));
  pintarFiltros();
  refrescar();
}

/** Avoids re-rendering the detail (and wiping half-filled forms) if the data did not change. */
function detalleSinCambios(datos) {
  const firma = JSON.stringify(datos);
  if (firma === panel.ultimoDetalle) return true;
  panel.ultimoDetalle = firma;
  return false;
}

function pintarFiltros() {
  const cont = $("#filtros");
  cont.replaceChildren();
  for (const [valor, texto] of FILTROS[panel.seccion]) {
    const b = el("button", "filtro", texto);
    b.type = "button";
    b.setAttribute("aria-pressed", String(valor === panel.filtro));
    b.addEventListener("click", () => {
      panel.filtro = valor;
      pintarFiltros();
      refrescar();
    });
    cont.append(b);
  }
  // In "En camino": printable route sheet for couriers and shipping carriers
  if (panel.seccion === "pedidos" && panel.filtro === "en_camino") {
    const imprimir = el("button", "btn-sec btn-imprimir", "Imprimir hoja de ruta");
    imprimir.type = "button";
    imprimir.addEventListener("click", () => imprimirHojaDeRuta(imprimir));
    cont.append(imprimir);
  }
}

/* ---------- printing: route sheet for orders out for delivery ---------- */
/** Fetches the detail of each order out for delivery, builds the sheet (grouped by assignee) and opens the print dialog. */
async function imprimirHojaDeRuta(boton) {
  boton.disabled = true;
  const textoOriginal = boton.textContent;
  boton.textContent = "Preparando…";
  try {
    const filas = await api("GET", "/api/panel/pedidos?estado=en_camino");
    if (!filas.length) return toast("No hay pedidos en camino para imprimir.");
    const pedidos = await Promise.all(filas.map((f) => api("GET", `/api/panel/pedidos/${f.id}`)));
    pintarHojaDeRuta(pedidos);
    window.print();
  } catch (e) {
    if (e.status === 401) return mostrarAcceso(e.message);
    toast("No se pudo preparar la impresión: " + e.message, true);
  } finally {
    boton.disabled = false;
    boton.textContent = textoOriginal;
  }
}

function pintarHojaDeRuta(pedidos) {
  const hoja = $("#impresion");
  hoja.replaceChildren();

  const cab = el("header", "imp-cabecera");
  const titulos = el("div");
  titulos.append(el("h1", "", "Hoja de ruta · pedidos en camino"),
    el("p", "", `Impresa el ${fechaHora(new Date().toISOString())} por ${$("#quien").textContent}`));
  cab.append(titulos, el("p", "imp-conteo", `${pedidos.length} ${pedidos.length === 1 ? "pedido" : "pedidos"}`));
  hoja.append(cab);

  // Group by assignee (courier or shipping carrier): each one takes their part
  const grupos = new Map();
  for (const p of pedidos) {
    const quien = p.despacho?.responsable || "Sin responsable asignado";
    if (!grupos.has(quien)) grupos.set(quien, []);
    grupos.get(quien).push(p);
  }

  for (const [responsable, lista] of grupos) {
    const seccion = el("section", "imp-grupo");
    const tipo = lista[0].entrega?.tipo === "local" ? "Repartidor" : "Transportadora";
    seccion.append(el("h2", "", `${tipo}: ${responsable} · ${lista.length} ${lista.length === 1 ? "entrega" : "entregas"}`));

    for (const p of lista) {
      const art = el("article", "imp-pedido");
      const arriba = el("div", "imp-arriba");
      arriba.append(el("strong", "", `Pedido #${p.id}`),
        el("span", "", p.despacho ? `${p.despacho.fecha} · ${p.despacho.franja}` : ""),
        el("span", "", p.despacho?.guia ? `Guía ${p.despacho.guia}` : ""));
      art.append(arriba);

      const datos = el("dl", "imp-datos");
      for (const [k, v] of [
        ["Cliente", p.cliente.nombre], ["Teléfono", p.cliente.telefono],
        ["Dirección", p.entrega?.direccion], ["Ciudad", p.entrega?.ciudad],
      ]) datos.append(el("dt", "", k), el("dd", "", v || "—"));
      art.append(datos);

      const productos = el("ul", "imp-productos");
      for (const l of p.lineas) productos.append(el("li", "", `${l.cantidad} × ${l.nombre}`));
      art.append(productos);

      const pie = el("div", "imp-pie");
      pie.append(el("span", "", `Total ${pesos(p.total)} · ${p.pago?.estado === "aprobado" ? "PAGADO, no cobrar" : "revisar pago"}`),
        el("span", "imp-firma", "Recibí conforme: ______________________   Fecha y hora: __________"));
      art.append(pie);
      seccion.append(art);
    }
    hoja.append(seccion);
  }
}

/* ---------- listings ---------- */
async function refrescar() {
  const resumen = await api("GET", "/api/panel/resumen").catch(() => null);
  if (resumen) {
    const c = $("#contador-escaladas");
    c.textContent = resumen.conversaciones_escaladas;
    c.hidden = !resumen.conversaciones_escaladas;
  }
  const consulta = panel.filtro ? `?estado=${panel.filtro}` : "";
  try {
    if (panel.seccion === "pedidos") {
      pintarPedidos(await api("GET", "/api/panel/pedidos" + consulta));
      if (panel.seleccion) await abrirPedido(panel.seleccion, false);
    } else {
      pintarConversaciones(await api("GET", "/api/panel/conversaciones" + consulta));
      if (panel.seleccion) await abrirConversacion(panel.seleccion, false);
    }
  } catch (e) {
    if (e.status === 401) return mostrarAcceso(e.message);
    toast("No se pudo actualizar: " + e.message, true);
  }
}

function elementoLista(id, onClick, ...hijos) {
  const b = el("button", "item" + (id === panel.seleccion ? " activo" : ""));
  b.type = "button";
  b.dataset.id = id;
  b.append(...hijos);
  b.addEventListener("click", onClick);
  return b;
}

function pintarPedidos(filas) {
  const cont = $("#listado");
  cont.replaceChildren();
  if (!filas.length) cont.append(el("p", "suave centro", "Ningún pedido en este estado por ahora."));
  for (const p of filas) {
    const arriba = el("div", "item-arriba");
    arriba.append(el("strong", "", `#${p.id} · ${p.cliente || "Sin nombre"}`), etiquetaEstado(p.estado));
    const abajo = el("div", "item-abajo suave");
    const donde = p.ciudad ? `${p.ciudad} (${p.tipo_entrega === "local" ? "repartidor" : "transportadora"})` : "sin dirección";
    abajo.textContent = `${pesos(p.total)} · ${donde}${p.fecha_entrega ? " · entrega " + p.fecha_entrega : ""}`;
    cont.append(elementoLista(p.id, () => abrirPedido(p.id), arriba, abajo));
  }
}

function pintarConversaciones(filas) {
  const cont = $("#listado");
  cont.replaceChildren();
  if (!filas.length) cont.append(el("p", "suave centro", "Nadie está esperando en este estado. Buena señal."));
  for (const c of filas) {
    const arriba = el("div", "item-arriba");
    arriba.append(el("strong", "", c.cliente || `Conversación ${c.id}`), etiquetaConversacion(c));
    const abajo = el("div", "item-abajo suave");
    abajo.textContent = c.motivo_escalamiento || c.ultimo_mensaje || "Sin mensajes del cliente";
    cont.append(elementoLista(c.id, () => abrirConversacion(c.id), arriba, abajo));
  }
}

/* ---------- order detail ---------- */
async function abrirPedido(id, desdeLista = true) {
  panel.seleccion = id;
  if (desdeLista) {
    panel.ultimoDetalle = null;
    document.querySelectorAll(".item").forEach((b) => b.classList.toggle("activo", b.dataset.id === id));
  }
  const p = await api("GET", `/api/panel/pedidos/${id}`);
  if (panel.seleccion !== id || detalleSinCambios(p)) return;
  const d = $("#detalle");
  d.replaceChildren();

  const cab = el("div", "detalle-cabecera");
  cab.append(el("h2", "", `Pedido #${p.id}`), etiquetaEstado(p.estado));
  d.append(cab);

  const lineas = el("ul", "lineas");
  for (const l of p.lineas) {
    const li = el("li");
    li.append(el("span", "", `${l.cantidad}× ${l.nombre}`), el("span", "", pesos(l.subtotal)));
    lineas.append(li);
  }
  const total = el("div", "total");
  total.append(el("span", "", "Total"), el("strong", "", pesos(p.total)));
  d.append(bloque("Productos", lineas, total));

  const rejilla = el("div", "rejilla");
  rejilla.append(
    bloque("Cliente", fila("Nombre", p.cliente.nombre), fila("Teléfono", p.cliente.telefono)),
    bloque("Entrega",
      fila("Dirección", p.entrega?.direccion), fila("Ciudad", p.entrega?.ciudad),
      fila("Tipo", p.entrega ? (p.entrega.tipo === "local" ? "Repartidor propio" : "Transportadora") : null),
      fila("Programada", p.despacho ? `${p.despacho.fecha} · ${p.despacho.franja}` : null),
      fila("Responsable", p.despacho?.responsable), fila("Guía", p.despacho?.guia)),
    bloque("Pago", fila("Estado", p.pago?.estado), fila("Referencia", p.pago?.referencia), fila("Monto", p.pago ? pesos(p.pago.monto) : null)),
  );
  d.append(rejilla);

  d.append(bloque("Acciones", ...accionesPedido(p)));

  const hist = el("ol", "linea-tiempo");
  for (const h of p.historial) {
    const li = el("li");
    li.append(el("strong", "", NOMBRES_ESTADO[h.estado]), el("span", "suave", ` · ${fechaHora(h.momento)} · ${h.nota}`));
    hist.append(li);
  }
  if (!p.historial.length) hist.append(el("li", "suave", "Sin cambios todavía."));
  d.append(bloque("Historial", hist));

  const ver = el("button", "btn-sec", "Ver conversación del cliente");
  ver.type = "button";
  ver.addEventListener("click", () => cambiarSeccion("conversaciones", p.conversacion.id));
  d.append(ver, bloqueAuditoria(p.auditoria));
}

function accionesPedido(p) {
  const acciones = [];
  const ruta = (a) => `/api/panel/pedidos/${p.id}/${a}`;

  if (puede("entregas") && (p.estado === "pagado" || p.estado === "agendado")) {
    const f = el("form", "formulario");
    const fecha = Object.assign(el("input"), { type: "date", required: true, min: hoyISO(), value: p.despacho?.fecha || hoyISO() });
    const franja = el("select");
    for (const x of FRANJAS) franja.append(Object.assign(el("option", "", x), { value: x, selected: p.despacho?.franja === x }));
    const responsable = el("select");
    const opciones = p.entrega?.tipo === "local"
      ? panel.repartidores.repartidores.map((r) => r.nombre)
      : panel.repartidores.transportadoras;
    for (const x of opciones) responsable.append(Object.assign(el("option", "", x), { value: x, selected: p.despacho?.responsable === x }));
    const boton = Object.assign(el("button", "btn-pri", p.estado === "agendado" ? "Reprogramar" : "Agendar entrega"), { type: "submit" });
    f.append(etiquetado("Fecha", fecha), etiquetado("Franja", franja),
      etiquetado(p.entrega?.tipo === "local" ? "Repartidor" : "Transportadora", responsable), boton);
    f.addEventListener("submit", (ev) => {
      ev.preventDefault();
      accion(() => api("POST", ruta("agendar"), {
        fecha: fecha.value, franja: franja.value, responsable: responsable.value,
      }), "Entrega agendada y cliente avisado");
    });
    acciones.push(f);
  }

  if (puede("entregas") && p.estado === "agendado") {
    const f = el("form", "formulario");
    const nacional = p.entrega?.tipo === "nacional";
    const guia = Object.assign(el("input"), { type: "text", maxLength: 60, required: nacional, placeholder: nacional ? "Número de guía" : "Opcional" });
    f.append(etiquetado("Guía", guia), Object.assign(el("button", "btn-pri", "Marcar en camino"), { type: "submit" }));
    f.addEventListener("submit", (ev) => {
      ev.preventDefault();
      accion(() => api("POST", ruta("despachar"), { guia: guia.value || null }), "Pedido en camino");
    });
    acciones.push(f);
  }

  if (puede("entregas") && p.estado === "en_camino") {
    const b = el("button", "btn-pri", "Marcar entregado");
    b.type = "button";
    b.addEventListener("click", () => accion(() => api("POST", ruta("entregar")), "Pedido entregado"));
    acciones.push(b);
  }

  const pagado = ["pagado", "agendado"].includes(p.estado);
  if (puede(pagado ? "cancelar_pagados" : "cancelar") && ["borrador", "pendiente_pago", "pagado", "agendado"].includes(p.estado)) {
    const f = el("form", "formulario peligro");
    const motivo = Object.assign(el("input"), { type: "text", required: true, maxLength: 300, placeholder: "Motivo" });
    f.append(etiquetado("Cancelar", motivo), Object.assign(el("button", "btn-peligro", "Cancelar pedido"), { type: "submit" }));
    f.addEventListener("submit", (ev) => {
      ev.preventDefault();
      if (!confirm(`¿Cancelar el pedido #${p.id}?` + (pagado ? " Ya está pagado: habrá que reembolsar." : ""))) return;
      accion(() => api("POST", ruta("cancelar"), { motivo: motivo.value }), "Pedido cancelado");
    });
    acciones.push(f);
  }

  if (!acciones.length) acciones.push(el("p", "suave", "No hay acciones disponibles en este estado para tu rol."));
  return acciones;
}

function etiquetado(texto, control) {
  const l = el("label", "campo");
  l.append(el("span", "", texto), control);
  return l;
}

function bloqueAuditoria(eventos) {
  const det = el("details", "auditoria");
  det.append(el("summary", "", `Auditoría (${eventos.length})`));
  const ol = el("ol");
  for (const e of eventos) {
    const li = el("li");
    li.append(el("span", "mono", fechaHora(e.momento)), el("span", "", " · " + textoAuditoria(e)));
    ol.append(li);
  }
  if (!eventos.length) ol.append(el("li", "suave", "Todavía no hay nada registrado."));
  det.append(ol);
  return det;
}

/* ---------- audit log in plain language ---------- */
// Each event is told as a sentence (who did what) instead of showing the raw object.
const ACCIONES_PEDIDO = {
  agendar: "agendó la entrega", despachar: "marcó el pedido en camino",
  entregar: "marcó el pedido como entregado", cancelar: "canceló el pedido",
};
const AUTORES = { sistema: "La tienda", humano: "El equipo", agente: "El agente" };
const recortar = (t, n = 140) => (t && t.length > n ? t.slice(0, n - 1) + "…" : t || "");
const nombreEstado = (e) => (NOMBRES_ESTADO[e] || e || "").toLowerCase();

function textoHerramienta(d) {
  const a = d.argumentos || {};
  const frases = {
    ver_catalogo: () => "consultó el catálogo",
    agregar_producto: () => `agregó ${a.cantidad || 1} × ${a.producto} al pedido`,
    quitar_producto: () => `quitó ${a.cantidad ? a.cantidad + " × " : ""}${a.producto} del pedido`,
    definir_cliente: () => "registró los datos del cliente" + ([a.nombre, a.telefono].filter(Boolean).length ? ` (${[a.nombre, a.telefono].filter(Boolean).join(", ")})` : ""),
    definir_entrega: () => `registró la entrega en ${a.direccion}, ${a.ciudad}`,
    buscar_en_google: () => `buscó en Google «${a.consulta}»`,
    resumen_pedido: () => "le mostró al cliente el resumen del pedido",
    confirmar_pedido: () => "confirmó el pedido",
    link_de_pago: () => "generó el link de pago",
    estado_pedido: () => "consultó el estado del pedido",
    cancelar_pedido: () => "canceló el pedido" + (a.motivo ? ` (motivo: ${a.motivo})` : ""),
    escalar_a_humano: () => "pasó la conversación a una persona" + (a.motivo ? ` (motivo: ${a.motivo})` : ""),
  };
  const accion = (frases[d.nombre] || (() => `usó la herramienta ${d.nombre}`))();
  if (d.ok === false) return `El agente intentó: ${accion}, pero no se pudo: ${recortar(d.mensaje || d.error)}.`;
  return `El agente ${accion}.`;
}

function textoPago(d) {
  const monto = d.monto != null ? ` de ${pesos(d.monto)}` : "";
  const ref = d.referencia ? ` (referencia ${d.referencia}${d.transaccion_id ? ", transacción " + d.transaccion_id : ""})` : "";
  switch (d.resultado) {
    case "aprobado": return `La pasarela confirmó el pago${monto}${ref}. Se verificó la firma y se volvió a consultar la transacción.`;
    case "rechazado": return `La pasarela informó un pago rechazado${monto}${ref}.`;
    case "inconsistente": return `Llegó un pago que no cuadra${monto}${ref}: ${recortar(d.error)}. Se pasó a revisión de una persona.`;
    case "firma_invalida": return "Se rechazó un aviso de pago porque la firma no era válida (posible intento de suplantación).";
    case "pedido_desconocido": return `Llegó un pago para una referencia que no existe (${d.referencia}).`;
    default: return `Evento de pago: ${d.resultado || "sin detalle"}.`;
  }
}

function textoAuditoria(e) {
  const d = e.detalle || {};
  switch (e.tipo) {
    case "herramienta": return textoHerramienta(d);
    case "escalamiento": return `La conversación quedó esperando a una persona. Motivo: ${recortar(d.motivo) || "sin motivo"}.`;
    case "pago": return textoPago(d);
    case "aviso": {
      const quien = d.operador ? `${d.operador} (equipo)` : AUTORES[d.autor] || "La tienda";
      return `${quien} le escribió al cliente: «${recortar(d.texto)}»`;
    }
    case "aviso_no_enviado":
      return `No se pudo escribir al cliente porque la ventana de 24 h está cerrada. Mensaje pendiente: «${recortar(d.texto)}»`;
    case "estado_pedido": {
      let extra = "";
      if (d.accion === "agendar") extra = ` para el ${d.fecha} (${d.franja}) con ${d.responsable}`;
      if (d.accion === "despachar" && d.guia) extra = ` con la guía ${d.guia}`;
      if (d.accion === "cancelar" && d.motivo) extra = `. Motivo: ${d.motivo}`;
      return `${d.operador || "Alguien del equipo"} ${ACCIONES_PEDIDO[d.accion] || d.accion}${extra} (de «${nombreEstado(d.de)}» a «${nombreEstado(d.a)}»).`;
    }
    case "conversacion":
      return d.accion === "tomar"
        ? `${d.operador} tomó la conversación; el agente deja de responder.`
        : `${d.operador} devolvió la conversación al agente.`;
    case "acceso": return `${d.operador || d.usuario} entró al panel (usuario ${d.usuario}).`;
    case "acceso_fallido": return `Intento fallido de entrar al panel con el usuario «${d.usuario}».`;
    case "cuenta": {
      const acciones = { crear: "se creó o actualizó", cambiar_rol: "cambió de rol", desactivar: "se desactivó" };
      return `La cuenta ${d.usuario} ${acciones[d.accion] || d.accion} (rol ${NOMBRES_ROL[d.rol] || d.rol}${d.activo === false ? ", inactiva" : ""}).`;
    }
    default: {
      // New type without its own sentence: described with its data, without showing the raw object
      const partes = Object.entries(d).filter(([, v]) => v != null && typeof v !== "object").map(([k, v]) => `${k}: ${v}`);
      return `${e.tipo.replace(/_/g, " ")}${partes.length ? " — " + partes.join(", ") : ""}.`;
    }
  }
}

/* ---------- conversation detail ---------- */
async function abrirConversacion(id, desdeLista = true) {
  panel.seleccion = id;
  if (desdeLista) {
    panel.ultimoDetalle = null;
    document.querySelectorAll(".item").forEach((b) => b.classList.toggle("activo", b.dataset.id === id));
  }
  const c = await api("GET", `/api/panel/conversaciones/${id}`);
  if (panel.seleccion !== id || detalleSinCambios(c)) return;
  const d = $("#detalle");
  const borrador = d.querySelector("textarea")?.value || "";  // keep what was being typed
  d.replaceChildren();

  const cab = el("div", "detalle-cabecera");
  cab.append(el("h2", "", c.cliente || `Conversación ${c.id}`), etiquetaConversacion(c));
  d.append(cab);
  if (c.motivo_escalamiento) d.append(el("p", "motivo", "Motivo: " + c.motivo_escalamiento));
  d.append(el("p", c.ventana_abierta ? "ventana abierta" : "ventana cerrada",
    c.ventana_abierta
      ? "Ventana de 24 h abierta: se le puede escribir al cliente."
      : "Ventana de 24 h cerrada: Messenger no permite responder normalmente."));

  const hilo = el("div", "hilo");
  for (const m of c.mensajes) {
    const clase = m.role === "user" ? "cliente" : m.autor;
    const quien = { cliente: "Cliente", agente: "Agente", sistema: "Aviso", humano: "Equipo" }[clase] || clase;
    const msg = el("div", "msg " + clase);
    msg.append(el("span", "meta", quien), el("div", "", m.content));
    hilo.append(msg);
  }
  d.append(hilo);

  const acciones = el("div", "acciones-conv");
  if (puede("conversaciones") && c.estado === "escalada") {
    const b = el("button", "btn-pri", "Tomar conversación");
    b.type = "button";
    b.addEventListener("click", () => accion(() => api("POST", `/api/panel/conversaciones/${id}/tomar`), "Conversación tomada"));
    acciones.append(b);
  }
  if (puede("conversaciones") && c.estado !== "agente") {
    const b = el("button", "btn-sec", "Devolver al agente");
    b.type = "button";
    b.addEventListener("click", () => accion(() => api("POST", `/api/panel/conversaciones/${id}/devolver`), "El agente retoma la conversación"));
    acciones.append(b);
  }
  d.append(acciones);

  const f = el("form", "responder");
  const texto = Object.assign(el("textarea"), { rows: 3, maxLength: 2000, required: true, value: borrador, placeholder: "Responder al cliente como persona del equipo…" });
  const enviar = Object.assign(el("button", "btn-pri", "Enviar"), { type: "submit", disabled: !c.ventana_abierta });
  f.append(texto, enviar);
  f.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const valor = texto.value;
    accion(async () => {
      await api("POST", `/api/panel/conversaciones/${id}/responder`, { texto: valor });
      texto.value = "";
      texto.blur();
    }, "Mensaje enviado");
  });
  if (puede("conversaciones")) d.append(f);

  const ver = el("button", "btn-sec", `Ver pedido #${c.pedido.id}`);
  ver.type = "button";
  ver.disabled = !c.pedido.lineas.length;
  ver.addEventListener("click", () => cambiarSeccion("pedidos", c.pedido.id));
  d.append(ver, bloqueAuditoria(c.auditoria));
}

/* ---------- session ---------- */
// The session cookie is HttpOnly: JS cannot see it. It only knows whether there is a session by asking /api/panel/sesion.
let temporizadorRefresco = null;

function mostrarAcceso(mensaje) {
  clearInterval(temporizadorRefresco);
  temporizadorRefresco = null;
  for (const id of ["#principal", "#pestanas", "#quien", "#salir"]) $(id).hidden = true;
  $("#acceso").hidden = false;
  const error = $("#error-acceso");
  error.textContent = mensaje || "";
  error.hidden = !mensaje;
  $("#clave").value = "";
  $(($("#usuario").value ? "#clave" : "#usuario")).focus();
}

function entrarAlPanel(operador) {
  $("#acceso").hidden = true;
  for (const id of ["#principal", "#pestanas", "#quien", "#salir"]) $(id).hidden = false;
  panel.permisos = new Set(operador.permisos);
  $("#quien").textContent = `${operador.nombre} · ${NOMBRES_ROL[operador.rol] || operador.rol}`;
  $("#quien").title = "Usuario: " + operador.usuario;
  api("GET", "/api/panel/repartidores").then((r) => (panel.repartidores = r)).catch(() => {});
  // Advisor names; when they arrive the list is re-rendered to show "Con el agente: <nombre>"
  api("GET", "/api/asesores")
    .then((lista) => {
      panel.asesores = Object.fromEntries(lista.map((a) => [a.id, { nombre: a.nombre, genero: a.genero }]));
      refrescar();
    })
    .catch(() => {});
  cambiarSeccion(panel.seccion);
  if (!temporizadorRefresco) {
    temporizadorRefresco = setInterval(() => { if (!document.hidden) refrescar(); }, 5000);
  }
}

$("#form-acceso").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const boton = ev.submitter || $("#form-acceso button");
  boton.disabled = true;
  try {
    entrarAlPanel(await api("POST", "/api/panel/sesion", { usuario: $("#usuario").value.trim(), clave: $("#clave").value }));
  } catch (e) {
    mostrarAcceso(e.message);
  } finally {
    boton.disabled = false;
  }
});

$("#salir").addEventListener("click", async () => {
  await api("DELETE", "/api/panel/sesion").catch(() => {});
  mostrarAcceso();
});

/* ---------- startup ---------- */
$("#tab-pedidos").addEventListener("click", () => cambiarSeccion("pedidos"));
$("#tab-conversaciones").addEventListener("click", () => cambiarSeccion("conversaciones"));

api("GET", "/api/panel/sesion").then(entrarAlPanel).catch(() => mostrarAcceso());
