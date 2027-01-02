import {
  BarChart3,
  Bot,
  Camera,
  Cpu,
  GraduationCap,
  Grid3x3,
  LayoutDashboard,
  ListOrdered,
  Map as MapIcon,
  Plane,
  Scissors,
  Sparkles,
  Sprout,
  SquarePen,
  UploadCloud,
  Users,
} from "lucide-react";

export interface NavItem {
  href: string;
  label: string;
  icon: typeof Users;
}

/** What Training OP is made of: its pages, in the order of the work. */
export const TRAINING_PAGES: NavItem[] = [
  { href: "/training", label: "Cut images", icon: Scissors },
  { href: "/training/enhance", label: "Enhance", icon: Sparkles },
  { href: "/training/map", label: "Map", icon: MapIcon },
  { href: "/training/annotate", label: "Annotate", icon: SquarePen },
  { href: "/training/learn", label: "Train a model", icon: GraduationCap },
  { href: "/training/models", label: "AI models", icon: Cpu },
];

export const NAV_ITEMS: (NavItem & { adminOnly?: boolean; staffOnly?: boolean; pages?: NavItem[] })[] = [
  { href: "/dashboard", label: "Home", icon: LayoutDashboard },
  { href: "/fields", label: "Fields", icon: Sprout },
  { href: "/surveys", label: "Flights", icon: Camera },
  { href: "/analysis", label: "Crop health", icon: BarChart3 },
  { href: "/upload", label: "Upload", icon: UploadCloud },
  { href: "/flight-guide", label: "How to fly", icon: Plane },
  { href: "/ask-ai", label: "Ask AI", icon: Bot },
  { href: "/queue", label: "Queue", icon: ListOrdered, staffOnly: true },
  { href: "/training", label: "Training OP", icon: Grid3x3, adminOnly: true, pages: TRAINING_PAGES },
  { href: "/users", label: "Users", icon: Users, adminOnly: true },
];

/** The items this user may open: Queue for staff, Training OP and Users for admins. */
export function navItemsFor({ isStaff, isAdmin }: { isStaff: boolean; isAdmin: boolean }) {
  return NAV_ITEMS.filter((it) => (!it.adminOnly || isAdmin) && (!it.staffOnly || isStaff));
}
