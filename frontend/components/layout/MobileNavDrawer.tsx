"use client";

import { Fragment } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Leaf, Settings, X } from "lucide-react";
import clsx from "clsx";
import { navItemsFor } from "@/lib/navItems";
import { useMe } from "@/lib/useMe";
import { NavPages } from "./NavPages";

export function MobileNavDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const { isStaff, isAdmin } = useMe();
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 md:hidden">
      <div className="absolute inset-0 bg-black/40" onClick={onClose} />
      <div className="absolute inset-y-0 left-0 w-64 max-w-[85vw] bg-surface border-r border-border flex flex-col pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)]">
        <div className="flex items-center justify-between px-4 h-16 border-b border-border">
          <div className="flex items-center gap-2">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand text-white">
              <Leaf size={18} />
            </div>
            <span className="font-semibold">AgroTwin</span>
          </div>
          <button onClick={onClose} className="text-muted-foreground hover:text-foreground">
            <X size={20} />
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
          {navItemsFor({ isStaff, isAdmin }).map(({ href, label, icon: Icon, pages }) => {
            const active = pathname === href || (href !== "/dashboard" && pathname.startsWith(href));
            return (
              <Fragment key={href}>
                <Link
                  href={href}
                  onClick={onClose}
                  className={clsx(
                    "flex items-center gap-3 rounded-lg px-3 py-2 text-sm",
                    active ? "bg-brand/10 text-brand font-medium" : "text-muted-foreground hover:bg-surface-2 hover:text-foreground"
                  )}
                >
                  <Icon size={17} />
                  {label}
                </Link>
                {pages && <NavPages pages={pages} pathname={pathname} onOpen={onClose} />}
              </Fragment>
            );
          })}
        </nav>

        <div className="px-3 py-4 border-t border-border">
          <Link
            href="/settings"
            onClick={onClose}
            className="flex items-center gap-3 rounded-lg px-3 py-2 text-sm text-muted-foreground hover:bg-surface-2 hover:text-foreground"
          >
            <Settings size={17} />
            Settings
          </Link>
        </div>
      </div>
    </div>
  );
}
