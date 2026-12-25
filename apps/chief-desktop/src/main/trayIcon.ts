// Monochrome menu bar template image, drawn in code (no binary asset): a small shield with a four-point star
// cut out of it, matching the Master Chief app icon. macOS tints a template image to the menu bar colors.
import { nativeImage, type NativeImage } from "electron";
import { coverage } from "../shared/trayShape.js";

export function trayTemplateImage(): NativeImage {
  const scale = 2;
  const size = 18 * scale;
  const sub = 4; // 4x4 samples per pixel for smooth edges
  const buf = Buffer.alloc(size * size * 4); // BGRA, all transparent
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      let covered = 0;
      for (let sy = 0; sy < sub; sy++) {
        for (let sx = 0; sx < sub; sx++) {
          covered += coverage((px + (sx + 0.5) / sub) / scale, (py + (sy + 0.5) / sub) / scale);
        }
      }
      buf[(py * size + px) * 4 + 3] = Math.round((255 * covered) / (sub * sub)); // black pixel with alpha
    }
  }
  const image = nativeImage.createFromBitmap(buf, { width: size, height: size, scaleFactor: scale });
  image.setTemplateImage(true);
  return image;
}
