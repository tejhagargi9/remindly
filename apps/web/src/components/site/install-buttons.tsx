import { buttonVariants } from "@/components/ui/button";
import { DiscordLogo, SlackLogo } from "./brand-icons";
import { site } from "@/lib/site";
import { cn } from "@/lib/utils";

const base = "h-11 gap-2.5 rounded-full pr-5 pl-4 text-[0.95rem] font-medium";

export function InstallButtons({
  className,
  size = "lg",
}: {
  className?: string;
  size?: "lg" | "sm";
}) {
  const sizing = size === "sm" ? "h-9 gap-2 rounded-full pr-4 pl-3.5 text-sm font-medium" : base;
  const logo = size === "sm" ? "size-4" : "size-[1.15rem]";
  return (
    <div className={cn("flex flex-wrap items-center gap-3", className)}>
      <a
        href={site.install.discord}
        className={cn(buttonVariants({ variant: "default" }), sizing, "bg-ink hover:bg-iris")}
      >
        <DiscordLogo color="#fff" aria-hidden className={logo} />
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
        <SlackLogo aria-hidden className={logo} />
        Add to Slack
      </a>
    </div>
  );
}
