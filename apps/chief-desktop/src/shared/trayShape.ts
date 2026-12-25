// The menu bar mark as plain geometry (no Electron), so tests can check it: a shield with a four-point star cut out.

export type Pt = [number, number];

// Shapes are in a 0..18 box (points). The shield is a polygon; the star is a four-point star cut out of it.
export const SHIELD: Pt[] = [
  [9, 1.2], [12.4, 2.6], [15.6, 3.2], [15.6, 8.4], [14.6, 11.4], [12.6, 13.9], [9, 16.8],
  [5.4, 13.9], [3.4, 11.4], [2.4, 8.4], [2.4, 3.2], [5.6, 2.6],
];
export const STAR: Pt[] = [
  [9, 4.6], [9.9, 7.3], [12.6, 8.2], [9.9, 9.1], [9, 11.8], [8.1, 9.1], [5.4, 8.2], [8.1, 7.3],
];

export function inside(poly: readonly Pt[], x: number, y: number): boolean {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i]!;
    const [xj, yj] = poly[j]!;
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

/** 1 where the mark is solid (inside the shield, outside the star), else 0. The menu bar image samples this 4x4 per
 *  pixel, which is what gives its edges their smooth alpha. */
export function coverage(x: number, y: number): number {
  return inside(SHIELD, x, y) && !inside(STAR, x, y) ? 1 : 0;
}
