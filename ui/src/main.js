/* EarthSense v2 — Neo-Swiss × AccuWeather Live Dashboard Controller
 * Preserves 100% of docs/contracts.md:
 *   - REST initial load: GET /api/events?region=<tab>&days=30
 *   - REST detail panel: GET /api/events/{id}
 *   - REST health check: GET /api/health
 *   - Live WebSocket   : WS /ws (new inserts, revisions update in place, auto-reconnect + reload)
 *   - Citizen Alerts   : last 24h only (BigQuake >= 5.5, Swarm 5+/1h, Upgraded into 7-9)
 */

import gsap from "gsap";
import "./styles.css";
import {
  animateEventRows,
  animateSeverityGauge,
  createLoadingBar,
  hopIndicator,
  initArtCursor,
  initLiftAndTilt,
  initRetroButtons,
  initSmoothScroll,
  prefersReducedMotion,
  scrambleText,
} from "./motion.js";
import { setOdometer } from "./odometer.js";
import { fuzzyFilterEvents } from "./search.js";

const REGIONS = ["Pakistan", "Afghanistan", "India", "China", "World"];
const MAY_CHANGE_STATUSES = new Set(["automatic", "preliminary", "open"]);
const HOURS_24_MS = 24 * 60 * 60 * 1000;
const HOUR_1_MS = 60 * 60 * 1000;
const WELCOME_SESSION_KEY = "earthsense_welcome_seen_v2";

const state = {
  region: "Pakistan",
  days: 30,
  events: [],
  filteredEvents: [],
  searchQuery: "",
  regionCounts: { Pakistan: 0, Afghanistan: 0, India: 0, China: 0, World: 0 },
  selectedId: null,
  alerts: [],
  recent24hEvents: [],
  ws: null,
  reconnectDelayMs: 1000,
  hasConnectedOnce: false,
};

const loader = createLoadingBar();
let rowHopBar = null;
let lastDetailEventId = null;

/* --- Safe Formatting Helpers (Postel's Law: tolerate missing/null values cleanly) --- */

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

function formatSize(ev) {
  if (!ev || ev.size_value === null || ev.size_value === undefined || Number.isNaN(Number(ev.size_value))) {
    return "—";
  }
  const val = Number(ev.size_value);
  if (ev.category === "earthquake") return val.toFixed(1);
  if (val >= 1000) return `${Math.round(val).toLocaleString()}`;
  return `${Number(val.toFixed(1))}`;
}

function formatSizeWithUnit(ev) {
  const num = formatSize(ev);
  if (num === "—") return "Not rated";
  return ev.size_unit ? `${num} ${ev.size_unit}` : num;
}

