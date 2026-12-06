"use strict";
/* Simulated checkout: /pagar/{referencia}. Uses comun.js. */

const referencia = decodeURIComponent(location.pathname.split("/").pop());

function mostrar(info) {
  $("#pedido").textContent = "#" + info.pedido_id;
  $("#cliente").textContent = info.cliente ? `Cliente: ${info.cliente}` : "";
  $("#monto").textContent = pesos(info.monto);
  const ul = $("#lineas");
  ul.replaceChildren();
  for (const l of info.lineas) {
    const li = el("li");
    li.append(el("span", "", `${l.cantidad}× ${l.nombre}`), el("span", "", pesos(l.subtotal)));
    ul.append(li);
  }
  const vigente = info.estado_pago === "pendiente";
  $("#acciones").hidden = !vigente;
  if (!vigente) resultado(`Este link ya no está vigente (pago ${info.estado_pago}).`, info.estado_pago === "aprobado");
}

function resultado(texto, ok) {
  const r = $("#resultado");
  r.textContent = texto;
  r.className = "resultado " + (ok ? "ok" : "error");
}

async function pagar(aprobado) {
  for (const b of document.querySelectorAll("#acciones button")) b.disabled = true;
  try {
    const r = await api("POST", `/api/simulador/pagos/${encodeURIComponent(referencia)}`, { aprobado });
    $("#acciones").hidden = true;
    resultado(
      aprobado
        ? `Pago aprobado. El pedido quedó "${NOMBRES_ESTADO[r.estado_pedido]}". Ya puedes volver al chat.`
        : "Pago rechazado. Pide en el chat un link nuevo para intentarlo otra vez.",
      aprobado,
    );
  } catch (e) {
    resultado("No se pudo procesar: " + e.message, false);
    for (const b of document.querySelectorAll("#acciones button")) b.disabled = false;
  }
}

$("#aprobar").addEventListener("click", () => pagar(true));
$("#rechazar").addEventListener("click", () => pagar(false));

api("GET", `/api/simulador/pagos/${encodeURIComponent(referencia)}`)
  .then(mostrar)
  .catch((e) => {
    $("#acciones").hidden = true;
    resultado(e.message, false);
  });
