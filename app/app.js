'use strict';

const cabecera = document.getElementById('cabecera');
const contenido = document.getElementById('contenido');
const GRUPOS = [
  ['competencia', 'Competencia'],
  ['maquina', 'Máquina-herramienta'],
  ['proveedores', 'Tecnología'],
  ['ciencia', 'Patentes y ciencia'],
];
const NOMBRE_GRUPO = Object.fromEntries(GRUPOS);
const TIPOS = {
  web: 'Web oficial', revista: 'Revista', asociacion: 'Asociación', buscador: 'Prensa',
  ciencia: 'Artículo', patente: 'Patente', compartida: 'Compartida',
};

// --- Edición semanal ---
// Cada lunes llega una recogida nueva. La edición de la semana lleva todas las noticias nuevas
// y se completa hasta OBJETIVO con noticias del último año que aún no habías visto (como mucho
// MAX_RELLENO, para que el banco dure). Cada noticia sale en una sola edición.
const OBJETIVO = 20;
const MAX_RELLENO = 8;
const CUPOS = { competencia: 7, maquina: 5, proveedores: 5, ciencia: 3 };
const MIN_COMPETENCIA = 5;
const PRIORIDAD = { competencia: 1.5, maquina: 0.5, proveedores: 0.5, ciencia: 0 };
const DIAS_NUEVA = 14;  // publicada como mucho 14 días antes de la edición
const DIAS_BANCO = 365; // el relleno sale de noticias de menos de un año
const DIA = 24 * 60 * 60 * 1000;

let datos = { actualizado: null, edicion: null, empresas: [], noticias: [] };
const leer = clave => JSON.parse(localStorage.getItem(clave) || '{}');
let guardadas = leer('guardadas'); // { id: noticia } (también las compartidas desde otras apps)
let votos = leer('votos');         // { id: { v: 1 | -1, temas } }
let leidas = leer('leidas');       // { id: fecha }
let mostradas = leer('mostradas'); // { id: fecha de la edición en que salió }
let edicion = leer('edicion');     // { fecha, ids: [...], nuevas: [...] }
let pendiente = null;              // lo que llega al compartir
const posiciones = {};

function crear(etiqueta, props = {}, ...hijos) {
  const e = Object.assign(document.createElement(etiqueta), props);
  e.append(...hijos.filter(Boolean));
  return e;
}

function guardar(clave, valor) {
  try { localStorage.setItem(clave, JSON.stringify(valor)); return true; } catch {
    alert('No queda espacio en el móvil para guardar esto. Quita alguna noticia de Guardadas.');
    return false;
  }
}

function fecha(iso) {
  return new Date(iso).toLocaleDateString('es-ES', { day: 'numeric', month: 'short', year: 'numeric' });
}

// --- Aprender de los votos: cada empresa, medio y tipo de fuente suman o restan ---
const temasDe = n => [n.empresa && 'e:' + n.empresa, 'f:' + n.fuente, 't:' + n.tipo].filter(Boolean);

function afinidad() {
  const gusto = {};
  for (const { v, temas } of Object.values(votos)) {
    for (const t of temas) {
      gusto[t] ??= { suma: 0, total: 0 };
      gusto[t].suma += v;
      gusto[t].total += 1;
    }
  }
  return n => {
    const temas = temasDe(n).filter(t => gusto[t]);
    return temas.length ? temas.reduce((s, t) => s + gusto[t].suma / (gusto[t].total + 2), 0) / temas.length : 0;
  };
}

function esNueva(n) {
  return n.alta === datos.edicion && !n.sinFecha && new Date(datos.edicion) - new Date(n.fecha) <= DIAS_NUEVA * DIA;
}

