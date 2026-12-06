"use strict";
/* Utilities shared by the chat, the panel and the simulated checkout.
   Rule: text is ALWAYS inserted with textContent (never innerHTML with data). */

const $ = (sel, raiz = document) => raiz.querySelector(sel);

const pesos = (v) => "$" + Number(v || 0).toLocaleString("es-CO");

const NOMBRES_ESTADO = {
  borrador: "Borrador",
  pendiente_pago: "Pendiente de pago",
  pagado: "Pagado",
  agendado: "Agendado",
  en_camino: "En camino",
  entregado: "Entregado",
  cancelado: "Cancelado",
};

async function api(metodo, ruta, cuerpo) {
  const r = await fetch(ruta, {
    method: metodo,
    headers: { "Content-Type": "application/json" },
    body: cuerpo ? JSON.stringify(cuerpo) : undefined,
  });
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) {
    const detalle = Array.isArray(datos.detail) ? datos.detail.map((d) => d.msg).join("; ") : datos.detail;
    const error = new Error(detalle || `Error ${r.status}`);
    error.status = r.status;  // the panel uses 401 to ask for the session again
    throw error;
  }
  return datos;
}

function el(tag, clase, texto) {
  const e = document.createElement(tag);
  if (clase) e.className = clase;
  if (texto !== undefined && texto !== null) e.textContent = texto;
  return e;
}

function etiquetaEstado(estado) {
  return el("span", "estado " + estado, NOMBRES_ESTADO[estado] || estado);
}

function fechaHora(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" });
}

/** Safe link: http(s) only. */
function enlace(url, texto) {
  const a = el("a", "", texto);
  if (/^https?:\/\//.test(url)) a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
