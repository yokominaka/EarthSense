/* EarthSense Live Citizen Dashboard (plain JS, no frameworks)
 * - Initial load via REST: GET /api/events?region=<tab>&days=30
 * - Detail panel via REST: GET /api/events/{id}
 * - Live updates via WebSocket: WS /ws (new inserts, revisions update in place)
 * - Automatic WebSocket reconnect + REST reload if connection drops
 * - Citizen alerts (strictly last 24h events so 30-day backfill stays silent):
 *     BigQuake (new earthquake >= 5.5)
 *     Swarm (5+ events in one region within 1 hour)
 *     Upgraded (revision moves an event into severity levels 7-9)
 */

const REGIONS = ["Pakistan", "Afghanistan", "India", "China", "World"];
const MAY_CHANGE_STATUSES = new Set(["automatic", "preliminary", "open"]);
const HOURS_24_MS = 24 * 60 * 60 * 1000;
const HOUR_1_MS = 60 * 60 * 1000;

const state = {
  region: "Pakistan",
  days: 30,
  events: [],
  regionCounts: { Pakistan: 0, Afghanistan: 0, India: 0, China: 0, World: 0 },
  selectedId: null,
  alerts: [],
  recent24hEvents: [], // Tracks last-24h events across regions for Swarm detection
  ws: null,
  reconnectDelayMs: 1000,
  hasConnectedOnce: false,
};

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function isWithinLast24h(isoTime) {
  const ts = Date.parse(isoTime);
  if (Number.isNaN(ts)) return false;
  const age = Date.now() - ts;
  return age >= -HOUR_1_MS && age <= HOURS_24_MS;
}

function renderSeverityMeter(level, large = false) {
  if (level === null || level === undefined) {
    return '<span class="not-rated">not rated</span>';
  }
  const n = Math.max(1, Math.min(9, Number(level)));
  const lamps = [];
  for (let i = 1; i <= 9; i++) {
    let cls = "lamp";
    if (i <= n) {
      if (i <= 3) cls += " lit-green";
      else if (i <= 6) cls += " lit-yellow";
      else cls += " lit-red";
    }
    lamps.push(`<span class="${cls}"></span>`);
  }
  return `<span class="meter${large ? " large" : ""}" title="Severity level ${n} of 9" aria-label="Severity level ${n} of 9">${lamps.join("")}</span>`;
}

function severityDescription(category, level) {
  if (level === null || level === undefined) return "Not rated on severity scale";
  if (category === "wildfires") {
    if (level <= 2) return "Small wildfire (< 1,000 acres)";
    if (level <= 4) return "Moderate wildfire (1,000–4,999 acres)";
    if (level <= 6) return "Large wildfire (5,000–49,999 acres)";
    return "Very large wildfire (50,000+ acres)";
  }
  if (level <= 3) return "Minor — usually light or not felt";
  if (level <= 6) return "Moderate — felt widely, minor shaking";
  if (level === 7) return "Strong — can damage weak buildings";
  if (level === 8) return "Major — serious shaking possible";
  return "Great — severe widespread impact";
}

function formatSize(ev) {
  if (ev.size_value === null || ev.size_value === undefined) return "—";
  const val = Number(ev.size_value);
  if (ev.category === "earthquake") return val.toFixed(1);
  if (val >= 1000) return `${Math.round(val).toLocaleString()}`;
  return `${Number(val.toFixed(1))}`;
}

function formatSizeWithUnit(ev) {
  const num = formatSize(ev);
  if (num === "—") return "Not measured";
  const unit = ev.size_unit ? ` ${ev.size_unit}` : "";
  return `${num}${unit}`;
}

