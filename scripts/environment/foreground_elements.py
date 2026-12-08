"""Decorative foreground silhouettes framing the screen edges, drifting
past faster than the terrain layer and fully dissolving before reaching
the middle of the screen (Hollow Knight/Ori-style atmospheric dressing).
Reuses spike_N/vine_N assets as silhouette art -- see
terrain.BIOME_RULES[biome]["foreground_elements"]["kinds"], read via
_current_kinds -- independent of how elements/spike.py and elements/vine.py
use (or, for vine, don't use) those same image files for real gameplay
elements. Kept in BIOME_RULES rather than duplicated/localized here so all
per-biome info lives in one place, even though this module otherwise has
no other tie to terrain.

Unlike terrain/nest/etc. generation, nothing here is anchored to a
location -- there's no notion of "what's at (row, col)", just a small live
pool of elements (_active_elements) that top up when there are too few of
them on screen and get deleted once fully faded out. This is the same
tick()/draw() split (and the same "spawn to fill a quota" idea) particles.py
already uses, just for a handful of long-lived sprites instead of many
short-lived particles.

state ("top" or "bottom") is fixed for an element's entire life, decided
once at spawn -- never re-derived from its current position. An element
can't flip mid-flight; each spawn attempt separately decides where a tip
would land and only survives if a kind exists that can actually reach full
opacity from there (see _spawn_one), so no element is ever created already
doomed to sit at a low, stuck alpha.

Fade-in is rate-limited (FADE_IN_RATE, alpha per ms) so a fast-moving
camera can carry an element across its whole eligible band before it ever
gets fully visible -- a new element only reaches full opacity if it
happens to stay in an eligible position for a while, i.e. the camera has
settled down. Fade-out is NOT rate-limited: an element that becomes
ineligible (would show its wrong end past the screen's vertical midline)
snaps directly to its new (lower) target alpha, same as the fade math
already guarantees -- see _target_alpha.

Parallax is still done purely at draw/tick time the same way as before:
each element has a fixed world-space anchor, converted to screen space
with an exaggerated multiplier (PARALLAX_FACTOR > 1) instead of the normal
camera-to-screen conversion terrain uses.

Rendering itself is entirely on the GPU (see gl_present.py's
_render_foreground_elements) -- this module never touches a pygame Surface
for these elements at all, it just tracks live-pool state and hands back
plain per-element draw descriptors (get_draw_list) for gl_present to turn
into textured quads. Only each variant's native pixel size is needed here
(to preserve aspect ratio when computing an on-screen box for a given
world-space "size"), read once via get_asset(...).get_size().
"""

import math
import random

import scripts.environment.terrain as terrain
from config import CHUNK_SIZE
from scripts.core.global_assets import get_asset

PARALLAX_FACTOR = 1.5  # > 1 -- how much faster than terrain this layer scrolls

FADE_IN_RATE = 0.02  # max alpha increase per ms of frame_length -- fade-out is not capped, see module docstring
MIN_ON_SCREEN = 10  # top up whenever fewer than this many elements are alive
SPAWN_BATCH = 2  # elements to try adding per tick when below MIN_ON_SCREEN
MAX_SPAWN_ATTEMPTS = 20  # bounded retries per tick if candidates keep failing to find an eligible kind

_element_native_sizes = {}  # variant -> (w0, h0), native pixel size of the source asset

_active_elements = []  # list[_Element] -- the whole live pool; see module docstring


class _Element:
    """A single decorative silhouette anchored to a screen edge."""

    __slots__ = ("variant", "world_x", "world_y", "state", "h_flip", "size", "alpha")

    def __init__(self, variant, world_x, world_y, state, h_flip, size):
        """Create an element of `variant` at a world position, state, flip and size."""
        self.variant = variant
        self.world_x = world_x
        self.world_y = world_y
        self.state = state  # "top" or "bottom" -- fixed for life, see module docstring
        self.h_flip = h_flip  # cosmetic left-right mirror only
        self.size = size
        self.alpha = 0.0  # always starts invisible and fades in, never pops in