function formatAge(isoTime) {
  const ts = Date.parse(isoTime);
  if (Number.isNaN(ts)) return "—";
  const mins = Math.max(0, Math.round((Date.now() - ts) / 60000));
  if (mins < 1) return "NOW";
  if (mins < 60) return `${mins}m`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.round(hours / 24)}d`;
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
  if (depthKm === null || depthKm === undefined || Number.isNaN(Number(depthKm))) {
    return category === "earthquake" ? "UNKNOWN (MISSING DEPTH)" : "SURFACE EVENT (N/A)";
  }
  const d = Number(depthKm);
  const band = d < 70 ? "SHALLOW" : d < 300 ? "INTERMEDIATE" : "DEEP";
  return `${d.toFixed(1)} km (${band})`;
}

function sourceLabel(source) {
  if (source === "usgs") return "USGS EARTHQUAKE FEED";
  if (source === "eonet") return "NASA EONET v3";
  if (source === "csv_bulletin") return "LOCAL SEISMIC BULLETIN (CSV)";
  return String(source || "UNKNOWN").toUpperCase();
}

function severityImpact(category, level) {
  if (level === null || level === undefined) return "NOT RATED ON SEVERITY SCALE";
  const n = Number(level);
  if (category === "wildfires") {
    if (n <= 2) return "SMALL WILDFIRE (< 1,000 ACRES)";
    if (n <= 4) return "MODERATE WILDFIRE (1,000–4,999 ACRES)";
    if (n <= 6) return "LARGE WILDFIRE (5,000–49,999 ACRES)";
    return "EXTREME WILDFIRE (50,000+ ACRES)";
  }
  if (n <= 3) return "LOW — LIGHT OR INSTRUMENTAL TREMOR";
  if (n <= 6) return "MODERATE — FELT WIDELY, MINOR SHAKING";
  if (n === 7) return "STRONG — CAN DAMAGE WEAK STRUCTURES";
  if (n === 8) return "MAJOR — SERIOUS SHAKING EXPECTED";
  return "GREAT — SEVERE WIDESPREAD IMPACT";
}

/* --- Enhanced 9-Segment Neo-Swiss Severity Meter (1-3 Forest, 4-6 Lime, 7-9 Fuchsia) --- */

function renderSeverityMeter(level, large = false) {
  if (level === null || level === undefined) {
    return '<span class="not-rated mono">NOT RATED</span>';
  }
  const n = Math.max(1, Math.min(9, Number(level)));
  const segs = [];
  for (let i = 1; i <= 9; i++) {
    let cls = "sev-seg";
    if (i <= n) {
      if (i <= 3) cls += " lit-low";
      else if (i <= 6) cls += " lit-mid";
      else cls += " lit-high";
    }
    segs.push(`<span class="${cls}" data-step="${i}"></span>`);
  }

  const ruler = large
    ? `<div class="sev-ruler mono">${[1, 2, 3, 4, 5, 6, 7, 8, 9]
        .map((i) => `<span class="${i === n ? "active" : ""}">${i}</span>`)
        .join("")}</div>`
    : "";

  return `
    <div>
      <span class="sev-meter${large ? " large" : ""}" title="Severity level ${n} of 9" aria-label="Severity level ${n} of 9">
        ${segs.join("")}
      </span>
      ${ruler}
    </div>`;
}

/* --- Live UTC / PKT Slashed-Zero Clock --- */

function startLiveClock() {
  const clockEl = document.getElementById("live-clock");
  if (!clockEl) return;
  const pad = (x) => String(x).padStart(2, "0");
  function tick() {
    const now = new Date();
    const utc = `${pad(now.getUTCHours())}:${pad(now.getUTCMinutes())}:${pad(now.getUTCSeconds())} UTC`;
    const pkt = new Date(now.getTime() + 5 * 60 * 60 * 1000);
    const pktStr = `${pad(pkt.getUTCHours())}:${pad(pkt.getUTCMinutes())} PKT`;
    clockEl.textContent = `${utc} | ${pktStr}`;
  }
  tick();
  setInterval(tick, 1000);
}

/* --- Clean Welcome Card (once per session + reopenable via INFO button) --- */

async function checkPipelineHealthForWelcome() {
  const el = document.getElementById("welcome-health");
  if (!el) return;
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    if (res.ok && data.status === "ok") {
      el.textContent = "ALL SYSTEMS NOMINAL (PG · REDIS OK)";
    } else {
      el.textContent = `DEGRADED (PG:${data.postgres} · REDIS:${data.redis})`;
    }
  } catch {
    el.textContent = "RECONNECTING TO API...";
  }
}

function openWelcomeCard() {
  const overlay = document.getElementById("welcome-overlay");
  if (!overlay) return;
  overlay.classList.remove("hidden");
  checkPipelineHealthForWelcome();

  const card = overlay.querySelector(".welcome-card");
  const title = document.getElementById("welcome-title");

  if (!prefersReducedMotion() && card) {
    gsap.fromTo(
      overlay,
      { opacity: 0 },
      { opacity: 1, duration: 0.28, ease: "power2.out" }
    );
    gsap.fromTo(
      card,
      { y: 26, scale: 0.96, opacity: 0 },
      { y: 0, scale: 1, opacity: 1, duration: 0.44, ease: "power3.out" }
    );
  }
  if (title) {
    scrambleText(title, "REAL-TIME SEISMIC & NATURAL EVENT MONITOR", { duration: 0.72 });
  }
}

function closeWelcomeCard() {
  const overlay = document.getElementById("welcome-overlay");
  if (!overlay || overlay.classList.contains("hidden")) return;
  sessionStorage.setItem(WELCOME_SESSION_KEY, "1");

  if (prefersReducedMotion()) {
    overlay.classList.add("hidden");
    return;
  }

  const card = overlay.querySelector(".welcome-card");
  gsap.to(card, { y: 14, scale: 0.97, opacity: 0, duration: 0.22, ease: "power2.in" });
  gsap.to(overlay, {
    opacity: 0,
    duration: 0.24,
    ease: "power2.in",
    onComplete: () => overlay.classList.add("hidden"),
  });
}

/* --- AccuWeather-Style Region Snapshot (Odometers + 24h SVG Sparkline) --- */

function renderSnapshot() {
  const label = document.getElementById("snapshot-region-label");
  if (label) {
    label.textContent = `${state.region.toUpperCase()} · LAST ${state.days} DAYS`;
  }

  const visibleCount = state.filteredEvents.length;
  setOdometer(document.getElementById("odo-region-count"), String(visibleCount));

  // Peak earthquake magnitude in current filtered set
  const quakes = state.filteredEvents.filter(
    (e) => e.category === "earthquake" && e.size_value !== null && e.size_value !== undefined
  );
  const peakSub = document.getElementById("peak-mag-sub");
  if (quakes.length > 0) {
    const peak = quakes.reduce((best, cur) =>
      Number(cur.size_value) > Number(best.size_value) ? cur : best
    );
    setOdometer(document.getElementById("odo-peak-mag"), Number(peak.size_value).toFixed(1));
    if (peakSub) peakSub.textContent = peak.title.slice(0, 30).toUpperCase();
  } else {
    setOdometer(document.getElementById("odo-peak-mag"), "—");
    if (peakSub) peakSub.textContent = "NO QUAKES IN VIEW";
  }

  // 24-hour hourly buckets sparkline
  const buckets = new Array(24).fill(0);
  const now = Date.now();
  let total24 = 0;
  for (const ev of state.filteredEvents) {
    const ts = Date.parse(ev.event_time);
    if (Number.isNaN(ts)) continue;
    const diffHours = Math.floor((now - ts) / HOUR_1_MS);
    if (diffHours >= 0 && diffHours < 24) {
      buckets[23 - diffHours] += 1;
      total24 += 1;
    }
  }

  const sparkTotal = document.getElementById("spark-24h-total");
  if (sparkTotal) sparkTotal.textContent = `${total24} IN 24H`;

  const svg = document.getElementById("activity-sparkline");
  if (!svg) return;
  const maxVal = Math.max(1, ...buckets);
  const w = 240;
  const h = 44;
  const stepX = w / 23;

  const points = buckets.map((val, idx) => {
    const x = idx * stepX;
    const y = h - 4 - (val / maxVal) * (h - 10);
    return { x, y, val };
  });

  const linePath = points
    .map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
    .join(" ");
  const areaPath = `${linePath} L${w},${h} L0,${h} Z`;
  const peakPoint = points.reduce((best, cur) => (cur.val > best.val ? cur : best), points[0]);

  svg.innerHTML = `
    <line x1="0" y1="${h - 4}" x2="${w}" y2="${h - 4}" stroke="rgba(4,50,30,0.16)" stroke-width="1" />
    <path d="${areaPath}" fill="rgba(207,243,103,0.45)" />
    <path d="${linePath}" fill="none" stroke="#04321E" stroke-width="1.75" stroke-linejoin="round" />
    ${
      peakPoint.val > 0
        ? `<circle cx="${peakPoint.x.toFixed(1)}" cy="${peakPoint.y.toFixed(1)}" r="3.2" fill="#D72F92" stroke="#04321E" stroke-width="1" />`
        : ""
    }
  `;
}

/* --- Tab Counts with Odometers --- */

function updateTabCounts() {
  for (const r of REGIONS) {
    const el = document.getElementById(`count-${r}`);
    if (el) setOdometer(el, String(state.regionCounts[r] ?? 0), { duration: 0.55 });
  }
}

/* --- Apply Fuzzy Search & Render Feed --- */

function applySearchAndRender({ animateRows = false, flashId = null } = {}) {
  const { active, results, summary } = fuzzyFilterEvents(state.events, state.searchQuery);
  state.filteredEvents = results;

  const notice = document.getElementById("search-notice");
  const noticeText = document.getElementById("search-notice-text");
  const clearBtn = document.getElementById("search-clear");

  if (clearBtn) clearBtn.classList.toggle("hidden", !state.searchQuery.trim());
  if (notice && noticeText) {
    if (active) {
      notice.classList.remove("hidden");
      noticeText.textContent = `FUZZY MATCH (${summary}) → ${results.length} OF ${state.events.length}`;
    } else {
      notice.classList.add("hidden");
    }
  }

  renderSnapshot();
  renderEventList({ animateRows, flashId });
}

function renderEventList({ animateRows = false, flashId = null } = {}) {
  const listEl = document.getElementById("event-list");
  const heading = document.getElementById("feed-heading");
  const meta = document.getElementById("feed-meta");

  if (heading) {
    heading.textContent = state.region === "World" ? "WORLD FEED (ALL REGIONS)" : `${state.region.toUpperCase()} FEED`;
  }
  if (meta) {
    meta.textContent = `${state.filteredEvents.length} SHOWN · ${state.days}D WINDOW`;
  }

  if (state.filteredEvents.length === 0) {
    const offerWorld =
      state.searchQuery.trim() && state.region !== "World"
        ? `<div style="margin-top:0.85rem;"><button id="jump-world-btn" class="retro-btn retro-btn-accent mono" type="button">SEARCH ALL WORLD INSTEAD →</button></div>`
        : "";
    listEl.innerHTML = `<div class="empty-box mono">NO MATCHING EVENTS IN ${escapeHtml(state.region.toUpperCase())}.${offerWorld}</div>`;

    const jumpBtn = document.getElementById("jump-world-btn");
    if (jumpBtn) {
      jumpBtn.addEventListener("click", () => switchRegion("World"));
    }
    return;
  }

  // Detach existing hop bar before rebuilding rows so we can Flip it cleanly
  if (rowHopBar && rowHopBar.parentElement) {
    rowHopBar.remove();
  }

  listEl.innerHTML = state.filteredEvents
    .map((ev) => {
      const isSelected = ev.id === state.selectedId;
      const isSevere = ev.severity_level !== null && Number(ev.severity_level) >= 7;
      const flash = ev.id === flashId ? " ws-flash" : "";
      const mayChange = MAY_CHANGE_STATUSES.has(ev.status)
        ? '<span class="may-change-tag">MAY CHANGE</span>'
        : "";
      const sizeStr = formatSize(ev);
      const unitHint = ev.category === "earthquake" ? "" : ` ${ev.size_unit || ""}`;

      return `
        <button
          class="event-row${isSelected ? " selected" : ""}${isSevere ? " is-severe" : ""}${flash}"
          data-id="${ev.id}"
          role="option"
          aria-selected="${isSelected ? "true" : "false"}"
          type="button"
        >
          ${renderSeverityMeter(ev.severity_level, false)}
          <span class="event-mag mono${isSevere ? " severe" : ""}">${escapeHtml(sizeStr)}${escapeHtml(unitHint)}</span>
          <span class="event-title-col">
            <span class="event-title">${escapeHtml(ev.title)}</span>
            <span class="event-sub mono">
              <span>${escapeHtml(ev.region.toUpperCase())}</span>
              <span>·</span>
              <span>${escapeHtml(ev.category.toUpperCase())}</span>
              ${mayChange ? `<span>·</span>${mayChange}` : ""}
            </span>
          </span>
          <span class="event-age mono">${escapeHtml(formatAge(ev.event_time))}</span>
        </button>`;
    })
    .join("");

  // Re-attach the GSAP Flip row selection hop indicator
  if (!rowHopBar) {
    rowHopBar = document.createElement("span");
    rowHopBar.className = "row-hop-bar";
    rowHopBar.setAttribute("aria-hidden", "true");
  }
  const activeRow = listEl.querySelector(`.event-row[data-id="${state.selectedId}"]`);
  if (activeRow) {
    activeRow.prepend(rowHopBar);
  }

  listEl.querySelectorAll(".event-row").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = Number(btn.getAttribute("data-id"));
      selectEvent(id, { animateHop: true });
    });
  });

  if (animateRows) {
    animateEventRows(listEl);
  }
}

/* --- Select Event & Render AccuWeather Precision Detail Panel --- */

async function selectEvent(id, { animateHop = false } = {}) {
  const prevSelected = state.selectedId;
  state.selectedId = id;

  const listEl = document.getElementById("event-list");
  if (listEl) {
    listEl.querySelectorAll(".event-row").forEach((row) => {
      const isMatch = Number(row.getAttribute("data-id")) === id;
      row.classList.toggle("selected", isMatch);
      row.setAttribute("aria-selected", isMatch ? "true" : "false");
    });

    const targetRow = listEl.querySelector(`.event-row[data-id="${id}"]`);
    if (targetRow) {
      if (!rowHopBar) {
        rowHopBar = document.createElement("span");
        rowHopBar.className = "row-hop-bar";
        rowHopBar.setAttribute("aria-hidden", "true");
      }
      if (animateHop && rowHopBar.parentElement && prevSelected !== id) {
        hopIndicator(rowHopBar, targetRow, { duration: 0.32 });
      } else {
        targetRow.prepend(rowHopBar);
      }
    }
  }

  loader.start("LOADING EVENT DETAIL");
  try {
    const res = await fetch(`/api/events/${id}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const ev = await res.json();
    renderDetailPanel(ev);
  } catch (err) {
    const detailEl = document.getElementById("detail-panel");
    if (detailEl) {
      detailEl.innerHTML = `<div class="detail-empty mono">COULD NOT LOAD EVENT DETAILS (${escapeHtml(err.message)}).</div>`;
    }
  } finally {
    loader.done();
  }
}

