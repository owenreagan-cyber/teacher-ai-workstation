// ZIP code lookup against the bundled table (no network). Used by Settings to turn a ZIP into a
// weather place; cos still validates whatever coordinates are saved.

export type ZipPoint = { latitude: number; longitude: number };

let index: Map<string, ZipPoint> | null = null;
let indexedFrom: string | null = null;

/** Parse the packed table: "<5 digits><lat>,<lon>" entries joined by ";". Bad entries are skipped. */
export function parseZipTable(table: string): Map<string, ZipPoint> {
  const map = new Map<string, ZipPoint>();
  for (const entry of table.split(";")) {
    const m = /^(\d{5})(-?\d{1,3}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)$/.exec(entry);
    if (!m) continue;
    const latitude = Number(m[2]), longitude = Number(m[3]);
    if (Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180) map.set(m[1], { latitude, longitude });
  }
  return map;
}

/** Five digits, or ZIP+4 (the extra four digits are ignored). Anything else is not a ZIP. */
export function normalizeZip(input: unknown): string | null {
  if (typeof input !== "string" || input.length > 32) return null;
  const m = /^\s*(\d{5})(?:-\d{4})?\s*$/.exec(input);
  return m ? m[1] : null;
}

export type ZipLookupResult = { ok: true; zip: string; latitude: number; longitude: number } | { ok: false; error: string };

export function lookupZip(table: string, input: unknown): ZipPoint | null {
  const zip = normalizeZip(input);
  if (zip === null) return null;
  if (index === null || indexedFrom !== table) {
    index = parseZipTable(table);
    indexedFrom = table;
  }
  return index.get(zip) ?? null;
}

/** The answer the Settings page gets: a place, or a plain-words reason it is not one. */
export function zipLookupResult(table: string, input: unknown): ZipLookupResult {
  const zip = normalizeZip(input);
  if (zip === null) return { ok: false, error: "Type a 5-digit US ZIP code, like 27880." };
  const point = lookupZip(table, zip);
  return point
    ? { ok: true, zip, latitude: point.latitude, longitude: point.longitude }
    : { ok: false, error: `ZIP ${zip} is not in the built-in list. Check it, or use Advanced to type coordinates.` };
}