function formatAge(isoTime) {
  const ts = Date.parse(isoTime);
  if (Number.isNaN(ts)) return "";
  const mins = Math.max(0, Math.round((Date.now() - ts) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} m`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} h`;
  const days = Math.round(hours / 24);
  return `${days} d`;
}

function formatUtcAndPkt(isoTime) {
  const d = new Date(isoTime);
  if (Number.isNaN(d.getTime())) return isoTime || "—";
  const pad = (x) => String(x).padStart(2, "0");
  const utc = `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} UTC`;
  const pktDate = new Date(d.getTime() + 5 * 60 * 60 * 1000);
  const pkt = `${pad(pktDate.getUTCHours())}:${pad(pktDate.getUTCMinutes())} PKT`;
  return `${utc} | ${pkt}`;
}

function formatDepth(depthKm, category) {
  if (depthKm === null || depthKm === undefined) {
    return category === "earthquake" ? "Unknown (missing depth)" : "N/A (surface event)";
  }
  const d = Number(depthKm);
  const label = d < 70 ? "shallow" : d < 300 ? "intermediate" : "deep";
  return `${d.toFixed(1)} km (${label})`;
}

function sourceLabel(source) {
  if (source === "usgs") return "USGS Earthquake Feed";
  if (source === "eonet") return "NASA EONET";
  if (source === "csv_bulletin") return "Local Seismic Bulletin (CSV)";
  return source;
}

function updateTabCounts() {
  for (const r of REGIONS) {
    const el = document.getElementById(`count-${r}`);
    if (el) el.textContent = String(state.regionCounts[r] ?? 0);
  }
}

function renderEventList(flashId = null) {
  const listEl = document.getElementById("event-list");
  const heading = document.getElementById("list-heading");
  heading.textContent =
    state.region === "World"
      ? `World (all regions), last ${state.days} days`
      : `${state.region} region, last ${state.days} days`;

  if (state.events.length === 0) {
    listEl.innerHTML = `<div class="empty-state">No events recorded in ${escapeHtml(state.region)} over the last ${state.days} days.</div>`;
    return;
  }

  listEl.innerHTML = state.events
    .map((ev) => {
      const selected = ev.id === state.selectedId ? " selected" : "";
      const flash = ev.id === flashId ? " flash" : "";
      const mayChange = MAY_CHANGE_STATUSES.has(ev.status)
        ? `<span class="may-change-badge">may change</span>`
        : "";
      const sizeText = formatSize(ev);
      const unitHint = ev.category === "earthquake" ? "" : ` ${ev.size_unit || ""}`;
      return `
        <button class="event-row${selected}${flash}" data-id="${ev.id}" type="button">
          ${renderSeverityMeter(ev.severity_level, false)}
          <span class="event-size">${escapeHtml(sizeText)}${escapeHtml(unitHint)}</span>
          <span class="event-title-wrap">
            <span class="event-title">${escapeHtml(ev.title)}</span>
            ${mayChange}
          </span>
          <span class="event-meta-right">${escapeHtml(formatAge(ev.event_time))}</span>
        </button>`;
    })
    .join("");

  listEl.querySelectorAll(".event-row").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-id"));
      selectEvent(id);
    });
  });
}