function buildRadarSvg(lat, lon, isSevere) {
  // Map coordinates onto a minimalist 92x92 Neo-Swiss radar reticle
  const x = Math.max(12, Math.min(80, 46 + ((Number(lon) || 0) / 180) * 32));
  const y = Math.max(12, Math.min(80, 46 - ((Number(lat) || 0) / 90) * 32));
  const accent = isSevere ? "#D72F92" : "#CFF367";
  return `
    <svg class="radar-svg" viewBox="0 0 92 92" aria-label="Coordinate seismic locator">
      <circle cx="46" cy="46" r="40" fill="none" stroke="rgba(207,243,103,0.22)" stroke-width="1" />
      <circle cx="46" cy="46" r="24" fill="none" stroke="rgba(207,243,103,0.2)" stroke-width="1" />
      <line x1="46" y1="4" x2="46" y2="88" stroke="rgba(207,243,103,0.18)" stroke-width="1" />
      <line x1="4" y1="46" x2="88" y2="46" stroke="rgba(207,243,103,0.18)" stroke-width="1" />
      <circle class="radar-wave" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6" fill="none" stroke="${accent}" stroke-width="1.5" />
      <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.5" fill="${accent}" />
    </svg>`;
}

function renderDetailPanel(ev) {
  const detailEl = document.getElementById("detail-panel");
  if (!detailEl) return;

  const isSevere = ev.severity_level !== null && Number(ev.severity_level) >= 7;
  const isNewSelection = lastDetailEventId !== ev.id;
  lastDetailEventId = ev.id;

  const mayChangeHtml = MAY_CHANGE_STATUSES.has(ev.status)
    ? `<div class="detail-may-change mono">STATUS: ${escapeHtml(ev.status.toUpperCase())} — MAY CHANGE AS READINGS UPDATE</div>`
    : "";

  const flagsHtml = ev.quality_flag
    ? `<div class="detail-row-label mono">Quality Flags</div><div class="detail-row-val mono">${escapeHtml(ev.quality_flag.replaceAll(",", " · ").toUpperCase())}</div>`
    : "";

  const unitText = ev.size_unit ? `${ev.size_unit.toUpperCase()} SCALE` : ev.category.toUpperCase();

  detailEl.innerHTML = `
    <div class="detail-head">
      <span id="detail-event-id" class="detail-id mono">${escapeHtml(ev.event_id)}</span>
      <span class="detail-region-tag mono">${escapeHtml(ev.region)}</span>
    </div>
    <h2 class="detail-title">${escapeHtml(ev.title)}</h2>

    <div class="detail-hero">
      <div id="detail-sev-host">
        ${renderSeverityMeter(ev.severity_level, true)}
        <p class="detail-impact mono">${escapeHtml(severityImpact(ev.category, ev.severity_level))}</p>
      </div>
      <div>
        <div id="odo-detail-size" class="detail-big-num mono${isSevere ? " severe" : ""}">—</div>
        <div class="detail-scale mono">${escapeHtml(unitText)}</div>
      </div>
    </div>

    ${mayChangeHtml}

    <div class="radar-box">
      ${buildRadarSvg(ev.latitude, ev.longitude, isSevere)}
      <div class="radar-meta mono">
        <span class="radar-meta-label">EPICENTRE TELEMETRY</span>
        <span>LAT ${Number(ev.latitude).toFixed(3)}° · LON ${Number(ev.longitude).toFixed(3)}°</span>
        <span>DEPTH ${escapeHtml(formatDepth(ev.depth_km, ev.category))}</span>
        <span>NEARBY 24H: <strong id="odo-detail-nearby">0</strong> OTHER EVENT(S)</span>
      </div>
    </div>

    <div class="detail-table">
      <div class="detail-row-label mono">Event Time</div>
      <div class="detail-row-val mono">${escapeHtml(formatUtcAndPkt(ev.event_time))}</div>

      <div class="detail-row-label mono">Last Updated</div>
      <div class="detail-row-val mono">${escapeHtml(ev.updated_at)}</div>

      <div class="detail-row-label mono">Category</div>
      <div class="detail-row-val mono">${escapeHtml(ev.category.toUpperCase())}</div>

      <div class="detail-row-label mono">Source</div>
      <div class="detail-row-val mono">${escapeHtml(sourceLabel(ev.source))}</div>
      ${flagsHtml}
    </div>
  `;

  // Roll the odometers cleanly into the new values
  setOdometer(document.getElementById("odo-detail-size"), formatSize(ev), { duration: 0.65 });
  setOdometer(document.getElementById("odo-detail-nearby"), String(ev.nearby_24h_count ?? 0), { duration: 0.55 });

  // Stagger the 9-segment severity gauge & pulse the radar ring
  animateSeverityGauge(document.getElementById("detail-sev-host"));

  if (isNewSelection) {
    // Subtle retro teletype scramble on the event ID only when selecting a new event
    scrambleText(document.getElementById("detail-event-id"), ev.event_id, { duration: 0.45 });
  }

  const wave = detailEl.querySelector(".radar-wave");
  if (wave && !prefersReducedMotion()) {
    gsap.fromTo(
      wave,
      { attr: { r: 4 }, opacity: 0.95 },
      { attr: { r: 22 }, opacity: 0, duration: 1.8, repeat: -1, ease: "power1.out" }
    );
  }
}

