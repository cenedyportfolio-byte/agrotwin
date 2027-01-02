"use client";

import { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Grid3x3, Loader2 } from "lucide-react";
import { cn } from "cn";
import { TRAINING_PAGES } from "@/lib/navItems";
import { useMe } from "@/lib/useMe";
import { AppShell } from "@/components/layout/AppShell";

/** Training OP (admins): from an orthophoto to a model that finds weeds. Its
 * pages are the steps of that work, here as tabs; the side menu has them too. */
export default function TrainingLayout({ children }: { children: React.ReactNode }) {
  const { isAdmin, isPending } = useMe();
  const pathname = usePathname();
  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-5 px-4 py-5 sm:px-6 sm:py-7">
        <div className="space-y-3">
          <h1 className="flex items-center gap-2 text-xl font-semibold sm:text-2xl">
            <Grid3x3 size={22} className="text-brand" /> Training OP
          </h1>
          {isAdmin && (
            <nav aria-label="Training OP" className="-mx-4 overflow-x-auto px-4 sm:mx-0 sm:px-0">
              <ul className="flex w-max gap-1 rounded-xl border border-border bg-surface p-1">
                {TRAINING_PAGES.map(({ href, label, icon: Icon }) => (
                  <li key={href}>
                    <Link
                      href={href}
                      // on a phone the tabs are wider than the screen
                      ref={pathname === href ? (tab) => tab?.scrollIntoView({ block: "nearest", inline: "nearest" }) : undefined}
                      aria-current={pathname === href ? "page" : undefined}
                      className={cn(
                        "flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm whitespace-nowrap transition-colors",
                        pathname === href
                          ? "bg-brand font-medium text-primary-foreground"
                          : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
                      )}
                    >
                      <Icon size={15} /> {label}
                    </Link>
                  </li>
                ))}
              </ul>
            </nav>
          )}
        </div>
        {isAdmin ? (
          // the pages read the chosen images from the address
          <Suspense fallback={<Loader2 className="animate-spin text-muted-foreground" size={18} />}>{children}</Suspense>
        ) : (
          !isPending && <p className="text-sm text-muted-foreground">Only an admin can open Training OP.</p>
        )}
      </div>
    </AppShell>
  );
}
