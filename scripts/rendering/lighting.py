"""Light gradients and mist particles drawn over the world."""

import random
from collections import OrderedDict

import pygame

from scripts.core.global_assets import get_asset

# images loaded in init(), after the display exists
mist_particle_im_gs = []
light_gradient = None


def init():
    """Load mist and light-gradient images (call after the display exists)."""
    global mist_particle_im_gs, light_gradient
    mist_particle_im_gs = []
    for i in range(5):
        mist_particle_im_gs.append(get_asset("particles_mist_" + str(i + 1)))
    light_gradient = get_asset("gradient_light")
    # gradient_thick ("thick gradient") is loaded and used directly by
    # gl_present.py's load_static_textures/present -- that effect runs on
    # the GPU, not here.


def snap_color(color, snap=8):
    """Quantize each channel of `color` to a multiple of `snap` for cache reuse."""
    return (color[0] // snap * snap, color[1] // snap * snap, color[2] // snap * snap)


# General-purpose light-gradient sizing, used by every glow source (ambient
# player light, laser impact, and — via draw_gradient — nests and enemies).
# Sizes are snapped so the same handful of scaled base images get reused
# regardless of an individual entity's exact (often randomized) size.
_GRADIENT_SIZE_SNAP = 20


def _snap_gradient_size(size):
    """Round a gradient `size` to a snap step so images can be shared."""
    return max(_GRADIENT_SIZE_SNAP, int(round(size / _GRADIENT_SIZE_SNAP) * _GRADIENT_SIZE_SNAP))


class Lighting:
    """Draws colored light gradients and owns the active mist particles."""

    def __init__(self, default_zooms=(0.1, 2)):
        """Pre-scale light and mist images for each zoom in `default_zooms`."""
        self.particles = []
        self.default_zooms = default_zooms
        self.resized_light_im_gs = {}
        self.resized_light_im_gs["particles_mist"] = []
        for light_img in mist_particle_im_gs:
            for size in [110, 130, 150]:
                imgs = {}
                for zoom in default_zooms:
                    imgs[zoom] = pygame.transform.smoothscale(light_img, (zoom * size, zoom * size))
                self.resized_light_im_gs["particles_mist"].append(imgs)

        # Lazily-built, size-bucketed cache of scaled light_gradient images,
        # shared by every draw_gradient() caller (ambient light, laser
        # impact, nests, enemies) regardless of the size they ask for.
        self._gradient_size_cache = {}
        for size in (400, 600, 800):  # pre-warm the sizes used every frame for ambient light
            self._get_gradient_lookup(size)

    def _get_gradient_lookup(self, size):
        """Return per-zoom gradient images for the snapped `size`."""
        size = _snap_gradient_size(size)
        if size not in self._gradient_size_cache:
            self._gradient_size_cache[size] = {zoom: pygame.transform.smoothscale(light_gradient, (max(1, int(zoom * size)), max(1, int(zoom * size)))) for zoom in self.default_zooms}
        return self._gradient_size_cache[size]

    def add_mist_particle(self, x, y, color=(255, 255, 255)):
        """Spawn a mist particle of `color` at `(x, y)`."""
        mist_list = self.resized_light_im_gs["particles_mist"]
        new_particle = MistParticle(x, y, mist_list[random.randint(0, len(mist_list) - 1)], color)
        self.particles.append(new_particle)

    def tick_effects(self, frame_length):
        """Advance mist particles, removing finished ones."""
        for i in range(len(self.particles) - 1, -1, -1):
            if self.particles[i].tick(frame_length) == "end":
                del self.particles[i]

    def draw_gradient(self, surface: pygame.Surface, frame, color, x, y, size=400, darken=60 / 255, offset_x=0, offset_y=0):
        """Draw a light gradient of `color` centered at `(x, y)` onto `surface`."""
        left, top, zoom = frame

        img_lookup = self._get_gradient_lookup(size)
        dimensions = img_lookup[zoom].get_size()

        premul = GradientCache.get_premul(img_lookup, zoom, color, darken)

        surface.blit(
            premul,
            ((x - left) * zoom - dimensions[0] / 2 + offset_x, (y - top) * zoom - dimensions[1] / 2 + offset_y),
            special_flags=pygame.BLEND_ADD,
        )

    def draw_effects(self, surface: pygame.Surface, frame, offset_x=0, offset_y=0):
        """Draw all mist particles onto `surface`."""
        for particle in self.particles:
            particle.draw(surface, frame, offset_x=offset_x, offset_y=offset_y)


class MistParticle:
    """A drifting, fading mist sprite."""

    def __init__(self, x, y, imgs, color=(255, 255, 255)):
        """Create a mist particle at `(x, y)` using shared base `imgs`."""
        self.color = color
        self.base_imgs = imgs  # shared, untinted source images -- no per-particle copies
        self.x_speed = (random.random() - 0.5) / 12
        self.y_speed = (random.random() - 0.5) / 12
        self.life_time = 500
        self.x = x + random.randint(-50, 50)
        self.y = y + random.randint(-50, 50)
        self.brightness = (random.random() + 0.2) * 1.5
        self.fade_in = 0

    def tick(self, frame_length):
        """Advance the particle; return "end" when it has expired."""
        self.life_time -= frame_length / 3
        if self.life_time < 0:
            return "end"
        self.x += self.x_speed * frame_length
        self.y += self.y_speed * frame_length
        self.y_speed -= frame_length * 0.00001 * frame_length / 60
        self.x_speed *= 0.99994**frame_length
        self.y_speed *= 0.99994**frame_length

        if self.fade_in < 1:
            self.fade_in += 0.02 * frame_length / 16

    def draw(self, surface: pygame.Surface, frame, offset_x=0, offset_y=0):
        """Draw the particle with its current tint and opacity."""
        left, top, zoom = frame
        base_img = self.base_imgs[zoom]
        dimensions = (base_img.get_width(), base_img.get_height())

        alpha = max(0, min(255, int(self.life_time / 4 * self.brightness * self.fade_in)))
        premul = MistParticleCache.get_premul(self.base_imgs, self.color, zoom, alpha)

        surface.blit(
            premul,
            ((self.x - left) * zoom - dimensions[0] / 2 + offset_x, (self.y - top) * zoom - dimensions[1] / 2 + offset_y),
            special_flags=pygame.BLEND_ADD,
        )


_DARKEN_SNAP_STEPS = 16


def _snap_darken(darken):
    """Clamp `darken` to 0-1 and quantize it for cache reuse."""
    darken = max(0.0, min(1.0, darken))
    return round(darken * _DARKEN_SNAP_STEPS) / _DARKEN_SNAP_STEPS


class GradientCache:
    """
    Global cache of premultiplied (tinted + alpha-folded) gradient surfaces.
    Keyed by color, LRU-capped so slowly-drifting colors don't grow unboundedly.
    """

    MAX_COLORS = 64

    _cache: "OrderedDict[tuple, dict]" = OrderedDict()  # (source_id, color, darken) -> {zoom: surface}

    @classmethod
    def get_premul(cls, img_lookup: dict, zoom, color: tuple, darken: float) -> pygame.Surface:
        """Return the cached pre-multiplied gradient for `color`, `darken` and `zoom`."""
        color = snap_color(color)
        darken = _snap_darken(darken)
        cache_key = (id(img_lookup), color, darken)
        zoom_entry = cls._cache.get(cache_key)
        if zoom_entry is None:
            zoom_entry = {}
            cls._cache[cache_key] = zoom_entry
            if len(cls._cache) > cls.MAX_COLORS:
                cls._cache.popitem(last=False)
        else:
            cls._cache.move_to_end(cache_key)

        surf = zoom_entry.get(zoom)
        if surf is None:
            img = img_lookup[zoom]
            dimensions = img.get_size()

            filt = pygame.Surface(dimensions, flags=pygame.SRCALPHA)
            filt.fill((color[0] * darken, color[1] * darken, color[2] * darken, 255))
            filt.blit(img, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)

            premul = pygame.Surface(dimensions)
            premul.fill((0, 0, 0))
            premul.blit(filt, (0, 0))

            zoom_entry[zoom] = premul
            surf = premul
        return surf


class MistParticleCache:
    """LRU cache of tinted, alpha-bucketed mist images."""

    MAX_COLORS = 20
    ALPHA_STEP = 4

    _cache: "OrderedDict[tuple, dict]" = OrderedDict()

    @classmethod
    def get_premul(cls, base_imgs: dict, color: tuple, zoom, alpha: int) -> pygame.Surface:
        """Return the cached tinted mist image for `color`, `zoom` and `alpha`."""
        alpha_bucket = max(0, min(255, (alpha // cls.ALPHA_STEP) * cls.ALPHA_STEP))
        color = snap_color(color)

        cache_key = (id(base_imgs), color)
        color_entry = cls._cache.get(cache_key)
        if color_entry is None:
            color_entry = {}
            cls._cache[cache_key] = color_entry
            if len(cls._cache) > cls.MAX_COLORS:
                cls._cache.popitem(last=False)
        else:
            cls._cache.move_to_end(cache_key)

        key = (zoom, alpha_bucket)
        surf = color_entry.get(key)
        if surf is None:
            base = base_imgs[zoom]
            tinted = pygame.Surface(base.get_size(), flags=pygame.SRCALPHA)
            tinted.fill((*color, 255))
            tinted.blit(base, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
            tinted.set_alpha(alpha_bucket)

            premul = pygame.Surface(base.get_size())
            premul.fill((0, 0, 0))
            premul.blit(tinted, (0, 0))

            color_entry[key] = premul
            surf = premul
        return surf
