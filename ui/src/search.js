/* Postel's Law Fuzzy Search Engine (Fuse.js)
 * "Be liberal in what you accept, conservative in what you emit."
 *
 * Accepts:
 *  - Typos in place names or regions ("chtral" -> Chitral, "quett" -> Quetta, "pakstan")
 *  - Magnitude shorthands ("m5", "M5.5", ">=4.5", ">5", "<3", "5.8")
 *  - Depth & status keywords ("shallow", "deep", "prelim", "auto", "open", "closed")
 *  - Source aliases ("nasa" -> eonet, "usgs", "csv", "bulletin")
 *  - Messy extra spaces, punctuation, and mixed casing
 * Never throws and always returns a clean result set + human explanation.
 */

import Fuse from "fuse.js";

const SOURCE_ALIASES = {
  nasa: "eonet",
  fire: "wildfires",
  fires: "wildfires",
  wildfire: "wildfires",
  volcano: "volcanoes",
  storm: "severestorms",
  storms: "severestorms",
  quake: "earthquake",
  quakes: "earthquake",
  bulletin: "csv_bulletin",
  csv: "csv_bulletin",
  prelim: "preliminary",
  auto: "automatic",
};

function parseSmartQuery(rawInput) {
  const cleaned = String(rawInput ?? "").trim().replace(/\s+/g, " ");
  if (!cleaned) {
    return { empty: true, minMag: null, maxMag: null, depthMode: null, textTerms: "", summary: "" };
  }

  let minMag = null;
  let maxMag = null;
  let depthMode = null;
  const remaining = [];
  const hints = [];

  for (const rawToken of cleaned.split(" ")) {
    const token = rawToken.toLowerCase();

    // Match magnitude shorthands: "m5", "m5.5+", ">=5", ">4.5", "<3.0"
    const mPlus = token.match(/^m(\d+(?:\.\d+)?)\+?$/);
    const cmp = token.match(/^(>=|<=|>|<)m?(\d+(?:\.\d+)?)$/);

    if (mPlus) {
      minMag = Number(mPlus[1]);
      hints.push(`M >= ${minMag}`);
      continue;
    }
    if (cmp) {
      const op = cmp[1];
      const num = Number(cmp[2]);
      if (op === ">" || op === ">=") {
        minMag = op === ">" ? num + 0.0001 : num;
        hints.push(`M ${op} ${num}`);
      } else {
        maxMag = op === "<" ? num - 0.0001 : num;
        hints.push(`M ${op} ${num}`);
      }
      continue;
    }

    if (token === "shallow") {
      depthMode = "shallow";
      hints.push("depth < 70 km");
      continue;
    }
    if (token === "deep") {
      depthMode = "deep";
      hints.push("depth >= 300 km");
      continue;
    }

    // Map friendly aliases (e.g. "nasa" -> "eonet", "prelim" -> "preliminary")
    remaining.push(SOURCE_ALIASES[token] || rawToken);
  }

  const textTerms = remaining.join(" ").trim();
  if (textTerms) hints.push(`"${textTerms}"`);

  return {
    empty: false,
    minMag,
    maxMag,
    depthMode,
    textTerms,
    summary: hints.join(" · "),
  };
}

export function fuzzyFilterEvents(events, rawQuery) {
  const parsed = parseSmartQuery(rawQuery);
  if (parsed.empty) {
    return { active: false, results: events, summary: "" };
  }

  // Step 1: Apply forgiving structured filters (magnitude & depth)
  let pool = events.filter((ev) => {
    if (parsed.minMag !== null) {
      if (ev.size_value === null || ev.size_value === undefined || Number(ev.size_value) < parsed.minMag) {
        return false;
      }
    }
    if (parsed.maxMag !== null) {
      if (ev.size_value === null || ev.size_value === undefined || Number(ev.size_value) > parsed.maxMag) {
        return false;
      }
    }
    if (parsed.depthMode === "shallow") {
      if (ev.depth_km === null || ev.depth_km === undefined || Number(ev.depth_km) >= 70) {
        return false;
      }
    }
    if (parsed.depthMode === "deep") {
      if (ev.depth_km === null || ev.depth_km === undefined || Number(ev.depth_km) < 300) {
        return false;
      }
    }
    return true;
  });

  // Step 2: Apply Fuse.js fuzzy text matching across title, region, source, category, status, ID
  if (parsed.textTerms) {
    const fuse = new Fuse(pool, {
      includeScore: true,
      threshold: 0.42, // Liberal Postel's Law typo tolerance ("chtral", "quett", "pakstan")
      ignoreLocation: true,
      minMatchCharLength: 2,
      keys: [
        { name: "title", weight: 0.5 },
        { name: "region", weight: 0.2 },
        { name: "event_id", weight: 0.15 },
        { name: "category", weight: 0.08 },
        { name: "source", weight: 0.04 },
        { name: "status", weight: 0.03 },
      ],
    });
    pool = fuse.search(parsed.textTerms).map((hit) => hit.item);
  }

  return {
    active: true,
    results: pool,
    summary: parsed.summary,
  };
}
