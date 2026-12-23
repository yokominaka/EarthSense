/* EarthSense v2 Motion Engine
 * Powered by GSAP (Core, ScrollTrigger, Flip, ScrambleTextPlugin) + Lenis smooth scroll.
 * Handles:
 *   1. Custom Neo-Swiss art reticle cursor
 *   2. 3D lift-and-tilt physics on primary/submit buttons
 *   3. Retro-reactive click bounce on all buttons
 *   4. GSAP Flip selection-hop animation (tabs & event rows)
 *   5. Retro teletype letter scramble (sparingly, on key headlines/alerts/IDs)
 *   6. Smooth styled top loading bar with live percentage readout
 *   7. Clean ScrollTrigger reveals for the event feed
 */

import gsap from "gsap";
import { Flip } from "gsap/Flip";
import { ScrambleTextPlugin } from "gsap/ScrambleTextPlugin";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import Lenis from "lenis";

gsap.registerPlugin(Flip, ScrollTrigger, ScrambleTextPlugin);

export function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/* --- 1. Lenis Smooth Scroll synced with GSAP ScrollTrigger --- */
export function initSmoothScroll() {
  if (prefersReducedMotion()) return null;

  const lenis = new Lenis({
    duration: 1.05,
    easing: (t) => Math.min(1, 1.001 - Math.pow(2, -10 * t)),
    smoothWheel: true,
    touchMultiplier: 1.5,
  });

  lenis.on("scroll", ScrollTrigger.update);
  gsap.ticker.add((time) => {
    lenis.raf(time * 1000);
  });
  gsap.ticker.lagSmoothing(0);
  return lenis;
}

/* --- 2. Custom Art-Style Reticle Mouse Cursor --- */
export function initArtCursor() {
  if (prefersReducedMotion()) return;
  if (!window.matchMedia || !window.matchMedia("(pointer: fine)").matches) return;

  const cursor = document.getElementById("custom-cursor");
  if (!cursor) return;
  const dot = cursor.querySelector(".art-cursor-dot");
  const ring = cursor.querySelector(".art-cursor-ring");

  document.body.classList.add("has-art-cursor");

  // Instant inner dot + spring-lagged outer Neo-Swiss reticle ring
  const dotX = gsap.quickTo(dot, "x", { duration: 0.08, ease: "power2.out" });
  const dotY = gsap.quickTo(dot, "y", { duration: 0.08, ease: "power2.out" });
  const ringX = gsap.quickTo(ring, "x", { duration: 0.24, ease: "power3.out" });
  const ringY = gsap.quickTo(ring, "y", { duration: 0.24, ease: "power3.out" });

  let shown = false;

  window.addEventListener("pointermove", (e) => {
    if (!shown) {
      gsap.set([dot, ring], { x: e.clientX, y: e.clientY });
      cursor.classList.add("visible");
      shown = true;
    } else {
      dotX(e.clientX);
      dotY(e.clientY);
      ringX(e.clientX);
      ringY(e.clientY);
    }

    const target = e.target;
    const isInput = target && target.closest("input, textarea, select");
    const isInteractive =
      target && target.closest("a, button, .event-row, .region-tab, [role='option']");

    cursor.classList.toggle("text-mode", Boolean(isInput));
    cursor.classList.toggle("interactive", Boolean(isInteractive && !isInput));
  });

  window.addEventListener("pointerdown", () => cursor.classList.add("pressed"));
  window.addEventListener("pointerup", () => cursor.classList.remove("pressed"));
  document.addEventListener("mouseleave", () => {
    cursor.classList.remove("visible");
    shown = false;
  });
}

/* --- 3. 3D Lift-and-Tilt Physics on Primary & Submit Buttons --- */
export function initLiftAndTilt(root = document) {
  if (prefersReducedMotion()) return;
  const buttons = root.querySelectorAll(".tilt-btn");

  buttons.forEach((btn) => {
    if (btn.dataset.tiltBound === "1") return;
    btn.dataset.tiltBound = "1";

    const rotX = gsap.quickTo(btn, "rotationX", { duration: 0.25, ease: "power2.out" });
    const rotY = gsap.quickTo(btn, "rotationY", { duration: 0.25, ease: "power2.out" });
    const liftY = gsap.quickTo(btn, "y", { duration: 0.25, ease: "power2.out" });

    btn.addEventListener("pointermove", (e) => {
      const rect = btn.getBoundingClientRect();
      const relX = (e.clientX - rect.left) / rect.width - 0.5;
      const relY = (e.clientY - rect.top) / rect.height - 0.5;
      rotY(relX * 14);
      rotX(-relY * 14);
      liftY(-3);
    });

    btn.addEventListener("pointerleave", () => {
      rotX(0);
      rotY(0);
      liftY(0);
    });
  });
}