/* --- Citizen Alerts (last 24h ONLY so 30-day backfill stays silent) --- */

function addAlert(alertObj, { animateScramble = false } = {}) {
  if (state.alerts.some((a) => a.key === alertObj.key)) return;
  state.alerts.unshift(alertObj);
  if (state.alerts.length > 20) state.alerts.pop();
  renderAlerts({ animateScramble });
}

function checkSwarmForRegion(region, isLiveWs) {
  const now = Date.now();
  const inRegion = state.recent24hEvents
    .filter((e) => e.region === region && isWithinLast24h(e.event_time))
    .map((e) => Date.parse(e.event_time))
    .filter((t) => !Number.isNaN(t))
    .sort((a, b) => a - b);

  let left = 0;
  let maxCluster = 0;
  for (let right = 0; right < inRegion.length; right++) {
    while (inRegion[right] - inRegion[left] > HOUR_1_MS) left++;
    const size = right - left + 1;
    if (size > maxCluster) maxCluster = size;
  }

  if (maxCluster >= 5) {
    const hourBucket = Math.floor(now / HOUR_1_MS);
    addAlert(
      {
        key: `swarm:${region}:${hourBucket}`,
        type: "SWARM",
        severity: null,
        text: `${maxCluster} events within 1 hour in ${region}`,
      },
      { animateScramble: isLiveWs }
    );
  }
}

