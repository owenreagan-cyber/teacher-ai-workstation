// The menu bar mark: a shield with a four-point star cut out. Pure geometry, no Electron.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { coverage, inside, SHIELD, STAR } = require("../out/shared/trayShape.js");

test("the shield is solid and the star is cut out of it", () => {
  assert.equal(coverage(9, 13), 1); // lower body of the shield
  assert.equal(coverage(4, 5), 1); // upper left of the shield
  assert.equal(coverage(9, 8.2), 0); // star centre is open
  assert.equal(coverage(9, 5.2), 0); // star top point is open
  assert.equal(coverage(0.5, 0.5), 0); // outside the shield
  assert.equal(coverage(17, 17), 0);
});

test("the mark is symmetric left to right and sits inside the 18 point box", () => {
  for (const [x, y] of SHIELD.concat(STAR)) assert.ok(x >= 0 && x <= 18 && y >= 0 && y <= 18);
  for (let y = 0.37; y < 18; y += 0.93) for (let x = 0.41; x < 9; x += 0.89) assert.equal(coverage(x, y), coverage(18 - x, y), `${x},${y}`);
});

test("the star lies fully inside the shield so it reads as a cut-out", () => {
  for (const [x, y] of STAR) assert.ok(inside(SHIELD, x, y), `${x},${y}`);
});

test("enough of the box is filled to be readable at menu bar size", () => {
  let n = 0;
  for (let y = 0; y < 36; y++) for (let x = 0; x < 36; x++) n += coverage((x + 0.5) / 2, (y + 0.5) / 2);
  const share = n / (36 * 36);
  assert.ok(share > 0.3 && share < 0.65, String(share));
});
