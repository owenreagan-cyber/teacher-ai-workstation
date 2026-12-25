#!/usr/bin/env python3
"""Rebuild the Master Chief app icons from build/icons/icon.svg (needs rsvg-convert and Pillow).

Outputs, all under build/icons/:
  icon-1024.png         macOS master (rounded tile with the standard margin, transparent corners)
  icon.icns             macOS app icon (used by electron-builder: mac.icon)
  ios/AppIcon-1024.png  iOS master: full-bleed square, no transparency (iOS rounds the corners itself)
Run from apps/chief-desktop:  python3 scripts/make-icons.py
"""
import io, struct, subprocess, sys
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent / "build" / "icons"
SVG = ROOT / "icon.svg"

def render(svg_text: str, px: int) -> Image.Image:
    out = subprocess.run(["rsvg-convert", "-w", str(px), "-h", str(px), "-f", "png"],
                         input=svg_text.encode(), capture_output=True, check=True, timeout=60).stdout
    return Image.open(io.BytesIO(out)).convert("RGBA")

def main() -> int:
    mac = SVG.read_text()
    master = render(mac, 1024)
    master.save(ROOT / "icon-1024.png")

    # iOS: same artwork, tile stretched to the full canvas and flattened (no alpha).
    def swap(text: str, old: str, new: str) -> str:
        if old not in text:
            raise SystemExit(f"icon.svg changed: expected this to still be in it, so the iOS master would be wrong: {old[:60]}")
        return text.replace(old, new)

    ios = mac
    ios = swap(ios, '<rect x="100" y="100" width="824" height="824" rx="184"/>', '<rect x="0" y="0" width="1024" height="1024"/>')
    ios = swap(ios, '<rect x="100" y="100" width="824" height="824" fill="url(#bg)"/>', '<rect width="1024" height="1024" fill="url(#bg)"/>')
    ios = swap(ios, '<rect x="100" y="100" width="824" height="824" fill="url(#glow)"/>', '<rect width="1024" height="1024" fill="url(#glow)"/>')
    ios = swap(ios, '<rect x="101.5" y="101.5" width="821" height="821" rx="182.5" fill="none" stroke="#FFFFFF" stroke-opacity="0.28" stroke-width="3"/>', "")
    (ROOT / "ios").mkdir(exist_ok=True)
    flat = Image.new("RGB", (1024, 1024), (38, 48, 143))
    art = render(ios, 1024)
    flat.paste(art, (0, 0), art)
    flat.save(ROOT / "ios" / "AppIcon-1024.png")

    # .icns with PNG payloads: (type, pixel size)
    kinds = [("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128), ("ic08", 256), ("ic09", 512), ("ic10", 1024),
             ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512)]
    chunks = []
    for code, px in kinds:
        buf = io.BytesIO()
        master.resize((px, px), Image.LANCZOS).save(buf, "PNG")
        data = buf.getvalue()
        chunks.append(code.encode() + struct.pack(">I", len(data) + 8) + data)
    body = b"".join(chunks)
    (ROOT / "icon.icns").write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)
    print("wrote icon-1024.png, ios/AppIcon-1024.png, icon.icns")
    return 0

if __name__ == "__main__":
    sys.exit(main())