function evaluateEventForAlerts(ev, isLiveWs = false) {
  if (!isWithinLast24h(ev.event_time)) return;

  const idx = state.recent24hEvents.findIndex((x) => x.id === ev.id);
  if (idx >= 0) state.recent24hEvents[idx] = ev;
  else state.recent24hEvents.push(ev);

  const isNewOrInitial = !isLiveWs || ev.change === "new";
  if (
    isNewOrInitial &&
    ev.category === "earthquake" &&
    ev.size_value !== null &&
    Number(ev.size_value) >= 5.5
  ) {
    const tag = MAY_CHANGE_STATUSES.has(ev.status) ? ` (${ev.status})` : "";
    addAlert(
      {
        key: `bigquake:${ev.source}:${ev.event_id}`,
        type: "BIGQUAKE",
        severity: ev.severity_level,
        text: `M ${Number(ev.size_value).toFixed(1)} · ${ev.title} (${formatAge(ev.event_time)})${tag}`,
      },
      { animateScramble: isLiveWs }
    );
  }

  if (
    isLiveWs &&
    ev.change === "revised" &&
    ev.severity_level !== null &&
    Number(ev.severity_level) >= 7 &&
    (ev.previous_severity_level === null ||
      ev.previous_severity_level === undefined ||
      Number(ev.previous_severity_level) < 7)
  ) {
    addAlert(
      {
        key: `upgraded:${ev.source}:${ev.event_id}:${ev.severity_level}`,
        type: "UPGRADED",
        severity: ev.severity_level,
        text: `${ev.title} moved to severity level ${ev.severity_level} (${formatSizeWithUnit(ev)})`,
      },
      { animateScramble: true }
    );
  }

  checkSwarmForRegion(ev.region, isLiveWs);
}