function prepararEdicion() {
  if (!datos.edicion || edicion.fecha === datos.edicion) return;
  const gusta = afinidad();
  const nuevas = datos.noticias.filter(n => esNueva(n) && !mostradas[n.id]);
  const huecos = Math.min(MAX_RELLENO, Math.max(0, OBJETIVO - nuevas.length));
  const nota = n => PRIORIDAD[n.grupo] + 4 * gusta(n) - (Date.now() - new Date(n.fecha)) / (60 * DIA);
  const banco = datos.noticias
    .filter(n => !mostradas[n.id] && !esNueva(n) && Date.now() - new Date(n.fecha) <= DIAS_BANCO * DIA);

  // Elige de una en una la mejor; cada noticia de la misma empresa ya elegida resta, para variar
  const elegidas = [];
  const enEdicion = () => [...nuevas, ...elegidas];
  const siguiente = filtro => {
    const repetidas = {};
    for (const n of enEdicion()) if (n.empresa) repetidas[n.empresa] = (repetidas[n.empresa] || 0) + 1;
    let mejor = null, mejorNota = -Infinity;
    for (const n of banco) {
      if (elegidas.includes(n) || !filtro(n)) continue;
      const v = nota(n) - 1.5 * (repetidas[n.empresa] || 0);
      if (v > mejorNota) { mejor = n; mejorNota = v; }
    }
    return mejor;
  };
  const cuantas = g => enEdicion().filter(n => n.grupo === g).length;

  // Primero, cada pestaña hasta su cupo; luego, lo mejor que quede
  for (const [g] of GRUPOS) {
    let n;
    while (elegidas.length < huecos && cuantas(g) < CUPOS[g] && (n = siguiente(x => x.grupo === g))) elegidas.push(n);
  }
  for (let n; elegidas.length < huecos && (n = siguiente(() => true));) elegidas.push(n);
  // La competencia es lo más importante: siempre al menos MIN_COMPETENCIA, aunque se pase de OBJETIVO
  for (let n; cuantas('competencia') < MIN_COMPETENCIA && (n = siguiente(x => x.grupo === 'competencia'));) elegidas.push(n);

  edicion = { fecha: datos.edicion, ids: [...nuevas, ...elegidas].map(n => n.id), nuevas: nuevas.map(n => n.id) };
  const vistas = { ...mostradas };
  for (const id of edicion.ids) vistas[id] = datos.edicion;
  // Olvida lo que ya no puede volver a salir (más de un año)
  for (const [id, f] of Object.entries(vistas)) if (Date.now() - new Date(f) > 400 * DIA) delete vistas[id];
  if (guardar('edicion', edicion) && guardar('mostradas', vistas)) mostradas = vistas;
}

function deLaEdicion() {
  const porId = Object.fromEntries(datos.noticias.map(n => [n.id, n]));
  return (edicion.ids || []).map(id => porId[id]).filter(Boolean);
}

// --- Acciones ---
function votar(n, v) {
  const copia = { ...votos };
  if (copia[n.id]?.v === v) delete copia[n.id]; // pulsar otra vez quita el voto
  else copia[n.id] = { v, temas: temasDe(n) };
  if (guardar('votos', copia)) votos = copia;
}

function alternarGuardada(n) {
  const copia = { ...guardadas };
  if (copia[n.id]) delete copia[n.id]; else copia[n.id] = n;
  if (guardar('guardadas', copia)) guardadas = copia;
}

function marcarLeida(id) {
  if (leidas[id]) return;
  leidas[id] = new Date().toISOString();
  for (const [k, f] of Object.entries(leidas)) if (Date.now() - new Date(f) > 400 * DIA) delete leidas[k];
  try { localStorage.setItem('leidas', JSON.stringify(leidas)); } catch { /* sin espacio: solo se pierde la marca */ }
}

// --- Piezas ---
const PULGAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10v11H3V10zM7 10l4-8a3 3 0 0 1 3 3v4h5.5a2 2 0 0 1 2 2.3l-1.3 8a2 2 0 0 1-2 1.7H7"/></svg>';
const ESTRELLA = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/></svg>';

function boton(icono, nombre, pulsado, alPulsar, clase = '') {
  const b = crear('button', { type: 'button', title: nombre, innerHTML: icono, className: clase });
  b.setAttribute('aria-label', nombre);
  b.setAttribute('aria-pressed', String(pulsado));
  b.onclick = alPulsar;
  return b;
}

