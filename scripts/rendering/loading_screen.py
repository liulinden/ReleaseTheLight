"""Loading screen shown in a separate process while the game loads."""

import multiprocessing
import time
from multiprocessing import synchronize

import pygame

import config as config
from scripts.core.asset_manager import AssetManager

FPS = 24  # double animation time


class UserQuitDuringLoadingError(Exception):
    """Raised when the user closes the window while loading."""

    pass


class LoadingScreen:
    """Progress reporting for startup, rendered in its own process.

    In dummy mode progress is just printed to the console.
    """

    assets = AssetManager("loading_assets", use_cache=True)

    def __init__(self, *, _queue: multiprocessing.Queue = None, _has_quit_event: synchronize.Event = None, start_progress=0.0, end_progress=1.0, dev_mode=False, dummy_mode=False) -> None:
        """Configure the screen; `start_progress`/`end_progress` bound this instance's slice of the bar."""
        self.start_progress = start_progress
        self.end_progress = end_progress
        self.dev_mode = dev_mode
        self.dummy_mode = dummy_mode

        if self.dummy_mode:
            self.queue = None
            self.has_quit_event = None
        elif _queue is None or _has_quit_event is None:
            self.queue = multiprocessing.Queue()
            self.has_quit_event = multiprocessing.Event()
        else:
            self.queue = _queue
            self.has_quit_event = _has_quit_event

    def _interpolate_progress(self, progress: float) -> float:
        """Map a 0-1 sub-progress into this instance's slice of the overall bar."""
        return self.start_progress + (self.end_progress - self.start_progress) * progress

    def put(self, progress: float, msg: str = "") -> None:
        """Report `progress` (0-1 within this slice) with an optional message."""
        if self.dummy_mode:
            print(f"Loading {self._interpolate_progress(progress):.1%}: {msg}")
            return
        if self.is_quit():
            raise UserQuitDuringLoadingError("Loading screen has been quit.")
        self.queue.put((self._interpolate_progress(progress), msg))

    def is_quit(self) -> bool:
        """Return whether the user asked to quit while loading."""
        if self.dummy_mode:
            return False
        return self.has_quit_event.is_set()

    def subsection(self, start_at, end_at) -> "LoadingScreen":
        """Return a child screen covering `start_at`-`end_at` of this slice."""
        start_at = self._interpolate_progress(start_at)
        end_at = self._interpolate_progress(end_at)
        return LoadingScreen(_queue=self.queue, _has_quit_event=self.has_quit_event, start_progress=start_at, end_progress=end_at, dev_mode=self.dev_mode, dummy_mode=self.dummy_mode)

    def subsections(self, *subsections: float) -> list["LoadingScreen"]:
        """Split this slice into child screens starting at each given fraction."""
        return [self.subsection(start_at, end_at) for start_at, end_at in zip(subsections, subsections[1:] + (1.0,), strict=True)]

    def run(self):
        """Open the loading window and run its loop (blocking)."""
        if self.dummy_mode:
            print("Loading screen is in dummy mode. Skipping run.")
            return

        pygame.init()

        window = pygame.display.set_mode((0, 0), pygame.NOFRAME | pygame.FULLSCREEN)

        pygame.display.set_caption(config.WINDOW_NAME)
        pygame.display.set_icon(pygame.image.load(config.WINDOW_ICON_PATH))

        going = self._run(window)
        if not going:
            self.has_quit_event.set()
        pygame.quit()

    def _run(self, surface: pygame.Surface) -> bool:
        """Draw the spinner and bar onto `surface` until loading finishes."""
        LoadingScreen.assets.load()

        clock = pygame.time.Clock()

        title_spinner = TitleSpinner(int(surface.get_height() * (2 / 3)), 12)
        title_spinner.rect.center = (surface.get_width() // 2, surface.get_height() // 2)

        loading_bar = LoadingBar((title_spinner.rect.width * 0.9, surface.get_height() // 50), percentage_per_second=0.25)
        loading_bar.rect.center = (surface.get_width() // 2, int(title_spinner.rect.bottom - title_spinner.rect.height * 0.18))

        gradient = GradientSurface(int(surface.get_height() * 1.7))
        gradient.rect.center = (title_spinner.rect.centerx, int(title_spinner.rect.centery - title_spinner.rect.height * 0.13))

        font = pygame.font.SysFont("Arial", loading_bar.rect.height, bold=False)

        sprites = pygame.sprite.Group(gradient, title_spinner, loading_bar)

        show_debug_display = self.dev_mode
        progress = self.start_progress

        debug_message = ""

        loading_bar.set_progress(progress)

        going = True

        start = time.time()

        while going and progress < self.end_progress:
            surface.fill("black")

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    going = False
                if event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        going = False
                    elif event.key in (pygame.K_SPACE, pygame.K_F3):
                        show_debug_display = not show_debug_display
                    elif event.key == pygame.K_m:
                        pygame.display.iconify()

            sprites.update()
            sprites.draw(surface)

            if show_debug_display:
                fps_text = font.render(f"FPS: {clock.get_fps():.0f}", True, (255, 255, 255))
                surface.blit(fps_text, fps_text.get_rect(topright=surface.get_rect().inflate(-20, -20).topright))

                debug_text = font.render(debug_message, True, (230, 230, 255), (0, 0, 0, 150))
                surface.blit(debug_text, (10, 10))

                percentage_text = font.render(f"{progress:.1%}", True, (230, 230, 255), (0, 0, 0, 150))
                surface.blit(percentage_text, (10, 50))

                time_text = font.render(f"{time.time() - start:.1f} seconds...", True, (230, 230, 255), (0, 0, 0, 150))
                surface.blit(time_text, (10, 90))

            if not self.queue.empty():
                progress, debug_message = self.queue.get()
                loading_bar.set_progress(progress)

            pygame.display.flip()
            clock.tick(FPS)

        # print(f"Loading screen [{self.start_progress:.2f} - {self.end_progress:.2f}] finished.")
        return going


class TitleSpinner(pygame.sprite.Sprite):
    """Animated title graphic cycling through frames."""

    def __init__(self, width: int, fps: int) -> None:
        """Load and scale spinner frames to `width` and set the frame rate."""
        super().__init__()

        self.frames: list[pygame.Surface] = []
        for i in range(8):
            frame = LoadingScreen.assets.get(f"loading_{i}")
            frame = pygame.transform.scale(frame, (width, width * frame.get_height() // frame.get_width()))
            self.frames.append(frame)

        self.frame_index = 0

        self.image = self.frames[self.frame_index]
        self.rect = self.image.get_rect()

        self.previous_time = pygame.time.get_ticks()
        self.set_fps(fps)

    def set_fps(self, fps: int) -> None:
        """Set the animation speed in frames per second."""
        self.frame_duration = 1000 // fps

    def update(self) -> None:
        """Advance to the next frame when enough time has passed."""
        current_time = pygame.time.get_ticks()
        if current_time - self.previous_time >= self.frame_duration:
            self.previous_time = current_time
            self.frame_index = (self.frame_index + 1) % len(self.frames)
            self.image = self.frames[self.frame_index]


class LoadingBar(pygame.sprite.Sprite):
    """Smoothly animated progress bar."""

    def __init__(self, size: tuple[int, int], percentage_per_second: float = 1) -> None:
        """Create a bar of `size` filling at most `percentage_per_second` per second."""
        super().__init__()

        self.image = pygame.Surface(size, pygame.SRCALPHA)
        self.rect = self.image.get_rect()

        self.displayed_progress = 0
        self.set_progress(0)
        self.set_percentage_per_second(percentage_per_second)

    def set_percentage_per_second(self, percentage_per_second: float) -> None:
        """Set the maximum fill speed."""
        self.max_progress_change_per_frame = percentage_per_second / FPS

    def set_progress(self, progress: float, force_display: bool = False) -> None:
        """Set the target progress; `force_display` skips the animation."""
        self.progress = progress
        if force_display:
            self.displayed_progress = progress

    def get_progress(self) -> float:
        """Return the target progress."""
        return self.progress

    def get_display_progress(self) -> float:
        """Return the currently displayed (animated) progress."""
        return self.displayed_progress

    def update(self) -> None:
        """Advance the animation and redraw the bar image."""
        self.displayed_progress = min(self.progress, self.displayed_progress + self.max_progress_change_per_frame)

        outer_rect = self.image.get_rect()
        pygame.draw.rect(self.image, (0, 0, 0, 125), outer_rect, border_radius=10)
        pygame.draw.rect(self.image, (255, 255, 255, 255), outer_rect, width=2, border_radius=10)

        inner_rect = outer_rect.inflate(-10, -10)
        inner_rect.width *= self.displayed_progress
        pygame.draw.rect(self.image, (255, 255, 255, 245), inner_rect, border_radius=5)


class GradientSurface(pygame.sprite.Sprite):
    """Square gradient backdrop sprite for the loading screen."""

    def __init__(self, size: int) -> None:
        """Load and scale the gradient to `size` pixels."""
        super().__init__()

        self.image = LoadingScreen.assets.get("gradient_loading")
        self.image = pygame.transform.scale(self.image, (size, size))
        self.rect = self.image.get_rect()
