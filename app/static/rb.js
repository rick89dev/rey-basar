/* ReyBasar: carrusel, galería, carrito (localStorage → WhatsApp) y Quiero vender */
const RB = (() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const pesos = n => "$" + Number(n).toLocaleString("es-MX", { minimumFractionDigits: Number(n) % 1 ? 2 : 0, maximumFractionDigits: 2 });
  const CLAVE = "rb_carrito";

  const leer = () => { try { return JSON.parse(localStorage.getItem(CLAVE)) || []; } catch { return []; } };
  const guardar = c => { try { localStorage.setItem(CLAVE, JSON.stringify(c)); } catch {} contador(); };
  const cant = x => Math.max(1, +x.cantidad || 1);
  // Google Analytics / Tag Manager (si la tienda tiene ID; ver rbEvento en base.html)
  const ga = (evento, datos) => { if (window.rbEvento) rbEvento(evento, datos); };
  const gaItem = (p, n) => ({ item_id: p.sku, item_name: p.nombre, price: +p.precio, quantity: n });
  // Un doble clic en "Agregar" no debe sumar la pieza dos veces (ni contar dos eventos en GA4/Meta).
  const dobleClic = el => { const t = Date.now(), r = t - (el._rbClic || 0) < 1000; el._rbClic = t; return r; };
  function contador() {
    const n = leer().reduce((s, x) => s + cant(x), 0), el = $("#cartN");
    if (el) { el.textContent = n; el.hidden = !n; }
  }

  function hero() {
    const h = $("#hero"); if (!h) return;
    const items = $$(".hero-item", h), infos = $$(".hero-info", h), n = items.length;
    let i = 0, t;
    const pintar = () => {
      const ancho = h.clientWidth, paso = Math.min(300, ancho * 0.32);
      items.forEach((el, k) => {
        let d = k - i; if (d > n / 2) d -= n; if (d < -n / 2) d += n;
        const lejos = Math.abs(d);
        el.style.transform = `translateX(calc(-50% + ${d * paso}px)) scale(${d ? 0.75 : 1})`;
        el.style.opacity = lejos > 2 ? 0 : d ? 0.55 : 1;
        el.style.zIndex = 10 - lejos;
        el.style.pointerEvents = d ? "none" : "";
      });
      infos.forEach((el, k) => el.hidden = k !== i);
    };
    const mover = d => { i = (i + d + n) % n; pintar(); reiniciar(); };
    const reiniciar = () => { clearInterval(t); if (n > 1) t = setInterval(() => mover(1), 5000); };
    $(".hero-flecha.izq", h).onclick = () => mover(-1);
    $(".hero-flecha.der", h).onclick = () => mover(1);
    let x0 = null;
    h.addEventListener("touchstart", e => x0 = e.touches[0].clientX, { passive: true });
    h.addEventListener("touchend", e => { if (x0 === null) return; const dx = e.changedTouches[0].clientX - x0; if (Math.abs(dx) > 40) mover(dx < 0 ? 1 : -1); x0 = null; });
    addEventListener("resize", pintar);
    pintar(); reiniciar();
  }

  function banners() {
    const b = $("#banners"); if (!b) return;
    const items = $$(".banner", b), puntos = $$(".banners-puntos button", b);
    let i = 0, t;
    const ver = k => { i = (k + items.length) % items.length; items.forEach((el, j) => el.hidden = j !== i); puntos.forEach((p, j) => p.classList.toggle("on", j === i)); };
    const reiniciar = () => { clearInterval(t); t = setInterval(() => ver(i + 1), 10000); };
    puntos.forEach((p, k) => p.onclick = () => { ver(k); reiniciar(); });
    const iz = $(".banners-flecha.izq", b), de = $(".banners-flecha.der", b);
    if (iz) { iz.onclick = () => { ver(i - 1); reiniciar(); }; de.onclick = () => { ver(i + 1); reiniciar(); }; }
    let x0 = null;
    b.addEventListener("touchstart", e => x0 = e.touches[0].clientX, { passive: true });
    b.addEventListener("touchend", e => { if (x0 === null) return; const dx = e.changedTouches[0].clientX - x0; if (Math.abs(dx) > 40) { ver(i + (dx < 0 ? 1 : -1)); reiniciar(); } x0 = null; });
    reiniciar();
  }

  function galeria() {
    const g = $("#galeria"); if (!g) return;
    const imgs = $$(".galeria-principal img", g), mins = $$(".miniaturas button", g);
    let i = 0;
    const ver = k => { i = (k + imgs.length) % imgs.length; imgs.forEach((im, j) => im.hidden = j !== i); mins.forEach((b, j) => b.classList.toggle("on", j === i)); };
    mins.forEach(b => b.onclick = () => ver(+b.dataset.i));
    const iz = $(".gal-flecha.izq", g), de = $(".gal-flecha.der", g);
    if (iz) { iz.onclick = () => ver(i - 1); de.onclick = () => ver(i + 1); }
    if (imgs.length > 1) {   // deslizar con el dedo en celular
      const zona = $(".galeria-principal", g); let x0 = null, y0 = 0;
      zona.addEventListener("touchstart", e => { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; }, { passive: true });
      zona.addEventListener("touchend", e => {
        if (x0 === null) return;
        const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0; x0 = null;
        if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) ver(dx < 0 ? i + 1 : i - 1);
      }, { passive: true });
    }
  }

  function agregar() {
    const b = $("#agregar"); if (!b) return;
    const max = +b.dataset.max || 1, inp = $("#cantidad");
    const enCarrito = () => (leer().find(x => x.id == b.dataset.id) || {}).cantidad || 0;
    const pintar = () => { const n = +enCarrito(); if (n) b.textContent = `EN TU CARRITO (${n}) · VER`; };
    pintar();
    b.onclick = () => {
      if (dobleClic(b)) return;
      if (b.textContent.includes("VER") && (!inp || +enCarrito() >= max)) { location.href = "/carrito"; return; }
      const quiero = inp ? Math.max(1, Math.min(+inp.value || 1, max)) : 1;
      const c = leer(), i = c.findIndex(x => x.id == b.dataset.id);
      if (i >= 0) c[i].cantidad = Math.min(cant(c[i]) + quiero, max), c[i].max = max;
      else c.push({ ...b.dataset, cantidad: Math.min(quiero, max), max });
      guardar(c); pintar();
      ga("add_to_cart", { currency: "MXN", value: +b.dataset.precio * quiero, items: [gaItem(b.dataset, quiero)] });
      if (inp) { inp.value = 1; if (+enCarrito() >= max) inp.disabled = true; }
    };
    if (inp && +enCarrito() >= max) inp.disabled = true;
  }

  // Lista del carrito (cantidades y quitar). El pedido se hace en el checkout por pasos (/checkout).
  function pintarCarrito(opc, revisado) {
    const c = leer();
    $("#carritoVacio").hidden = !!c.length;
    $("#carritoLleno").hidden = !c.length;
    if (!c.length) return;
    if (!revisado && /ajustado=1/.test(location.search)) aviso("Algunas piezas ya no están disponibles en esa cantidad; ajustamos tu carrito.");
    // Las piezas son únicas: quitar las que ya se apartaron o vendieron
    if (!revisado) {
      fetch("/api/disponibles?ids=" + c.map(p => p.id).join(",")).then(r => r.json()).then(d => {
        if (ajustar(d.disponibles || {})) aviso("Algunas piezas ya no están disponibles en esa cantidad; ajustamos tu carrito.");
        pintarCarrito(opc, true);
      }).catch(() => {});
    }
    $("#carritoLista").innerHTML = c.map((p, k) => `
      <li>
        <a href="/producto/${p.slug}"><img src="${p.foto || "/static/img/conejo.png"}" alt=""></a>
        <div><a href="/producto/${p.slug}"><b>${p.nombre}</b></a><small>${p.sku}${p.talla ? " · Talla " + p.talla : ""}</small></div>
        <div class="c-cant">${(+p.max || 1) > 1 ? `<button data-k="${k}" data-d="-1" aria-label="Menos">−</button><span>${cant(p)}</span><button data-k="${k}" data-d="1" aria-label="Más" ${cant(p) >= (+p.max || 1) ? "disabled" : ""}>+</button>` : ""}
          <b>${pesos(p.precio * cant(p))}</b>${cant(p) > 1 ? `<small>${pesos(p.precio)} c/u</small>` : ""}</div>
        <button data-k="${k}" class="c-quitar" aria-label="Quitar">✕</button>
      </li>`).join("");
    $$("#carritoLista .c-quitar").forEach(b => b.onclick = () => { const n = leer(); n.splice(+b.dataset.k, 1); guardar(n); pintarCarrito(opc, true); });
    $$("#carritoLista .c-cant button").forEach(b => b.onclick = () => {
      const n = leer(), it = n[+b.dataset.k], nueva = cant(it) + +b.dataset.d;
      if (nueva < 1) n.splice(+b.dataset.k, 1); else it.cantidad = Math.min(nueva, +it.max || 1);
      guardar(n); pintarCarrito(opc, true);
    });
    const sub = c.reduce((s, p) => s + p.precio * cant(p), 0);
    $("#cSub").textContent = pesos(sub);
    $("#cTotal").textContent = pesos(sub);
    const ir = $("#cPagar");
    if (ir && !ir.dataset.listo) {
      ir.dataset.listo = 1;
      ir.onclick = () => { const l = leer(); ga("begin_checkout", { currency: "MXN", value: l.reduce((s, p) => s + p.precio * cant(p), 0), items: l.map(p => gaItem(p, cant(p))) }); };
    }
  }

  // Checkout por pasos (1. Envío, 2. Pago): resumen del carrito a un lado y, en el paso 2, hacer el pedido.
  function checkout(opc) {
    const c = leer();
    if (!c.length) { location.href = "/carrito"; return; }
    const sub = c.reduce((s, p) => s + p.precio * cant(p), 0);
    $("#coItems").innerHTML = c.map(p => `<li><img src="${p.foto || "/static/img/conejo.png"}" alt=""><div><b>${p.nombre}</b><small>${cant(p) > 1 ? cant(p) + " × " : ""}${pesos(p.precio)}${p.talla ? " · Talla " + p.talla : ""}</small></div><b>${pesos(p.precio * cant(p))}</b></li>`).join("");
    $("#coN").textContent = c.reduce((s, p) => s + cant(p), 0);
    if (innerWidth < 820) $(".co-resumen details").open = false;  // en celular el resumen va cerrado arriba
    $("#coSub").textContent = pesos(sub);
    const pintarEnvio = env => {
      $("#coEnvio").textContent = env === null ? "Siguiente paso" : env ? pesos(env) : "Gratis";
      $("#coTotal").textContent = pesos(sub + (env || 0));
    };
    if (opc.paso === 1) {
      // Método de envío: local (gratis) o paqueterías cotizadas en el servidor con Envia.com
      const f = $("#coForm"), norm = t => (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z ]/g, "").trim();
      const tipo = () => norm(f.municipio.value).startsWith(norm(opc.ciudad)) && norm(f.entidad.value) === norm(opc.estado) ? "local" : "nacional";
      const caja = $("#coOpciones"), nota = $("#coCotizando");
      let opciones = [], ultima = "", t = null, elegida = opc.elegida || "";
      const precioElegido = () => { const o = opciones.find(x => x.id === elegida); return o ? o.precio : null; };
      const pintarOpciones = () => {
        caja.innerHTML = opciones.map(o => `<label class="co-opcion"><input type="radio" name="envio_opcion" value="${o.id}" ${o.id === elegida ? "checked" : ""}>
          <span><b>${o.paqueteria}</b> · ${o.descripcion}${o.estimado ? `<small>Entrega estimada: ${o.estimado}</small>` : ""}</span><b>${pesos(o.precio)}</b></label>`).join("");
        $$("input", caja).forEach(r => r.onchange = () => { elegida = r.value; pintarEnvio(precioElegido()); });
        pintarEnvio(precioElegido());
      };
      const cotizar = async () => {
        const firma = [f.cp.value, f.municipio.value, f.entidad.value].join("|");
        if (firma === ultima) return;
        if (!/^\d{5}$/.test(f.cp.value.trim()) || f.municipio.value.trim().length < 3 || !f.entidad.value) {
          opciones = []; caja.innerHTML = ""; nota.hidden = false; nota.textContent = "Escribe tu código postal, ciudad y estado para ver las paqueterías."; pintarEnvio(null); ultima = ""; return;
        }
        ultima = firma; nota.hidden = false; nota.textContent = "Cotizando paqueterías…"; caja.innerHTML = ""; pintarEnvio(null);
        try {
          const r = await fetch("/api/cotizar-envio", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ cp: f.cp.value, colonia: f.colonia.value, municipio: f.municipio.value, entidad: f.entidad.value,
              items: c.map(p => ({ id: +p.id, cantidad: cant(p) })) }) });
          const j = await r.json();
          if (firma !== ultima) return;  // llegó tarde: el cliente ya cambió la dirección
          if (!r.ok) { nota.textContent = j.error || "No pudimos cotizar el envío."; ultima = ""; return; }
          opciones = j.opciones || [];
          if (!opciones.some(o => o.id === elegida)) elegida = opciones.length ? opciones[0].id : "";
          nota.hidden = !j.aviso; nota.textContent = j.aviso || "";
          pintarOpciones();
        } catch { nota.textContent = "No hay conexión. Inténtalo de nuevo."; ultima = ""; }
      };
      const pintar = () => {
        const tp = tipo();
        $$(".co-metodo").forEach(el => el.hidden = el.dataset.tipo !== tp);
        if (tp === "local") pintarEnvio(opc.local);
        else { pintarEnvio(precioElegido()); clearTimeout(t); t = setTimeout(cotizar, 500); }
      };
      ["municipio", "cp"].forEach(n => f[n].addEventListener("input", pintar)); f.entidad.addEventListener("change", pintar);
      pintar();
      f.addEventListener("submit", e => {
        if (tipo() === "nacional" && !elegida) { e.preventDefault(); aviso("Espera a que carguen las paqueterías y elige una."); return; }
        ga("add_shipping_info", { currency: "MXN", value: sub, shipping_tier: tipo() === "local" ? "local" : elegida, items: c.map(p => gaItem(p, cant(p))) });
      });
      return;
    }
    pintarEnvio(opc.envio);
    const f = $("#coPago");
    const verFormas = () => $$(".co-forma").forEach(el => { const r = $("input", el); el.classList.toggle("on", r.checked); const d = $(".co-forma-det", el); if (d) d.hidden = !r.checked; });
    $$("input[name=forma_pago]", f).forEach(r => r.onchange = verFormas); verFormas();
    f.onsubmit = async e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(f));
      if (!d.forma_pago) { aviso("Elige una forma de pago."); return; }
      const lista = leer();
      ga("add_payment_info", { currency: "MXN", value: sub, payment_type: d.forma_pago, items: lista.map(p => gaItem(p, cant(p))) });
      const btn = $("#coEnviar"), txt = btn.textContent; btn.disabled = true; btn.textContent = "ENVIANDO…";
      try {
        const r = await fetch("/api/pedidos", { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ forma_pago: d.forma_pago, notas: d.notas || "", acepto: !!d.acepto,
            items: lista.map(p => ({ id: +p.id, cantidad: cant(p) })) }) });
        const j = await r.json();
        if (r.ok) { guardar([]); location.href = j.url; return; }
        if (j.disponibles) { ajustar(j.disponibles); location.href = "/carrito?ajustado=1"; return; }
        if (j.url) { location.href = j.url; return; }
        aviso(j.error || "No se pudo hacer el pedido.");
      } catch { aviso("No hay conexión. Inténtalo de nuevo."); }
      btn.disabled = false; btn.textContent = txt;
    };
  }

  function aviso(txt) { const a = $("#cAviso"); if (a) { a.textContent = txt; a.hidden = false; scrollTo(0, 0); } }
  // Ajusta cantidades a lo disponible; devuelve true si cambió algo
  function ajustar(disp) {
    let cambio = false;
    const n = leer().filter(p => {
      if (!(p.id in disp)) return true;
      const max = +disp[p.id];
      if (max <= 0) { cambio = true; return false; }
      if (cant(p) > max) { p.cantidad = max; cambio = true; }
      p.max = max;
      return true;
    });
    guardar(n);
    return cambio;
  }

  function vender(wa) {
    $("#formVender").onsubmit = e => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      const txt = `Hola ReyBasar, quiero vender:\nNombre: ${d.nombre}\nTeléfono: ${d.tel}\nQué: ${d.tipo}\nPiezas aprox.: ${d.piezas}\nOpción: ${d.opcion}` + (d.comentario ? `\nComentarios: ${d.comentario}` : "");
      open(`https://wa.me/${wa}?text=${encodeURIComponent(txt)}`, "_blank");
    };
  }

  // ---- Diseño de la tienda (Rey Basar, copiado de Magento): deslizadores, "Añadir" en tarjetas y pie ----
  // Deslizador con scroll-snap: flechas [data-prev]/[data-next], puntos [data-puntos] y avance automático opcional.
  function deslizador(raiz, auto) {
    const pista = $("[data-pista]", raiz); if (!pista) return;
    const puntos = $("[data-puntos]", raiz);
    const paginas = () => Math.max(1, Math.round(pista.scrollWidth / pista.clientWidth));
    const actual = () => Math.round(pista.scrollLeft / pista.clientWidth);
    const ir = k => { const n = paginas(); pista.scrollTo({ left: ((k + n) % n) * pista.clientWidth, behavior: "smooth" }); };
    const pintar = () => {
      if (!puntos) return;
      const n = paginas(), k = Math.min(actual(), n - 1);
      if (puntos.children.length !== n) puntos.innerHTML = n > 1 ? Array.from({ length: n }, (_, i) => `<button type="button" aria-label="Página ${i + 1}"></button>`).join("") : "";
      $$("button", puntos).forEach((b, i) => { b.setAttribute("aria-current", i === k); b.onclick = () => ir(i); });
    };
    const ant = $("[data-prev]", raiz), sig = $("[data-next]", raiz);
    if (ant) ant.onclick = () => ir(actual() - 1);
    if (sig) sig.onclick = () => ir(actual() + 1);
    pista.addEventListener("scroll", () => requestAnimationFrame(pintar), { passive: true });
    addEventListener("resize", pintar);
    pintar();
    if (auto && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      let t = null;
      const correr = () => { if (t === null) t = setInterval(() => ir(actual() + 1), auto); };
      const parar = () => { clearInterval(t); t = null; };
      raiz.addEventListener("mouseenter", parar); raiz.addEventListener("mouseleave", correr);
      raiz.addEventListener("touchstart", parar, { passive: true });
      new IntersectionObserver(e => e[0].isIntersecting ? correr() : parar(), { threshold: 0.25 }).observe(raiz);
    }
  }

  function tienda() {
    if (!document.body.classList.contains("tienda")) return;
    const s = $("#tSlider"); if (s) deslizador(s, 5000);
    $$("[data-carrusel]").forEach(c => deslizador(c, 0));
    const b = $(".t-beneficios ul");
    if (b) setInterval(() => { if (b.scrollWidth > b.clientWidth + 1) { const k = Math.round(b.scrollLeft / b.clientWidth); b.scrollTo({ left: ((k + 1) % b.children.length) * b.clientWidth, behavior: "smooth" }); } }, 4000);
    // Pie: en escritorio las columnas van abiertas; en celular se abren con un toque
    const pie = () => $$(".t-pie-col").forEach(d => { d.open = innerWidth >= 768; });
    pie(); addEventListener("resize", pie);
    // Menú de categorías: se cierra al hacer clic fuera o con Escape
    const cerrar = () => $$(".t-menu-sub.abierto").forEach(li => { li.classList.remove("abierto"); $("button", li).setAttribute("aria-expanded", false); });
    document.addEventListener("click", e => { if (!e.target.closest(".t-menu-sub")) cerrar(); });
    document.addEventListener("keydown", e => { if (e.key === "Escape") cerrar(); });
    // "Añadir" en las tarjetas: mismo carrito (localStorage) que la página de producto
    $$("[data-agregar]").forEach(btn => {
      const txt = $("span", btn);
      const pintarB = () => { const en = leer().some(x => x.id == btn.dataset.id); btn.classList.toggle("en-carrito", en); txt.textContent = en ? "En tu carrito" : "Añadir"; };
      pintarB();
      btn.onclick = () => {
        if (dobleClic(btn)) return;
        const c = leer();
        if (c.some(x => x.id == btn.dataset.id)) { location.href = "/carrito"; return; }
        const { id, sku, nombre, precio, foto, slug, talla } = btn.dataset;
        c.push({ id, sku, nombre, precio, foto, slug, talla, cantidad: 1, max: +btn.dataset.max || 1 });
        guardar(c); pintarB();
        ga("add_to_cart", { currency: "MXN", value: +precio, items: [gaItem(btn.dataset, 1)] });
      };
    });
  }

  // Clics a WhatsApp = la conversión principal (las ventas se cierran por chat). Va a GA4
  // (generate_lead, metodo whatsapp), al Pixel de Meta (Contact), a Clarity y a la tienda (Admin › Métricas).
  // Ubicación: data-wa en el enlace, o se deduce (botón flotante, pie). "wa.me/?text" es compartir, no cuenta.
  function whatsapp() {
    document.addEventListener("click", e => {
      const a = e.target.closest('a[href*="wa.me/"]');
      if (!a || !/wa\.me\/\d/.test(a.href)) return;
      const u = a.dataset.wa || (a.closest(".wa-flotante") ? "flotante" : a.closest("footer, .t-pie, .ft") ? "pie" : "sitio");
      const d = { metodo: "whatsapp", ubicacion: u, pagina: location.pathname };
      if (a.dataset.sku) { d.item_id = a.dataset.sku; d.item_name = a.dataset.nombre || ""; d.value = +a.dataset.precio || 0; d.currency = "MXN"; }
      ga("generate_lead", d);
      if (window.RB_WA) {
        const cuerpo = JSON.stringify({ u, id: a.dataset.id || "", ruta: location.pathname });
        try { navigator.sendBeacon("/e/wa", new Blob([cuerpo], { type: "application/json" })); } catch {}
      }
    }, true);
  }

  document.addEventListener("DOMContentLoaded", () => { contador(); hero(); banners(); galeria(); agregar(); tienda(); whatsapp(); });
  return { pintarCarrito, checkout, vender };
})();
