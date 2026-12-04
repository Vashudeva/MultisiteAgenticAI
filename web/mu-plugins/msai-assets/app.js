/* Multisite InSAR AI map (msai/v1). One page for all case sites; each site's connector answers its own questions. */
(function () {
  'use strict';
  function start() {
    const root = document.getElementById('msai-app');
    if (!root) return;
    const $ = id => document.getElementById(id);
    const rest = window.MsaiConfig && window.MsaiConfig.rest;
    if (!rest || !window.L || !L.PM) {
      $('msai-count').textContent = 'Could not load the map libraries. Check the browser network console.';
      return;
    }
    const state = {sites: {}, order: [], site: null, layerFetch: null, busy: false, drawn: null};

    // ------------------------------------------------------------------ map
    const map = L.map('msai-map', {preferCanvas: true, zoomControl: true}).setView([30, 40], 3);
    const osm = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors'});
    const imagery = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      maxZoom: 19, attribution: 'Imagery &copy; Esri, Maxar, Earthstar Geographics and the GIS User Community'});
    imagery.addTo(map);
    L.control.layers({'Satellite imagery': imagery, 'OpenStreetMap': osm}, {}, {position: 'topright'}).addTo(map);
    L.control.scale({imperial: false}).addTo(map);
    map.pm.addControls({position: 'topleft', drawMarker: true, drawPolyline: true, drawRectangle: true, drawPolygon: true,
      drawCircle: false, drawCircleMarker: false, drawText: false, editMode: true, dragMode: false, cutPolygon: false,
      removalMode: true, rotateMode: false});
    map.pm.setGlobalOptions({snappable: false});
    const canvas = L.canvas({padding: 0.5});
    map.createPane('msaiTop'); map.getPane('msaiTop').style.zIndex = 450;   // outlines above the points
    const top = L.canvas({pane: 'msaiTop', padding: 0.5});
    const pointsLayer = L.layerGroup().addTo(map);
    const structLayer = L.layerGroup().addTo(map);
    const areaLayer = L.layerGroup().addTo(map);
    const refLayer = L.layerGroup().addTo(map);

    // ------------------------------------------------------------------ helpers
    async function api(path, options) {
      const r = await fetch(rest + path, Object.assign({credentials: 'same-origin'}, options || {}));
      let data;
      try { data = await r.json(); } catch (e) { throw new Error('Invalid response from the website.'); }
      if (!r.ok) throw new Error(data.message || ('HTTP ' + r.status));
      return data;
    }
    function el(tag, attrs, text) {
      const n = document.createElement(tag);
      Object.entries(attrs || {}).forEach(([k, v]) => n.setAttribute(k, v));
      if (text !== undefined) n.textContent = text;
      return n;
    }
    function option(value, text) { const o = el('option', {value: value}); o.textContent = text; return o; }
    const site = () => state.sites[state.site];
    const dataset = key => (site().datasets || []).find(d => d.key === key);
    // diverging colour ramp, red (negative) - light grey (0) - blue (positive)
    const ramp = [[-1, [178, 24, 43]], [-0.5, [239, 138, 98]], [0, [235, 235, 235]], [0.5, [103, 169, 207]], [1, [33, 102, 172]]];
    function colour(v) {
      if (v === null || !Number.isFinite(Number(v))) return '#8f9aa3';
      const clip = Number($('msai-clip').value) || 10;
      const x = Math.max(-1, Math.min(1, Number(v) / clip));
      for (let i = 1; i < ramp.length; i++) {
        if (x <= ramp[i][0]) {
          const [x0, c0] = ramp[i - 1], [x1, c1] = ramp[i], f = (x - x0) / (x1 - x0);
          return 'rgb(' + c0.map((c, k) => Math.round(c + f * (c1[k] - c))).join(',') + ')';
        }
      }
      return 'rgb(33,102,172)';
    }
    $('msai-ramp').style.background = 'linear-gradient(90deg,' + ramp.map(r => 'rgb(' + r[1].join(',') + ')').join(',') + ')';

    // ------------------------------------------------------------------ sites
    function renderSiteButtons() {
      const nav = $('msai-sites');
      nav.textContent = '';
      state.order.forEach(key => {
        const s = state.sites[key];
        const b = el('button', {type: 'button', 'data-site': key, 'aria-pressed': String(key === state.site)});
        b.append(el('span', {class: 'msai-dot ' + (s.online ? 'on' : 'off'), title: s.online ? 'AI online' : 'AI offline'}),
                 document.createTextNode(s.label || key));
        b.addEventListener('click', () => chooseSite(key, true));
        nav.appendChild(b);
      });
      if (!state.order.length) nav.textContent = 'No site has been published yet. The research computer must run "msai web".';
    }
    function fillSelect(sel, items, keep) {
      const old = sel.value;
      sel.textContent = '';
      items.forEach(([v, t]) => sel.appendChild(option(v, t)));
      if (keep && items.some(([v]) => v === old)) sel.value = old;
    }
    function chooseSite(key, fit) {
      if (!state.sites[key]) return;
      state.site = key;
      const s = site();
      renderSiteButtons();
      try { history.replaceState(null, '', '#' + key); } catch (e) { /* ignore */ }
      $('msai-site-text').textContent = (s.description ? s.description.charAt(0).toUpperCase() + s.description.slice(1) + '. ' : '') + (s.note || '');
      const ds = (s.datasets || []).map(d => [d.key, d.label]);
      fillSelect($('msai-layer'), ds, false);
      fillSelect($('msai-dataset'), ds.concat([['all', 'All products (each analysed separately)']]), false);
      $('msai-dataset').value = 'all';
      const st = ((s.structures || {}).features || []).map(f => [f.properties.name, f.properties.label || f.properties.name]);
      fillSelect($('msai-structure'), st, false);
      $('msai-scope').querySelector('option[value="structure"]').disabled = !st.length;
      if (!st.length && $('msai-scope').value === 'structure') $('msai-scope').value = 'global';
      structLayer.clearLayers(); areaLayer.clearLayers(); refLayer.clearLayers(); $('msai-areas').textContent = '';
      if (s.structures && s.structures.features && s.structures.features.length) {
        L.geoJSON(s.structures, {pmIgnore: true, interactive: true,
          style: {color: '#ffd166', weight: 2, fill: false, dashArray: '5 4', pmIgnore: true, renderer: top},
          onEachFeature: (f, layer) => layer.bindTooltip(f.properties.label || f.properties.name, {sticky: true})
        }).eachLayer(l => structLayer.addLayer(l));
      }
      if (Array.isArray(s.reference) && s.reference.length === 2 && s.reference[0] !== null) {
        L.circleMarker([s.reference[1], s.reference[0]], {radius: 6, color: '#111', weight: 2, fillColor: '#fff', fillOpacity: 1, pmIgnore: true, renderer: top})
          .bindTooltip('Reference: ' + (s.reference_name || 'site reference')).addTo(refLayer);
      }
      if (fit && Array.isArray(s.bbox)) {
        map.fitBounds([[s.bbox[1], s.bbox[0]], [s.bbox[3], s.bbox[2]]], {padding: [20, 20], maxZoom: s.zoom || 16});
      }
      updateScope(); updateStatus(); defaultQuestion(); refreshPoints();
    }
    function updateStatus() {
      const s = site();
      if (!s) { $('msai-status').textContent = 'No site online'; $('msai-ask').disabled = true; return; }
      $('msai-status').textContent = s.online ? '● AI for ' + (s.label || state.site) + ' connected' : '○ AI offline for this site — map available';
      $('msai-status').className = 'msai-status ' + (s.online ? 'on' : 'off');
      $('msai-ask').disabled = !s.online || state.busy;
    }
    async function loadStatus(first) {
      try {
        const r = await api('status');
        state.sites = r.sites || {}; state.order = r.order || [];
        if (first) {
          const wanted = (location.hash || '').replace('#', '');
          chooseSite(state.sites[wanted] ? wanted : state.order[0], true);
          if (!state.order.length) { renderSiteButtons(); updateStatus(); }
        } else { renderSiteButtons(); updateStatus(); }
      } catch (e) {
        $('msai-status').textContent = 'Map online · status unavailable (' + e.message + ')';
      }
    }

    // ------------------------------------------------------------------ points
    async function refreshPoints() {
      if (!site()) return;
      const key = $('msai-layer').value;
      if (!key) return;
      const b = map.getBounds();
      const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(n => n.toFixed(6)).join(',');
      const token = Symbol(); state.layerFetch = token;
      $('msai-count').textContent = 'Loading ' + key + '…';
      try {
        const r = await api('points/' + encodeURIComponent(state.site) + '/' + encodeURIComponent(key) + '?bbox=' + encodeURIComponent(bbox) + '&limit=4000');
        if (state.layerFetch !== token) return;
        pointsLayer.clearLayers();
        const d = dataset(key) || {};
        r.points.forEach(p => {
          const m = L.circleMarker([p[1], p[0]], {radius: 3.4, weight: 0.5, color: '#222', fillColor: colour(p[2]), fillOpacity: 0.9,
            renderer: canvas, pmIgnore: true});
          m.on('click', () => {
            const box = el('div', {class: 'msai-pop'});
            box.append(el('strong', {}, d.label || key));
            [['Point ID', p[5]], ['Velocity', p[2] === null ? 'n/a' : Number(p[2]).toFixed(2) + ' mm/yr'],
             ['Coherence', p[3] === null ? 'n/a' : p[3]], ['Scatterer', p[4] || 'n/a']].forEach(row => box.append(el('div', {}, row[0] + ': ' + row[1])));
            L.popup().setLatLng([p[1], p[0]]).setContent(box).openOn(map);
          });
          pointsLayer.addLayer(m);
        });
        const layerInfo = (site().layers || {})[key] || {};
        $('msai-count').textContent = r.matched.toLocaleString() + ' points in view' + (r.truncated ? ' (' + r.points.length.toLocaleString() + ' drawn)' : '') +
          (layerInfo.total && layerInfo.count < layerInfo.total ? ' · map shows ' + layerInfo.count.toLocaleString() + ' of ' + layerInfo.total.toLocaleString() + ' points; the AI uses all' : '');
        if (!r.matched && !layerInfo.count) $('msai-count').textContent = 'No points uploaded yet for ' + key + '.';
        $('msai-period').textContent = d.first ? (d.method ? d.method + ' · ' : '') + d.first + ' to ' + d.last + ' · ' + d.observations + ' acquisitions' : '';
      } catch (e) { $('msai-count').textContent = 'Layer error: ' + e.message; }
    }
    let debounce;
    map.on('moveend', () => { clearTimeout(debounce); debounce = setTimeout(refreshPoints, 250); });
    $('msai-layer').addEventListener('change', refreshPoints);
    $('msai-clip').addEventListener('change', () => {
      $('msai-clip-lo').textContent = $('msai-clip').value; $('msai-clip-hi').textContent = $('msai-clip').value; refreshPoints();
    });

    // ------------------------------------------------------------------ drawing and scope
    map.on('pm:create', e => {
      if (state.drawn && map.hasLayer(state.drawn)) map.removeLayer(state.drawn);
      state.drawn = e.layer;
      if (state.drawn.setStyle) state.drawn.setStyle({color: '#f28c28', weight: 3, fillOpacity: 0.12});
      state.drawn.on('pm:remove', () => { state.drawn = null; updateSelection(); });
      state.drawn.on('pm:edit', updateSelection);
      $('msai-scope').value = 'selection';
      updateScope(); updateSelection();
    });
    map.on('pm:remove', updateSelection);
    function drawnGeometry() { return state.drawn && map.hasLayer(state.drawn) ? state.drawn.toGeoJSON().geometry : null; }
    function updateSelection() {
      const g = drawnGeometry();
      $('msai-selection').textContent = g ? 'Drawn: ' + g.type + (g.type === 'Polygon' ? '' : ' · buffer ' + $('msai-buffer').value + ' m') : 'No area drawn';
    }
    $('msai-buffer').addEventListener('change', updateSelection);
    function updateScope() {
      const v = $('msai-scope').value;
      $('msai-structure-box').hidden = v !== 'structure';
      $('msai-draw-box').hidden = v !== 'selection';
      highlightStructure(false);
      defaultQuestion();
    }
    $('msai-scope').addEventListener('change', updateScope);
    const STRUCT_STYLE = {color: '#ffd166', weight: 2, fill: false, dashArray: '5 4'};
    function highlightStructure(zoom) {
      const name = $('msai-scope').value === 'structure' ? $('msai-structure').value : null;
      structLayer.eachLayer(l => {
        if (!l.feature || !l.setStyle) return;
        const on = l.feature.properties.name === name;
        l.setStyle(on ? {color: '#f28c28', weight: 3.5, fill: true, fillOpacity: 0.08, dashArray: null} : STRUCT_STYLE);
        if (on) { l.bringToFront(); if (zoom && l.getBounds) map.fitBounds(l.getBounds().pad(1.5), {maxZoom: 17}); }
      });
    }
    $('msai-structure').addEventListener('change', () => { defaultQuestion(); highlightStructure(true); });
    let edited = false;
    $('msai-question').addEventListener('input', () => { edited = true; });
    function defaultQuestion() {
      if (edited || !site()) return;
      const v = $('msai-scope').value;
      const q = v === 'global' ? 'Where are the strongest candidate clusters of motion in the analysis window? Show them on the map and explain the limitations.'
        : v === 'structure' ? 'How has ' + ($('msai-structure').selectedOptions[0] || {}).textContent + ' moved over the whole period? Give the rate with its uncertainty.'
        : 'How has the drawn area moved over the whole period? Give the rate with its uncertainty and explain the limitations.';
      $('msai-question').value = q;
    }

    // ------------------------------------------------------------------ answers
    function drawAreas(items) {
      areaLayer.clearLayers();
      const box = $('msai-areas'); box.textContent = '';
      if (!Array.isArray(items) || !items.length) return;
      box.append(el('h4', {}, 'Candidate areas outlined by the AI (' + items.length + ')'),
                 el('p', {class: 'msai-muted'}, 'Screening hulls, not validated deformation or hazard boundaries. Click to zoom.'));
      items.forEach((f, i) => {
        const p = f.properties || {};
        const layer = L.geoJSON(f, {pmIgnore: true, style: {color: '#e4572e', weight: 3, fillOpacity: 0.15, pmIgnore: true, renderer: top}});
        layer.bindPopup(el('div', {}, (p.title || 'Candidate area') + ' · ' + p.count + ' points · ' + p.value + ' mm/yr'));
        layer.addTo(areaLayer);
        const b = el('button', {type: 'button', class: 'msai-area-button'}, (i + 1) + '. ' + (p.title || p.dataset) + ' · ' + p.count + ' points · ' + p.value + ' mm/yr');
        b.addEventListener('click', () => {
          const bounds = layer.getBounds(); if (bounds.isValid()) map.fitBounds(bounds.pad(0.6), {maxZoom: 17});
          if (dataset(p.dataset)) { $('msai-layer').value = p.dataset; refreshPoints(); }
        });
        box.appendChild(b);
      });
      const all = L.featureGroup(areaLayer.getLayers());
      if (all.getBounds().isValid()) map.fitBounds(all.getBounds().pad(0.4), {maxZoom: 16});
    }
    function drawCharts(stats) {
      const panel = $('msai-charts'); panel.textContent = '';
      (Array.isArray(stats) ? stats : []).forEach(item => {
        if (!item || !Array.isArray(item.series)) return;
        const s = item.series.filter(r => Array.isArray(r) && r.length >= 2 && Number.isFinite(Number(r[1])));
        if (s.length < 3) return;
        const w = 760, h = 250, pl = 52, pr = 16, pt = 16, pb = 34;
        const t = s.map(r => Date.parse(r[0])), y = s.map(r => Number(r[1]));
        let lo = Math.min(0, ...y), hi = Math.max(0, ...y); if (hi === lo) { hi += 1; lo -= 1; }
        const X = v => pl + (v - t[0]) * (w - pl - pr) / Math.max(1, t[t.length - 1] - t[0]);
        const Y = v => pt + (hi - v) * (h - pt - pb) / (hi - lo);
        const ns = 'http://www.w3.org/2000/svg';
        const mk = (tag, a, text) => { const n = document.createElementNS(ns, tag); Object.entries(a).forEach(([k, v]) => n.setAttribute(k, String(v))); if (text !== undefined) n.textContent = text; return n; };
        const svg = mk('svg', {viewBox: '0 0 ' + w + ' ' + h, role: 'img', 'aria-label': 'Median displacement history'});
        svg.append(mk('line', {x1: pl, y1: Y(0), x2: w - pr, y2: Y(0), stroke: '#c4ced4', 'stroke-dasharray': '4 3'}),
                   mk('line', {x1: pl, y1: pt, x2: pl, y2: h - pb, stroke: '#8b9ca6'}),
                   mk('line', {x1: pl, y1: h - pb, x2: w - pr, y2: h - pb, stroke: '#8b9ca6'}),
                   mk('path', {d: s.map((r, i) => (i ? 'L' : 'M') + X(t[i]).toFixed(1) + ' ' + Y(y[i]).toFixed(1)).join(' '), fill: 'none', stroke: '#126a86', 'stroke-width': 2.2}),
                   mk('text', {x: pl - 6, y: Y(hi) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#5b6c77'}, hi.toFixed(1)),
                   mk('text', {x: pl - 6, y: Y(lo) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#5b6c77'}, lo.toFixed(1)),
                   mk('text', {x: 12, y: (pt + h - pb) / 2, 'font-size': 11, fill: '#5b6c77', transform: 'rotate(-90 12 ' + (pt + h - pb) / 2 + ')', 'text-anchor': 'middle'}, 'mm'),
                   mk('text', {x: pl, y: h - 10, 'font-size': 11, fill: '#5b6c77'}, s[0][0]),
                   mk('text', {x: w - pr, y: h - 10, 'font-size': 11, fill: '#5b6c77', 'text-anchor': 'end'}, s[s.length - 1][0]));
        const d = dataset(item.dataset) || {};
        const card = el('div', {class: 'msai-chart'});
        const rate = item.median_rate ? ' · median rate ' + Number(item.median_rate.rate_mm_yr).toFixed(1) + ' ± ' + Number(item.median_rate.ci95_mm_yr).toFixed(1) + ' mm/yr' : '';
        card.append(el('h4', {}, (d.label || item.dataset) + ' — ' + (item.point_count || item.points || 0) + ' points' + rate),
                    el('small', {}, item.series_label ? item.series_label : 'Median displacement of the selected points (mm), relative to the first date'), svg);
        panel.appendChild(card);
      });
    }
    async function poll(id) {
      for (let i = 0; i < 240; i++) {
        await new Promise(r => setTimeout(r, 2500));
        const r = await api('job/' + encodeURIComponent(id));
        if (r.status === 'done' || r.status === 'error') {
          $('msai-answer').textContent = r.answer || 'No text returned.';
          $('msai-ask-status').textContent = r.status === 'done' ? 'Analysis complete.' : 'The connector reported an error.';
          drawCharts(r.statistics); drawAreas(r.annotations);
          return;
        }
        $('msai-ask-status').textContent = r.status === 'processing' ? 'Analysing the measurements on the research computer…' : 'Waiting in the queue…';
      }
      throw new Error('No answer after 10 minutes; the research computer may be busy. Try again later.');
    }
    $('msai-ask').addEventListener('click', async () => {
      if (state.busy || !site()) return;
      const scope = $('msai-scope').value;
      const question = $('msai-question').value.trim();
      if (question.length < 8) { $('msai-ask-status').textContent = 'Please write a question.'; return; }
      const body = {site: state.site, scope: scope, dataset: $('msai-dataset').value, question: question,
                    radius_m: Number($('msai-buffer').value) || 200};
      if (scope === 'selection') {
        body.geometry = drawnGeometry();
        if (!body.geometry) { $('msai-ask-status').textContent = 'Draw a marker, line, rectangle or polygon first.'; return; }
      }
      if (scope === 'structure') body.structure = $('msai-structure').value;
      state.busy = true; updateStatus();
      $('msai-answer').textContent = ''; $('msai-charts').textContent = ''; $('msai-areas').textContent = ''; areaLayer.clearLayers();
      $('msai-ask-status').textContent = 'Sending…';
      try {
        const job = await api('ask', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
        await poll(job.job_id);
      } catch (e) { $('msai-ask-status').textContent = 'Question failed: ' + e.message; }
      finally { state.busy = false; updateStatus(); }
    });

    loadStatus(true);
    setInterval(() => loadStatus(false), 40000);
    setTimeout(() => map.invalidateSize(), 500);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
