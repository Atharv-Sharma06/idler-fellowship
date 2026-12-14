from pathlib import Path
from xml.etree import ElementTree as ET

from rev_engine_m4c_render_probes import SVG, mask, pixels

for index in (0, 21):
    raw = Path(f".scratch/r3/render-{index}/environment/workspace/figures/growth.svg").read_bytes()
    scaled = raw.replace(b"<svg ", b'<svg width="250" height="150" ', 1)
    malformed = scaled.replace(b"0 0 500 300", b"0,,0,,500,,300")

    def only_b(raw_svg):
        root = ET.fromstring(raw_svg)
        root[:] = [t for t in root.iter(f"{SVG}text") if t.get("data-label") == "fertilizer_b"]
        return ET.tostring(root)

    inside_viewport = {y * 500 + x for y in range(150) for x in range(250)}
    a, b = pixels(scaled), pixels(malformed)
    print(
        index,
        "pixel components changed",
        sum(x != y for x, y in zip(a, b, strict=True)),
        "Fertilizer B pixel counts",
        len(mask(only_b(scaled)) & inside_viewport),
        len(mask(only_b(malformed)) & inside_viewport),
    )