function pintarFila(n) {
  const fila = crear('li', { className: leidas[n.id] ? 'leida' : '' });
  const titulo = crear('a', { href: n.enlace, target: '_blank', rel: 'noopener', textContent: n.titulo });
  titulo.onclick = () => { marcarLeida(n.id); fila.classList.add('leida'); pintarCabecera(rutaActual()); };
  const cuando = n.sinFecha ? 'fecha desconocida' : n.fechaAprox ? 'detectada ' + fecha(n.fecha) : fecha(n.fecha);
  const acciones = crear('div', { className: 'acciones', lang: 'es' });
  const repintar = () => {
    acciones.replaceChildren(
      boton(PULGAR, 'Me interesa', votos[n.id]?.v === 1, () => { votar(n, 1); repintar(); }),
      boton(PULGAR, 'No me interesa', votos[n.id]?.v === -1, () => { votar(n, -1); repintar(); }, 'abajo'),
      boton(ESTRELLA, 'Guardar', !!guardadas[n.id], () => { alternarGuardada(n); repintar(); }));
    fila.classList.toggle('no-gusta', votos[n.id]?.v === -1);
  };
  repintar();
  fila.append(
    crear('div', { className: 'etiquetas' },
      edicion.nuevas?.includes(n.id) && crear('span', { className: 'nueva', textContent: 'Nueva' }),
      n.empresa && crear('span', { className: 'empresa', textContent: n.empresa }),
      crear('span', { textContent: `${TIPOS[n.tipo] || ''} · ${n.fuente} · ${cuando}` })),
    crear('h2', {}, titulo),
    n.resumen && crear('p', { className: 'resumen', textContent: n.resumen }),
    acciones);
  return fila;
}

