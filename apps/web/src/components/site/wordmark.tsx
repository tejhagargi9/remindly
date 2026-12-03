import Link from "next/link";
import { cn } from "@/lib/utils";

/** Text wordmark. Swap for the real logo once it exists. */
export function Wordmark({ className }: { className?: string }) {
  return (
    <Link
      href="/"
      className={cn(
        "font-serif text-[1.65rem] leading-none tracking-tight italic text-ink",
        className,
      )}
    >
      Remindly
    </Link>
  );
}
