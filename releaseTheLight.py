# imports
import cProfile
import math
import random

import pygame

import scripts.environment.foreground_elements as foreground_elements
import scripts.rendering.gl_present as gl_present
import scripts.rendering.loading_screen as loading_screen
import scripts.world as world
from config import CHUNK_SIZE
from scripts.core.global_assets import load_assets
from scripts.ui.charge_display import ChargeDisplay

# from scripts.ui.minimap import Minimap

profile = cProfile.Profile()

FLASH_DURATION = 120  # ms -- held through hit-stop, then fades. shared by all screen-flash triggers below
LASER_FIRST_HIT_FLASH_ALPHA = 10  # slight, not a full whiteout
LASER_RAMP_FLASH_ALPHA = 5  # significantly slighter -- every later damage frame of the same cast, not just the first
DAMAGE_FLASH_COLOR = (0, 0, 0)
DAMAGE_FLASH_ALPHA = 90


class Game:
    def __init__(self, window: pygame.Surface, fps=60, full_world=True, dev_mode=False, loading_screen: loading_screen.LoadingScreen = None):

        self.set_window(window)

        self.font = pygame.font.SysFont("Arial", 16)

        # constants
        self.fps = fps
        if dev_mode:
            self.DEFAULT_ZOOMS = [0.1, 1, 2.5]  # must include 1
        else:
            self.DEFAULT_ZOOMS = [1, 1.8]
        # self.HITBOX_ZOOM=0.2 -- add later
        self.WORLD_WIDTH = 15 * CHUNK_SIZE
        self.WORLD_HEIGHT = 100 * CHUNK_SIZE
        if not full_world:
            self.WORLD_WIDTH = 5 * CHUNK_SIZE
            self.WORLD_HEIGHT = 10 * CHUNK_SIZE
        # high temporarily

        self.offset_x = 0
        self.offset_y = 0

        self.cam_scroll_x_active = False
        self.cam_scroll_y_active = False
        self.cam_focus = "neutral"  # left, right, neutral, laser

        # set up variables
        self.mode = "play"

        self.developing_mode = dev_mode
        self.loading_screen = loading_screen

    def set_window(self, window: pygame.Surface):
        # window is now an OpenGL-context handle (see main.py), which can no
        # longer be blitted onto directly -- everything draws onto
        # render_surface instead, an ordinary off-screen Surface matching
        # the window's size, and gl_present.present() uploads/shows it as
        # the very last step of each frame (see run()).
        self.window = window
        self.window_width, self.window_height = window.get_size()
        # opaque (.convert(), not .convert_alpha()): render_surface is the
        # FINAL frame, nothing ever composites it against anything else, so
        # it doesn't need its own alpha channel -- and giving it one made
        # every blit draw_world does into it (there are hundreds per frame)
        # pay for alpha-channel bookkeeping on the destination for no
        # reason, which measured as a much bigger cost than the whole
        # gl_present step was ever going to save. Source images with real
        # alpha (sprites, particles, the flash overlay, etc.) still
        # composite correctly onto an opaque destination -- the source's
        # own alpha is what controls blending either way.
        self.render_surface = pygame.Surface(window.get_size()).convert()
        # UI (charge_display, flash overlay, debug rect, fps text) draws
        # onto this SEPARATE, transparent surface instead of render_surface
        # -- gl_present.present() alpha-blends it on TOP of the foreground-
        # elements + bloomed scene, so UI never gets affected by an effect
        # that's meant to apply only to the world.
        self.ui_surface = pygame.Surface(window.get_size(), pygame.SRCALPHA).convert_alpha()
        # scripts/environment/foreground_elements.py's screen-edge silhouettes are
        # rendered entirely on the GPU (see gl_present.render_foreground_
        # elements) -- there's no CPU Surface for them at all anymore, just
        # a plain draw-list built fresh each frame in run() below.

    def coords_window_to_world(self, coords: list[int]):
        return self.cam_x + (coords[0] - self.offset_x) / self.zoom, self.cam_y + (coords[1] - self.offset_y) / self.zoom

    def get_world_centered_cam(self):
        # world x is centered on the origin (0) -- see terrain.py's
        # MASTER_CAVE_ORIGIN -- only y still spans [0, WORLD_HEIGHT]
        return self.get_centered_cam((0, self.WORLD_HEIGHT / 2))

    def get_centered_cam(self, center):
        return center[0] - self.window_width / self.zoom / 2, center[1] - self.window_height / self.zoom / 2

    def get_window_center_world_coords(self):
        return self.coords_window_to_world([self.window_width / 2, self.window_height / 2])

    def set_zoom(self, new_zoom, zoom_center):
        zoom_ratio = self.zoom / new_zoom
        self.cam_x -= (zoom_center[0] - self.cam_x) * (zoom_ratio - 1)
        self.cam_y -= (zoom_center[1] - self.cam_y) * (zoom_ratio - 1)
        self.zoom = new_zoom

    def update_cam_pos(self, fps, zoom, player):
        max_y = self.WORLD_HEIGHT - 100
        frame_length = 1000 / fps
        half_width = self.WORLD_WIDTH / 2
        half_win_w = self.window_width / zoom / 2
        half_win_h = self.window_height / zoom / 2
        cam_center_x = self.cam_x + half_win_w
        cam_center_y = self.cam_y + half_win_h
        player_x = player.x
        player_y = player.y
        old_focus = self.cam_focus

        focus_half_w = half_win_w * 0.3
        focus_half_h = half_win_h * 0.3
        if player.laser:
            if player.laser.collision and math.dist(player.laser.collision[0], (player.x, player.y)) > math.hypot(half_win_w, half_win_h) * 0.2:
                self.cam_focus = "laser"
        else:
            if self.cam_focus == "laser":
                self.cam_focus = "neutral"

        if self.cam_focus == "laser":
            # goal_x/goal_y (below) is player_pos - focus, so to make the
            # camera target the laser's hit point itself, focus needs to be
            # the full player-to-collision offset: player - focus = hit.
            # player.laser.collision can briefly be its empty-list default
            # (see laser.py) even while cam_focus is still "laser" from a
            # prior frame -- fall back to centering on the player alone then.
            if player.laser.collision:
                laser_x, laser_y = player.laser.collision[0]
                focus_x = player_x - laser_x
                focus_y = player_y - laser_y
            else:
                focus_x = 0
                focus_y = 0
        else:
            focus_y = 0
            if player.x_speed > 0.18:
                self.cam_focus = "right"
            elif player.x_speed < -0.18:
                self.cam_focus = "left"
            # else:
            #    if self.cam_focus != "neutral":
            #        self.cam_focus = "neutral"
            #        self.cam_scroll_x_active = False
            #    focus_x = 0
            #    focus_half_w = half_win_w * 0.5
            if self.cam_focus == "right":
                focus_x = -half_win_w * 0.3
            elif self.cam_focus == "left":
                focus_x = half_win_w * 0.3
            else:
                focus_x = 0
                focus_half_w = half_win_w * 0.5

        if not (focus_x - focus_half_w < player_x - cam_center_x < focus_x + focus_half_w):
            self.cam_scroll_x_active = True
        elif old_focus != self.cam_focus:
            self.cam_scroll_x_active = False
            # if old_focus != "laser":
            #    self.cam_focus = "neutral"

        if not (focus_y - focus_half_h < player_y - cam_center_y < focus_y + focus_half_h):
            self.cam_scroll_y_active = True

        goal_x = player_x - focus_x
        goal_y = player_y - focus_y
        if not half_win_w > half_width:
            goal_x = max(-half_width + half_win_w, min(half_width - half_win_w, goal_x))
        goal_y = max(-100, min(max_y, goal_y))

        if self.cam_scroll_x_active:
            d = (goal_x - cam_center_x) * 2.5
            self.cam_x += d * frame_length / 1000
            if abs(d) <= 1:
                self.cam_scroll_x_active = False
        if self.cam_scroll_y_active:
            d = (goal_y - cam_center_y) * 2
            self.cam_y += d * frame_length / 1000
            if abs(d) <= 1:
                self.cam_scroll_y_active = False

        if player_y - self.cam_y > 1.5 * half_win_h:
            self.cam_y = player_y - 1.5 * half_win_h

    def setup(self):

        self.loading_screen.put(0.0, "Starting game setup")

        asset_loading, world_loading, _ = self.loading_screen.subsections(0, 0.4, 0.9999)

        load_assets(asset_loading)

        self.game_world = world.World(self.WORLD_WIDTH, self.WORLD_HEIGHT, loading_screen=world_loading, default_zooms=self.DEFAULT_ZOOMS, developing_mode=self.developing_mode, profiler=profile)

        self.charge_display = ChargeDisplay()
        # self.minimap = Minimap(self.WORLD_WIDTH, self.WORLD_HEIGHT)

        self.clock = pygame.time.Clock()
        self.keys_down = {pygame.K_w: False, pygame.K_a: False, pygame.K_d: False, pygame.K_e: False, "left_mouse": False, "right_mouse": False}
        self.events = {"left_mouse_down": False, "left_mouse_up": False, "right_mouse_down": False, "right_mouse_up": False, pygame.K_SPACE: False, pygame.K_RIGHT: False, pygame.K_LEFT: False}

        self.zoom = self.DEFAULT_ZOOMS[len(self.DEFAULT_ZOOMS) - 1]
        self.default_cam_coords = self.get_world_centered_cam()[0], -100
        self.cam_x, self.cam_y = self.default_cam_coords
        self.cam_offset_x, self.cam_offset_y = 0, 0

        self.shake = 0
        self.tilt = 0
        self.hit_stop_timer = 0
        self.frame_jitter = (0, 0)
        self.flash_timer = 0
        self.flash_color = (255, 255, 255)
        self.flash_max_alpha = 0
        self._flash_surface = None
        self._flash_surface_size = None

        self.loading_screen.put(1.0, "Game setup complete.")

        # threading.Thread(target=self.game_world.generate_next_layer, daemon=True).start()

    def run(self):

        running = True

        previous_time = pygame.time.get_ticks()
        self.kind_visibility = False
        practical_fps = self.fps
        self.visible_hitboxes = False
        self.loading_debug = False
        self.crosshair = False
        self.show_fps = self.developing_mode

        while running:
            # get mouse pos -- pygame.mouse.get_pos() is in the real window's
            # native-resolution pixel space (see main.py: the actual window
            # is native-sized, while self.window_width/height and everything
            # derived from them -- offset_x/offset_y, cam math, etc -- run at
            # the smaller fixed logical_size gl_present.py upscales onto
            # it). Rescale into that same logical space here, once, so every
            # downstream use of mouse_x/mouse_y (coords_window_to_world,
            # event handling below) is already in the right coordinates.
            # self.window.get_size() (not self.window_width/height, which
            # the loading_debug toggle further down temporarily shrinks to
            # 300x200) is always the true, fixed logical_size.
            mouse_x, mouse_y = pygame.mouse.get_pos()
            native_w, native_h = pygame.display.get_window_size()
            logical_w, logical_h = self.window.get_size()
            mouse_x = mouse_x * logical_w / native_w
            mouse_y = mouse_y * logical_h / native_h

            # player inputs
            self.events = {"left_mouse_down": False, "left_mouse_up": False, "right_mouse_down": False, "right_mouse_up": False, pygame.K_SPACE: False, pygame.K_RIGHT: False, pygame.K_LEFT: False}
            for event in pygame.event.get():
                # close game
                if event.type == pygame.QUIT:
                    print("quit")
                    self.running = False
                    return

                if event.type == pygame.MOUSEBUTTONDOWN:
                    match event.button:
                        case 1:
                            self.events["left_mouse_down"] = True
                            self.keys_down["left_mouse"] = True
                        case 3:
                            self.events["right_mouse_down"] = True
                            self.keys_down["right_mouse"] = True
                    x, y = self.coords_window_to_world((mouse_x, mouse_y))

                if event.type == pygame.MOUSEBUTTONUP:
                    match event.button:
                        case 1:
                            self.events["left_mouse_up"] = True
                            self.keys_down["left_mouse"] = False
                        case 3:
                            self.events["right_mouse_up"] = True
                            self.keys_down["right_mouse"] = False

                if event.type == pygame.KEYDOWN:
                    if event.key in self.keys_down:
                        self.keys_down[event.key] = True

                    if event.key in self.events:
                        self.events[event.key] = True

                    if event.key == pygame.K_ESCAPE:
                        self.running = False
                        profile.dump_stats("profile.prof")
                        return

                    if event.key == pygame.K_F4:
                        self.show_fps = not self.show_fps

                    if self.developing_mode:
                        if event.key == pygame.K_z:
                            new_zoom = 0
                            new_zoom = self.DEFAULT_ZOOMS[0] if self.DEFAULT_ZOOMS.index(self.zoom) == len(self.DEFAULT_ZOOMS) - 1 else self.DEFAULT_ZOOMS[self.DEFAULT_ZOOMS.index(self.zoom) + 1]
                            self.set_zoom(new_zoom, (self.game_world.player.x, self.game_world.player.y))
                        elif event.key == pygame.K_i:
                            added_dist = {"white": 0, "red": 0, "blue": 0}
                            added_dist[self.game_world.player.filter_type] = 1
                            self.game_world.player.add_charge(25, added_dist)
                        elif event.key == pygame.K_0:
                            self.kind_visibility = not self.kind_visibility
                        elif event.key == pygame.K_h:
                            self.visible_hitboxes = not self.visible_hitboxes
                        elif event.key == pygame.K_t:
                            x, y = self.coords_window_to_world((mouse_x, mouse_y))

                            self.game_world.player.x, self.game_world.player.y = x, y
                            self.game_world.player.update_rect()
                        elif event.key == pygame.K_p:
                            print(self.game_world.player.__dict__)
                        elif event.key == pygame.K_l:
                            if not self.loading_debug:
                                self.window_width, self.window_height = 300, 200
                                self.offset_x = (self.window.get_width() - self.window_width) / 2
                                self.offset_y = (self.window.get_height() - self.window_height) / 2
                            else:
                                self.window_width, self.window_height = self.window.get_size()
                                self.offset_x = 0
                                self.offset_y = 0
                            self.loading_debug = not self.loading_debug
                        elif event.key == pygame.K_F1:
                            self.crosshair = not self.crosshair
                        elif event.key == pygame.K_r:
                            self.game_world.player.reset_player()

                if event.type == pygame.KEYUP:
                    if event.key in self.keys_down:
                        self.keys_down[event.key] = False

            # while hit-stop is active, freeze world simulation (huge fps -> ~0 frame_length)
            # but keep decrementing the timer on real elapsed time so the freeze still ends.
            # captured before the tick so a hit landing *this* frame is treated as unfrozen --
            # otherwise its own freeze (set below) would suppress its shake spike immediately.
            frozen_this_frame = self.hit_stop_timer > 0
            tick_fps = 100000 if frozen_this_frame else practical_fps

            if self.game_world.tick(tick_fps, (self.window_width, self.window_height), [self.cam_x, self.cam_y, self.zoom], self.coords_window_to_world((mouse_x, mouse_y)), self.keys_down, self.events):
                self.cam_x, self.cam_y = self.default_cam_coords
                self.game_world.heal_nests()
                self.game_world.remove_enemies()

            if self.game_world.player.pending_hit_stop > 0:
                self.hit_stop_timer = max(self.hit_stop_timer, self.game_world.player.pending_hit_stop)
                self.game_world.player.pending_hit_stop = 0
            elif self.hit_stop_timer > 0:
                self.hit_stop_timer = max(0, self.hit_stop_timer - 1000 / practical_fps)

            # each trigger unconditionally overwrites flash state, so whichever fired
            # most recently wins -- checked in ascending priority, damage-taken last,
            # so a same-frame collision (e.g. hit while your own laser also connects)
            # resolves in favor of the more urgent "you got hit" signal
            laser_ramp_flash = self.game_world.player.pending_laser_ramp_flash
            laser_first_flash = self.game_world.player.pending_laser_flash
            damage_flash = self.game_world.player.pending_damage_flash

            if laser_ramp_flash:
                self.flash_timer = FLASH_DURATION
                self.flash_color = self.game_world.player.color
                self.flash_max_alpha = LASER_RAMP_FLASH_ALPHA
                self.game_world.player.pending_laser_ramp_flash = False
            if laser_first_flash:
                self.flash_timer = FLASH_DURATION
                self.flash_color = self.game_world.player.color
                self.flash_max_alpha = LASER_FIRST_HIT_FLASH_ALPHA
                self.game_world.player.pending_laser_flash = False
            if damage_flash:
                self.flash_timer = FLASH_DURATION
                self.flash_color = DAMAGE_FLASH_COLOR
                self.flash_max_alpha = DAMAGE_FLASH_ALPHA
                self.game_world.player.pending_damage_flash = False

            if not (laser_ramp_flash or laser_first_flash or damage_flash) and self.flash_timer > 0:
                # decays on real time regardless of hit-stop -- unlike the tilt, a full-screen
                # flash held static through the whole freeze reads as much more intense than
                # its alpha suggests, since there's nothing else on screen to compete with it
                self.flash_timer = max(0, self.flash_timer - 1000 / practical_fps)

            self.charge_display.update(practical_fps, self.game_world.player)
            # self.minimap.update(self.game_world.player, self.game_world.terrain)

            self.update_cam_pos(practical_fps, self.zoom, self.game_world.player)
            # world wrapping
            # if self.gameWorld.player.x>self.WORLD_WIDTH:
            #    self.gameWorld.player.x-=self.WORLD_WIDTH
            #    self.camX-=self.WORLD_WIDTH
            # elif self.gameWorld.player.x<0:
            #    self.gameWorld.player.x+=self.WORLD_WIDTH
            #    self.camX+=self.WORLD_WIDTH

            # clear window -- render_surface, not self.window; see set_window
            self.render_surface.fill((255, 255, 255))
            self.ui_surface.fill((0, 0, 0, 0))

            # hold shake/jitter perfectly still during hit-stop -- otherwise the ongoing
            # laser-fire camera shake keeps moving the screen and the freeze isn't felt
            if not frozen_this_frame:
                if self.game_world.player.laser:
                    if self.game_world.player.laser.damage_frame:
                        self.shake = self.game_world.player.laser_attributes.base_xpl / 8
                    else:
                        self.shake += self.game_world.player.laser_attributes.base_xpl / 450

                if self.game_world.terrain.pending_shake > 0:
                    self.shake += self.game_world.terrain.pending_shake
                    self.game_world.terrain.pending_shake = 0

                self.shake *= 0.9
                if self.shake < 0.02:
                    self.shake = 0

                self.frame_jitter = ((2 * random.random() - 1) * self.shake, (2 * random.random() - 1) * self.shake)

            if self.game_world.player.queued_damage > 0:
                tilt = math.sqrt(self.game_world.player.queued_damage * 5) * 2
                tilt = min(tilt, 10)
                tilt = math.copysign(tilt, self.game_world.player.queued_damage * -self.game_world.player.x_speed)
                if abs(tilt) > abs(self.tilt):
                    self.tilt = tilt
            elif self.hit_stop_timer == 0:
                # held at its peak for the duration of hit-stop, then eases back
                delta = 1.8
                if self.tilt > 0:
                    self.tilt = max(0, self.tilt - delta)
                elif self.tilt < 0:
                    self.tilt = min(0, self.tilt + delta)

            # display world layer
            frame = [self.cam_x + self.frame_jitter[0], self.cam_y + self.frame_jitter[1], self.zoom]
            # self.window.blit(self.gameWorld.getSurface((self.window_width,self.window_height),frame,hitboxes=self.visibleHitboxes,kindVisibility=self.kindVisibility),(0,0))

            # profile.enable()
            self.game_world.draw_world(
                self.render_surface,
                (self.window_width, self.window_height),
                frame,
                hitboxes=self.visible_hitboxes,
                kind_visibility=self.kind_visibility,
                real_window_size=self.window.get_size(),
                offset_x=self.offset_x,
                offset_y=self.offset_y,
                tilt=self.tilt,
                crosshair=self.crosshair,
            )
            # profile.disable()

            fg_draw_list = foreground_elements.get_draw_list(
                (self.window_width, self.window_height),
                frame,
                offset_x=self.offset_x,
                offset_y=self.offset_y,
            )

            if self.flash_timer > 0:
                window_size = self.window.get_size()
                if window_size != self._flash_surface_size:
                    self._flash_surface = pygame.Surface(window_size, pygame.SRCALPHA)
                    self._flash_surface_size = window_size
                alpha = int(self.flash_max_alpha * self.flash_timer / FLASH_DURATION)
                r, g, b = self.flash_color[:3]
                self._flash_surface.fill((int(r), int(g), int(b), alpha))
                self.ui_surface.blit(self._flash_surface, (0, 0))

            """
            self.window.blit(
                self.game_world.get_surface(
                    (self.window_width, self.window_height),
                    frame,
                    hitboxes=self.visible_hitboxes,
                    kind_visibility=self.kind_visibility,
                    real_window_size=self.window.get_size(),
                    offset_x=self.offset_x,
                    offset_y=self.offset_y,
                    tilt=self.tilt,
                    crosshair=self.crosshair,
                ),
                (0, 0),
            )"""

            # display UI stuff
            self.charge_display.draw(self.ui_surface)
            # self.minimap.draw(self.ui_surface, self.charge_display.color)

            if self.loading_debug:
                pygame.draw.rect(self.ui_surface, (0, 255, 0), pygame.Rect(self.offset_x, self.offset_y, self.window_width, self.window_height), 1)

            practical_fps = max(1, round(1000 / (pygame.time.get_ticks() - previous_time)))
            practical_fps = max(30, practical_fps)
            previous_time = pygame.time.get_ticks()

            if self.show_fps:
                text_surf = self.font.render(f"FPS: {self.clock.get_fps():.0f}", True, (255, 255, 255))
                self.ui_surface.blit(text_surf, (self.window_width - 10 - text_surf.get_width(), 10))

            # update window -- uploads render_surface + ui_surface to the
            # GPU, renders fg_draw_list's foreground-element sprites
            # straight into their own FBO, computes bloom + composites the
            # foreground elements (with a thick-gradient clear zone cut
            # around the player/laser) and alpha-blends the UI on top, and
            # presents -- replacing the old plain pygame.display.flip()
            # (see gl_present.py for why/how)
            laser_pos = None
            if self.game_world.player.laser and self.game_world.player.laser.collision:
                laser_pos = self.game_world.player.laser.collision[0]
            gl_present.present(
                self.render_surface,
                self.ui_surface,
                fg_draw_list,
                frame,
                (self.offset_x, self.offset_y),
                (self.game_world.player.x, self.game_world.player.y),
                laser_pos,
                self.kind_visibility,
                self.game_world.ambient_tint_int,
            )

            # tick game
            self.clock.tick(self.fps)
