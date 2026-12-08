import multiprocessing
import os
import math

import pygame

import config as config
import scripts.rendering.gl_present as gl_present
from releaseTheLight import Game
from scripts.rendering.loading_screen import LoadingScreen, UserQuitDuringLoadingError


def main():

    # loading_screen = LoadingScreen(dev_mode=config.DEV_MODE, dummy_mode=True)
    loading_screen = LoadingScreen(dev_mode=config.DEV_MODE)
    loading_process = multiprocessing.Process(target=loading_screen.run, daemon=True)
    loading_process.start()

    pygame.init()

    pygame.display.set_caption(config.WINDOW_NAME)
    pygame.display.set_icon(pygame.image.load(config.WINDOW_ICON_PATH))

    info = pygame.display.Info()
    aspect_ratio = info.current_h / info.current_w

    resolution_w = 1500
    logical_size = (resolution_w, math.ceil(resolution_w * aspect_ratio))
    native_size = (info.current_w, info.current_h)
    flags = pygame.OPENGL | pygame.DOUBLEBUF
    if config.DEV_MODE:
        os.environ["SDL_VIDEO_WINDOW_POS"] = "0,1"
    else:
        os.environ["SDL_VIDEO_WINDOW_POS"] = "0,0"
        flags |= pygame.NOFRAME

    pygame.display.set_mode(native_size, pygame.HIDDEN | flags)

    # Game only ever reads .get_size() off what's passed to set_window (see
    # Game.set_window) -- never blits onto it -- so a plain off-screen
    # Surface at logical_size is all it needs; the game never has to know
    # its rendered output ends up upscaled onto a differently-sized window
    game = Game(pygame.Surface(logical_size), fps=100, full_world=True, loading_screen=loading_screen, dev_mode=config.DEV_MODE)

    did_user_quit_during_loading = False

    try:
        game.setup()
    except UserQuitDuringLoadingError:
        did_user_quit_during_loading = True

    loading_process.join()
    loading_process.close()

    if not did_user_quit_during_loading:
        pygame.display.set_mode(native_size, flags)
        gl_present.init()
        gl_present.load_static_textures()
        game.run()

    pygame.quit()


if __name__ == "__main__":
    main()