def init():
    """Load element images and reset active elements."""
    global _element_native_sizes, _active_elements
    _element_native_sizes = {}
    # every biome's kinds get loaded up front, not just whichever is
    # active right now -- which biome applies can change as the player
    # moves (see _current_kinds), so nothing here can be deferred to
    # first use the way a per-biome-fixed asset set normally could be.
    for rules in terrain.BIOME_RULES.values():
        for kind in rules.get("foreground_elements", {}).get("kinds", ()):
            variant = kind["variant"]
            if variant in _element_native_sizes:
                continue
            _element_native_sizes[variant] = get_asset(variant).get_size()
    _active_elements = []


def _is_vine(variant):
    """Return whether `variant` is a vine type."""
    return variant.startswith("vine")


def _current_kinds(window_size, frame):
    """Resolves which biome's kinds list (terrain.BIOME_RULES[biome]
    ["foreground_elements"]["kinds"]) applies right now, from the world
    position at the center of the screen -- the closest thing to "where
    the player currently is" this module has, since it otherwise never
    touches player/terrain state at all."""
    left, top, zoom = frame
    w_width, w_height = window_size
    center_row = math.floor((top + w_height / 2 / zoom) / CHUNK_SIZE)
    center_col = math.floor((left + w_width / 2 / zoom) / CHUNK_SIZE)
    biome = terrain.get_biome(center_row, center_col)
    rules = terrain.BIOME_RULES.get(biome, terrain.BIOME_RULES["default"])
    return rules.get("foreground_elements", {}).get("kinds", ())


def _scaled_size(variant, size, zoom):
    """Return the on-screen `(width, height)` of `variant` at `size` and `zoom`."""
    w0, h0 = _element_native_sizes[variant]
    target_w = max(1, int(size * zoom))
    target_h = max(1, int(target_w * h0 / w0))
    return target_w, target_h


def _fade_thresholds(half_h, state, cy, w_height):
    """(faded_y, opaque_y): screen_y (the sprite's own center) is fully
    transparent at/past faded_y, fully opaque at/before opaque_y, linear
    between. faded_y is where the near edge (the one facing center) would
    just reach the midline -- capped by cy/w_height so an oversized sprite
    can't claim a "fully opaque" zone that would already show its far end
    off the opposite edge."""
    if state == "top":
        faded_y = half_h
        return faded_y, faded_y - cy * 0.3
    faded_y = w_height - half_h
    return faded_y, faded_y + cy * 0.3


def _target_alpha(screen_y, half_h, state, cy, w_height):
    """Return the opacity an element should have at its screen position."""
    faded_y, opaque_y = _fade_thresholds(half_h, state, cy, w_height)
    if state == "top":
        if screen_y <= opaque_y:
            return 255.0
    elif screen_y >= opaque_y:
        return 255.0
    if opaque_y == faded_y:
        return 0.0
    return max(0.0, 255.0 * (screen_y - faded_y) / (opaque_y - faded_y))


def _spawn_one(window_size, frame):
    """One spawn attempt: picks a random tip (near-edge) position and
    orientation first, then only keeps kinds that can actually reach full
    opacity from there (see _fade_thresholds) -- geometry decides what's
    even possible before any specific kind is chosen, rather than picking
    a kind blind and hoping its size happens to fit. Returns a new
    _Element, or None if no kind fit this particular attempt (see
    MAX_SPAWN_ATTEMPTS -- callers just retry a bounded number of times)."""
    left, top, zoom = frame
    w_width, w_height = window_size
    cy = w_height / 2

    state = random.choice(("top", "bottom"))
    near_edge_y = random.uniform(0, cy) if state == "top" else random.uniform(cy, w_height)

    candidates = []
    for kind in _current_kinds(window_size, frame):
        if state not in kind["states"]:
            continue
        _, target_h = _scaled_size(kind["variant"], kind["size"], zoom)
        half_h = target_h / 2
        screen_y = near_edge_y - half_h if state == "top" else near_edge_y + half_h
        _, opaque_y = _fade_thresholds(half_h, state, cy, w_height)
        reaches_full = screen_y <= opaque_y if state == "top" else screen_y >= opaque_y
        if reaches_full:
            candidates.append((kind, screen_y))
    if not candidates:
        return None

    kind, screen_y = random.choice(candidates)
    screen_x = random.uniform(0, w_width)
    world_x = screen_x / (PARALLAX_FACTOR * zoom) + left
    world_y = screen_y / (PARALLAX_FACTOR * zoom) + top
    h_flip = random.choice((False, True))
    return _Element(kind["variant"], world_x, world_y, state, h_flip, kind["size"])


