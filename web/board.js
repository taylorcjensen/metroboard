'use strict';

const $ = id => document.getElementById(id);
const viewport = $('viewport'), board = $('board');
const lights = $('lights').getContext('2d');
const faults = new Map();
let map, state, selected, hovered, frame, homeStop, following;
let zoom = 1, scale = 1, left = 0, topEdge = 0, drag;

function warn(key, message) {
  if (message) faults.set(key, message);
  else faults.delete(key);
  const text = [...faults.values()].join(' ');
  if ($('warnings').textContent !== text) $('warnings').textContent = text;
}

async function request(path, options) {
  const response = await fetch('/api/' + path, {
    cache: 'no-store', signal: AbortSignal.timeout(6000), ...options
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response;
}

function circle(ctx, x, y, radius, fill) {
  ctx.fillStyle = fill;
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, 2 * Math.PI);
  ctx.fill();
}

function setupPhoto() {
  for (const canvas of [$('sockets'), $('lights')]) {
    canvas.width = map.width;
    canvas.height = map.height;
  }
  // The source photograph has lit pixels. Mask them even when powered off.
  const sockets = $('sockets').getContext('2d');
  for (const {xy: [x,y]} of map.leds) {
    circle(sockets, x, y, 7.8, '#aaa9a5');
    circle(sockets, x, y, 6.5, '#525354');
    circle(sockets, x, y, 5.6, '#202329');
  }
  board.classList.add('ready');
  new ResizeObserver(layout).observe(viewport);
}

function draw() {
  lights.clearRect(0, 0, map.width, map.height);
  if (!frame || !state?.values.power) return;
  for (const {led, xy: [x,y]} of map.leds) {
    const i = led * 3, r = frame[i], g = frame[i+1], b = frame[i+2];
    const peak = Math.max(r, g, b);
    if (!peak) continue;
    const rgb = [r,g,b].map(v => Math.round(v * 255 / peak)).join(',');
    lights.globalAlpha = Math.sqrt(peak / 255);
    const glow = lights.createRadialGradient(x,y,4,x,y,18);
    glow.addColorStop(0, `rgba(${rgb},.85)`);
    glow.addColorStop(1, `rgba(${rgb},0)`);
    circle(lights, x, y, 18, glow);
    circle(lights, x, y, 5.8, `rgb(${rgb})`);
    circle(lights, x, y, 3.5, 'rgba(255,255,255,.24)');
  }
}

async function pollFrame() {
  if (state && !state.values.power) {
    setTimeout(pollFrame, 160);
    return;
  }
  const start = performance.now();
  let delay = 40;
  try {
    const bytes = new Uint8Array(await (await request('frame')).arrayBuffer());
    if (bytes.length !== map.leds.length * 3) throw new Error('Invalid frame');
    frame = bytes;
    warn('frame');
    draw();
  } catch {
    warn('frame', 'Lights disconnected. Retrying…');
    delay = 1200;
  }
  setTimeout(pollFrame, Math.max(0, delay - (performance.now() - start)));
}

const point = led => map.leds.find(p => p.led === led);
const names = p => [...new Set(p.stops.map(s => s.name))].join(' / ');
const direction = d => ({N:'Northbound', S:'Southbound'})[d] || d;

function positionMarker(p) {
  $('marker').hidden = !p;
  if (!p) return;
  Object.assign($('marker').style, {
    left: `${p.xy[0] * scale}px`, top: `${p.xy[1] * scale}px`, width: `22px`,
    transform: `translate(-50%,-50%) scale(${Math.max(1,scale)})`
  });
}

function inspect() {
  const p = following ? selected : hovered || selected;
  positionMarker(p);
  $('locate').hidden = !selected;
  if (!p) {
    $('station').textContent = 'Tap a light or search for a station to inspect it.';
    return;
  }
  const trains = state?.trains.filter(t => t.led === p.led) || [];
  const service = p.stops.map(s => `${s.borough} · ${s.routes}`).join(' / ');
  const status = trains.map(t => `${t.route} ${direction(t.direction)} · ${t.moving ? 'moving' : 'stopped'}`);
  const text = [names(p), `LED ${p.led}`, service, status.join('  /  ') || 'No matching trains'];
  if ($('station').dataset.last === JSON.stringify(text) && $('station').firstElementChild) return;
  $('station').dataset.last = JSON.stringify(text);
  $('station').replaceChildren(...text.map((s,i) => {
    const el = document.createElement(['strong','small','div','div'][i]);
    el.textContent = s;
    return el;
  }));
}

// Track the exact reported trip, not the next train of the same color.
const tripKey = t => JSON.stringify([t.route, t.date, t.trip]);

function track() {
  const box = $('trips');
  const match = following && state.trains.find(t => tripKey(t) === tripKey(following));
  if (following) {
    const next = match ? point(match.led) : null;
    if (next && next !== selected && zoom > 1) magnify(zoom, next);
    selected = next;
    homeStop = next?.stops.find(s => s.id === match.stop.slice(0,3));
  }
  const candidates = selected ? state.trains.filter(t => t.led === selected.led) : [];
  const tag = JSON.stringify([following && tripKey(following), match?.stop, candidates.map(tripKey)]);
  if (box.dataset.tag === tag) return;
  box.dataset.tag = tag;
  box.replaceChildren();
  box.hidden = !following && !candidates.length;
  if (following) {
    const label = document.createElement('span'), stop = document.createElement('button');
    const note = match ? match.stop : 'not in current selection or feed';
    label.textContent = `Following ${following.route} · ${following.trip} · ${note}`;
    stop.textContent = 'Stop following';
    stop.onclick = () => select(selected, homeStop);
    box.append(label, stop);
    return;
  }
  for (const t of candidates) {
    const button = document.createElement('button');
    button.textContent = `Follow ${t.route} ${direction(t.direction)} · ${t.trip}`;
    button.onclick = () => {
      following = t;
      hovered = null;
      render(state);
    };
    box.append(button);
  }
}

function select(p, preferred) {
  following = null;
  selected = p;
  homeStop = preferred || p?.stops.find(s => map.options.home.includes(s.id));
  hovered = null;
  track();
  inspect();
  updateHome();
}

function layout() {
  const w = viewport.clientWidth, h = viewport.clientHeight;
  // The board occupies the middle 72% of the transparent square.
  scale = Math.min(w / (map.width * .76), h / (map.height * 1.06)) * zoom;
  const width = map.width * scale, height = map.height * scale;
  const clamp = (v, min, max) => Math.min(max, Math.max(min, v));
  left = zoom === 1 ? (w-width)/2 : clamp(left, w/2-width, w/2);
  topEdge = zoom === 1 ? (h-height)/2 : clamp(topEdge, h/2-height, h/2);
  Object.assign(board.style, {width:`${width}px`, height:`${height}px`, transform:`translate(${left}px,${topEdge}px)`});
  viewport.classList.toggle('enlarged', zoom > 1);
  $('minus').disabled = $('reset').disabled = zoom === 1;
  $('plus').disabled = zoom === 6;
  positionMarker(following ? selected : hovered || selected);
}

function magnify(next, target) {
  const cx = viewport.clientWidth/2, cy = viewport.clientHeight/2;
  const [x,y] = target?.xy || [(cx-left)/scale, (cy-topEdge)/scale];
  next = Math.min(6, Math.max(1,next));
  left = cx - x * scale * next / zoom;
  topEdge = cy - y * scale * next / zoom;
  zoom = next;
  layout();
}

function nearest(event) {
  const rect = board.getBoundingClientRect();
  let best, distance = 21;
  for (const p of map.leds) {
    const d = Math.hypot(event.clientX-rect.left-p.xy[0]*scale, event.clientY-rect.top-p.xy[1]*scale);
    if (d < distance) { best = p; distance = d; }
  }
  return best;
}

function setupNavigation() {
  $('plus').onclick = () => magnify(zoom*2, selected);
  $('minus').onclick = () => magnify(zoom/2);
  $('reset').onclick = () => magnify(1);
  $('locate').onclick = () => magnify(4, selected);
  viewport.onpointerdown = e => {
    if (!e.isPrimary || e.button || e.target !== viewport) return;
    viewport.setPointerCapture(e.pointerId);
    drag = {x:e.clientX, y:e.clientY, left, topEdge};
  };
  viewport.onpointermove = e => {
    if (!e.isPrimary) return;
    if (!drag) {
      const p = e.target === viewport && e.pointerType !== 'touch' ? nearest(e) : null;
      if (hovered !== p) { hovered = p; inspect(); }
      return;
    }
    const dx = e.clientX-drag.x, dy = e.clientY-drag.y;
    if (Math.hypot(dx,dy) > 5) drag.moved = true;
    if (drag.moved && zoom > 1) {
      left = drag.left + dx;
      topEdge = drag.topEdge + dy;
      layout();
    }
  };
  viewport.onpointerup = e => {
    if (!e.isPrimary || !drag) return;
    if (!drag.moved) select(nearest(e));
    drag = null;
  };
  viewport.onpointercancel = () => { drag = null; };
  viewport.onpointerleave = () => { hovered = null; inspect(); };
}

function updateHome() {
  const current = point(state?.values.home);
  $('home').textContent = current ? `Home: ${names(current)} · LED ${current.led}` : 'No home station';
  $('home').disabled = !current;
  const stop = homeStop;
  $('setHome').hidden = !stop || selected === current;
  $('setOrigin').hidden = !stop || state.values.origin === stop.id;
  if (stop) {
    $('setOrigin').textContent = `Start at ${stop.name} · ${stop.id} (${stop.routes})`;
    $('setOrigin').onclick = () => control('origin', stop.id);
    $('setHome').textContent = `Set ${stop.name} as home`;
    $('setHome').onclick = () => control('home', stop.id);
  }
}

function search() {
  const query = $('search').value.toLowerCase().trim();
  const results = $('results');
  results.replaceChildren();
  if (!query) return;
  const exact = query.match(/^(?:led\s*#?|#)\s*(\d+)$/);
  const words = query.split(/[^a-z0-9]+/).filter(Boolean);
  for (const {p, s} of stations) {
    const detail = `${s.borough} · ${s.routes} · ${s.line} · ${s.id}`;
    const text = `${s.name} ${detail} ${p.led}`.toLowerCase();
    if (exact ? p.led !== Number(exact[1]) : !words.every(word => text.includes(word))) continue;
    const button = document.createElement('button');
    button.textContent = `${s.name} · LED ${p.led}`;
    const small = document.createElement('small');
    small.textContent = detail;
    button.append(small);
    button.onclick = () => {
      select(p, s);
      magnify(4,p);
      $('search').value = '';
      results.replaceChildren();
      (!$('setOrigin').hidden ? $('setOrigin') : $('setHome').hidden ? $('home') : $('setHome')).focus();
    };
    results.append(button);
  }
  if (!results.childElementCount) results.textContent = 'No matching stations';
}

let adjusting = false, pending = 0, generation = 0;
let writes = Promise.resolve();

function showLevel() {
  $('level').value = `${Math.max(1, Math.round($('brightness').value / 255 * 100))}%`;
}

const stations = [];
function setupControls() {
  for (const p of map.leds) for (const s of p.stops) stations.push({p, s});
  stations.sort((a,b) => a.s.name.localeCompare(b.s.name, 'en', {numeric:true}));
  $('origin').add(new Option('Random station on each start', 'Random'));
  for (const {s} of stations) {
    $('origin').add(new Option(`${s.name} · ${s.routes} · ${s.id}`, s.id));
  }
  $('origin').onchange = e => control('origin', e.target.value);
  $('replay').onclick = () => control('effect','Transfer wave');
  for (const [field,label] of Object.entries({color:'Color', motion:'Motion', direction:'Direction', effect:'Effect'})) {
    const group = $(field);
    group.setAttribute('role','radiogroup');
    group.setAttribute('aria-label',label);
    group.className = 'choices';
    for (const value of map.options[field]) {
      const choice = document.createElement('label');
      choice.className = 'choice';
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = field;
      radio.value = value;
      radio.onchange = () => control(field,value);
      const text = document.createElement('span');
      text.textContent = value === 'Normal (Trains)' ? 'Trains' : value;
      choice.append(radio,text);
      group.append(choice);
    }
  }
  for (const value of map.options.route) $('route').add(new Option(value,value));
  $('route').onchange = e => control('route', e.target.value);
  $('three').onclick = () => control('route', $('route').value === '3' ? 'All trains' : '3');
  $('power').onchange = e => control('power', e.target.checked);
  $('brightness').oninput = () => { adjusting = true; showLevel(); };
  $('brightness').onchange = e => {
    adjusting = false;
    control('brightness', Number(e.target.value));
  };
  $('brightness').onpointercancel = () => { adjusting = false; };
  $('home').onclick = () => {
    select(point(state.values.home));
    magnify(4,selected);
    viewport.scrollIntoView({block:'center'});
  };
  $('search').oninput = search;
}

function render(next) {
  state = next;
  const {values, mode, feeds, visible} = state;
  $('controls').disabled = false;
  $('power').checked = values.power;
  if (!adjusting) {
    $('brightness').value = values.brightness;
    showLevel();
  }
  $('route').value = values.route;
  $('origin').value = values.origin;
  $('replay').disabled = !values.power;
  const source = state.wave_origin && stations.find(({s}) => s.id === state.wave_origin)?.s;
  $('waveNote').textContent = source ? `Spreading from ${source.name} · ${source.routes}` :
    'On startup and wake, the wave follows service and transfer connections.';
  $('three').setAttribute('aria-pressed', String(values.route === '3'));
  for (const radio of document.querySelectorAll('.choice input')) {
    radio.checked = radio.value === values[radio.name];
  }
  const stale = feeds.filter(f => f.stale && f.age !== null);
  const loading = mode === 'live' && feeds.some(f => f.age === null);
  $('mode').textContent = loading ? (feeds.some(f => f.error) ? 'Partial' : 'Connecting') :
    mode[0].toUpperCase() + mode.slice(1) + (stale.length ? ' · Stale' : '');
  $('mode').className = stale.length || loading ? '' : mode;
  $('count').textContent = `${visible} train${visible === 1 ? '' : 's'}`;
  const missing = feeds.filter(f => f.age === null && f.error);
  warn('stale', stale.length ? `MTA data over a minute old: ${stale.map(f => f.id).join(', ')}. Positions hidden.` : '');
  warn('failed', missing.length ? `Feed unavailable: ${missing.map(f => f.id).join(', ')}.` : '');
  warn('offline', mode === 'replay' ? 'Recorded snapshot — not live.' : mode === 'demo' ? 'Simulated trains — not live.' : '');
  $('feeds').replaceChildren(...feeds.map(f => {
    const row = document.createElement('div');
    const age = f.age === null ? 'no data' : mode === 'replay' ? 'snapshot' : `${Math.round(f.age)}s ago`;
    const service = f.id === 'irt' ? '1–7 / GS' : f.id.toUpperCase();
    const skipped = f.unplaced ? ' · ' + f.unplaced + ' unplaced' : '';
    row.textContent = `${service} · ${f.vehicles} reports · ${age}${skipped}${f.error ? ' · '+f.error : ''}`;
    return row;
  }));
  if (!feeds.length) $('feeds').textContent = 'No active MTA feeds';
  if (!values.power) {
    frame = null;
    warn('frame');
    $('mode').textContent = 'Off';
    $('mode').className = '';
    $('count').textContent = 'Paused';
    $('feeds').textContent = 'Display off · no MTA polling';
  }
  track();
  updateHome();
  inspect();
  draw();
}

// Serialize edits and discard any poll that began before an edit.
function control(field,value) {
  generation++;
  pending++;
  writes = writes.then(async () => {
    try {
      const response = await request('control', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({field,value})
      });
      state = await response.json();
      warn('control');
    } catch (error) {
      warn('control', `Could not change ${field} (${error.message}).`);
    } finally {
      pending--;
      if (!pending) render(state);
    }
  });
}

async function pollState() {
  const token = generation;
  try {
    if (!pending) {
      const next = await (await request('state')).json();
      if (token === generation) {
        render(next);
        warn('state');
      }
    }
  } catch {
    if (token === generation) {
      $('mode').textContent = 'Offline';
      $('mode').className = '';
      warn('state','Board status unavailable. Retrying…');
    }
  }
  setTimeout(pollState, 1000);
}

async function start() {
  try {
    const [data] = await Promise.all([request('map').then(r => r.json()), $('photo').decode()]);
    map = data;
    setupPhoto();
    setupNavigation();
    setupControls();
    pollState();
    pollFrame();
  } catch {
    warn('load','Unable to load board. Reload this page to try again.');
  }
}
start();
