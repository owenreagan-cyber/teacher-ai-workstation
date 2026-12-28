import assert from "node:assert/strict";
import { test } from "node:test";

import { dialogDetail } from "../out/main/files-actions.js";

test("the confirm dialog names every folder to be created", () => {
  const items = Array.from({ length: 12 }, (_, n) => ({ src: `/r/f${n}`, dst: `/r/f${n}` }));
  const text = dialogDetail({ kind: "make_folder", plan_hash: "a".repeat(64), items });
  for (const i of items) assert.ok(text.includes(`Create  ${i.dst}`), i.dst);
  assert.ok(!text.includes("From"));
});
