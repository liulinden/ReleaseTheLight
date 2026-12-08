<p align="center">
  <img src="assets/banner.png" alt="Release the Light banner" width="56.7%"><img src="assets/screenshot1.png" alt="Release the Light gameplay screenshot" width="43.3%">
</p>

# Release the Light

A 2D action-platformer set in a procedurally generated cave, written in Python. You carve through rock with a light laser, swap between colour filters that change how the laser behaves, and clear enemy nests to push the darkness back.

I built the engine myself on **pygame-ce**, **NumPy** and **ModernGL**: terrain streaming, collision, lighting and a GPU post-processing pipeline. It has been in active development since February 2025, with around 10,000 lines of Python over 250+ commits.

---

## Highlights

| Area | What I built |
| --- | --- |
| **Procedural, destructible terrain** | Chunk-based cave generation with biomes. Terrain is built on demand as the player approaches and can be carved away in real time. |
| **Hybrid CPU/GPU rendering** | The world is composited on the CPU, then a ModernGL layer runs bloom, foreground overlays and UI compositing on the GPU in one present call. |
| **Background chunk streaming** | A worker thread builds chunk visuals and collision masks off the main thread, so new terrain loads without the frame rate stuttering. |
| **Multi-process loading screen** | The loading screen runs in its own process and receives progress over a queue, so it stays animated and responsive while assets load. |
| **Game feel** | Hit-stop, screen shake, damage and impact flashes, coyote-time jumping and knockback physics. |
| **Tooling** | Ruff linting and formatting, profiling with `cProfile`, and small scripts in `tools/` for naming and refactoring checks. |

---

## Technical deep dive

### Terrain: separate "truth" and "visual" layers
`scripts/environment/terrain.py` splits every chunk into two layers:

- **Truth data**: plain Python objects (air pockets, nests, cells, structures) with no pygame surfaces attached. This data is cheap to generate and easy to change when the player mines.
- **Derived caches**: rendered surfaces and collision masks for each zoom level. These are built lazily from the truth data and thrown away when they go stale.

Because of this split, terrain can be destroyed without the main thread re-rendering whole chunks, and collision queries always run against a mask that matches what the player sees.

### GPU present pipeline
`scripts/rendering/gl_present.py` takes the CPU-rendered frame and finishes it on the GPU:

- **Zero-copy texture upload.** It uses `Surface.get_view()` instead of `pygame.image.tostring()`, which skipped a format conversion that took about 3.5 ms per frame at 1080p. The shaders swizzle pygame's native BGRA layout themselves.
- **Bloom.** The scene is downscaled with mipmaps and passed through a brightness threshold. Separable Gaussian blur passes run next, and the result is blended back additively. Bloom is recomputed only every few frames, since a soft glow changes slowly.
- **Fixed internal resolution.** The game renders at a fixed logical resolution and is upscaled to the native display on the GPU. CPU blitting cost therefore stays the same on any monitor.

### Performance work
- Snapped sizes and quantised colours for gradients, nests and air pockets, so a small set of cached scaled images gets reused instead of being rebuilt every frame.
- Enemy and nest image caches are pre-warmed during loading, so no sprite scaling happens in the middle of gameplay.
- Asset loading runs in parallel on a `ThreadPoolExecutor` and has an optional on-disk cache that is invalidated by file signatures.
- Profiling with `cProfile` (`profile.prof`) guided these optimisations.

---

## Gameplay

- **Laser mining**: aim with the mouse to dig tunnels and damage enemies.
- **Colour filters (white / red / blue)**: each filter has its own laser stats and a special ability that unlocks as you gather charge.
- **Charge cells**: physics objects you can pick up, store charge in, throw and detonate.
- **Enemy nests**: spawn enemies (walkers, flyers, bouncers and chargers) and break apart in stages as you damage them.
- **World elements**: bounce pads, spikes, vines, checkpoints and gateways.

### Controls

| Input | Action |
| --- | --- |
| `A` / `D` | Move |
| `W` | Jump |
| Left mouse | Fire laser |
| Right mouse (hold) | Charge and throw a cell |
| `←` / `→` | Cycle colour filter |
| `Space` | Filter ability |
| `E` | Interact (pick up cells, hold to drain nests) |
| `F4` | Toggle FPS counter |
| `Esc` | Quit |

---

## Running it

Requires **Python 3.10+** and a GPU with OpenGL 3.3 support.

```bash
git clone https://github.com/liulinden/ReleaseTheLight.git
cd ReleaseTheLight
pip install -r requirements.txt
python main.py
```

Set `DEV_MODE = False` in `config.py` for a borderless full-screen window. Dev mode adds debug keys for zoom levels, hitbox view, teleport and more.

---

## Project structure

```
main.py                 entry point: window setup, loading process, GL init
releaseTheLight.py      Game class: main loop, input, camera, screen effects
config.py               global settings
scripts/
  core/                 asset manager, global asset registry, math utils
  entities/             player, laser, nests, enemies (base class + variants)
  environment/          terrain generation, cells, bounce pads, elements, structures
  rendering/            GPU present layer, bloom, lighting, particles, loading screen
  ui/                   charge display, health bar, minimap, interaction prompts
  world.py              World: owns and ticks every system, draws a frame
tools/                  small codebase maintenance scripts
assets/                 sprites and textures
```

---

## Tech stack

**Python** · **pygame-ce** · **ModernGL** (GLSL shaders) · **NumPy** · **Ruff**