function renderAlerts({ animateScramble = false } = {}) {
  const strip = document.getElementById("alert-strip");
  const list = document.getElementById("alerts-list");

  if (state.alerts.length === 0) {
    if (strip) strip.classList.add("hidden");
    if (list) list.innerHTML = '<li class="alerts-empty mono">NO ACTIVE ALERTS IN THE LAST 24 HOURS.</li>';
    return;
  }

  const latest = state.alerts[0];
  if (strip) {
    strip.classList.remove("hidden");
    strip.innerHTML = `
      <div class="alert-strip-left">
        <span id="alert-strip-kind" class="alert-kind mono">${escapeHtml(latest.type)}</span>
        <span class="alert-msg">${escapeHtml(latest.text)}</span>
      </div>
      ${latest.severity ? renderSeverityMeter(latest.severity, false) : ""}
    `;
    if (animateScramble) {
      scrambleText(document.getElementById("alert-strip-kind"), latest.type, { duration: 0.5 });
    }
  }

  if (list) {
    list.innerHTML = state.alerts
      .slice(0, 8)
      .map(
        (a) => `
        <li>
          <span class="alert-list-type mono">${escapeHtml(a.type)}</span>
          <span>${escapeHtml(a.text)}</span>
        </li>`
      )
      .join("");
  }
}

