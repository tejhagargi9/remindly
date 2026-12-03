import { buttonVariants } from "@/components/ui/button";
import { site } from "@/lib/site";
import { cn } from "@/lib/utils";

const base = "h-11 rounded-full px-5 text-[0.95rem] font-medium";

export function InstallButtons({
  className,
  size = "lg",
}: {
  className?: string;
  size?: "lg" | "sm";
}) {
  const sizing = size === "sm" ? "h-9 rounded-full px-4 text-sm font-medium" : base;
  return (
    <div className={cn("flex flex-wrap items-center gap-3", className)}>
      <a
        href={site.install.discord}
        className={cn(buttonVariants({ variant: "default" }), sizing, "bg-ink hover:bg-iris")}
      >
        Add to Discord
      </a>
      <a
        href={site.install.slack}
        className={cn(
          buttonVariants({ variant: "outline" }),
          sizing,
          "border-ink/15 bg-white/70 backdrop-blur hover:bg-white",
        )}
      >
        Add to Slack
      </a>
    </div>
  );
}
