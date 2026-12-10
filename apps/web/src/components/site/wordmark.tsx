import Image from "next/image";
import Link from "next/link";
import { cn } from "@/lib/utils";

/**
 * The brand-kit logo for white backgrounds (public/brand/remindly-logo-light.svg:
 * black tile, black name), used as-is: no recolouring or stretching. Keep clear
 * space of at least the dot's size around it.
 */
export function Wordmark({ className }: { className?: string }) {
  return (
    <Link href="/" aria-label="Remindly home" className={cn("inline-flex shrink-0", className)}>
      <Image
        src="/brand/remindly-logo-light.svg"
        alt="remindly"
        width={923}
        height={220}
        priority
        unoptimized
        className="h-8 w-auto"
      />
    </Link>
  );
}
