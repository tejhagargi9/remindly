"use client";

import { ReactLenis } from "lenis/react";
import { useEffect, useState } from "react";
import "lenis/dist/lenis.css";

/**
 * Smooth wheel/trackpad scrolling with Lenis. It drives the window's native
 * scroll position, so scroll listeners (like the hero demo's), anchors and
 * browser find still work. Touch keeps native scrolling (no syncTouch), and
 * it's off entirely for people who prefer reduced motion.
 */
export function SmoothScroll() {
  const [enabled, setEnabled] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setEnabled(!mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);

  if (!enabled) return null;

  return (
    <ReactLenis
      root
      options={{
        lerp: 0.1,
        autoRaf: true,
        // Smooth-scroll in-page links (#install, #faq, legal page contents).
        // Lenis honours each target's scroll-margin (scroll-mt-8), so no offset here.
        anchors: true,
      }}
    />
  );
}