/* --- REST Loading --- */

async function loadEvents({ animateRows = true } = {}) {
  loader.start(`LOADING ${state.region.toUpperCase()}`);
  try {
    const res = await fetch(
      `/api/events?region=${encodeURIComponent(state.region)}&days=${state.days}`
    );
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    state.events = Array.isArray(data.events) ? data.events : [];
    state.regionCounts = data.region_counts || state.regionCounts;
    updateTabCounts();

    for (const ev of state.events) {
      evaluateEventForAlerts(ev, false);
    }

    applySearchAndRender({ animateRows });

    if (state.filteredEvents.length > 0) {
      const stillVisible = state.filteredEvents.some((e) => e.id === state.selectedId);
      if (!stillVisible) {
        selectEvent(state.filteredEvents[0].id, { animateHop: false });
      }
    } else {
      state.selectedId = null;
      const detailEl = document.getElementById("detail-panel");
      if (detailEl) {
        detailEl.innerHTML =
          '<div class="detail-empty mono">NO EVENTS MATCH THE CURRENT REGION OR FILTER.</div>';
      }
    }
  } catch (err) {
    const listEl = document.getElementById("event-list");
    if (listEl) {
      listEl.innerHTML = `<div class="empty-box mono">ERROR LOADING EVENTS: ${escapeHtml(err.message)}</div>`;
    }
  } finally {
    loader.done();
  }
}

/* --- Region Tab Switch with GSAP Flip Selection Hop --- */

function switchRegion(nextRegion) {
  if (!REGIONS.includes(nextRegion) || nextRegion === state.region) return;
  state.region = nextRegion;

  const tabsRoot = document.getElementById("region-tabs");
  const hopBg = document.getElementById("tab-hop-bg");
  const nextBtn = tabsRoot?.querySelector(`.region-tab[data-region="${nextRegion}"]`);

  tabsRoot?.querySelectorAll(".region-tab").forEach((b) => {
    b.classList.toggle("active", b === nextBtn);
  });

  if (hopBg && nextBtn) {
    hopIndicator(hopBg, nextBtn, { duration: 0.36 });
  }

  loadEvents({ animateRows: true });
}

/* --- Live WebSocket Connection (Auto-Reconnect + REST Reload) --- */

function setLiveStatus(connected, text) {
  const statusEl = document.getElementById("live-status");
  const labelEl = document.getElementById("live-label");
  if (statusEl) statusEl.classList.toggle("disconnected", !connected);
  if (labelEl) labelEl.textContent = text;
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
      state.events[existingIdx] = { ...state.events[existingIdx], ...msg };
      state.events.sort((a, b) => Date.parse(b.event_time) - Date.parse(a.event_time));
      applySearchAndRender({ animateRows: false, flashId: msg.id });
    } else {
      state.events.splice(existingIdx, 1);
      applySearchAndRender({ animateRows: false });
    }
  } else if (matchesTab) {
    state.events.unshift(msg);
    state.events.sort((a, b) => Date.parse(b.event_time) - Date.parse(a.event_time));
    applySearchAndRender({ animateRows: false, flashId: msg.id });
  }

  if (state.selectedId === msg.id) {
    selectEvent(msg.id, { animateHop: false });
  }
}

