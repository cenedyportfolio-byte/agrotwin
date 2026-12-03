import type { NextRequest } from "next/server";
import { serveFieldFile } from "@/lib/server/fieldFiles";

/** A flight's splat files, from the data folder's field-files/splats (see lib/server/fieldFiles). */
export async function GET(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return serveFieldFile(request, "splats", (await params).path);
}
