"""The `World`: owns terrain, player, enemies and effects, and renders a frame."""

# imports
import math
import random

import pygame

import scripts.entities.enemies._enemy as enemies
import scripts.entities.enemies._enemy_handling as enemy_handling
import scripts.entities.laser as laser
import scripts.entities.nest as nest
import scripts.entities.player as player
import scripts.environment.cells as cells
import scripts.environment.elements.spike as spike
import scripts.environment.elements.vine as vine
import scripts.environment.foreground_elements as foreground_elements
import scripts.environment.terrain as terrain
import scripts.rendering.lighting as lighting
import scripts.rendering.loading_screen as loading_screen
import scripts.rendering.particles as particles
import scripts.ui.charge_display as charge_display
import scripts.ui.interaction_display as interaction_display
from scripts.core.global_assets import get_asset
from scripts.core.util import dist, frame_random, rotate_and_get_offset


class World:
    """Top-level game state that ticks all systems and draws the scene."""

    def __init__(self, world_width, world_height, loading_screen: loading_screen.LoadingScreen, default_zooms=(0.1, 2), developing_mode=False, profiler=None):
        """Build terrain, player and effects for a world of the given size.

        Args:
            world_width: World width in pixels.
            world_height: World height in pixels.
            loading_screen: Receives progress updates during construction.
            default_zooms: Zoom levels for which images are pre-scaled.
            developing_mode: Enable developer shortcuts.
            profiler: Optional profiler to wrap expensive sections.
        """
        self.world_width = world_width
        self.world_height = world_height
        self.default_zooms = default_zooms
        self.developing_mode = developing_mode

        # Split points below are sized from measured wall-clock proportions
        # (asset-heavy prewarm steps dominate; object creation and init()
        # calls are near-instant) rather than being evenly spaced, so the
        # bar advances at roughly the same rate throughout instead of
        # racing through cheap steps and stalling on expensive ones.
        init_loading_screen, objects_loading_screen, generate_loading_screen = loading_screen.subsections(0, 0.05, 0.45)

        inits = [lighting.init, cells.init, enemies.init, nest.init, spike.init, vine.init, particles.init, terrain.init, player.init, laser.init, interaction_display.init, charge_display.init, foreground_elements.init]

        for i, init in enumerate(inits):
            init_loading_screen.put((i + 1) / len(inits), f"{init.__module__}.{init.__name__}()")
            init()

        self.decorations = []

        # object creation itself is near-instant; the three prewarm_cache
        # calls are where almost all the real time in this phase goes, so
        # they get the bulk of the range and report their own progress
        # internally instead of jumping straight from start to finish.
        creation_loading_screen, enemy_prewarm_screen, nest_prewarm_screen, spike_prewarm_screen, vine_prewarm_screen = objects_loading_screen.subsections(0, 0.05, 0.43, 0.97, 0.99)

        creation_loading_screen.put(1 / 6, "Creating terrain object")
        self.terrain = terrain.Terrain(world_width, world_height, default_zooms=default_zooms)
        creation_loading_screen.put(2 / 6, "Creating player object")
        self.player = player.Player(default_zooms, 0, -200 if developing_mode else -1200)
        creation_loading_screen.put(3 / 6, "Creating lighting object")
        self.light = lighting.Lighting(default_zooms=default_zooms)
        creation_loading_screen.put(4 / 6, "Creating background surfaces")
        self.bg_size_1 = 3000
        self.bg_size_2 = 4000
        background_raw = get_asset("background_1")
        self.background_1 = pygame.transform.scale(background_raw, (self.bg_size_1, self.bg_size_1)).convert()
        background_raw = get_asset("background_3")
        self.background_2 = pygame.transform.scale(background_raw, (self.bg_size_2, self.bg_size_2))
        self.gradient_vertical_raw = get_asset("gradient_vertical")
        self.gradient_vertical = None
        creation_loading_screen.put(1.0, "Object creation complete")

        enemy_prewarm_screen.put(0.0, "Pre-building enemy image cache")
        enemy_handling.prewarm_cache(default_zooms, loading_screen=enemy_prewarm_screen)
        nest_prewarm_screen.put(0.0, "Pre-building nest image cache")
        nest.prewarm_cache(default_zooms, loading_screen=nest_prewarm_screen)
        spike_prewarm_screen.put(0.0, "Pre-building spike image cache")
        spike.prewarm_cache(default_zooms, loading_screen=spike_prewarm_screen)
        vine_prewarm_screen.put(0.0, "Pre-building vine image cache")
        vine.prewarm_cache(default_zooms, loading_screen=vine_prewarm_screen)
        objects_loading_screen.put(1.0, "Object creation complete.")

        self._world_layer = None
        self._world_layer_size = None
        self.scratch_layer = None
        self.profiler = profiler

        self.foreground_alpha = 0
        self.ambient_tint = (0, 0, 0)
        self.ambient_tint_int = (0, 0, 0)

        self._present_starting_chunk(generate_loading_screen)
        self.terrain.start_streaming()

    def _present_starting_chunk(self, loading_screen):
        """Presents just the one chunk the player actually spawns into --
        generation happens on demand from here on (see Terrain.present_chunk),
        not as a whole-world pass. Safe to run synchronously, before
        start_streaming's background worker exists (see present_chunk's
        own docstring)."""
        if loading_screen is not None:
            loading_screen.put(0, "Preparing starting area")
        self.terrain.present_chunk(*terrain.MASTER_CAVE_ORIGIN)
        if loading_screen is not None:
            loading_screen.put(1, "Starting area ready")

    def _get_world_layer(self, real_window_size):
        """Return the cached world layer surface, recreating it if the size changed."""
        if self._world_layer is None or self._world_layer_size != real_window_size:
            self._world_layer = pygame.Surface(real_window_size)
            self._world_layer_size = real_window_size
            self.scratch_layer = pygame.Surface(real_window_size)
        return self._world_layer, self.scratch_layer

    def add_air_pocket(self, x, y, radius):
        # player-mined pockets go into the layer the player is currently in
        """Carve an air pocket of `radius` at `(x, y)` in the player's layer."""
        layer_index = self.terrain._layer_for_y(self.player.y)
        self.terrain.add_air_pocket(x, y, radius, layer_index=layer_index, player_made=True)

    def heal_nests(self):
        """Restore every nest to full health (developer helper)."""
        for n in self.terrain.nests:
            if n.health > 0:
                n.health = n.max_health
                n.stage = 0

    def remove_enemies(self):
        """Remove all enemies from the world (developer helper)."""
        for n in self.terrain.nests:
            n.enemies.clear()
        self.terrain.enemies = []

    def tick(self, fps, window_size, frame, mouse_pos, keys_down, events):
        """Advance the whole world one frame.

        Args:
            fps: Current frames per second.
            window_size: Window size in pixels.
            frame: Camera `(left, top, zoom)`.
            mouse_pos: Mouse position in screen space.
            keys_down: Currently pressed keys.
            events: pygame events from this frame.
        """
        left, top, zoom = frame
        frame_length = 1000 / fps
        width, height = window_size[0] / zoom, window_size[1] / zoom
        screen_rect = pygame.Rect(left, top, width, height)

        # update world gen
        self.terrain.update_streaming(self.player.x, self.player.y)
        self.terrain.evict_far_chunks(self.player.x, self.player.y)

        foreground_elements.tick(frame_length, window_size, frame)

        self.terrain.new_knockback_circles = []
        self.terrain.new_player_damage_circles = []

        if self.player.tick(frame_length, self.terrain, mouse_pos, keys_down, events):
            return True

        player_speed = dist(self.player.x_speed, self.player.y_speed)
        alpha_target = max(0, 255 - 600 * player_speed)
        # consumed by gl_present.present() (see gl_present.py), not drawn here directly
        self.foreground_alpha += (alpha_target - self.foreground_alpha) * frame_length / (100 if alpha_target < self.foreground_alpha else 1500)
        frame_tint = self.terrain.get_frame_color(window_size, frame)
        self.ambient_tint = (
            self.ambient_tint[0] + (frame_tint[0] - self.ambient_tint[0]) * frame_length / 100,
            self.ambient_tint[1] + (frame_tint[1] - self.ambient_tint[1]) * frame_length / 100,
            self.ambient_tint[2] + (frame_tint[2] - self.ambient_tint[2]) * frame_length / 100,
        )
        self.ambient_tint_int = (int(self.ambient_tint[0]), int(self.ambient_tint[1]), int(self.ambient_tint[2]))

        if frame_random(frame_length, 5) == 1:
            self.light.add_mist_particle(self.player.x, self.player.y, color=self.player.color)
        if frame_random(frame_length, 4) == 1:
            self.terrain.particles.spawn_light_particles(1, self.player.color, random.randint(5, 20), self.player.x, self.player.y)
        if self.player.laser:
            lase = self.player.laser
            if frame_random(frame_length, lase.length / 20):
                mist_pos = random.random()
                self.light.add_mist_particle(lase.start_x + mist_pos * lase.length * math.cos(lase.angle), lase.start_y + mist_pos * lase.length * math.sin(lase.angle), color=self.player.color)

        # active nests only
        for n in self.terrain._nests_touching_rect(screen_rect):
            n.update_visuals(frame_length)
            if self.terrain.player_damage_circles:
                for particle_coords in n.apply_damage_from_circles(self.terrain, self.player):
                    self.terrain.particles.spawn_mining_particles(3, (0, 0, 0), particle_coords[2], particle_coords[0], particle_coords[1])
                    self.terrain.particles.spawn_spark_particles(5, n.color, particle_coords[2] / 2, particle_coords[0], particle_coords[1])

            if n.stage != n.max_stage:
                d = math.dist((n.x, n.y), (self.player.x, self.player.y))
                if d < 300 and frame_random(frame_length, 0.2 + 0.5 * (300 - d) / 300):
                    n.add_enemy(self.terrain, self.player)
            else:
                if frame_random(frame_length, 8 if n.interaction_display.active else 2):
                    self.light.add_mist_particle(n.x, n.y, color=n.color)

        # Enemies tick by their OWN on-screen presence, not their nest's --
        # an enemy has no leash to its nest (tick_enemy_behavior just chases
        # the player), so it can easily still be on screen, right next to
        # the player, well after its own nest has scrolled off screen.
        # Gating this loop on the nest instead (like the block above) would
        # stop calling tick() on such an enemy entirely -- freezing it in
        # place forever, since draw_enemies (which checks the enemy's own
        # rect, not its nest's) would keep drawing it regardless. Iterating
        # self.terrain.enemies directly, every frame, regardless of screen
        # position, fixes that; it also stays cheap on its own, since
        # check_despawn (in Enemy.tick) prunes anything more than 500 units
        # from the player the moment it's evaluated, keeping this list to
        # roughly "enemies actually near the player" rather than growing
        # with how much of the world has been visited.
        for i in range(len(self.terrain.enemies) - 1, -1, -1):
            enemy = self.terrain.enemies[i]
            if enemy.tick(frame_length, self.terrain, self.player):
                del self.terrain.enemies[i]
                if enemy in enemy.nest.enemies:
                    enemy.nest.enemies.remove(enemy)

        # elements (e.g. Vine's sway) -- scoped to what's on screen, same
        # reasoning as the cells loop just below
        for e in self.terrain._elements_touching_rect(screen_rect):
            e.tick(frame_length, self.terrain, self.player, self.terrain.enemies)

        # dynamic objects cells can nudge away from -- scoped to what's on screen, same as
        # the cells themselves, so this stays cheap regardless of total world population
        visible_cells = self.terrain._cells_in_rect(screen_rect)
        dynamic_objects = [(cell.x, cell.y, cell) for cell in visible_cells]

        for cell in visible_cells:
            if cell.close(window_size, frame):
                if cell.tick(frame_length, self.terrain, self.player, dynamic_objects):
                    self.terrain.remove_cell(cell)

        self.terrain.display_manager.tick(frame_length, keys_down)

        self.light.tick_effects(frame_length)
        self.terrain.particles.tick_particles(frame_length)

        self.terrain.knockback_circles = self.terrain.new_knockback_circles
        self.terrain.player_damage_circles = self.terrain.new_player_damage_circles

        return False

    def draw_vertical_gradient(self, layer, window_size):
        """Draw the depth-based vertical gradient onto `layer`."""
        if not self.gradient_vertical or self.gradient_vertical.get_size() != window_size:
            self.gradient_vertical = pygame.transform.smoothscale(self.gradient_vertical_raw, window_size)
        layer.blit(self.gradient_vertical, (0, 0))

    def draw_background(self, layer, window_size, frame, kind_visibility=False):
        """Draw the parallax background onto `layer`."""
        left, top, zoom = frame
        x = (-left * 1 * zoom) % self.bg_size_1 / 2 - self.bg_size_1 / 2
        y = (-top * 1 * zoom) % self.bg_size_1 / 2 - self.bg_size_1 / 2
        layer.blit(self.background_1, (x, y))
        # self.draw_vertical_gradient(layer, window_size)
        x = (-left * 1.2 * zoom) % self.bg_size_2 / 2 - self.bg_size_2 / 2
        y = (-top * 1.2 * zoom) % self.bg_size_2 / 2 - self.bg_size_2 / 2
        layer.blit(self.background_2, (x, y))

    def draw_world(self, window, window_size, frame, hitboxes=False, kind_visibility=False, real_window_size=None, offset_x=0, offset_y=0, tilt=0, crosshair=False):
        """Draw the full world (terrain, entities, lighting, effects) onto `window`."""
        if real_window_size is None:
            real_window_size = window_size

        layer, scratch_layer = self._get_world_layer(real_window_size)
        layer = window

        if kind_visibility:
            layer.fill((200, 200, 200))
        else:
            layer.fill((3, 3, 3))
            # self.terrain.draw_depth_background(layer, frame, offset_x=offset_x, offset_y=offset_y)

        self.light.draw_gradient(layer, frame, self.player.color, self.player.x, self.player.y, size=400, offset_x=offset_x, offset_y=offset_y)
        if self.player.laser:
            if self.player.laser.collision:
                cx, cy = self.player.laser.collision[0]
                self.light.draw_gradient(layer, frame, self.player.color, cx, cy, offset_x=offset_x, offset_y=offset_y)

        self.terrain.draw_nest_gradients(window_size, layer, frame, self.light, offset_x=offset_x, offset_y=offset_y)

        self.terrain.draw_enemy_gradients(window_size, layer, frame, self.light, offset_x=offset_x, offset_y=offset_y)

        self.draw_background(scratch_layer, window_size, frame, kind_visibility)

        # struct back elements (behind terrain)
        self.terrain.draw_structures_back(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)
        self.terrain.draw_elements_back(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        layer.blit(scratch_layer, (0, 0), special_flags=pygame.BLEND_RGB_MULT)

        self.light.draw_gradient(layer, frame, self.player.color, self.player.x, self.player.y, offset_x=offset_x, offset_y=offset_y)

        scratch_layer.fill(self.ambient_tint_int)
        layer.blit(scratch_layer, (0, 0), special_flags=pygame.BLEND_RGB_MULT)

        self.light.draw_effects(layer, frame, offset_x=offset_x, offset_y=offset_y)

        self.terrain.particles.draw_pulse_particles(layer, frame, offset_x=offset_x, offset_y=offset_y)

        self.terrain.particles.draw_light_particles(layer, frame, offset_x=offset_x, offset_y=offset_y)

        self.player.draw(layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y, tilt=tilt)

        self.terrain.draw_cells(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        self.terrain.draw_enemies(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        self.terrain.particles.draw_particles(layer, frame, offset_x=offset_x, offset_y=offset_y)

        self.terrain.draw_nests(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        # elements-front has to come BEFORE draw_terrain: an element's
        # anchor -- and often much of its body, e.g. a vine's full-width top
        # anchor -- is deliberately embedded in solid rock, and that's meant
        # to look embedded, not floating in front of it. draw_terrain's
        # final blit fully overwrites solid-rock pixels (only carved/open
        # areas let what's underneath show through), so drawing here first
        # lets terrain naturally occlude the buried parts of the element and
        # only show whatever actually hangs out into open/carved space.
        self.terrain.draw_elements_front(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        # structures-front draws after elements-front (in front of it), for
        # the same buried-in-rock occlusion reason as above -- structures
        # still need draw_terrain's blit after them to occlude any part of
        # their own front visual meant to look embedded.
        self.terrain.draw_structures_front(window_size, layer, frame, hitboxes=hitboxes, offset_x=offset_x, offset_y=offset_y)

        self.terrain.draw_terrain(window_size, layer, frame, hitboxes=hitboxes, real_window_size=real_window_size, offset_x=offset_x, offset_y=offset_y)

        # foreground_elements no longer draws onto any pygame Surface at all
        # -- releaseTheLight.py builds a plain draw list from its
        # get_draw_list() each frame and gl_present.render_foreground_
        # elements() rasterizes it straight into its own GPU FBO, which
        # present() then blends on top of the finished scene with a
        # thick-gradient clear zone cut around the player/laser. Only
        # foreground_elements.tick() (state update, not drawing) still runs
        # from World.tick.

        time = pygame.time.get_ticks()
        self.terrain.draw_health_bars(window_size, layer, frame, time, offset_x=offset_x, offset_y=offset_y)
        self.player.draw_cell_charge_bar(layer, frame, offset_x=offset_x, offset_y=offset_y)
        self.terrain.draw_interaction_displays(layer, frame, time, offset_x=offset_x, offset_y=offset_y)

        # Foreground darkening and its thick-gradient "clear zone" around the
        # player/laser are computed on the GPU in gl_present.present(),
        # called on this same (still-unmultiplied) layer right after
        # draw_world returns. See gl_present.py.

        if crosshair:
            pygame.draw.line(layer, (100, 100, 100, 0.3), (real_window_size[0] * 0.45, real_window_size[1] // 2), (real_window_size[0] * 0.55, real_window_size[1] // 2), 2)
            pygame.draw.line(layer, (100, 100, 100, 0.3), (real_window_size[0] // 2, real_window_size[1] * 0.45), (real_window_size[0] // 2, real_window_size[1] * 0.55), 2)

        if tilt != 0:
            rotated, cx, cy = rotate_and_get_offset(layer, real_window_size[0] / 2, real_window_size[1] / 2, math.radians(tilt))
            layer.blit(rotated, (cx, cy))

        if crosshair:
            size = 10
            pygame.draw.line(layer, (255, 0, 0), (real_window_size[0] // 2 - size, real_window_size[1] // 2), (real_window_size[0] // 2 + size, real_window_size[1] // 2), 2)
            pygame.draw.line(layer, (255, 0, 0), (real_window_size[0] // 2, real_window_size[1] // 2 - size), (real_window_size[0] // 2, real_window_size[1] // 2 + size), 2)

        # Bloom is computed on the GPU in gl_present.present(), called on
        # this same (still-pre-bloom) layer right after draw_world returns.
        # See gl_present.py.

        return layer