def _spawn_to_fill(window_size, frame):
    """Spawn new elements until the minimum on-screen count is reached."""
    if len(_active_elements) >= MIN_ON_SCREEN:
        return
    spawned = 0
    attempts = 0
    while spawned < SPAWN_BATCH and attempts < MAX_SPAWN_ATTEMPTS:
        attempts += 1
        element = _spawn_one(window_size, frame)
        if element is not None:
            _active_elements.append(element)
            spawned += 1


def tick(frame_length, window_size, frame):
    """Advance, spawn and cull elements for the current camera `frame`."""
    left, top, zoom = frame
    w_width, w_height = window_size
    cy = w_height / 2

    for element in _active_elements[:]:
        screen_x = (element.world_x - left) * PARALLAX_FACTOR * zoom
        screen_y = (element.world_y - top) * PARALLAX_FACTOR * zoom
        target_w, target_h = _scaled_size(element.variant, element.size, zoom)
        half_w, half_h = target_w / 2, target_h / 2

        # Off-screen removal is separate from (and in addition to) the
        # alpha-based one below: there's no horizontal fade at all, so an
        # element that's drifted fully past the left/right edge would
        # otherwise sit at whatever vertical alpha its position implies --
        # possibly fully opaque -- forever, since nothing about horizontal
        # drift ever brings its alpha down to trigger the other check.
        if screen_x + half_w < 0 or screen_x - half_w > w_width or screen_y + half_h < 0 or screen_y - half_h > w_height:
            _active_elements.remove(element)
            continue

        target = _target_alpha(screen_y, half_h, element.state, cy, w_height)
        if target > element.alpha:
            element.alpha = min(target, element.alpha + FADE_IN_RATE * frame_length)
        else:
            element.alpha = target  # fade-out is immediate, see module docstring
        if element.alpha <= 0:
            _active_elements.remove(element)

    _spawn_to_fill(window_size, frame)


def get_draw_list(window_size, frame, offset_x=0, offset_y=0):
    """Plain per-element draw descriptors for gl_present's GPU quad renderer
    -- no pygame Surface work happens here at all (see module docstring).
    Each entry is {variant, x, y, w, h, alpha, flip_h, flip_v}: (x, y) is
    the quad's top-left corner in screen pixels, (w, h) its size in screen
    pixels, alpha is 0..1, flip_h/flip_v say whether gl_present should
    sample the texture mirrored on that axis (h_flip is a cosmetic
    left-right mirror decided at spawn; flip_v replicates the old
    pygame.transform.flip(..., False, True) done for non-vine "top"-state
    elements, i.e. spikes rooted in a ceiling)."""
    left, top, zoom = frame
    draw_list = []
    for element in _active_elements:
        if element.alpha <= 0:
            continue
        screen_x = (element.world_x - left) * PARALLAX_FACTOR * zoom + offset_x
        screen_y = (element.world_y - top) * PARALLAX_FACTOR * zoom + offset_y
        target_w, target_h = _scaled_size(element.variant, element.size, zoom)
        flip_v = element.state == "top" and not _is_vine(element.variant)
        draw_list.append(
            {
                "variant": element.variant,
                "x": screen_x - target_w / 2,
                "y": screen_y - target_h / 2,
                "w": target_w,
                "h": target_h,
                "alpha": element.alpha / 255.0,
                "flip_h": element.h_flip,
                "flip_v": flip_v,
            }
        )
    return draw_list
