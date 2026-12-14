import ctypes as c
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, "tests/review")
from test_review_engine_m4_contract import generated, solve
from test_review_engine_m4c_contract import SVG, inherited_axis


def bind(lib, name, out, *args):
    func = getattr(lib, name)
    func.restype, func.argtypes = out, args
    return func


rsvg = c.CDLL("librsvg-2.so.2")
cairo = c.CDLL("libcairo.so.2")
gobject = c.CDLL("libgobject-2.0.so.0")
pointer = c.c_void_p
integer = c.c_int
handle_new = bind(rsvg, "rsvg_handle_new_from_data", pointer, c.c_char_p, c.c_size_t, pointer)
surface_new = bind(cairo, "cairo_image_surface_create", pointer, integer, integer, integer)
context_new = bind(cairo, "cairo_create", pointer, pointer)
render = bind(rsvg, "rsvg_handle_render_cairo", integer, pointer, pointer)
data = bind(cairo, "cairo_image_surface_get_data", pointer, pointer)
stride = bind(cairo, "cairo_image_surface_get_stride", integer, pointer)
destroy = bind(cairo, "cairo_destroy", None, pointer)
flush = bind(cairo, "cairo_surface_flush", None, pointer)
surface_destroy = bind(cairo, "cairo_surface_destroy", None, pointer)
unref = bind(gobject, "g_object_unref", None, pointer)


def pixels(svg):
    handle = handle_new(svg, len(svg), None)
    assert handle
    surface = surface_new(0, 500, 300)
    context = context_new(surface)
    assert render(handle, context)
    flush(surface)
    raw = c.string_at(data(surface), 300 * stride(surface))
    destroy(context)
    surface_destroy(surface)
    unref(handle)
    return raw


def mask(svg):
    return {i for i, opacity in enumerate(pixels(svg)[3::4]) if opacity}


def labels(svg, treatment, size):
    root = ET.fromstring(svg)
    target = next(t for t in root.iter(f"{SVG}text") if t.get("data-label") == treatment)
    target.set("font-size", str(size))
    root[:] = [target]
    return mask(ET.tostring(root))


for index in (0, 21):
    root = Path(f".scratch/r3/render-{index}").resolve()
    work, _ = generated(index, root)
    solve(root, work)
    raw = (work / "figures/growth.svg").read_bytes()
    no_axis = re.sub(rb"<line [^>]+/>", b"", raw, count=1)
    edit = ET.fromstring(raw)
    inherited_axis(edit, "1e-100")
    tiny = ET.tostring(edit)
    malformed = raw.replace(b"0 0 500 300", b"0,,0,,500,,300")
    good_mask, bad_mask = mask(raw), mask(malformed)
    only_a = labels(raw, "fertilizer_a", 46)
    only_b = labels(raw, "fertilizer_b", 30)
    print(
        index,
        "axis removed pixels",
        len(good_mask - mask(no_axis)),
        "tiny axis pixels equal axis absent",
        pixels(tiny) == pixels(no_axis),
        "overlapping glyph pixels",
        len(only_a & only_b),
        "invalid viewBox equals original",
        pixels(malformed) == pixels(raw),
        "invalid viewBox pixel changes",
        len(good_mask ^ bad_mask),
        flush=True,
    )
