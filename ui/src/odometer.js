/* Vertical Digit-Reel Odometer powered by GSAP.
 * Every numeric digit (0-9) sits inside a clipped vertical reel styled with
 * slashed-zero JetBrains Mono and rolls smoothly into place instead of jumping.
 */

import gsap from "gsap";

const REDUCED_MOTION = () =>
  window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function buildDigitSlot(targetDigit) {
  const win = document.createElement("span");
  win.className = "odo-digit-window";

  const reel = document.createElement("span");
  reel.className = "odo-digit-reel";
  reel.dataset.digit = String(targetDigit);

  for (let d = 0; d <= 9; d++) {
    const cell = document.createElement("span");
    cell.textContent = String(d);
    reel.appendChild(cell);
  }

  win.appendChild(reel);
  return { win, reel };
}

/**
 * Roll a numeric string (e.g. "5.8", "18.0", "164", "—") into `hostEl`.
 * Reuses existing digit reels when the character pattern matches so numbers
 * smoothly roll between values without rebuilding the DOM.
 */
export function setOdometer(hostEl, formattedValue, { duration = 0.72 } = {}) {
  if (!hostEl) return;
  const text = String(formattedValue ?? "—");
  const prevText = hostEl.dataset.odoValue;

  if (prevText === text && hostEl.querySelector(".odo-wrap")) {
    return;
  }
  hostEl.dataset.odoValue = text;

  const chars = [...text];
  const existingWrap = hostEl.querySelector(".odo-wrap");
  const existingChildren = existingWrap ? [...existingWrap.children] : [];

  // Reuse slots if shape matches (same length and digit/static positions)
  const canReuse =
    existingWrap &&
    existingChildren.length === chars.length &&
    chars.every((ch, idx) => {
      const isDigit = ch >= "0" && ch <= "9";
      const childIsDigit = existingChildren[idx].classList.contains("odo-digit-window");
      return isDigit === childIsDigit && (isDigit || existingChildren[idx].textContent === ch);
    });

  if (canReuse) {
    chars.forEach((ch, idx) => {
      if (ch < "0" || ch > "9") return;
      const reel = existingChildren[idx].querySelector(".odo-digit-reel");
      const digit = Number(ch);
      if (REDUCED_MOTION()) {
        gsap.set(reel, { yPercent: -digit * 10 });
      } else {
        gsap.to(reel, {
          yPercent: -digit * 10,
          duration,
          ease: "power3.out",
          overwrite: "auto",
        });
      }
    });
    return;
  }

  // Fresh build: start reels at 0 and roll staggered into their target digits
  const wrap = document.createElement("span");
  wrap.className = "odo-wrap";
  const reelsToRoll = [];

  chars.forEach((ch, idx) => {
    if (ch >= "0" && ch <= "9") {
      const digit = Number(ch);
      const { win, reel } = buildDigitSlot(digit);
      wrap.appendChild(win);
      reelsToRoll.push({ reel, digit, idx });
    } else {
      const span = document.createElement("span");
      span.className = "odo-static";
      span.textContent = ch;
      wrap.appendChild(span);
    }
  });

  hostEl.innerHTML = "";
  hostEl.appendChild(wrap);

  reelsToRoll.forEach(({ reel, digit, idx }) => {
    if (REDUCED_MOTION()) {
      gsap.set(reel, { yPercent: -digit * 10 });
    } else {
      // Start slightly offset so even "0" has a crisp subtle settle
      gsap.fromTo(
        reel,
        { yPercent: digit === 0 ? -10 : 0 },
        {
          yPercent: -digit * 10,
          duration: duration + idx * 0.04,
          ease: "power3.out",
          overwrite: "auto",
        }
      );
    }
  });
}
