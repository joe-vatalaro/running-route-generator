const units = navigator.language && navigator.language.toLowerCase().startsWith("en-us") ? "mi" : "km";
const statusEl = document.getElementById("status");
const noticeEl = document.getElementById("notice");
const textEl = document.getElementById("text");
const cardsEl = document.getElementById("cards");
const addressForm = document.getElementById("address-form");
const addressEl = document.getElementById("address");
const addressResults = document.getElementById("address-results");
const addressToggle = document.getElementById("address-toggle");
const addressStatus = document.getElementById("address-status");
const historyToggle = document.getElementById("history-toggle");
const historyEl = document.getElementById("history");

let start = { lat: 40.7549, lon: -73.984 };
let routes = [];
let activeId = null;
let marker = null;
let savedSearches = [];
let addressTimer = null;
let addressSearchId = 0;

const map = new maplibregl.Map({
  container: "map",
  style: "https://tiles.openfreemap.org/styles/liberty",
  center: [start.lon, start.lat],
  zoom: 13,
  attributionControl: true,
});
map.on("load", () => {
  placeMarker();
  if (routes.length) {
    drawRoutes();
    if (activeId) selectRoute(activeId);
  }
});

addressToggle.onclick = () => {
  if (addressForm.hidden) openAddressSearch();
  else closeAddressSearch();
};

document.getElementById("locate").onclick = () => {
  closeAddressSearch();
  if (!navigator.geolocation) {
    openAddressSearch();
    return;
  }
  navigator.geolocation.getCurrentPosition(
    (position) => setStart(position.coords.latitude, position.coords.longitude),
    () => openAddressSearch(),
    { enableHighAccuracy: true, timeout: 8000 }
  );
};

document.getElementById("search-form").onsubmit = async (event) => {
  event.preventDefault();
  const text = textEl.value.trim();
  if (!text) return;
  statusEl.textContent = "Finding routes…";
  noticeEl.hidden = true;
  try {
    const response = await fetch("/api/routes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, start, units }),
    });
    const body = await response.json();
    if (!response.ok) {
      showProblem(body.detail || "Could not find routes.");
      return;
    }
    showResults(body);
    await loadHistory();
  } catch (error) {
    showProblem("Could not find routes.");
  }
};

historyToggle.onclick = () => {
  historyEl.hidden = !historyEl.hidden;
};

addressEl.oninput = () => {
  clearTimeout(addressTimer);
  addressTimer = setTimeout(() => {
    if (addressEl.value.trim().length >= 3) searchAddress();
  }, 300);
};

addressForm.onsubmit = (event) => {
  event.preventDefault();
  searchAddress();
};

async function searchAddress() {
  const query = addressEl.value.trim();
  if (!query) return;
  const searchId = ++addressSearchId;
  addressStatus.hidden = false;
  addressStatus.textContent = "Looking up address…";
  addressResults.hidden = true;
  addressResults.innerHTML = "";
  try {
    const params = new URLSearchParams({ q: query, lat: String(start.lat), lon: String(start.lon) });
    const response = await fetch(`/api/geocode?${params}`);
    const body = await response.json();
    if (searchId !== addressSearchId) return;
    if (!response.ok) {
      addressStatus.textContent = body.detail || "Address lookup is unavailable right now.";
      return;
    }
    const places = body.places || [];
    if (!places.length) {
      addressStatus.textContent = "No matching address found.";
      return;
    }
    addressStatus.hidden = true;
    addressResults.hidden = false;
    for (const place of places) {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      const title = document.createElement("span");
      title.textContent = place.name;
      button.appendChild(title);
      if (place.detail) {
        const detail = document.createElement("span");
        detail.className = "detail";
        detail.textContent = place.detail;
        button.appendChild(detail);
      }
      button.onclick = () => {
        setStart(place.lat, place.lon);
        closeAddressSearch();
      };
      item.appendChild(button);
      addressResults.appendChild(item);
    }
  } catch (error) {
    if (searchId !== addressSearchId) return;
    addressStatus.textContent = "Address lookup is unavailable right now.";
  }
}

async function boot() {
  const hashToken = new URLSearchParams(location.hash.slice(1)).get("t");
  if (hashToken) {
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: hashToken }),
    });
    history.replaceState(null, "", "/");
    if (!response.ok) {
      statusEl.textContent = "Open the link you were sent.";
      return;
    }
  }
  const me = await fetch("/api/me");
  if (!me.ok) {
    statusEl.textContent = "Open the link you were sent.";
    return;
  }
  const body = await me.json();
  statusEl.textContent = `${body.name}: ${body.searches_left} searches left today`;
  await loadHistory();
}

async function loadHistory() {
  const response = await fetch("/api/searches");
  if (!response.ok) return;
  const body = await response.json();
  savedSearches = body.searches || [];
  historyToggle.hidden = savedSearches.length === 0;
  historyEl.innerHTML = "";
  for (const search of savedSearches) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    const label = document.createElement("span");
    label.textContent = search.text;
    const when = document.createElement("span");
    when.className = "when";
    when.textContent = formatWhen(search.created_at);
    button.appendChild(label);
    button.appendChild(when);
    button.onclick = () => openSavedSearch(search.id);
    item.appendChild(button);
    historyEl.appendChild(item);
  }
}