/* --- 4. Retro-Reactive Click Feedback on Every Button --- */
export function initRetroButtons() {
  document.addEventListener("pointerdown", (e) => {
    const btn = e.target && e.target.closest(".retro-btn, .region-tab");
    if (!btn) return;
    btn.classList.add("is-pressed");
    if (!prefersReducedMotion()) {
      gsap.fromTo(
        btn,
        { scale: 0.96 },
        { scale: 1, duration: 0.28, ease: "back.out(2.2)", overwrite: "auto" }
      );
    }
  });

  window.addEventListener("pointerup", () => {
    document.querySelectorAll(".is-pressed").forEach((el) => el.classList.remove("is-pressed"));
  });
}

/* --- 5. GSAP Flip Selection-Hop Indicator --- */
export function hopIndicator(indicatorEl, nextParentEl, { duration = 0.36 } = {}) {
  if (!indicatorEl || !nextParentEl) return;
  if (indicatorEl.parentElement === nextParentEl) return;

  if (prefersReducedMotion()) {
    nextParentEl.prepend(indicatorEl);
    return;
  }

  const state = Flip.getState(indicatorEl);
  nextParentEl.prepend(indicatorEl);
  Flip.from(state, {
    duration,
    ease: "back.out(1.45)",
    absolute: false,
    simple: true,
  });
}

/* --- 6. Retro Teletype Letter Scramble (used sparingly on key headlines/IDs/alerts) --- */
export function scrambleText(el, finalText, { duration = 0.55 } = {}) {
  if (!el) return;
  const text = String(finalText ?? "");
  if (prefersReducedMotion()) {
    el.textContent = text;
    return;
  }

  gsap.to(el, {
    duration,
    scrambleText: {
      text,
      chars: "0123456789ABCDEF/+-_",
      revealDelay: 0.08,
      speed: 0.45,
    },
    ease: "none",
    overwrite: "auto",
  });
}

/* --- 7. Staggered 9-Segment Severity Gauge Fill --- */
export function animateSeverityGauge(containerEl) {
  if (!containerEl || prefersReducedMotion()) return;
  const litSegs = containerEl.querySelectorAll(".sev-seg.lit-low, .sev-seg.lit-mid, .sev-seg.lit-high");
  if (!litSegs.length) return;

  gsap.fromTo(
    litSegs,
    { scaleY: 0.15, opacity: 0.3 },
    {
      scaleY: 1,
      opacity: 1,
      duration: 0.34,
      stagger: 0.035,
      ease: "back.out(1.6)",
      overwrite: "auto",
    }
  );
}

/* --- 8. Clean ScrollTrigger Reveals for Event Rows --- */
export function animateEventRows(listEl) {
  if (!listEl || prefersReducedMotion()) return;
  const rows = listEl.querySelectorAll(".event-row");
  if (!rows.length) return;

  // Reveal the immediately visible top rows with a crisp stagger
  const immediate = [...rows].slice(0, 12);
  gsap.fromTo(
    immediate,
    { y: 12, opacity: 0 },
    {
      y: 0,
      opacity: 1,
      duration: 0.35,
      stagger: 0.025,
      ease: "power2.out",
      overwrite: "auto",
      clearProps: "transform",
    }
  );

  // Use ScrollTrigger batch for deeper rows further down the feed
  const deeper = [...rows].slice(12);
  if (deeper.length > 0) {
    gsap.set(deeper, { y: 14, opacity: 0 });
    ScrollTrigger.batch(deeper, {
      start: "top 94%",
      once: true,
      onEnter: (batch) =>
        gsap.to(batch, {
          y: 0,
          opacity: 1,
          duration: 0.32,
          stagger: 0.03,
          ease: "power2.out",
          clearProps: "transform",
        }),
    });
    ScrollTrigger.refresh();
  }
}

/* --- 9. Smooth Styled Top Loading Bar Controller --- */
export function createLoadingBar() {
  const bar = document.getElementById("loading-bar");
  const fill = document.getElementById("loading-bar-fill");
  const label = document.getElementById("loading-bar-label");
  const pctEl = document.getElementById("loading-bar-pct");

  const progress = { value: 0 };
  let activeRequests = 0;
  let hideTimer = null;

  function render() {
    const v = Math.round(progress.value);
    if (fill) fill.style.width = `${progress.value}%`;
    if (pctEl) pctEl.textContent = `${v}%`;
  }

  return {
    start(message = "SYNCING TELEMETRY") {
      activeRequests++;
      if (hideTimer) {
        clearTimeout(hideTimer);
        hideTimer = null;
      }
      if (label) label.textContent = message;
      if (bar) bar.classList.add("active");

      gsap.killTweensOf(progress);
      if (progress.value >= 95 || activeRequests === 1) {
        progress.value = 8;
        render();
      }
      gsap.to(progress, {
        value: 84,
        duration: 1.1,
        ease: "power2.out",
        onUpdate: render,
      });
    },
    done() {
      activeRequests = Math.max(0, activeRequests - 1);
      if (activeRequests > 0) return;

      gsap.killTweensOf(progress);
      gsap.to(progress, {
        value: 100,
        duration: 0.28,
        ease: "power2.out",
        onUpdate: render,
        onComplete: () => {
          hideTimer = setTimeout(() => {
            if (bar) bar.classList.remove("active");
            progress.value = 0;
            render();
          }, 260);
        },
      });
    },
  };
}