function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${window.location.host}/ws`);
  state.ws = ws;

  ws.addEventListener("open", () => {
    setLiveStatus(true, "LIVE");
    state.reconnectDelayMs = 1000;
    if (state.hasConnectedOnce) {
      loadEvents({ animateRows: false });
    }
    state.hasConnectedOnce = true;
  });

  ws.addEventListener("message", (event) => {
    try {
      const msg = JSON.parse(event.data);
      handleLiveMessage(msg);
    } catch (err) {
      console.error("Invalid WebSocket message:", err);
    }
  });

  ws.addEventListener("close", () => {
    setLiveStatus(false, "RECONNECTING");
    const wait = state.reconnectDelayMs;
    state.reconnectDelayMs = Math.min(state.reconnectDelayMs * 2, 10000);
    setTimeout(connectWebSocket, wait);
  });

  ws.addEventListener("error", () => {
    ws.close();
  });
}

/* --- Wire Events, Postel's Law Keyboard Shortcuts & Boot --- */

function bindControls() {
  // Region tabs
  document.getElementById("region-tabs")?.addEventListener("click", (e) => {
    const btn = e.target.closest(".region-tab");
    if (!btn) return;
    switchRegion(btn.getAttribute("data-region"));
  });

  // Fuzzy Search (live + submit)
  const searchInput = document.getElementById("search-input");
  const searchForm = document.getElementById("search-form");
  const searchClear = document.getElementById("search-clear");
  const searchNoticeReset = document.getElementById("search-notice-reset");

  function setQuery(val) {
    state.searchQuery = val;
    if (searchInput && searchInput.value !== val) searchInput.value = val;
    applySearchAndRender({ animateRows: false });
    if (state.filteredEvents.length > 0 && !state.filteredEvents.some((e) => e.id === state.selectedId)) {
      selectEvent(state.filteredEvents[0].id, { animateHop: true });
    }
  }

  searchInput?.addEventListener("input", (e) => setQuery(e.target.value));
  searchForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    setQuery(searchInput?.value || "");
  });
  searchClear?.addEventListener("click", () => {
    setQuery("");
    searchInput?.focus();
  });
  searchNoticeReset?.addEventListener("click", () => setQuery(""));

  // Manual Sync button
  document.getElementById("refresh-btn")?.addEventListener("click", () => {
    loadEvents({ animateRows: true });
  });

  // Welcome Card controls
  document.getElementById("welcome-enter-btn")?.addEventListener("click", closeWelcomeCard);
  document.getElementById("welcome-close-x")?.addEventListener("click", closeWelcomeCard);
  document.getElementById("welcome-reopen-btn")?.addEventListener("click", openWelcomeCard);
  document.getElementById("welcome-overlay")?.addEventListener("click", (e) => {
    if (e.target.id === "welcome-overlay") closeWelcomeCard();
  });

  // Keyboard shortcuts (Postel's Law: helpful, forgiving, never hijack typing)
  document.addEventListener("keydown", (e) => {
    const activeTag = document.activeElement?.tagName;
    const isTyping = activeTag === "INPUT" || activeTag === "TEXTAREA";

    if (e.key === "Escape") {
      const overlay = document.getElementById("welcome-overlay");
      if (overlay && !overlay.classList.contains("hidden")) {
        closeWelcomeCard();
        return;
      }
      if (state.searchQuery) {
        setQuery("");
      }
      if (isTyping) document.activeElement.blur();
      return;
    }

    if (isTyping) return;

    if (e.key === "/") {
      e.preventDefault();
      searchInput?.focus();
      return;
    }

    if (e.key >= "1" && e.key <= "5") {
      switchRegion(REGIONS[Number(e.key) - 1]);
      return;
    }

    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (state.filteredEvents.length === 0) return;
      e.preventDefault();
      const idx = state.filteredEvents.findIndex((ev) => ev.id === state.selectedId);
      const nextIdx =
        e.key === "ArrowDown"
          ? Math.min(state.filteredEvents.length - 1, idx + 1)
          : Math.max(0, idx - 1);
      const nextEv = state.filteredEvents[nextIdx];
      if (nextEv && nextEv.id !== state.selectedId) {
        selectEvent(nextEv.id, { animateHop: true });
        document
          .querySelector(`.event-row[data-id="${nextEv.id}"]`)
          ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    }
  });
}

function boot() {
  initSmoothScroll();
  initArtCursor();
  initRetroButtons();
  initLiftAndTilt();
  startLiveClock();
  bindControls();

  // Show Welcome Card once per session on first visit
  if (!sessionStorage.getItem(WELCOME_SESSION_KEY)) {
    openWelcomeCard();
  }

  loadEvents({ animateRows: true });
  connectWebSocket();
}

boot();