async function openSavedSearch(searchId) {
  const response = await fetch(`/api/searches/${searchId}`);
  const body = await response.json();
  if (!response.ok) {
    showProblem(body.detail || "Could not open that search.");
    return;
  }
  historyEl.hidden = true;
  textEl.value = body.text || "";
  if (body.start) setStart(body.start.lat, body.start.lon);
  showResults(body);
}

function showResults(body) {
  routes = body.routes || [];
  const notes = [...(body.assumptions || []), body.notice].filter(Boolean);
  noticeEl.hidden = notes.length === 0;
  noticeEl.textContent = notes.join(" ");
  cardsEl.hidden = routes.length === 0;
  cardsEl.innerHTML = "";
  for (const route of routes) {
    const card = document.createElement("article");
    card.className = "card";
    card.dataset.id = route.id;
    card.innerHTML = `<h2>${route.label}</h2><p>${formatDistance(route.distance_m)} · ${formatClimb(route.climb_m)}</p><p>${route.reason}</p>`;
    card.onclick = () => selectRoute(route.id);
    cardsEl.appendChild(card);
  }
  drawRoutes();
  if (routes[0]) selectRoute(routes[0].id);
  statusEl.textContent = routes.length ? "Pick a route." : "No routes found.";
}

function selectRoute(id) {
  activeId = id;
  for (const card of cardsEl.querySelectorAll(".card")) {
    card.classList.toggle("active", card.dataset.id === id);
  }
  if (map.getLayer("routes-active")) {
    map.setFilter("routes-faint", ["!=", ["get", "id"], id]);
    map.setFilter("routes-active", ["==", ["get", "id"], id]);
    map.setFilter("route-casing", ["==", ["get", "id"], id]);
  }
  const route = routes.find((item) => item.id === id);
  if (!route) return;
  const bounds = new maplibregl.LngLatBounds();
  for (const point of route.path.coordinates) {
    bounds.extend([point[0], point[1]]);
  }
  if (!bounds.isEmpty()) {
    map.fitBounds(bounds, { padding: { top: 40, bottom: 220, left: 30, right: 30 }, maxZoom: 15 });
  }
}

function drawRoutes() {
  if (!map.isStyleLoaded()) {
    map.once("load", drawRoutes);
    return;
  }
  const data = {
    type: "FeatureCollection",
    features: routes.map((route) => ({
      type: "Feature",
      properties: { id: String(route.id) },
      geometry: {
        type: "LineString",
        coordinates: route.path.coordinates.map((point) => [Number(point[0]), Number(point[1])]),
      },
    })),
  };
  for (const layerId of ["routes-active", "route-casing", "routes-faint"]) {
    if (map.getLayer(layerId)) map.removeLayer(layerId);
  }
  if (map.getSource("routes")) map.removeSource("routes");
  map.addSource("routes", { type: "geojson", data });
  map.addLayer({
    id: "routes-faint",
    type: "line",
    source: "routes",
    paint: { "line-color": "#9a3412", "line-width": 4, "line-opacity": 0.35 },
  });
  map.addLayer({
    id: "route-casing",
    type: "line",
    source: "routes",
    paint: { "line-color": "#ffffff", "line-width": 9 },
  });
  map.addLayer({
    id: "routes-active",
    type: "line",
    source: "routes",
    paint: { "line-color": "#c2410c", "line-width": 6 },
  });
}

function setStart(lat, lon) {
  start = { lat, lon };
  placeMarker();
  map.easeTo({ center: [lon, lat], zoom: 14 });
}

function placeMarker() {
  if (marker) marker.remove();
  marker = new maplibregl.Marker({ draggable: true, color: "#c2410c" })
    .setLngLat([start.lon, start.lat])
    .addTo(map);
  marker.on("dragend", () => {
    const point = marker.getLngLat();
    start = { lat: point.lat, lon: point.lng };
  });
  marker.getElement().addEventListener("click", (event) => {
    event.stopPropagation();
    openAddressSearch();
  });
}

function openAddressSearch() {
  addressForm.hidden = false;
  addressToggle.classList.add("active");
  addressEl.focus();
}

function closeAddressSearch() {
  clearTimeout(addressTimer);
  addressSearchId += 1;
  addressForm.hidden = true;
  addressResults.hidden = true;
  addressStatus.hidden = true;
  addressToggle.classList.remove("active");
}

function showProblem(message) {
  statusEl.textContent = message;
}

function formatDistance(metres) {
  if (units === "mi") return `${(metres / 1609.344).toFixed(2)} mi`;
  return `${(metres / 1000).toFixed(2)} km`;
}

function formatClimb(metres) {
  if (units === "mi") return `${Math.round(metres * 3.281)} ft climb`;
  return `${Math.round(metres)} m climb`;
}

function formatWhen(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function emptyCollection() {
  return { type: "FeatureCollection", features: [] };
}

boot();