async function selectEvent(id) {
  state.selectedId = id;
  renderEventList();

  const detailEl = document.getElementById("detail-panel");
  detailEl.innerHTML = '<div class="detail-empty">Loading event details...</div>';

  try {
    const res = await fetch(`/api/events/${id}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const ev = await res.json();
    renderDetailPanel(ev);
  } catch (err) {
    detailEl.innerHTML = `<div class="detail-empty">Could not load event details: ${escapeHtml(err.message)}</div>`;
  }
}

function renderDetailPanel(ev) {
  const detailEl = document.getElementById("detail-panel");
  const mayChangeHtml = MAY_CHANGE_STATUSES.has(ev.status)
    ? `<div class="detail-may-change">${escapeHtml(ev.status.toUpperCase())}: may change as new readings arrive</div>`
    : "";

  const flagsHtml = ev.quality_flag
    ? `<div class="detail-label">Data flags</div><div class="detail-value">${escapeHtml(ev.quality_flag.replaceAll(",", ", "))}</div>`
    : "";

  const unitText = ev.size_unit ? `${ev.size_unit.toUpperCase()} scale` : ev.category;

  detailEl.innerHTML = `
    <h2 class="detail-title">${escapeHtml(ev.title)}</h2>
    <div class="detail-hero">
      <div>
        ${renderSeverityMeter(ev.severity_level, true)}
        <p class="detail-severity-desc">${escapeHtml(severityDescription(ev.category, ev.severity_level))}</p>
      </div>
      <div>
        <div class="detail-big-size">${escapeHtml(formatSize(ev))}</div>
        <div class="detail-unit">${escapeHtml(unitText)}</div>
      </div>
    </div>
    ${mayChangeHtml}
    <div class="detail-grid">
      <div class="detail-label">Region</div>
      <div class="detail-value">${escapeHtml(ev.region)}</div>
      <div class="detail-label">Category</div>
      <div class="detail-value">${escapeHtml(ev.category)}</div>
      <div class="detail-label">Depth</div>
      <div class="detail-value">${escapeHtml(formatDepth(ev.depth_km, ev.category))}</div>
      <div class="detail-label">Time</div>
      <div class="detail-value">${escapeHtml(formatUtcAndPkt(ev.event_time))}</div>
      <div class="detail-label">Updated</div>
      <div class="detail-value">${escapeHtml(ev.updated_at)}</div>
      <div class="detail-label">Nearby, 24 h</div>
      <div class="detail-value">${ev.nearby_24h_count} other event(s) in ${escapeHtml(ev.region)}</div>
      <div class="detail-label">Coordinates</div>
      <div class="detail-value">${Number(ev.latitude).toFixed(3)}, ${Number(ev.longitude).toFixed(3)}</div>
      <div class="detail-label">Source</div>
      <div class="detail-value">${escapeHtml(sourceLabel(ev.source))} (${escapeHtml(ev.event_id)})</div>
      ${flagsHtml}
    </div>
  `;
}

/* --- Citizen Alerts (strictly last 24h events so backfill stays silent) --- */

function addAlert(alertObj) {
  // Deduplicate by key so reconnect reloads don't repeat identical alerts
  if (state.alerts.some((a) => a.key === alertObj.key)) return;
  state.alerts.unshift(alertObj);
  if (state.alerts.length > 20) state.alerts.pop();
  renderAlerts();
}

function checkSwarmForRegion(region) {
  const now = Date.now();
  const inRegion = state.recent24hEvents
    .filter((e) => e.region === region && isWithinLast24h(e.event_time))
    .map((e) => Date.parse(e.event_time))
    .filter((t) => !Number.isNaN(t))
    .sort((a, b) => a - b);

  // Sliding 1-hour window check: 5 or more events in one region within 1 hour
  let left = 0;
  let maxCluster = 0;
  for (let right = 0; right < inRegion.length; right++) {
    while (inRegion[right] - inRegion[left] > HOUR_1_MS) {
      left++;
    }
    const clusterSize = right - left + 1;
    if (clusterSize > maxCluster) maxCluster = clusterSize;
  }

  if (maxCluster >= 5) {
    const hourBucket = Math.floor(now / HOUR_1_MS);
    addAlert({
      key: `swarm:${region}:${hourBucket}`,
      type: "Swarm",
      severity: null,
      text: `${maxCluster} events within 1 hour in ${region}`,
    });
  }
}

function evaluateEventForAlerts(ev, isLiveWs = false) {
  if (!isWithinLast24h(ev.event_time)) return;

  // Track unique recent 24h events for Swarm detection
  const idx = state.recent24hEvents.findIndex((x) => x.id === ev.id);
  if (idx >= 0) state.recent24hEvents[idx] = ev;
  else state.recent24hEvents.push(ev);

  // 1. BigQuake: earthquake >= 5.5 within last 24h (on initial load or live "new")
  const isNewOrInitial = !isLiveWs || ev.change === "new";
  if (
    isNewOrInitial &&
    ev.category === "earthquake" &&
    ev.size_value !== null &&
    Number(ev.size_value) >= 5.5
  ) {
    const badge = MAY_CHANGE_STATUSES.has(ev.status) ? ` (${ev.status})` : "";
    addAlert({
      key: `bigquake:${ev.source}:${ev.event_id}`,
      type: "BigQuake",
      severity: ev.severity_level,
      text: `M ${Number(ev.size_value).toFixed(1)}, ${ev.title}, ${formatAge(ev.event_time)} ago${badge}`,
    });
  }

  // 2. Upgraded: live revision moves an event into the red zone (levels 7-9)
  if (
    isLiveWs &&
    ev.change === "revised" &&
    ev.severity_level !== null &&
    Number(ev.severity_level) >= 7 &&
    (ev.previous_severity_level === null ||
      ev.previous_severity_level === undefined ||
      Number(ev.previous_severity_level) < 7)
  ) {
    addAlert({
      key: `upgraded:${ev.source}:${ev.event_id}:${ev.severity_level}`,
      type: "Upgraded",
      severity: ev.severity_level,
      text: `${ev.title} upgraded to level ${ev.severity_level} (now red, ${formatSizeWithUnit(ev)})`,
    });
  }

  // 3. Swarm: 5+ events in one region within 1 hour
  checkSwarmForRegion(ev.region);
}

function renderAlerts() {
  const banner = document.getElementById("alert-banner");
  const list = document.getElementById("alerts-list");

  if (state.alerts.length === 0) {
    banner.classList.add("hidden");
    list.innerHTML =
      '<li class="empty-state" style="border:none;background:transparent;padding:0.5rem;">No active citizen alerts in the last 24 hours.</li>';
    return;
  }

  const latest = state.alerts[0];
  banner.classList.remove("hidden");
  banner.innerHTML = `
    ${latest.severity ? renderSeverityMeter(latest.severity, false) : ""}
    <span class="alert-tag">${escapeHtml(latest.type)}</span>
    <span>${escapeHtml(latest.text)}</span>
  `;

  list.innerHTML = state.alerts
    .slice(0, 8)
    .map(
      (a) => `
      <li>
        <span class="alert-tag">${escapeHtml(a.type)}</span>
        <span>${escapeHtml(a.text)}</span>
      </li>`
    )
    .join("");
}

/* --- REST Loading --- */

async function loadEvents() {
  const listEl = document.getElementById("event-list");
  try {
    const res = await fetch(
      `/api/events?region=${encodeURIComponent(state.region)}&days=${state.days}`
    );
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    state.events = data.events;
    state.regionCounts = data.region_counts || state.regionCounts;
    updateTabCounts();

    // Evaluate last-24h events from REST so recent BigQuake/Swarm alerts show immediately
    for (const ev of state.events) {
      evaluateEventForAlerts(ev, false);
    }

    renderEventList();

    // Auto-select first event if nothing selected or selected event isn't in this tab
    if (state.events.length > 0) {
      const stillVisible = state.events.some((e) => e.id === state.selectedId);
      if (!stillVisible) {
        selectEvent(state.events[0].id);
      }
    } else {
      state.selectedId = null;
      document.getElementById("detail-panel").innerHTML =
        '<div class="detail-empty">No events in this region over the last 30 days.</div>';
    }
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state">Error loading events: ${escapeHtml(err.message)}</div>`;
  }
}

/* --- Live WebSocket Connection (with auto-reconnect + REST reload) --- */

function setConnectionStatus(connected, text) {
  const pill = document.getElementById("live-pill");
  const label = document.getElementById("live-label");
  pill.classList.toggle("disconnected", !connected);
  label.textContent = text;
}

function handleLiveMessage(msg) {
  evaluateEventForAlerts(msg, true);

  if (msg.change === "new") {
    state.regionCounts.World = (state.regionCounts.World || 0) + 1;
    if (msg.region && msg.region !== "World") {
      state.regionCounts[msg.region] = (state.regionCounts[msg.region] || 0) + 1;
    }
    updateTabCounts();
  }

  const matchesTab = state.region === "World" || state.region === msg.region;
  const existingIdx = state.events.findIndex(
    (e) => e.id === msg.id || (e.source === msg.source && e.event_id === msg.event_id)
  );

  if (existingIdx >= 0) {
    if (matchesTab) {
      // Update existing row in place on revision (never duplicate!)
      state.events[existingIdx] = { ...state.events[existingIdx], ...msg };
      state.events.sort((a, b) => Date.parse(b.event_time) - Date.parse(a.event_time));
      renderEventList(msg.id);
    } else {
      state.events.splice(existingIdx, 1);
      renderEventList();
    }
  } else if (matchesTab) {
    state.events.unshift(msg);
    state.events.sort((a, b) => Date.parse(b.event_time) - Date.parse(a.event_time));
    renderEventList(msg.id);
  }

  // If the user is currently viewing this event in the detail panel, refresh it live
  if (state.selectedId === msg.id) {
    selectEvent(msg.id);
  }
}

function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${proto}//${window.location.host}/ws`;
  const ws = new WebSocket(wsUrl);
  state.ws = ws;

  ws.addEventListener("open", () => {
    setConnectionStatus(true, "Live");
    state.reconnectDelayMs = 1000;
    // If this was a reconnect after a drop, reload fresh events via REST so nothing was missed
    if (state.hasConnectedOnce) {
      loadEvents();
    }
    state.hasConnectedOnce = true;
  });

  ws.addEventListener("message", (event) => {
    try {
      const msg = JSON.parse(event.data);
      handleLiveMessage(msg);
    } catch (err) {
      console.error("Invalid WebSocket JSON:", err);
    }
  });

  ws.addEventListener("close", () => {
    setConnectionStatus(false, "Reconnecting...");
    const wait = state.reconnectDelayMs;
    state.reconnectDelayMs = Math.min(state.reconnectDelayMs * 2, 10000);
    setTimeout(connectWebSocket, wait);
  });

  ws.addEventListener("error", () => {
    ws.close();
  });
}

/* --- Wire up Region Tabs & Boot --- */

document.getElementById("region-tabs").addEventListener("click", (event) => {
  const btn = event.target.closest(".tab-btn");
  if (!btn) return;
  const nextRegion = btn.getAttribute("data-region");
  if (!nextRegion || nextRegion === state.region) return;

  state.region = nextRegion;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b === btn);
  });
  loadEvents();
});

loadEvents();
connectWebSocket();
