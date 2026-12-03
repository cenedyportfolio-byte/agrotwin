import type { NextRequest } from "next/server";
import { serveFieldFile } from "@/lib/server/fieldFiles";

/** A flight's map tiles, from the data folder's field-files/tiles (see lib/server/fieldFiles). */
export async function GET(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  return serveFieldFile(request, "tiles", (await params).path);
}
