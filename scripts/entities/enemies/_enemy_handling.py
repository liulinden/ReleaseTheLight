"""Enemy registry: sizes, costumes, cache pre-warming and spawning."""

import math
import random

import pygame

from scripts.entities.enemies import basic_enemy, basic_flying, bouncer, charger
from scripts.entities.enemies._enemy import costume_dimensions, prewarm_size_range

enemies = [basic_enemy.BasicEnemy, basic_flying.BasicFlying, bouncer.Bouncer, charger.Charger]
enemy_sizes = {}
enemy_costumes = {}

for enemy in enemies:
    enemy_sizes[enemy] = enemy.size_range
    enemy_costumes[enemy] = enemy.costume

eligible_enemies = {"white": [basic_enemy.BasicEnemy], "blue": [basic_enemy.BasicEnemy, basic_flying.BasicFlying, bouncer.Bouncer], "red": [basic_enemy.BasicEnemy, charger.Charger]}


def prewarm_cache(default_zooms, loading_screen=None):
    """Pre-builds every enemy costume's resized image cache across all
    reachable size buckets, so the first live enemy spawn of the game
    doesn't have to build any images itself."""
    sub_screens = loading_screen.subsections(*[i / len(enemies) for i in range(len(enemies))]) if loading_screen is not None else [None] * len(enemies)
    for enemy_cls, sub_screen in zip(enemies, sub_screens, strict=False):
        size_min, size_max = enemy_sizes[enemy_cls]
        prewarm_size_range(enemy_costumes[enemy_cls], size_min, size_max, default_zooms, loading_screen=sub_screen)


def get_enemy(_terrain, player, nest):
    """Try to create an enemy for `nest` at a valid position near the player; return None on failure."""
    for i in range(20):
        angle = math.atan2(player.y - nest.y, player.x - nest.x) + (random.random() * 2 - 1) * math.pi / 2
        r = random.randint(int(nest.size / 2 - 10), int(nest.size / 2 + 10))
        # floor, not int() -- int() truncates toward zero rather than down,
        # which only matters (by up to 1px) when nest.x/y is negative.
        x, y = math.floor(nest.x + r * math.cos(angle)), math.floor(nest.y + r * math.sin(angle))

        eligible = eligible_enemies[nest.nest_type]
        variant = eligible[random.randint(0, len(eligible) - 1)]

        size_min, size_max = enemy_sizes[variant]
        size = random.randint(size_min, size_max)
        width = size * costume_dimensions[enemy_costumes[variant]][0]
        height = size * costume_dimensions[enemy_costumes[variant]][1]

        new_enemy_rect = pygame.Rect(x - width / 2, y - height / 2, width, height)
        if not (_terrain.collide_rect(new_enemy_rect) or new_enemy_rect.colliderect(player.rect)):
            new_enemy = variant(_terrain.default_zooms, nest, nest.color, size, nest.max_health, x, y)
            new_enemy.spawn_particles(_terrain)
            return new_enemy
    return False
