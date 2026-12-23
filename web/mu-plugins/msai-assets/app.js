/* Multisite InSAR AI map (msai/v1). One page for all case sites; each site's connector answers its own questions.
   v1.1.0: every layer of every site is shown by default; L (location), D (data), A (area of interest), B (base map)
   buttons sit top right on the map.
   v1.1.2: the AI follows the map buttons: A chooses the area (default: all sites), D chooses the products. */
(function () {
  'use strict';
  // Country of each case site, and track numbers for products whose label does not name them.
  const COUNTRY = {cancano: 'Italy', indirasagar: 'India', kaligandaki: 'Nepal'};
  const COUNTRY_ORDER = ['cancano', 'indirasagar', 'kaligandaki'];
  const TRACKS = {
    cancano: {ascending: 'track 15', descending: 'track 168', vertical: 'tracks 15 + 168', east: 'tracks 15 + 168'},
    kaligandaki: {vertical: 'tracks 158 + 92', east: 'tracks 158 + 92'},
    indirasagar: {os_descending: 'track 63'}
  };
  function start() {
    const root = document.getElementById('msai-app');
    if (!root) return;
    const $ = id => document.getElementById(id);
    const rest = window.MsaiConfig && window.MsaiConfig.rest;
    if (!rest || !window.L || !L.PM) {
      $('msai-count').textContent = 'Could not load the map libraries. Check the browser network console.';
      return;
    }
    // enabled: "site|dataset" ids drawn on the map. null until the first status arrives, then every layer is on.
    const state = {sites: {}, order: [], site: null, allSites: true, busy: false, drawn: null, enabled: null, cache: {}, fetchToken: null};

    // ------------------------------------------------------------------ map
    const map = L.map('msai-map', {preferCanvas: true, zoomControl: true}).setView([30, 40], 3);
    const osm = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors'});
    const imagery = L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
      maxZoom: 19, attribution: 'Imagery &copy; Esri, Maxar, Earthstar Geographics and the GIS User Community'});
    const BASES = [['Satellite imagery', imagery], ['OpenStreetMap', osm]];
    imagery.addTo(map);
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
    const siteLayer = L.layerGroup().addTo(map);   // every site's outline and label, visible when zoomed out
    const groups = {};                              // "site|dataset" -> layerGroup of points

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
    const dataset = key => ((site() || {}).datasets || []).find(d => d.key === key);
    const siteName = key => (state.sites[key] || {}).label || key;
    const isOpen = key => /^os_/.test(key);
    function layerLabel(siteKey, d, short) {
      let label = d.label || d.key;
      const t = (TRACKS[siteKey] || {})[d.key];
      if (t && !/track/i.test(label)) label += ' · ' + t;
      if (short) label = label.replace(/\s*\(open source, HyP3 \+ MintPy decomposition\)/i, ' (decomposition)')
                              .replace(/\s*\(open source, HyP3 \+ MintPy\)/i, '')
                              .replace(/\(ascending \+ descending( PS)? decomposition\)/i, '(asc + desc decomposition)');
      return label;
    }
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

    // The old single-layer list is replaced by the D button; the sidebar shows a short summary instead.
    const layerSelect = $('msai-layer');
    const layerLabelEl = root.querySelector('label[for="msai-layer"]');
    const summary = el('div', {id: 'msai-layer-summary', class: 'msai-selection'}, 'Loading layers…');
    layerSelect.hidden = true; layerSelect.setAttribute('aria-hidden', 'true');
    if (layerLabelEl) layerLabelEl.textContent = 'Data shown on the map';
    layerSelect.insertAdjacentElement('afterend', summary);

    // ------------------------------------------------------------------ L / D / A / B buttons (top right)
    const menus = {};
    let openMenu = null;
    const Buttons = L.Control.extend({options: {position: 'topright'}, onAdd: function () {
      const box = L.DomUtil.create('div', 'leaflet-bar msai-btns');
      [['L', 'Location'], ['D', 'Data'], ['A', 'Area of interest'], ['B', 'Base map']].forEach(([k, tip]) => {
        const a = L.DomUtil.create('a', 'msai-btn', box);
        a.href = '#'; a.setAttribute('role', 'button'); a.setAttribute('aria-label', tip); a.title = tip;
        a.textContent = k; a.appendChild(el('span', {class: 'msai-tip'}, tip));
        a.addEventListener('click', e => { e.preventDefault(); toggleMenu(k, a); });
        menus[k] = {button: a};
      });
      const panel = L.DomUtil.create('div', 'msai-menu', box);
      menus.panel = panel;
      L.DomEvent.disableClickPropagation(box); L.DomEvent.disableScrollPropagation(box);
      return box;
    }});
    new Buttons().addTo(map);
    function toggleMenu(k, a) {
      const panel = menus.panel;
      Object.keys(menus).forEach(x => { if (menus[x].button) menus[x].button.classList.remove('msai-open'); });
      if (openMenu === k) { openMenu = null; panel.classList.remove('msai-show'); return; }
      openMenu = k; a.classList.add('msai-open');
      panel.style.top = '0px';
      renderMenu();
      panel.classList.add('msai-show');
    }
    function closeMenu() {
      openMenu = null; menus.panel.classList.remove('msai-show');
      Object.keys(menus).forEach(x => { if (menus[x].button) menus[x].button.classList.remove('msai-open'); });
    }
    map.on('click', closeMenu);
    function opt(text, current, onClick, extraClass) {
      const b = el('button', {type: 'button', class: 'msai-opt' + (current ? ' msai-current' : '') + (extraClass ? ' ' + extraClass : '')}, text);
      b.addEventListener('click', e => { e.preventDefault(); onClick(); renderMenu(); });
      return b;
    }
    function renderMenu() {
      const p = menus.panel; if (!openMenu) return;
      p.textContent = '';
      const title = t => p.appendChild(el('div', {class: 'msai-menu-title'}, t));
      const sub = t => p.appendChild(el('div', {class: 'msai-menu-sub'}, t));
      const known = COUNTRY_ORDER.filter(k => state.sites[k]).concat(state.order.filter(k => !COUNTRY_ORDER.includes(k)));
      if (openMenu === 'L') {
        title('Location');
        p.appendChild(opt('All three countries', false, () => { fitAllSites(); closeMenu(); }));
        known.forEach(k => p.appendChild(opt((COUNTRY[k] || siteName(k)) + ' · ' + shortSite(k), false, () => { chooseSite(k, true); closeMenu(); })));
      } else if (openMenu === 'D') {
        title('Data');
        const all = allIds(), on = all.filter(id => state.enabled.has(id)).length;
        p.appendChild(opt('All data of all sites', on === all.length, () => { all.forEach(id => state.enabled.add(id)); refreshPoints(); }));
        p.appendChild(opt('Hide all', on === 0, () => { state.enabled.clear(); refreshPoints(); }));
        [['ENVI (SARscape)', k => !isOpen(k)], ['MintPy (open source, HyP3)', isOpen]].forEach(([fam, test]) => {
          const famIds = all.filter(id => test(id.split('|')[1]));
          if (!famIds.length) return;
          const famOn = famIds.every(id => state.enabled.has(id));
          p.appendChild(opt(fam, famOn, () => { famIds.forEach(id => famOn ? state.enabled.delete(id) : state.enabled.add(id)); refreshPoints(); }, 'msai-opt-head'));
          known.forEach(sk => {
            const ds = (state.sites[sk].datasets || []).filter(d => test(d.key));
            if (!ds.length) return;
            sub(shortSite(sk) + ' (' + (COUNTRY[sk] || '') + ')');
            ds.forEach(d => {
              const id = sk + '|' + d.key;
              p.appendChild(opt(layerLabel(sk, d, true), state.enabled.has(id), () => {
                state.enabled.has(id) ? state.enabled.delete(id) : state.enabled.add(id); refreshPoints();
              }));
            });
          });
        });
      } else if (openMenu === 'A') {
        title('Area of interest');
        const scope = $('msai-scope').value;
        p.appendChild(opt('All sites', state.allSites, () => { setAllSites(true); fitAllSites(); closeMenu(); }));
        known.forEach(k => p.appendChild(opt(shortSite(k), !state.allSites && k === state.site && scope === 'global', () => {
          state.allSites = false; $('msai-scope').value = 'global'; chooseSite(k, true); closeMenu();
        })));
        const st = ((site() || {}).structures || {}).features || [];
        if (st.length) {
          sub('Structures at ' + shortSite(state.site));
          st.forEach(f => {
            const name = f.properties.name;
            p.appendChild(opt(f.properties.label || name, !state.allSites && scope === 'structure' && $('msai-structure').value === name, () => {
              state.allSites = false; $('msai-scope').value = 'structure'; $('msai-structure').value = name;
              updateScope(); highlightStructure(true); closeMenu();
            }));
          });
        }
        p.appendChild(opt(drawnGeometry() ? 'Selected area (drawn)' : 'Selected area: draw on the map', !state.allSites && scope === 'selection', () => {
          state.allSites = false; $('msai-scope').value = 'selection'; updateScope(); closeMenu();
          if (!drawnGeometry()) map.pm.enableDraw('Rectangle');
        }));
      } else if (openMenu === 'B') {
        title('Base map');
        BASES.forEach(([name, layer]) => p.appendChild(opt(name, map.hasLayer(layer), () => {
          BASES.forEach(([, l]) => { if (map.hasLayer(l)) map.removeLayer(l); });
          layer.addTo(map); layer.bringToBack();
        })));
      }
    }
    function shortSite(k) { return siteName(k).replace(/\s*\((Nepal|India|Italy)\)\s*$/i, ''); }
    function allIds() {
      const ids = [];
      state.order.forEach(sk => (state.sites[sk].datasets || []).forEach(d => ids.push(sk + '|' + d.key)));
      return ids;
    }

    // ------------------------------------------------------------------ sites
    function renderSiteButtons() {
      const nav = $('msai-sites');
      nav.textContent = '';
      state.order.forEach(key => {
        const s = state.sites[key];
        const b = el('button', {type: 'button', 'data-site': key, 'aria-pressed': String(!state.allSites && key === state.site)});
        b.append(el('span', {class: 'msai-dot ' + (s.online ? 'on' : 'off'), title: s.online ? 'AI online' : 'AI offline'}),
                 document.createTextNode(s.label || key));
        b.addEventListener('click', () => { state.allSites = false; $('msai-scope').value = 'global'; chooseSite(key, true); });
        nav.appendChild(b);
      });
      if (!state.order.length) { nav.textContent = 'No site has been published yet. The research computer must run "msai web".'; return; }
      const all = el('button', {type: 'button', 'aria-pressed': String(state.allSites), title: 'Zoom out to see every case site'}, 'All sites');
      all.addEventListener('click', () => { setAllSites(true); fitAllSites(); });
      nav.appendChild(all);
      renderSiteOutlines();
    }
    function siteBounds(s) {
      return s && Array.isArray(s.bbox) && s.bbox.length === 4 ? L.latLngBounds([[s.bbox[1], s.bbox[0]], [s.bbox[3], s.bbox[2]]]) : null;
    }
    function renderSiteOutlines() {
      siteLayer.clearLayers();
      state.order.forEach(key => {
        const s = state.sites[key], b = siteBounds(s);
        if (!b) return;
        const label = s.label || key, active = key === state.site;
        L.rectangle(b, {color: active ? '#ffd166' : '#ffffff', weight: active ? 2 : 1.5, fill: false, pmIgnore: true, interactive: false, renderer: top})
          .addTo(siteLayer);
        L.marker(b.getCenter(), {pmIgnore: true, title: label, riseOnHover: true})
          .bindTooltip(label + ' (click to open)', {direction: 'top'})
          .on('click', () => chooseSite(key, true))
          .addTo(siteLayer);
      });
    }
    function toggleSiteOutlines() {   // hide the site markers once zoomed in, so they never cover the points
      if (map.getZoom() <= 10) { if (!map.hasLayer(siteLayer)) siteLayer.addTo(map); }
      else if (map.hasLayer(siteLayer)) map.removeLayer(siteLayer);
    }
    map.on('zoomend', toggleSiteOutlines);
    function fitAllSites() {
      const all = L.latLngBounds([]);
      state.order.forEach(key => { const b = siteBounds(state.sites[key]); if (b) all.extend(b); });
      if (all.isValid()) map.fitBounds(all.pad(0.3), {maxZoom: 6});
    }
    function fillSelect(sel, items, keep) {
      const old = sel.value;
      sel.textContent = '';
      items.forEach(([v, t]) => sel.appendChild(option(v, t)));
      if (keep && items.some(([v]) => v === old)) sel.value = old;
    }
    // Make a site the one the AI answers for. fit: also zoom the map to it.
    function chooseSite(key, fit) {
      if (!state.sites[key]) return;
      const changed = key !== state.site;
      state.site = key;
      const s = site();
      renderSiteButtons();
      if (fit) { try { history.replaceState(null, '', '#' + key); } catch (e) { /* ignore */ } }
      $('msai-site-text').textContent = (s.description ? s.description.charAt(0).toUpperCase() + s.description.slice(1) + '. ' : '') + (s.note || '');
      if (changed) {
        const ds = (s.datasets || []).map(d => [d.key, layerLabel(key, d, false)]);
        fillSelect(layerSelect, ds, false);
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
        edited = false;
      }
      if (fit && Array.isArray(s.bbox)) {
        map.fitBounds([[s.bbox[1], s.bbox[0]], [s.bbox[3], s.bbox[2]]], {padding: [20, 20], maxZoom: s.zoom || 16});
      }
      updateScope(); updateStatus(); renderMenu();
    }
    function updateStatus() {
      const s = site();
      if (!s) { $('msai-status').textContent = 'No site online'; $('msai-ask').disabled = true; return; }
      updateTarget();
      if (state.allSites) {
        const on = state.order.filter(k => state.sites[k].online).length;
        $('msai-status').textContent = (on ? '● AI connected for ' : '○ AI offline · ') + on + ' of ' + state.order.length + ' sites';
        $('msai-status').className = 'msai-status ' + (on ? 'on' : 'off');
        $('msai-ask').disabled = !on || state.busy;
        return;
      }
      $('msai-status').textContent = s.online ? '● AI for ' + (s.label || state.site) + ' connected' : '○ AI offline for this site — map available';
      $('msai-status').className = 'msai-status ' + (s.online ? 'on' : 'off');
      $('msai-ask').disabled = !s.online || state.busy;
    }
    async function loadStatus(first) {
      try {
        const r = await api('status');
        state.sites = r.sites || {}; state.order = r.order || [];
        if (state.enabled === null) state.enabled = new Set(allIds());   // default: all data of all sites
        if (first) {
          const wanted = (location.hash || '').replace('#', '');
          if (!state.order.length) { renderSiteButtons(); updateStatus(); return; }
          if (state.sites[wanted]) state.allSites = false;   // a link to one site (#kaligandaki) opens that site
          chooseSite(state.sites[wanted] ? wanted : state.order[0], !!state.sites[wanted]);
          if (!state.sites[wanted]) fitAllSites();
          refreshPoints();
        } else { renderSiteButtons(); updateStatus(); }
      } catch (e) {
        $('msai-status').textContent = 'Map online · status unavailable (' + e.message + ')';
      }
    }
    // When the map is zoomed onto one site, the AI follows it.
    function followView() {
      if (map.getZoom() < 10) return;
      const c = map.getCenter();
      const hit = state.order.find(k => { const b = siteBounds(state.sites[k]); return b && b.pad(0.2).contains(c); });
      if (hit && hit !== state.site) chooseSite(hit, false);
    }

    // ------------------------------------------------------------------ points (all enabled layers of all sites)
    function drawPoints(id, pts) {
      const [sk, key] = id.split('|');
      const g = groups[id] || (groups[id] = L.layerGroup().addTo(pointsLayer));
      g.clearLayers();
      const d = (state.sites[sk].datasets || []).find(x => x.key === key) || {key: key};
      const label = shortSite(sk) + ' · ' + (isOpen(key) ? 'MintPy: ' : 'ENVI: ') + layerLabel(sk, d, true);
      const r = map.getZoom() >= 12 ? 3.4 : map.getZoom() >= 9 ? 2.6 : 2;
      pts.forEach(p => {
        const m = L.circleMarker([p[1], p[0]], {radius: r, weight: 0.4, color: '#222', fillColor: colour(p[2]), fillOpacity: 0.9,
          renderer: canvas, pmIgnore: true});
        m.on('click', () => {
          const box = el('div', {class: 'msai-pop'});
          box.append(el('strong', {}, label));
          [['Point ID', p[5]], ['Velocity', p[2] === null ? 'n/a' : Number(p[2]).toFixed(2) + ' mm/yr'],
           ['Coherence', p[3] === null ? 'n/a' : p[3]], ['Scatterer', p[4] || 'n/a']].forEach(row => box.append(el('div', {}, row[0] + ': ' + row[1])));
          L.popup().setLatLng([p[1], p[0]]).setContent(box).openOn(map);
        });
        g.addLayer(m);
      });
    }
    async function refreshPoints() {
      if (!state.enabled) return;
      const view = map.getBounds(), zoom = map.getZoom();
      const wanted = allIds().filter(id => state.enabled.has(id));
      Object.keys(groups).forEach(id => { if (!state.enabled.has(id)) groups[id].clearLayers(); });
      const inView = wanted.filter(id => { const b = siteBounds(state.sites[id.split('|')[0]]); return b && b.intersects(view); });
      wanted.filter(id => !inView.includes(id)).forEach(id => { if (groups[id]) groups[id].clearLayers(); });
      const token = Symbol(); state.fetchToken = token;
      const zoomedOut = zoom < 10;
      const limit = zoomedOut ? 1200 : Math.max(1500, Math.min(4000, Math.floor(20000 / Math.max(1, inView.length))));
      $('msai-count').textContent = inView.length ? 'Loading ' + inView.length + ' layers…' : 'No site in view. Use L (location) to go to a site.';
      let matched = 0, drawn = 0, failed = 0;
      await Promise.all(inView.map(async id => {
        const [sk, key] = id.split('|');
        let b = view;
        if (zoomedOut) b = siteBounds(state.sites[sk]);   // whole site, cached: panning does not reload it
        const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(n => n.toFixed(6)).join(',');
        const cacheKey = id + '@' + bbox + '@' + limit;
        try {
          const r = state.cache[cacheKey] || await api('points/' + encodeURIComponent(sk) + '/' + encodeURIComponent(key) +
            '?bbox=' + encodeURIComponent(bbox) + '&limit=' + limit);
          if (zoomedOut) state.cache[cacheKey] = r;
          if (state.fetchToken !== token) return;
          drawPoints(id, r.points); matched += r.matched; drawn += r.points.length;
        } catch (e) { failed++; }
      }));
      if (state.fetchToken !== token) return;
      const sitesShown = new Set(inView.map(id => id.split('|')[0]));
      $('msai-count').textContent = inView.length
        ? inView.length + ' layers from ' + sitesShown.size + ' site' + (sitesShown.size > 1 ? 's' : '') + ' · ' + drawn.toLocaleString() + ' points drawn' +
          (matched > drawn ? ' (sample of ' + matched.toLocaleString() + '; zoom in for more)' : '') + (failed ? ' · ' + failed + ' layer(s) failed to load' : '')
        : (wanted.length ? 'No site in view. Use L (location) to go to a site.' : 'All layers are hidden. Use D (data) to show them.');
      const total = allIds().length;
      summary.textContent = wanted.length === total ? 'All data of all sites (' + total + ' layers). Use D on the map to choose layers.'
        : wanted.length + ' of ' + total + ' layers shown. Use D on the map to choose layers.';
      $('msai-period').textContent = '';
      if (openMenu === 'D') renderMenu();
      updateTarget();
    }
    let debounce;
    map.on('moveend', () => { followView(); clearTimeout(debounce); debounce = setTimeout(refreshPoints, 250); });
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
      // the AI of the site that contains the drawn shape answers
      const c = state.drawn.getBounds ? state.drawn.getBounds().getCenter() : state.drawn.getLatLng();
      const hit = state.order.find(k => { const b = siteBounds(state.sites[k]); return b && b.contains(c); });
      state.allSites = false;
      if (hit && hit !== state.site) chooseSite(hit, false);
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
      defaultQuestion(); updateTarget();
    }
    // What the AI will analyse, taken from the A (area) and D (data) buttons on the map.
    function setAllSites(on) {
      state.allSites = on;
      if (on) $('msai-scope').value = 'global';
      renderSiteButtons(); updateScope(); updateStatus(); renderMenu();
    }
    // Product sent to a site's AI: the one layer shown for that site, otherwise all its products. null = none shown.
    function askDataset(sk) {
      const ds = (state.sites[sk].datasets || []).map(d => d.key);
      const on = state.enabled ? ds.filter(k => state.enabled.has(sk + '|' + k)) : ds;
      return !on.length ? null : on.length === 1 ? on[0] : 'all';
    }
    function updateTarget() {
      const box = $('msai-target'); if (!box || !site()) return;
      const scope = $('msai-scope').value;
      const dsText = sk => { const d = askDataset(sk); if (d === null) return 'no product shown'; if (d === 'all') return 'all products';
        return layerLabel(sk, (state.sites[sk].datasets || []).find(x => x.key === d) || {key: d}, true); };
      let area, data;
      if (state.allSites) {
        area = 'All sites (each site answers separately)';
        data = state.order.map(k => shortSite(k) + ': ' + dsText(k)).join(' · ');
      } else {
        area = scope === 'selection' ? 'Drawn area at ' + shortSite(state.site)
          : scope === 'structure' ? (($('msai-structure').selectedOptions[0] || {}).textContent || 'Structure') + ' at ' + shortSite(state.site)
          : shortSite(state.site) + ' (whole analysis window)';
        data = dsText(state.site);
      }
      box.textContent = '';
      box.append(el('div', {}, 'Area (A on the map): ' + area), el('div', {}, 'Data (D on the map): ' + data));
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
    $('msai-structure').addEventListener('change', () => { defaultQuestion(); highlightStructure(true); updateTarget(); });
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
    function drawAreas(items, sk, append, prefix) {
      sk = sk || state.site;
      if (!append) areaLayer.clearLayers();
      const box = $('msai-areas'); if (!append) box.textContent = '';
      if (!Array.isArray(items) || !items.length) return;
      box.append(el('h4', {}, (prefix || '') + 'Candidate areas outlined by the AI (' + items.length + ')'),
                 el('p', {class: 'msai-muted'}, 'Screening hulls, not validated deformation or hazard boundaries. Click to zoom.'));
      items.forEach((f, i) => {
        const p = f.properties || {};
        const layer = L.geoJSON(f, {pmIgnore: true, style: {color: '#e4572e', weight: 3, fillOpacity: 0.15, pmIgnore: true, renderer: top}});
        layer.bindPopup(el('div', {}, (p.title || 'Candidate area') + ' · ' + p.count + ' points · ' + p.value + ' mm/yr'));
        layer.addTo(areaLayer);
        const b = el('button', {type: 'button', class: 'msai-area-button'}, (i + 1) + '. ' + (p.title || p.dataset) + ' · ' + p.count + ' points · ' + p.value + ' mm/yr');
        b.addEventListener('click', () => {
          const bounds = layer.getBounds(); if (bounds.isValid()) map.fitBounds(bounds.pad(0.6), {maxZoom: 17});
          if ((state.sites[sk].datasets || []).some(d => d.key === p.dataset)) { state.enabled.add(sk + '|' + p.dataset); refreshPoints(); }
        });
        box.appendChild(b);
      });
      const all = L.featureGroup(areaLayer.getLayers());
      if (all.getBounds().isValid()) map.fitBounds(all.getBounds().pad(0.4), {maxZoom: 16});
    }
    function drawCharts(stats, sk, append, prefix) {
      sk = sk || state.site;
      const panel = $('msai-charts'); if (!append) panel.textContent = '';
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
        const d = (state.sites[sk].datasets || []).find(x => x.key === item.dataset) || {};
        const card = el('div', {class: 'msai-chart'});
        const rate = item.median_rate ? ' · median rate ' + Number(item.median_rate.rate_mm_yr).toFixed(1) + ' ± ' + Number(item.median_rate.ci95_mm_yr).toFixed(1) + ' mm/yr' : '';
        card.append(el('h4', {}, (prefix || '') + (d.label || item.dataset) + ' — ' + (item.point_count || item.points || 0) + ' points' + rate),
                    el('small', {}, item.series_label ? item.series_label : 'Median displacement of the selected points (mm), relative to the first date'), svg);
        panel.appendChild(card);
      });
    }
    async function poll(id, who) {
      for (let i = 0; i < 240; i++) {
        await new Promise(r => setTimeout(r, 2500));
        const r = await api('job/' + encodeURIComponent(id));
        if (r.status === 'done' || r.status === 'error') return r;
        $('msai-ask-status').textContent = (who || '') + (r.status === 'processing' ? 'Analysing the measurements on the research computer…' : 'Waiting in the queue…');
      }
      throw new Error('No answer after 10 minutes; the research computer may be busy. Try again later.');
    }
    $('msai-ask').addEventListener('click', async () => {
      if (state.busy || !site()) return;
      const scope = state.allSites ? 'global' : $('msai-scope').value;
      const question = $('msai-question').value.trim();
      if (question.length < 8) { $('msai-ask-status').textContent = 'Please write a question.'; return; }
      if (state.allSites) { askAllSites(question); return; }
      const ds = askDataset(state.site);
      if (ds === null) { $('msai-ask-status').textContent = 'No product of this site is shown. Use D on the map to show one.'; return; }
      $('msai-dataset').value = ds;
      const body = {site: state.site, scope: scope, dataset: ds, question: question,
                    radius_m: Number($('msai-buffer').value) || 200};
      if (scope === 'selection') {
        body.geometry = drawnGeometry();
        if (!body.geometry) { $('msai-ask-status').textContent = 'Draw a marker, line, rectangle or polygon first.'; return; }
      }
      if (scope === 'structure') body.structure = $('msai-structure').value;
      body.question = startTurn(question);
      state.busy = true; updateStatus();
      $('msai-answer').textContent = ''; $('msai-charts').textContent = ''; $('msai-areas').textContent = ''; areaLayer.clearLayers();
      $('msai-ask-status').textContent = 'Sending…';
      try {
        const job = await api('ask', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
        const r = await poll(job.job_id);
        $('msai-answer').textContent = r.answer || 'No text returned.';
        $('msai-ask-status').textContent = r.status === 'done' ? 'Analysis complete.' : 'The connector reported an error.';
        addChat('a', gist(r.answer || 'No text returned.'));
        drawCharts(r.statistics); drawAreas(r.annotations);
      } catch (e) { $('msai-ask-status').textContent = 'Question failed: ' + e.message; addChat('a', 'Question failed: ' + e.message); }
      finally { state.busy = false; updateStatus(); }
    });
    // Conversation in the side panel: short answers here, the full text under "Detailed explanation".
    function addChat(who, text) {
      const box = $('msai-chat'); if (!box) return;
      box.appendChild(el('div', {class: 'msai-msg ' + (who === 'q' ? 'msai-q' : 'msai-a')}, text));
      box.scrollTop = box.scrollHeight;
    }
    // Short answer = first paragraph of the text (the connector writes it from the measurements), cut at a line or sentence.
    function gist(text) {
      const para = String(text || '').split(/\n\s*\n/).map(x => x.replace(/^==.*==\s*$/gm, '').trim()).find(x => x) || '';
      if (para.length <= 1500) return para;
      const cut = para.slice(0, 1500), end = Math.max(cut.lastIndexOf('\n'), cut.lastIndexOf('. ') + 1);
      return cut.slice(0, end > 200 ? end : 1500).trim() + ' …';
    }
    // Sites that a question names (site or structure name); a follow-up such as "is it seasonal?" stays with the last sites.
    const SITE_RE = {cancano: /\bcancano\b|\b(san |s\.? ?)giacomo\b|\bitaly\b/i, indirasagar: /\bindira ?sagar\b|\bjag ?murti\b|\bindia\b/i,
      kaligandaki: /\bkali ?gandaki\b|\bnepal\b/i};
    function sitesNamed(question) {
      const low = question.toLowerCase();
      let hit = state.order.filter(k => SITE_RE[k] && SITE_RE[k].test(question));
      if (!hit.length) hit = state.order.filter(k => ((state.sites[k].structures || {}).features || []).some(f =>
        [f.properties.name, f.properties.label].some(n => n && n.length > 5 && low.includes(String(n).toLowerCase()))));
      if (!hit.length && state.lastSites && /\b(it|its|that|this|they|them|there|same)\b/i.test(question)) hit = state.lastSites;
      return hit;
    }
    // Show the question in the conversation, clear the box for a follow-up, and give the AI the previous question as context.
    function startTurn(question) {
      addChat('q', question);
      $('msai-question').value = ''; $('msai-question').placeholder = 'Ask a follow-up question…'; edited = true;
      let send = question;
      if (state.lastQ) {
        const withCtx = 'Follow-up to my earlier question "' + state.lastQ + '": ' + question;
        if (new TextEncoder().encode(withCtx).length <= 590) send = withCtx;
      }
      state.lastQ = question;
      return send;
    }
    // A = All sites: every online site's AI answers the same question for its whole analysis window, one after the other.
    // One overall introduction for all sites, written in the page from the published site descriptions.
    const ABOUT_RE = /(who are you|what are you|what (can|do) you|what can i ask|which sites|only about|do you (only )?answer|capabilit|introduce yourself|^\s*(help|hi|hello)\b)/i;
    function monthText(d) {
      const m = /^(\d{4})-(\d{2})/.exec(d || ''); if (!m) return '';
      return ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'][Number(m[2]) - 1] + ' ' + m[1];
    }
    function overview(full) {
      let first = '', last = '';
      const lines = state.order.map(k => {
        const s = state.sites[k], ds = s.datasets || [];
        ds.forEach(d => { if (d.first && (!first || d.first < first)) first = d.first; if (d.last && d.last > last) last = d.last; });
        const nOpen = ds.filter(d => isOpen(d.key)).length, nEnvi = ds.length - nOpen;
        const st = ((s.structures || {}).features || []).map(f => f.properties.label || f.properties.name);
        return '- ' + siteName(k) + ': ' + ds.length + (ds.length === 1 ? ' product (' : ' products (') + nEnvi + ' ENVI SARscape' + (nOpen ? ', ' + nOpen + ' open source HyP3 + MintPy' : '') + ')' +
          (full && st.length ? '; structures: ' + st.join(', ') : '') + (s.online ? '' : ' (AI offline now)');
      });
      const period = first && last ? ', measured by Sentinel-1 radar satellites from ' + monthText(first) + ' to ' + monthText(last) : '';
      let t = 'I am the multisite InSAR assistant. I answer questions about ground and structure motion at ' + state.order.length +
        ' case sites' + (full ? ', not only Kali Gandaki' : '') + period + ':\n' + lines.join('\n');
      if (full) t += '\n\nHow to use me:\n' +
        '- A on the map chooses the area: All sites (each site answers in turn), one site, one of its named structures, or an area you draw.\n' +
        '- D on the map chooses the products (ENVI SARscape or open source MintPy, per site).\n' +
        '- Ask, for example, \'Where are the strongest candidate clusters?\', \'How has the dam moved?\' or \'How has this area moved since 2020?\'. ' +
        'You get displacement histories, rates with 95% intervals and, on request, the clusters outlined on the map.\n\n' +
        'Limits: these are screening measurements in mm and mm/yr. I cannot judge whether a structure is safe, predict failures, or use data other than these products.';
      return t;
    }
    async function askAllSites(question) {
      if (ABOUT_RE.test(question)) {
        const prev = state.lastQ; startTurn(question); state.lastQ = prev;   // an introduction is no context for the next question
        addChat('a', 'I am the multisite InSAR assistant for ' + state.order.length + ' case sites: ' + state.order.map(siteName).join('; ') +
          '. I am not limited to Kali Gandaki: I answer questions about ground and structure motion at all of them, from Sentinel-1 radar measurements. More under Detailed explanation.');
        $('msai-answer').textContent = overview(true); $('msai-charts').textContent = ''; $('msai-areas').textContent = ''; areaLayer.clearLayers();
        $('msai-ask-status').textContent = 'Overview of all sites.';
        return;
      }
      const named = sitesNamed(question);
      const targets = state.order.filter(k => state.sites[k].online && askDataset(k) !== null && (!named.length || named.includes(k)));
      if (!targets.length) { $('msai-ask-status').textContent = 'No site with shown data has its AI online.'; return; }
      state.lastSites = named.length ? named : null;
      const send = startTurn(question);
      const gists = [];
      state.busy = true; updateStatus();
      $('msai-answer').textContent = ''; $('msai-charts').textContent = ''; $('msai-areas').textContent = ''; areaLayer.clearLayers();
      const parts = targets.length > 1 ? [overview(false) + '\n\nAnswers from each site follow.'] : [];
      for (const sk of targets) {
        const name = shortSite(sk);
        $('msai-ask-status').textContent = name + ': sending…';
        try {
          const job = await api('ask', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(
            {site: sk, scope: 'global', dataset: askDataset(sk), question: send, radius_m: Number($('msai-buffer').value) || 200})});
          const r = await poll(job.job_id, name + ': ');
          const txt = r.answer || (r.status === 'done' ? 'No text returned.' : 'The connector reported an error.');
          parts.push('== ' + siteName(sk) + ' ==\n' + txt); gists.push(name + ': ' + gist(txt));
          drawCharts(r.statistics, sk, true, name + ' · '); drawAreas(r.annotations, sk, true, name + ' · ');
        } catch (e) { parts.push('== ' + siteName(sk) + ' ==\nQuestion failed: ' + e.message); gists.push(name + ': question failed.'); }
        $('msai-answer').textContent = parts.join('\n\n');
      }
      const plain = gists.map((g, i) => g.replace(shortSite(targets[i]) + ': ', ''));
      addChat('a', new Set(plain).size === 1 ? plain[0] : gists.join('\n\n'));      // the same reply from every site is shown once
      const skipped = state.order.filter(k => !targets.includes(k) && (!named.length || named.includes(k))).map(shortSite);
      $('msai-ask-status').textContent = 'Analysis complete for ' + targets.length + ' site' + (targets.length > 1 ? 's' : '') + '.' +
        (skipped.length ? ' Not asked (AI offline or no data shown): ' + skipped.join(', ') + '.' : '');
      const all = L.featureGroup(areaLayer.getLayers());
      if (all.getLayers().length && all.getBounds().isValid()) map.fitBounds(all.getBounds().pad(0.4), {maxZoom: 16});
      state.busy = false; updateStatus();
    }

    loadStatus(true);
    setInterval(() => loadStatus(false), 40000);
    setTimeout(() => map.invalidateSize(), 500);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
