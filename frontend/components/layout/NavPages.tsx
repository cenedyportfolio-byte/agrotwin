import Link from "next/link";
import clsx from "clsx";
import type { NavItem } from "@/lib/navItems";

/** The pages of a menu item, under it. */
export function NavPages({
  pages,
  pathname,
  onOpen,
  className,
}: {
  pages: NavItem[];
  pathname: string;
  onOpen?: () => void;
  className?: string;
}) {
  return (
    <ul className={clsx("ml-[1.3rem] space-y-0.5 border-l border-border pl-2", className)}>
      {pages.map(({ href, label, icon: Icon }) => (
        <li key={href}>
          <Link
            href={href}
            onClick={onOpen}
            aria-current={pathname === href ? "page" : undefined}
            className={clsx(
              "flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] transition-colors",
              pathname === href
                ? "bg-brand/10 font-medium text-brand"
                : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
            )}
          >
            <Icon size={15} className="shrink-0" />
            {label}
          </Link>
        </li>
      ))}
    </ul>
  );
}
