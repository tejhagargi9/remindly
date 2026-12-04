import type { SVGProps } from "react";

/**
 * The "Caret r" mark without a tile, for light backgrounds (brand kit:
 * svg/remindly-mark-light-bg.svg): a black r built from a typing cursor plus
 * the deep lime nudge dot. Decorative uses (like the large faint mark, as on the
 * kit's OG image) lower the opacity of the whole mark; never recolour the parts.
 */
export function BrandMark(props: SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 100 100" aria-hidden {...props}>
      <g transform="translate(-5,-1)">
        <rect x="30" y="24" width="11" height="54" rx="5.5" fill="var(--mark-r)" />
        <path
          d="M41,52 C41,36 52,31 68,31"
          fill="none"
          stroke="var(--mark-r)"
          strokeWidth="11"
          strokeLinecap="round"
        />
        <circle cx="72" cy="70" r="8" fill="var(--mark-dot)" />
      </g>
    </svg>
  );
}
