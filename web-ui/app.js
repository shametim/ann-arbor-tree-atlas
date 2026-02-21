(function () {
  const geojson = window.A2_TREE_GEOJSON;
  const meta = window.A2_TREE_META || {};
  const treeImageIndex = window.TREE_IMAGE_INDEX || {};

  if (!geojson || !Array.isArray(geojson.features)) {
    throw new Error("Missing tree dataset. Expected window.A2_TREE_GEOJSON from data/trees-data.js");
  }

  const allFeatures = geojson.features;

  const streetInput = document.getElementById("street-filter");
  const genusSelect = document.getElementById("genus-filter");
  const dbhSelect = document.getElementById("dbh-filter");
  const vacancySelect = document.getElementById("vacancy-filter");
  const resetBtn = document.getElementById("reset-filters");
  const heatBtn = document.getElementById("toggle-heat");
  const fitBtn = document.getElementById("fit-all");

  const statCount = document.getElementById("stat-count");
  const statVacant = document.getElementById("stat-vacant");
  const statVacancyRate = document.getElementById("stat-vacancy-rate");
  const statTopGenus = document.getElementById("stat-top-genus");
  const statStreetCount = document.getElementById("stat-street-count");
  const streetList = document.getElementById("street-list");
  const legend = document.getElementById("legend");
  const sourceNote = document.getElementById("source-note");
  const openControlsBtn = document.getElementById("open-controls");
  const closeControlsBtn = document.getElementById("close-controls");
  const controlsBackdrop = document.getElementById("controls-backdrop");
  const mobileControlsQuery = window.matchMedia("(max-width: 1000px)");
  const touchLikeDevice =
    window.matchMedia("(pointer: coarse)").matches ||
    navigator.maxTouchPoints > 0 ||
    window.matchMedia("(max-width: 1000px)").matches;

  const nf = new Intl.NumberFormat("en-US");
  const pct = (v) => `${(v * 100).toFixed(1)}%`;

  const dbhOrder = ["0 - 5", "6 - 10", "11 - 15", "16 - 20", "21 - 25", "26 - 30", "31 - 35", "GT35", "N/A", "Unknown"];

  const genusCounts = new Map();
  const dbhCounts = new Map();

  for (const f of allFeatures) {
    const p = f.properties;
    genusCounts.set(p.genus, (genusCounts.get(p.genus) || 0) + 1);
    dbhCounts.set(p.dbh, (dbhCounts.get(p.dbh) || 0) + 1);
  }

  const sortedGenera = [...genusCounts.entries()].sort((a, b) => b[1] - a[1]);
  const topGeneraForColors = sortedGenera.slice(0, 7).map(([name]) => name);

  const palette = {
    Vacant: "#d1713b",
    Maple: "#2f8c56",
    Oak: "#5f8e32",
    Honeylocust: "#8ea847",
    AppleCrabapple: "#87a853",
    SycamorePlanetree: "#4f9a8b",
    Linden: "#5b8f71",
    Elm: "#6f9585",
    Other: "#697564"
  };

  function genusColor(name) {
    return palette[name] || palette.Other;
  }

  function dbhRadius(dbh) {
    switch (dbh) {
      case "0 - 5":
        return 2.1;
      case "6 - 10":
        return 2.5;
      case "11 - 15":
        return 2.9;
      case "16 - 20":
        return 3.3;
      case "21 - 25":
        return 3.6;
      case "26 - 30":
        return 3.9;
      case "31 - 35":
        return 4.2;
      case "GT35":
        return 4.5;
      default:
        return 2.3;
    }
  }

  function markerStyle(p, heatMode) {
    const base = dbhRadius(p.dbh);
    const radius = heatMode ? base * 2.6 : base;
    return {
      renderer: canvasRenderer,
      radius,
      color: heatMode ? genusColor(p.genus) : "#173122",
      weight: heatMode ? 0 : 0.45,
      fillColor: genusColor(p.genus),
      fillOpacity: heatMode ? (p.vacant ? 0.24 : 0.13) : p.vacant ? 0.9 : 0.72
    };
  }

  function addOptions(select, options, allLabel) {
    select.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "all";
    allOpt.textContent = allLabel;
    select.appendChild(allOpt);

    for (const option of options) {
      const el = document.createElement("option");
      el.value = option.value;
      el.textContent = option.label;
      select.appendChild(el);
    }
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/\"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function popupHtml(p) {
    const imageSrc = treeImageIndex[p.genus] || treeImageIndex.Other || treeImageIndex.Unknown || "";
    const imageAlt = `${escapeHtml(p.genus)} tree image`;
    return `
      <div class="popup-head">
        <img class="popup-thumb" src="${escapeHtml(imageSrc)}" alt="${imageAlt}" loading="lazy" decoding="async" />
        <p class="popup-title">${escapeHtml(p.name)}</p>
      </div>
      <div class="popup-grid">
        <span>Genus</span><strong>${escapeHtml(p.genus)}</strong>
        <span>Street</span><strong>${escapeHtml(p.street)}</strong>
        <span>DBH</span><strong>${escapeHtml(p.dbh)}</strong>
        <span>Height</span><strong>${escapeHtml(p.height)}</strong>
        <span>Side</span><strong>${escapeHtml(p.side)}</strong>
        <span>Mgmt Area</span><strong>${escapeHtml(p.mgmt)}</strong>
        <span>Site Type</span><strong>${p.vacant ? "Vacant" : "Live tree"}</strong>
      </div>
    `;
  }

  addOptions(
    genusSelect,
    sortedGenera.map(([name, count]) => ({ value: name, label: `${name} (${nf.format(count)})` })),
    "All Genera"
  );

  const dbhSet = new Set([...dbhCounts.keys()]);
  const orderedDbh = dbhOrder.filter((d) => dbhSet.has(d));
  const remainingDbh = [...dbhSet].filter((d) => !dbhOrder.includes(d)).sort();

  addOptions(
    dbhSelect,
    [...orderedDbh, ...remainingDbh].map((name) => ({ value: name, label: `${name} (${nf.format(dbhCounts.get(name) || 0)})` })),
    "All DBH bins"
  );

  sourceNote.innerHTML = `Source: <a href="${meta.source || "https://data.a2gov.org/city-of-ann-arbor/street-trees"}" target="_blank" rel="noreferrer">City of Ann Arbor Street Trees</a>. Coordinates transformed from EPSG:2253 to WGS84.`;

  function updateLegend() {
    const entries = topGeneraForColors.map((name) => ({ name, color: genusColor(name) }));
    entries.push({ name: "Other genera", color: genusColor("Other") });

    legend.innerHTML = "<h3>Genus Colors</h3>";
    for (const item of entries) {
      const row = document.createElement("div");
      row.className = "legend-row";
      row.innerHTML = `<span class=\"swatch\" style=\"background:${item.color}\"></span><span>${escapeHtml(item.name)}</span>`;
      legend.appendChild(row);
    }
  }

  const map = L.map("map", {
    preferCanvas: true,
    minZoom: 10,
    maxZoom: 19,
    zoomControl: true,
    doubleClickZoom: false,
    touchZoom: true
  });

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors"
  }).addTo(map);

  const canvasRenderer = L.canvas({
    padding: 0.35,
    tolerance: touchLikeDevice ? 11 : 2
  });
  const pointLayer = L.layerGroup().addTo(map);

  let filteredFeatures = allFeatures;
  let heatmapOn = false;

  const allBounds = L.latLngBounds();
  for (const f of allFeatures) {
    const [lng, lat] = f.geometry.coordinates;
    allBounds.extend([lat, lng]);
  }
  map.fitBounds(allBounds, { padding: [28, 28] });

  function setControlsExpanded(expanded) {
    if (openControlsBtn) {
      openControlsBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
    }
  }

  function closeControlsPanel() {
    document.body.classList.remove("controls-open");
    setControlsExpanded(false);
    setTimeout(() => map.invalidateSize(), 240);
  }

  function openControlsPanel() {
    if (!mobileControlsQuery.matches) {
      return;
    }
    document.body.classList.add("controls-open");
    setControlsExpanded(true);
  }

  function syncControlsPanelLayout() {
    if (!mobileControlsQuery.matches) {
      document.body.classList.remove("controls-open");
      setControlsExpanded(false);
      map.invalidateSize();
    }
  }

  function summarizeSelection(features) {
    const genus = new Map();
    const streets = new Map();
    let vacant = 0;

    for (const f of features) {
      const p = f.properties;
      genus.set(p.genus, (genus.get(p.genus) || 0) + 1);
      streets.set(p.street, (streets.get(p.street) || 0) + 1);
      if (p.vacant) {
        vacant += 1;
      }
    }

    const topGenusEntry = [...genus.entries()].sort((a, b) => b[1] - a[1])[0];

    statCount.textContent = nf.format(features.length);
    statVacant.textContent = nf.format(vacant);
    statVacancyRate.textContent = features.length ? pct(vacant / features.length) : "0.0%";
    statTopGenus.textContent = topGenusEntry ? `${topGenusEntry[0]} (${nf.format(topGenusEntry[1])})` : "-";
    statStreetCount.textContent = nf.format(streets.size);

    return { vacant, streets };
  }

  function updateStreetsInViewport(bounds) {
    const counts = new Map();

    for (const f of filteredFeatures) {
      const [lng, lat] = f.geometry.coordinates;
      if (!bounds.contains([lat, lng])) {
        continue;
      }
      const street = f.properties.street;
      counts.set(street, (counts.get(street) || 0) + 1);
    }

    const top = [...counts.entries()]
      .filter(([name]) => name && name !== "Unknown")
      .sort((a, b) => b[1] - a[1])
      .slice(0, 8);

    streetList.innerHTML = "";
    if (!top.length) {
      const li = document.createElement("li");
      li.textContent = "No trees in current map frame.";
      streetList.appendChild(li);
      return top;
    }

    for (const [street, count] of top) {
      const li = document.createElement("li");
      li.innerHTML = `<span>${escapeHtml(street)}</span><strong>${nf.format(count)}</strong>`;
      streetList.appendChild(li);
    }

    return top;
  }

  function matchesFilters(properties, streetNeedle, selectedGenus, selectedDbh, vacancyMode) {
    if (selectedGenus !== "all" && properties.genus !== selectedGenus) {
      return false;
    }

    if (selectedDbh !== "all" && properties.dbh !== selectedDbh) {
      return false;
    }

    if (vacancyMode === "live" && properties.vacant) {
      return false;
    }

    if (vacancyMode === "vacant" && !properties.vacant) {
      return false;
    }

    if (streetNeedle && !properties.street.toLowerCase().includes(streetNeedle)) {
      return false;
    }

    return true;
  }

  function viewCapForZoom(zoom) {
    if (zoom <= 11) {
      return 5500;
    }
    if (zoom <= 12) {
      return 8000;
    }
    if (zoom <= 13) {
      return 13000;
    }
    if (zoom <= 14) {
      return 22000;
    }
    return 40000;
  }

  function onMarkerClick(event) {
    const marker = event.target;
    marker.bindPopup(popupHtml(marker.featureProps), { maxWidth: 300 }).openPopup();
  }

  function drawPointsInView() {
    const bounds = map.getBounds().pad(0.08);
    const inView = [];

    for (const f of filteredFeatures) {
      const [lng, lat] = f.geometry.coordinates;
      if (bounds.contains([lat, lng])) {
        inView.push(f);
      }
    }

    const cap = viewCapForZoom(map.getZoom());
    let draw = inView;

    if (inView.length > cap) {
      const step = Math.ceil(inView.length / cap);
      draw = [];
      for (let i = 0; i < inView.length; i += step) {
        draw.push(inView[i]);
      }
    }

    pointLayer.clearLayers();
    for (const f of draw) {
      const [lng, lat] = f.geometry.coordinates;
      const marker = L.circleMarker([lat, lng], markerStyle(f.properties, heatmapOn));
      marker.featureProps = f.properties;
      marker.on("click", onMarkerClick);
      marker.addTo(pointLayer);
    }

    updateStreetsInViewport(bounds);
  }

  function runFilter() {
    const streetNeedle = streetInput.value.trim().toLowerCase();
    const selectedGenus = genusSelect.value;
    const selectedDbh = dbhSelect.value;
    const vacancyMode = vacancySelect.value;

    const next = [];
    for (const f of allFeatures) {
      if (matchesFilters(f.properties, streetNeedle, selectedGenus, selectedDbh, vacancyMode)) {
        next.push(f);
      }
    }

    filteredFeatures = next;
    summarizeSelection(filteredFeatures);
    drawPointsInView();
  }

  function debounce(fn, ms) {
    let id = null;
    return () => {
      if (id) {
        clearTimeout(id);
      }
      id = setTimeout(() => fn(), ms);
    };
  }

  function resetFilters() {
    genusSelect.value = "all";
    dbhSelect.value = "all";
    vacancySelect.value = "all";
    streetInput.value = "";
    runFilter();
  }

  function toggleHeatmap() {
    heatmapOn = !heatmapOn;
    heatBtn.textContent = heatmapOn ? "Point View" : "Heatmap View";
    drawPointsInView();
  }

  const debouncedFilter = debounce(runFilter, 180);
  const debouncedDraw = debounce(drawPointsInView, 90);

  streetInput.addEventListener("input", debouncedFilter);
  genusSelect.addEventListener("change", runFilter);
  dbhSelect.addEventListener("change", runFilter);
  vacancySelect.addEventListener("change", runFilter);

  resetBtn.addEventListener("click", resetFilters);
  heatBtn.addEventListener("click", toggleHeatmap);

  fitBtn.addEventListener("click", () => {
    const bounds = L.latLngBounds();
    for (const f of filteredFeatures) {
      const [lng, lat] = f.geometry.coordinates;
      bounds.extend([lat, lng]);
    }
    if (bounds.isValid()) {
      map.fitBounds(bounds, { padding: [28, 28] });
    }
  });

  map.on("moveend zoomend", debouncedDraw);
  map.on("dblclick", (event) => {
    const target = event.originalEvent?.target;
    if (target && typeof target.closest === "function" && target.closest(".leaflet-popup")) {
      return;
    }
    const nextZoom = Math.min(map.getZoom() + 1, map.getMaxZoom());
    map.setView(event.latlng, nextZoom, { animate: true });
  });
  map.on("click", () => {
    if (mobileControlsQuery.matches && document.body.classList.contains("controls-open")) {
      closeControlsPanel();
    }
  });

  if (openControlsBtn) {
    openControlsBtn.addEventListener("click", openControlsPanel);
  }
  if (closeControlsBtn) {
    closeControlsBtn.addEventListener("click", closeControlsPanel);
  }
  if (controlsBackdrop) {
    controlsBackdrop.addEventListener("click", closeControlsPanel);
  }

  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && document.body.classList.contains("controls-open")) {
      closeControlsPanel();
    }
  });

  if (typeof mobileControlsQuery.addEventListener === "function") {
    mobileControlsQuery.addEventListener("change", syncControlsPanelLayout);
  } else if (typeof mobileControlsQuery.addListener === "function") {
    mobileControlsQuery.addListener(syncControlsPanelLayout);
  }

  setControlsExpanded(false);
  updateLegend();
  runFilter();
})();