function rutaActual() {
  return location.hash.replace(/^#\/?/, '').split('/')[0];
}

function pintarCabecera(ruta) {
  const sinLeer = {};
  for (const n of deLaEdicion()) if (!leidas[n.id]) sinLeer[n.grupo] = (sinLeer[n.grupo] || 0) + 1;
  const pestanas = [...GRUPOS, ['guardadas', '★ Guardadas']].map(([g, nombre]) => {
    const a = crear('a', { href: '#/' + g }, nombre, sinLeer[g] ? crear('span', { className: 'cuenta', textContent: sinLeer[g] }) : null);
    if (g === ruta) a.setAttribute('aria-current', 'page');
    return a;
  });
  cabecera.replaceChildren(
    crear('div', { className: 'marca' }, crear('img', { src: 'logo.png', alt: 'GEMINIS' }), crear('span', { textContent: 'Vigilancia tecnológica' })),
    crear('nav', {}, ...pestanas));
}

// --- Pantallas ---
function pintarLista(ruta) {
  pintarCabecera(ruta);
  let lista, vacio, estado;
  if (ruta === 'guardadas') {
    lista = Object.values(guardadas).sort((a, b) => b.fecha.localeCompare(a.fecha));
    vacio = 'Aún no has guardado nada. Pulsa la estrella de una noticia para conservarla aquí.';
    estado = 'Las guardadas no caducan.';
  } else {
    const todas = deLaEdicion();
    const nuevas = new Set(edicion.nuevas || []);
    lista = todas.filter(n => n.grupo === ruta)
      .sort((a, b) => (nuevas.has(b.id) - nuevas.has(a.id)) || b.fecha.localeCompare(a.fecha));
    vacio = 'Esta semana no hay noticias en este grupo.';
    estado = edicion.fecha && `Edición del ${fecha(edicion.fecha)} · ${todas.length} noticias, ${nuevas.size} nuevas`;
  }
  contenido.replaceChildren(...[
    estado && crear('p', { className: 'estado', textContent: estado }),
    lista.length ? crear('ul', { className: 'lista' }, ...lista.map(pintarFila)) : crear('p', { className: 'vacio', textContent: vacio }),
  ].filter(Boolean));
  scrollTo(0, posiciones[location.hash] || 0);
}

function pintarCompartir() {
  if (!pendiente) { location.replace('#/competencia'); return; }
  pintarCabecera('');
  const { titulo, enlace } = pendiente;
  const campoTitulo = crear('input', { id: 'c-titulo', value: titulo, required: true });
  const campoEnlace = crear('input', { id: 'c-enlace', value: enlace, type: 'url', required: true });
  const campoGrupo = crear('select', { id: 'c-grupo' }, ...GRUPOS.map(([g, n]) => crear('option', { value: g, textContent: n })));
  const lista = crear('datalist', { id: 'c-empresas' }, ...datos.empresas.map(e => crear('option', { value: e.nombre })));
  const campoEmpresa = crear('input', { id: 'c-empresa', placeholder: 'Opcional' });
  campoEmpresa.setAttribute('list', 'c-empresas');
  campoEmpresa.onchange = () => {
    const e = datos.empresas.find(x => x.nombre.toLowerCase() === campoEmpresa.value.trim().toLowerCase());
    if (e) { campoEmpresa.value = e.nombre; campoGrupo.value = e.grupo; }
  };
  const campoNota = crear('textarea', { id: 'c-nota', rows: 3, value: pendiente.nota || '' });
  const form = crear('form', {},
    crear('label', { htmlFor: 'c-titulo', textContent: 'Título' }), campoTitulo,
    crear('label', { htmlFor: 'c-empresa', textContent: 'Empresa' }), campoEmpresa, lista,
    crear('label', { htmlFor: 'c-grupo', textContent: 'Grupo' }), campoGrupo,
    crear('label', { htmlFor: 'c-nota', textContent: 'Texto o nota' }), campoNota,
    crear('label', { htmlFor: 'c-enlace', textContent: 'Enlace' }), campoEnlace,
    crear('button', { type: 'submit', className: 'boton', textContent: 'Guardar en Vigilancia' }));
  form.onsubmit = ev => {
    ev.preventDefault();
    const url = campoEnlace.value.trim();
    let fuente = 'Compartida';
    try { fuente = new URL(url).hostname.includes('linkedin.') ? 'LinkedIn' : new URL(url).hostname.replace(/^www\./, ''); } catch { /* enlace raro */ }
    const n = {
      id: 'c' + Date.now().toString(36), titulo: campoTitulo.value.trim(), resumen: campoNota.value.trim(),
      fecha: new Date().toISOString(), enlace: url, fuente, tipo: 'compartida',
      grupo: campoGrupo.value, empresa: campoEmpresa.value.trim() || null,
    };
    const copia = { ...guardadas, [n.id]: n };
    if (!guardar('guardadas', copia)) return;
    guardadas = copia;
    pendiente = null;
    location.replace('#/guardadas');
  };
  contenido.replaceChildren(crear('div', { className: 'pagina' },
    crear('h1', { textContent: 'Guardar publicación' }),
    crear('p', { textContent: 'Se guardará en ★ Guardadas, solo en este móvil.' }), form));
  scrollTo(0, 0);
}

function pintar() {
  const ruta = rutaActual();
  if (ruta === 'compartir') return pintarCompartir();
  if (ruta === 'guardadas' || NOMBRE_GRUPO[ruta]) return pintarLista(ruta);
  location.replace('#/competencia');
}

// Recuerda por dónde ibas en cada lista
history.scrollRestoration = 'manual';
addEventListener('scroll', () => { posiciones[location.hash] = scrollY; }, { passive: true });
addEventListener('hashchange', pintar);

// Llega algo compartido desde otra app (LinkedIn pone el enlace dentro del texto)
function recogerCompartido() {
  const p = new URLSearchParams(location.search);
  if (!p.has('enlace') && !p.has('texto') && !p.has('titulo')) return;
  const texto = p.get('texto') || '';
  const enlace = p.get('enlace') || (texto.match(/https?:\/\/\S+/) || [''])[0];
  const nota = texto.replace(enlace, '').trim();
  const titulo = p.get('titulo') || nota.split('\n')[0].slice(0, 140) || 'Publicación compartida';
  pendiente = { titulo, enlace, nota: nota === titulo ? '' : nota };
  history.replaceState(null, '', location.pathname + '#/compartir');
}

async function arrancar() {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
  recogerCompartido();
  try {
    const r = await fetch('noticias.json');
    if (r.ok) datos = await r.json();
  } catch { /* sin conexión y sin copia: quedan las guardadas */ }
  prepararEdicion();
  pintar();
}
arrancar();
