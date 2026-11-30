"""
Pac-Man: Avoid The Kasongolettes Ghosts EDITION
------------------------------------------------
Features:
  - Lattice maze (border + periodic pillars). Each level adds extra wall
    blocks, placed only where they keep every walkable tile reachable and
    leave enough room for that level's dots.
  - 20 levels. Level 1 has 200 dots; levels 2-4 add 20 each; from level 5
    onward each level adds 60 (level 20 = 1,220; 13,240 in total).
    Clearing level 20 wins the game.
  - Levels speed ghosts up and add ghosts (capped).
  - Ghosts chase Pac-Man with BFS some of the time and wander (avoiding
    reversal) the rest of the time.
  - Ghost sprite is a scaled-down copy of a photo (fit to the sprite box,
    aspect ratio preserved), loaded once and shared by all ghosts.
  - Power-ups: invincibility, speed boost, extra ammo, ghost freeze.
  - Missiles: tile-by-tile collision (no tunnelling), wrap at edges, and
    pass harmlessly through dead/respawning ghosts.
  - Respawning ghosts wait until Pac-Man is clear of the ghost house and
    get a short grace period. Pac-Man gets a short shield after respawning.
  - Frame-rate independent movement (delta time, capped against spikes)
    with smooth sub-tile interpolation for rendering.
  - Ad screen before a new game and between levels. Ads are read from
    pacman_ads.json (optional) so sponsor messages can be changed
    without touching the code.
  - All assets load from paths relative to this file (assets/images,
    assets/sounds), so the game folder can be moved or deployed as-is.
    File names are matched case-insensitively (Salale.ogg == salale.ogg).
  - "Caught" sound plays assets/sounds/salale.ogg (falls back to the
    music player if Sound can't load it, then to the default sound).
  - Other sound effects (Kenney's CC0 "Interface Sounds" pack) are bundled
    as .ogg files in assets/sounds. Missing audio never crashes the game.
  - Async main loop, so the same file runs on desktop (python main.py)
    and in the browser (pygbag).
  - High score and session saved as small JSON files next to this file.
  - Classic arcade palette with flat rendering (no glow effects).

Dev tools (temporary):
  - Press ESC while playing to open a prompt that lets you skip the
    current level. Every piece of this is tagged "DEV" so it can be
    found and removed later (or switched off with DEV_TOOLS_ENABLED).
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
from collections import deque
from enum import Enum, auto
from typing import Optional

import pygame

# --------------------------------------------------------------------------
# Paths (relative to this file so the game folder can be moved/deployed)
# --------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
IMAGES_DIR = os.path.join(ASSETS_DIR, "images")
SOUNDS_DIR = os.path.join(ASSETS_DIR, "sounds")


def find_asset(folder: str, filename: str) -> str:
    """Return the path to filename inside folder, ignoring upper/lower case.
    Windows doesn't care about case, but browsers and Linux servers do."""
    path = os.path.join(folder, filename)
    if os.path.exists(path):
        return path
    try:
        wanted = filename.lower()
        for entry in os.listdir(folder):
            if entry.lower() == wanted:
                return os.path.join(folder, entry)
    except OSError:
        pass
    return path


PACMAN_IMAGE_PATH = find_asset(IMAGES_DIR, "pacman.png")    # optional; drawn shape if missing
GHOST_IMAGE_PATH = find_asset(IMAGES_DIR, "kasongo.jpg")
CAUGHT_SOUND_PATH = find_asset(SOUNDS_DIR, "salale.ogg")

SFX_FILES = {
    "dot": "dot.ogg",
    "powerup": "powerup.ogg",
    "shoot": "shoot.ogg",
    "ghost_kill": "ghost_kill.ogg",
    "death": "death.ogg",
}

HIGH_SCORE_FILE = os.path.join(BASE_DIR, "pacman_highscore.json")
SESSION_FILE = os.path.join(BASE_DIR, "pacman_session.json")
ADS_FILE = os.path.join(BASE_DIR, "pacman_ads.json")           # optional

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

WINDOW_WIDTH = 800
HUD_HEIGHT = 60
TILE_SIZE = 16                                  # 16px tiles so level 20's 1,220 dots fit
MAZE_WIDTH = WINDOW_WIDTH // TILE_SIZE          # 50
MAZE_HEIGHT = 600 // TILE_SIZE                  # 37
WINDOW_HEIGHT = HUD_HEIGHT + MAZE_HEIGHT * TILE_SIZE  # 652
FPS = 60
MAX_FRAME_DT = 0.05  # cap delta time so window drags don't teleport entities

DEV_TOOLS_ENABLED = False  # DEV: set to False (or delete every "DEV" block) to remove

# Colors -- based on the original arcade palette
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
YELLOW = (255, 255, 0)
RED = (255, 0, 0)
PINK = (255, 184, 255)
CYAN = (0, 255, 255)
ORANGE = (255, 184, 82)
AMBER = (255, 140, 0)
GOLD = (255, 215, 0)
WALL_BLUE = (33, 33, 222)
FRIGHT_BLUE = (33, 33, 255)
DOT_COLOR = (255, 184, 151)
TEXT_DIM = (150, 150, 150)
BG = BLACK

# Movement timing (seconds per tile moved). Smaller = faster.
BASE_PACMAN_MOVE_INTERVAL = 0.11
BASE_GHOST_MOVE_INTERVAL = 0.16
GHOST_INTERVAL_REDUCTION_PER_LEVEL = 0.012
MIN_GHOST_MOVE_INTERVAL = 0.07
MISSILE_MOVE_INTERVAL = 0.018
PACMAN_SPEED_BOOST_MULTIPLIER = 0.55  # applied to move interval, so <1 is faster

# Timed effects (seconds)
INVINCIBILITY_DURATION = 12.0
SPEED_BOOST_DURATION = 8.0
FREEZE_DURATION = 6.0
FREEZE_WARNING = 1.5  # frozen ghosts flash during the last this-many seconds
DEATH_DELAY = 2.0
RESPAWN_SHIELD_DURATION = 2.5
GHOST_RESPAWN_DELAY = 6.0
GHOST_RESPAWN_GRACE = 1.0
GHOST_RESPAWN_CLEAR_DISTANCE = 3   # Pac-Man must be at least this far (Manhattan) from spawn
GHOST_RESPAWN_RETRY = 0.5
POWERUP_RESPAWN_INTERVAL = 10.0

# Scoring
DOT_SCORE = 10
GHOST_KILL_SCORE = 50
POWERUP_SCORE = 100
SCORE_MULTIPLIER_DURATION = 10.0

# Gameplay tuning
STARTING_LIVES = 4
BASE_POWERUP_COUNT = 3
MAX_GHOSTS = 7
BASE_GHOST_COUNT = 4
LEVELS_PER_EXTRA_GHOST = 2
PAC_SPAWN = (1, 1)

EXTRA_BLOCKS_PER_LEVEL = 10
MAX_EXTRA_BLOCKS = 150
BLOCK_SAFE_RADIUS = 3

# Dot progression
DOTS_LEVEL_1 = 200            # exact dot count on level 1
DOTS_PER_LEVEL_EARLY = 20     # added per level for levels 2-4
FAST_GROWTH_FROM_LEVEL = 5    # from this level on, use the larger step
DOTS_PER_LEVEL_LATE = 60      # added per level from level 5 (level 20 = 1,220)
FINAL_LEVEL = 20              # clearing this level wins the game

GHOST_CHASE_PROBABILITY = 0.3
MISSILE_COOLDOWN = 0.5
STARTING_AMMO = 5  # -1 means unlimited
GHOST_COLORS = [RED, PINK, CYAN, ORANGE, (120, 220, 90), (230, 120, 40), (200, 200, 200)]

# Ghost sprite: a scaled-down version of the photo.
GHOST_SIZE = 24  # px; raise this if the face is too small to read

# Caught sound: 0 = play the whole file; e.g. 4 = cut it off after 4 seconds.
CAUGHT_SOUND_MAX_SECONDS = 0

# Ad screen
AD_MIN_DISPLAY = 3.0           # seconds before the ad can be skipped
AD_SHOW_ON_NEW_GAME = True
AD_SHOW_BETWEEN_LEVELS = True
DEFAULT_ADS = [
    {
        "sponsor": "Avoid the Kasongolettes Ghosts",
        "headline": "Gonna be showing quick 3-5 second ads here",
        "message": "This space is available soon. "
                   "d. leaderboard also coming soon",
        "color": YELLOW,
    },
]

Direction = str  # 'UP' | 'DOWN' | 'LEFT' | 'RIGHT'
DIRECTIONS: list[Direction] = ["UP", "DOWN", "LEFT", "RIGHT"]
OPPOSITE = {"UP": "DOWN", "DOWN": "UP", "LEFT": "RIGHT", "RIGHT": "LEFT"}
DELTA = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
FACING_DEG = {"RIGHT": 0, "UP": 90, "LEFT": 180, "DOWN": 270}


class GameState(Enum):
    MENU = auto()
    AD_SCREEN = auto()
    PLAYING = auto()
    PAUSED = auto()
    LEVEL_COMPLETE = auto()
    GAME_OVER = auto()
    VICTORY = auto()
    DEV_MENU = auto()  # DEV


class PowerUpType(Enum):
    INVINCIBILITY = "invincibility"
    SPEED_BOOST = "speed_boost"
    EXTRA_AMMO = "extra_ammo"
    FREEZE = "freeze"


POWERUP_COLORS = {
    PowerUpType.INVINCIBILITY: WHITE,
    PowerUpType.SPEED_BOOST: CYAN,
    PowerUpType.EXTRA_AMMO: AMBER,
    PowerUpType.FREEZE: FRIGHT_BLUE,
}
POWERUP_LABELS = {
    PowerUpType.INVINCIBILITY: "I",
    PowerUpType.SPEED_BOOST: "S",
    PowerUpType.EXTRA_AMMO: "A",
    PowerUpType.FREEZE: "F",
}
POWERUP_NAMES = {
    PowerUpType.INVINCIBILITY: "INVINCIBLE",
    PowerUpType.SPEED_BOOST: "SPEED UP",
    PowerUpType.EXTRA_AMMO: "+5 AMMO",
    PowerUpType.FREEZE: "FREEZE",
}


def dots_for_level(level: int) -> int:
    """200 on level 1, +20 per level up to level 4, then +60 per level."""
    early_steps = min(level, FAST_GROWTH_FROM_LEVEL - 1) - 1
    late_steps = max(0, level - (FAST_GROWTH_FROM_LEVEL - 1))
    return DOTS_LEVEL_1 + DOTS_PER_LEVEL_EARLY * early_steps + DOTS_PER_LEVEL_LATE * late_steps


# --------------------------------------------------------------------------
# Rendering helpers
# --------------------------------------------------------------------------

_font_cache: dict[tuple[int, bool], pygame.font.Font] = {}


def get_font(size: int, bold: bool = False) -> pygame.font.Font:
    """Fonts are created once and cached. Monospace for an arcade feel."""
    key = (size, bold)
    if key not in _font_cache:
        _font_cache[key] = pygame.font.SysFont("consolas,menlo,dejavusansmono,couriernew", size, bold=bold)
    return _font_cache[key]


def wrap_text(text: str, font: pygame.font.Font, max_width: int) -> list[str]:
    """Split text into lines that fit max_width pixels."""
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if font.size(candidate)[0] <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def tile_center(x: float, y: float) -> tuple[int, int]:
    return int(x * TILE_SIZE + TILE_SIZE / 2), int(y * TILE_SIZE + TILE_SIZE / 2) + HUD_HEIGHT


def draw_pacman_shape(surface: pygame.Surface, center: tuple[int, int], radius: int,
                      color: tuple[int, int, int], facing_deg: float, gap_deg: float) -> None:
    if gap_deg <= 1:
        pygame.draw.circle(surface, color, center, radius)
        return
    start = math.radians(facing_deg + gap_deg / 2)
    end = math.radians(facing_deg - gap_deg / 2 + 360)
    points = [center]
    steps = 24
    for i in range(steps + 1):
        a = start + (end - start) * i / steps
        points.append((center[0] + radius * math.cos(a), center[1] - radius * math.sin(a)))
    pygame.draw.polygon(surface, color, points)


def draw_ghost_shape(surface: pygame.Surface, cx: int, cy: int, size: int,
                     color: tuple[int, int, int], look: tuple[float, float], wave: float) -> None:
    """Classic ghost silhouette: dome, body, wavy skirt, eyes tracking `look`.
    Only used when the ghost photo can't be loaded."""
    r = size // 2 - 2
    top = cy - size // 2 + 2
    body_bottom = cy + size // 2 - 5
    pygame.draw.circle(surface, color, (cx, top + r), r)
    pygame.draw.rect(surface, color, (cx - r, top + r, 2 * r, body_bottom - (top + r)))
    bumps = 3
    w = (2 * r) / bumps
    for i in range(bumps):
        bx = int(cx - r + w * (i + 0.5))
        by = body_bottom + int(1.5 * math.sin(wave * 10 + i * 2))
        pygame.draw.circle(surface, color, (bx, by), int(w / 2) + 1)

    eye_w, eye_h = max(4, int(r * 0.55)), max(5, int(r * 0.75))
    pupil_r = max(1, int(r * 0.2))
    for sign in (-1, 1):
        ex = int(cx + sign * r * 0.42)
        ey = int(top + r * 0.9)
        pygame.draw.ellipse(surface, WHITE, (ex - eye_w // 2, ey - eye_h // 2, eye_w, eye_h))
        px = int(ex + look[0] * eye_w * 0.25)
        py = int(ey + look[1] * eye_h * 0.25)
        pygame.draw.circle(surface, FRIGHT_BLUE, (px, py), pupil_r)


def draw_dot(surface: pygame.Surface, cx: int, cy: int) -> None:
    pygame.draw.rect(surface, DOT_COLOR, (cx - 2, cy - 2, 4, 4))


def build_maze_surface(maze: list[list[int]]) -> pygame.Surface:
    """Pre-render walls once per level: arcade-style blue outlines on black."""
    height, width = len(maze), len(maze[0])
    surf = pygame.Surface((width * TILE_SIZE, height * TILE_SIZE))
    surf.fill(BG)

    def is_wall(x: int, y: int) -> bool:
        if not (0 <= x < width and 0 <= y < height):
            return True
        return maze[y][x] == 1

    t = TILE_SIZE
    inset = 3
    for y in range(height):
        for x in range(width):
            if maze[y][x] != 1:
                continue
            px, py = x * t, y * t
            if not is_wall(x, y - 1):
                pygame.draw.line(surf, WALL_BLUE, (px, py + inset), (px + t - 1, py + inset), 2)
            if not is_wall(x, y + 1):
                pygame.draw.line(surf, WALL_BLUE, (px, py + t - 1 - inset), (px + t - 1, py + t - 1 - inset), 2)
            if not is_wall(x - 1, y):
                pygame.draw.line(surf, WALL_BLUE, (px + inset, py), (px + inset, py + t - 1), 2)
            if not is_wall(x + 1, y):
                pygame.draw.line(surf, WALL_BLUE, (px + t - 1 - inset, py), (px + t - 1 - inset, py + t - 1), 2)
    return surf


# --------------------------------------------------------------------------
# Ads
# --------------------------------------------------------------------------

class Ad:
    """One sponsor message. Kept separate from the ad screen so the same
    data can later feed an in-game message area."""
    __slots__ = ("sponsor", "headline", "message", "color")

    def __init__(self, sponsor: str, headline: str, message: str,
                 color: tuple[int, int, int] = YELLOW):
        self.sponsor = sponsor
        self.headline = headline
        self.message = message
        self.color = color


def _parse_color(value: object, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(c, int) and 0 <= c <= 255 for c in value)):
        return (value[0], value[1], value[2])
    return fallback


def load_ads(path: str) -> list[Ad]:
    """Read ads from JSON ({"ads": [...]} or a bare list). Bad or missing
    entries are skipped; if nothing usable is found, the built-in ad is used."""
    items: list = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data.get("ads", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            items = []
    except (OSError, ValueError):
        items = []

    ads: list[Ad] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        headline = str(item.get("headline", "")).strip()
        if not headline:
            continue
        sponsor = str(item.get("sponsor", "")).strip() or "SPONSORED"
        message = str(item.get("message", "")).strip()
        ads.append(Ad(sponsor, headline, message, _parse_color(item.get("color"), YELLOW)))

    if not ads:
        ads = [Ad(d["sponsor"], d["headline"], d["message"], d["color"]) for d in DEFAULT_ADS]
    return ads


# --------------------------------------------------------------------------
# Maze generation
# --------------------------------------------------------------------------

def generate_maze(width: int, height: int) -> list[list[int]]:
    """Lattice maze: border wall plus periodic interior pillars.
    Returns a grid where 1 = wall and 2 = dot (walkable)."""
    grid = [[1] * width for _ in range(height)]
    for y in range(height):
        for x in range(width):
            is_border = x == 0 or x == width - 1 or y == 0 or y == height - 1
            is_pillar = (
                (x % 8 == 0 and y % 8 == 0)
                or (x % 12 == 0 and y % 4 == 0)
                or (y % 12 == 0 and x % 4 == 0)
            )
            grid[y][x] = 1 if (is_border or is_pillar) else 2
    return grid


def clear_room(maze: list[list[int]], cx: int, cy: int, radius: int = 1) -> None:
    for y in range(max(0, cy - radius), min(MAZE_HEIGHT, cy + radius + 1)):
        for x in range(max(0, cx - radius), min(MAZE_WIDTH, cx + radius + 1)):
            maze[y][x] = 0


def reachable_tiles(maze: list[list[int]], start: tuple[int, int]) -> set[tuple[int, int]]:
    width, height = len(maze[0]), len(maze)
    seen = {start}
    queue: deque[tuple[int, int]] = deque([start])
    while queue:
        x, y = queue.popleft()
        for dx, dy in DELTA.values():
            nx, ny = x + dx, y + dy
            if 0 <= nx < width and 0 <= ny < height and maze[ny][nx] != 1 and (nx, ny) not in seen:
                seen.add((nx, ny))
                queue.append((nx, ny))
    return seen


BLOCK_SHAPES = [
    [(0, 0)],
    [(0, 0), (1, 0)],
    [(0, 0), (0, 1)],
    [(0, 0), (1, 0), (0, 1), (1, 1)],
]


def count_dots(maze: list[list[int]]) -> int:
    return sum(row.count(2) for row in maze)


def add_level_blocks(maze: list[list[int]], count: int, protected: set[tuple[int, int]],
                     start: tuple[int, int], min_dot_tiles: int) -> None:
    """Drop extra wall blocks, keeping every walkable tile reachable and
    never leaving fewer than min_dot_tiles dot tiles."""
    if count <= 0:
        return
    reachable = reachable_tiles(maze, start)
    reachable_count = len(reachable)
    dot_tiles = count_dots(maze)
    candidates = [t for t in reachable if t not in protected]
    if not candidates:
        return

    placed = 0
    attempts = 0
    while placed < count and attempts < count * 40:
        attempts += 1
        bx, by = random.choice(candidates)
        cells = [(bx + dx, by + dy) for dx, dy in random.choice(BLOCK_SHAPES)]
        if any(c in protected or maze[c[1]][c[0]] != 2 for c in cells):
            continue
        if dot_tiles - len(cells) < min_dot_tiles:
            continue  # would leave too little room for this level's dots
        for cx, cy in cells:
            maze[cy][cx] = 1
        if len(reachable_tiles(maze, start)) == reachable_count - len(cells):
            reachable_count -= len(cells)
            dot_tiles -= len(cells)
            placed += 1
        else:
            for cx, cy in cells:
                maze[cy][cx] = 2


def thin_dots(maze: list[list[int]], keep_count: int) -> None:
    """Remove random dots until exactly keep_count remain (or fewer if the
    maze doesn't have that many walkable tiles)."""
    dots = [(x, y) for y, row in enumerate(maze) for x, tile in enumerate(row) if tile == 2]
    remove_count = max(0, len(dots) - keep_count)
    for x, y in random.sample(dots, remove_count):
        maze[y][x] = 0


def bfs_next_step(maze: list[list[int]], start: tuple[int, int], goal: tuple[int, int]) -> Optional[Direction]:
    if start == goal:
        return None
    width, height = len(maze[0]), len(maze)
    visited = {start}
    queue: deque[tuple[tuple[int, int], Optional[Direction]]] = deque([(start, None)])
    while queue:
        (x, y), first_move = queue.popleft()
        for direction, (dx, dy) in DELTA.items():
            nx, ny = x + dx, y + dy
            if not (0 <= nx < width and 0 <= ny < height):
                continue
            if maze[ny][nx] == 1 or (nx, ny) in visited:
                continue
            step = first_move or direction
            if (nx, ny) == goal:
                return step
            visited.add((nx, ny))
            queue.append(((nx, ny), step))
    return None


def valid_neighbors(maze: list[list[int]], x: int, y: int) -> list[Direction]:
    width, height = len(maze[0]), len(maze)
    options = []
    for direction, (dx, dy) in DELTA.items():
        nx, ny = (x + dx) % width, (y + dy) % height
        if maze[ny][nx] != 1:
            options.append(direction)
    return options


# --------------------------------------------------------------------------
# Effects
# --------------------------------------------------------------------------

class Particle:
    """Small square 'pixel' debris."""
    __slots__ = ("x", "y", "vx", "vy", "life", "max_life", "color", "size")

    def __init__(self, x: float, y: float, vx: float, vy: float, life: float,
                 color: tuple[int, int, int], size: float):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max_life = life
        self.color = color
        self.size = size

    def update(self, dt: float) -> bool:
        damping = 0.05 ** dt
        self.vx *= damping
        self.vy *= damping
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt
        return self.life > 0

    def draw(self, screen: pygame.Surface) -> None:
        s = max(1, int(self.size * max(0.0, self.life / self.max_life)))
        pygame.draw.rect(screen, self.color, (int(self.x) - s // 2, int(self.y) - s // 2, s, s))


class FloatingText:
    def __init__(self, text: str, x: float, y: float, color: tuple[int, int, int], life: float = 0.9):
        self.surface = get_font(14, True).render(text, True, color)
        self.x, self.y = x, y
        self.life = self.max_life = life

    def update(self, dt: float) -> bool:
        self.y -= 30 * dt
        self.life -= dt
        return self.life > 0

    def draw(self, screen: pygame.Surface) -> None:
        self.surface.set_alpha(int(255 * max(0.0, self.life / self.max_life)))
        screen.blit(self.surface, self.surface.get_rect(center=(int(self.x), int(self.y))))


# --------------------------------------------------------------------------
# Entities
# --------------------------------------------------------------------------

class GridSprite(pygame.sprite.Sprite):
    """Base class for anything on the tile grid. Logic is tile-based; the
    rect can be interpolated between prev and current tile for rendering."""

    def __init__(self, x: int, y: int, size: int):
        super().__init__()
        self.x, self.y = x, y
        self.prev_x, self.prev_y = x, y
        self.image = pygame.Surface((size, size), pygame.SRCALPHA)
        self.rect = self.image.get_rect()
        self._sync_rect()

    def _sync_rect(self, frac: float = 1.0) -> None:
        rx, ry = float(self.x), float(self.y)
        if frac < 1.0 and abs(self.x - self.prev_x) + abs(self.y - self.prev_y) == 1:
            rx = self.prev_x + (self.x - self.prev_x) * frac
            ry = self.prev_y + (self.y - self.prev_y) * frac
        self.rect.center = tile_center(rx, ry)


class Missile(GridSprite):
    SIZE = 12

    def __init__(self, x: int, y: int, direction: Direction):
        super().__init__(x, y, Missile.SIZE)
        self.direction = direction
        self.move_timer = 0.0
        self.fresh = True
        self.trail: deque[tuple[int, int]] = deque(maxlen=5)
        c = Missile.SIZE // 2
        pygame.draw.circle(self.image, AMBER, (c, c), 5)
        pygame.draw.circle(self.image, WHITE, (c, c), 2)

    def update(self, dt: float, maze: list[list[int]]) -> tuple[bool, list[tuple[int, int]]]:
        """Advance the missile. Returns (still_alive, tiles_visited_this_frame)
        so the caller can check every tile crossed, not just the end tile."""
        path: list[tuple[int, int]] = []
        if self.fresh:
            path.append((self.x, self.y))
            self.fresh = False

        self.move_timer += dt
        while self.move_timer >= MISSILE_MOVE_INTERVAL:
            self.move_timer -= MISSILE_MOVE_INTERVAL
            dx, dy = DELTA[self.direction]
            nx, ny = (self.x + dx) % MAZE_WIDTH, (self.y + dy) % MAZE_HEIGHT
            if maze[ny][nx] == 1:
                self._sync_rect()
                return False, path
            if abs(nx - self.x) > 1 or abs(ny - self.y) > 1:
                self.trail.clear()  # wrapped around; don't streak across screen
            else:
                self.trail.append((self.x, self.y))
            self.x, self.y = nx, ny
            path.append((nx, ny))
        self._sync_rect()
        return True, path


class PowerUp(GridSprite):
    SIZE = TILE_SIZE
    RADIUS = TILE_SIZE // 2 - 1

    def __init__(self, x: int, y: int, power_type: PowerUpType):
        super().__init__(x, y, PowerUp.SIZE)
        self.power_type = power_type
        self.pulse_timer = random.random() * 3
        color = POWERUP_COLORS[power_type]
        self.label_on = get_font(10, True).render(POWERUP_LABELS[power_type], True, BLACK)
        self.label_off = get_font(10, True).render(POWERUP_LABELS[power_type], True, color)
        self._label_white = get_font(10, True).render(POWERUP_LABELS[power_type], True, WHITE)
        self._redraw()

    def update(self, dt: float) -> None:
        self.pulse_timer += dt
        self._redraw()

    def _redraw(self) -> None:
        """Blinks between filled and outlined, like an arcade power pellet."""
        self.image.fill((0, 0, 0, 0))
        c = PowerUp.SIZE // 2
        r = PowerUp.RADIUS
        color = POWERUP_COLORS[self.power_type]
        if int(self.pulse_timer * 4) % 2 == 0:
            pygame.draw.circle(self.image, color, (c, c), r)
            if self.power_type == PowerUpType.FREEZE:
                pygame.draw.circle(self.image, WHITE, (c, c), r, 1)
                label = self._label_white  # black is unreadable on dark blue
            else:
                label = self.label_on
        else:
            pygame.draw.circle(self.image, color, (c, c), r, 2)
            label = self.label_off
        self.image.blit(label, label.get_rect(center=(c, c)))


class PacMan(GridSprite):
    def __init__(self, x: int, y: int):
        super().__init__(x, y, int(TILE_SIZE * 1.3))
        self.direction: Direction = "RIGHT"
        self.next_direction: Direction = "RIGHT"
        self.move_timer = 0.0
        self.base_move_interval = BASE_PACMAN_MOVE_INTERVAL

        self.ammo = STARTING_AMMO
        self.shoot_cooldown = 0.0

        self.invincible = False
        self.invincible_timer = 0.0
        self.speed_boost = False
        self.speed_boost_timer = 0.0
        self.shield_timer = RESPAWN_SHIELD_DURATION
        self.score_multiplier = 1
        self.score_multiplier_timer = 0.0
        self.anim_time = 0.0

        self.custom_image: Optional[pygame.Surface] = None
        try:
            loaded = pygame.image.load(PACMAN_IMAGE_PATH).convert_alpha()
            box = self.image.get_width()
            w, h = loaded.get_size()
            scale = box / max(w, h)
            self.custom_image = pygame.transform.smoothscale(
                loaded, (max(1, int(w * scale)), max(1, int(h * scale)))
            )
        except (pygame.error, FileNotFoundError, OSError):
            self.custom_image = None
        self._redraw()

    @property
    def move_interval(self) -> float:
        if self.speed_boost:
            return self.base_move_interval * PACMAN_SPEED_BOOST_MULTIPLIER
        return self.base_move_interval

    @property
    def protected(self) -> bool:
        """True while ghosts can't hurt Pac-Man (power-up or respawn shield)."""
        return self.invincible or self.shield_timer > 0

    def update(self, dt: float, maze: list[list[int]]) -> None:
        self.shoot_cooldown = max(0.0, self.shoot_cooldown - dt)
        self.shield_timer = max(0.0, self.shield_timer - dt)

        if self.invincible:
            self.invincible_timer -= dt
            if self.invincible_timer <= 0:
                self.invincible = False
        if self.speed_boost:
            self.speed_boost_timer -= dt
            if self.speed_boost_timer <= 0:
                self.speed_boost = False
        if self.score_multiplier > 1:
            self.score_multiplier_timer -= dt
            if self.score_multiplier_timer <= 0:
                self.score_multiplier = 1

        self.anim_time += dt
        self.move_timer += dt
        if self.move_timer >= self.move_interval:
            self.move_timer = min(self.move_timer - self.move_interval, self.move_interval)
            self.prev_x, self.prev_y = self.x, self.y
            width, height = len(maze[0]), len(maze)

            ndx, ndy = DELTA[self.next_direction]
            tx = (self.x + ndx) % width
            if 0 <= self.y + ndy < height and maze[self.y + ndy][tx] != 1:
                self.direction = self.next_direction

            dx, dy = DELTA[self.direction]
            ny = self.y + dy
            if 0 <= ny < height and maze[ny][(self.x + dx) % width] != 1:
                self.x = (self.x + dx) % width
                self.y = ny

        self._redraw()
        self._sync_rect(min(1.0, self.move_timer / self.move_interval))

    def shoot(self) -> Optional[Missile]:
        if self.shoot_cooldown > 0 or self.ammo == 0:
            return None
        self.shoot_cooldown = MISSILE_COOLDOWN
        if self.ammo > 0:
            self.ammo -= 1
        return Missile(self.x, self.y, self.direction)

    def apply_power_up(self, power_type: PowerUpType) -> None:
        if power_type == PowerUpType.INVINCIBILITY:
            self.invincible = True
            self.invincible_timer = INVINCIBILITY_DURATION
        elif power_type == PowerUpType.SPEED_BOOST:
            self.speed_boost = True
            self.speed_boost_timer = SPEED_BOOST_DURATION
        elif power_type == PowerUpType.EXTRA_AMMO:
            if self.ammo >= 0:
                self.ammo += 5
        # FREEZE is handled at the Game level.

    def reset_position(self, x: int, y: int) -> None:
        self.x, self.y = x, y
        self.prev_x, self.prev_y = x, y
        self.direction = "RIGHT"
        self.next_direction = "RIGHT"
        self.move_timer = 0.0
        self.invincible = False
        self.invincible_timer = 0.0
        self.shield_timer = RESPAWN_SHIELD_DURATION
        self._redraw()
        self._sync_rect()

    def _redraw(self) -> None:
        size = self.image.get_width()
        self.image.fill((0, 0, 0, 0))
        center = (size // 2, size // 2)
        flicker = (
            (self.invincible and int(self.invincible_timer * 8) % 2 == 0)
            or (self.shield_timer > 0 and int(self.shield_timer * 10) % 2 == 0)
        )

        if self.custom_image is not None:
            sprite = self.custom_image
            if self.direction == "LEFT":
                sprite = pygame.transform.flip(sprite, True, False)
            elif self.direction == "UP":
                sprite = pygame.transform.rotate(sprite, 90)
            elif self.direction == "DOWN":
                sprite = pygame.transform.rotate(sprite, -90)
            self.image.blit(sprite, sprite.get_rect(center=center))
        else:
            color = YELLOW
            if self.invincible and int(self.invincible_timer * 8) % 2 == 0:
                color = WHITE
            elif self.speed_boost:
                color = (255, 255, 170)
            gap = 6 + 44 * abs(math.sin(self.anim_time * 14))
            draw_pacman_shape(self.image, center, size // 2 - 1, color, FACING_DEG[self.direction], gap)

        self.image.set_alpha(110 if flicker else 255)


_ghost_image_cache: dict[tuple[str, int], Optional[pygame.Surface]] = {}


def load_ghost_image(path: str, size: int) -> Optional[pygame.Surface]:
    """Load the photo once, scale it down to fit a size x size box while
    keeping its aspect ratio, and share the result across all ghosts."""
    key = (path, size)
    if key in _ghost_image_cache:
        return _ghost_image_cache[key]
    try:
        loaded = pygame.image.load(path).convert_alpha()
        w, h = loaded.get_size()
        scale = size / max(w, h)
        scaled = pygame.transform.smoothscale(
            loaded, (max(1, int(w * scale)), max(1, int(h * scale)))
        )
        surface = pygame.Surface((size, size), pygame.SRCALPHA)
        surface.blit(scaled, scaled.get_rect(center=(size // 2, size // 2)))
    except (pygame.error, FileNotFoundError, OSError):
        surface = None
    _ghost_image_cache[key] = surface
    return surface


class Ghost(GridSprite):
    def __init__(self, x: int, y: int, color: tuple[int, int, int], spawn_x: int, spawn_y: int, image_path: str):
        super().__init__(x, y, GHOST_SIZE)
        self.spawn_x, self.spawn_y = spawn_x, spawn_y
        self.color = color
        self.direction: Direction = random.choice(DIRECTIONS)
        self.move_timer = 0.0
        self.move_interval = BASE_GHOST_MOVE_INTERVAL

        # Named is_alive/die() so pygame's Sprite.alive()/kill() aren't shadowed.
        self.is_alive = True
        self.respawn_timer = 0.0
        self.spawn_grace_timer = 0.0
        self.moved_this_frame = False
        self.frozen_timer = 0.0
        self.look: tuple[float, float] = (0.0, 0.0)
        self.anim_time = random.random() * 3

        # Shared, pre-scaled photo. Falls back to the drawn ghost if missing.
        self.custom_image = load_ghost_image(image_path, GHOST_SIZE)
        self.frozen_image: Optional[pygame.Surface] = None
        if self.custom_image is not None:
            self.frozen_image = self.custom_image.copy()
            self.frozen_image.fill((110, 130, 255), special_flags=pygame.BLEND_RGB_MULT)
        self._redraw()

    @property
    def frozen(self) -> bool:
        return self.frozen_timer > 0

    @property
    def hittable(self) -> bool:
        return self.is_alive and self.spawn_grace_timer <= 0

    def freeze(self, duration: float) -> None:
        if self.is_alive:
            self.frozen_timer = max(self.frozen_timer, duration)

    def update(self, dt: float, maze: list[list[int]], pacman: PacMan) -> None:
        self.moved_this_frame = False

        if not self.is_alive:
            self.respawn_timer -= dt
            if self.respawn_timer <= 0:
                distance = abs(pacman.x - self.spawn_x) + abs(pacman.y - self.spawn_y)
                if distance < GHOST_RESPAWN_CLEAR_DISTANCE:
                    self.respawn_timer = GHOST_RESPAWN_RETRY  # spawn area not clear yet
                else:
                    self.respawn()
            return

        self.spawn_grace_timer = max(0.0, self.spawn_grace_timer - dt)
        self.anim_time += dt

        vx, vy = pacman.x - self.x, pacman.y - self.y
        length = math.hypot(vx, vy)
        self.look = (vx / length, vy / length) if length else (0.0, 0.0)

        if self.frozen_timer > 0:
            self.frozen_timer -= dt
            self._redraw()
            self._sync_rect(min(1.0, self.move_timer / self.move_interval))
            return

        self.move_timer += dt
        if self.move_timer >= self.move_interval:
            self.move_timer = min(self.move_timer - self.move_interval, self.move_interval)
            options = valid_neighbors(maze, self.x, self.y)
            if options:
                chosen: Optional[Direction] = None
                if random.random() < GHOST_CHASE_PROBABILITY:
                    chosen = bfs_next_step(maze, (self.x, self.y), (pacman.x, pacman.y))
                if chosen is None or chosen not in options:
                    non_reverse = [d for d in options if d != OPPOSITE.get(self.direction)]
                    chosen = random.choice(non_reverse or options)
                self.direction = chosen
                dx, dy = DELTA[chosen]
                width, height = len(maze[0]), len(maze)
                self.prev_x, self.prev_y = self.x, self.y
                self.x = (self.x + dx) % width
                self.y = (self.y + dy) % height
                self.moved_this_frame = True

        self._redraw()
        self._sync_rect(min(1.0, self.move_timer / self.move_interval))

    def die(self) -> None:
        self.is_alive = False
        self.respawn_timer = GHOST_RESPAWN_DELAY
        self.frozen_timer = 0.0
        self.image.fill((0, 0, 0, 0))

    def respawn(self) -> None:
        self.is_alive = True
        self.x, self.y = self.spawn_x, self.spawn_y
        self.prev_x, self.prev_y = self.x, self.y
        self.move_timer = 0.0
        self.direction = random.choice(DIRECTIONS)
        self.spawn_grace_timer = GHOST_RESPAWN_GRACE
        self._redraw()
        self._sync_rect()

    def _redraw(self) -> None:
        size = self.image.get_width()
        self.image.fill((0, 0, 0, 0))
        self.image.set_alpha(255)
        if not self.is_alive:
            return

        # Frozen ghosts go blue and flash back to normal just before thawing.
        warning_flash = (
            self.frozen and self.frozen_timer < FREEZE_WARNING
            and int(self.frozen_timer * 6) % 2 == 0
        )
        show_frozen = self.frozen and not warning_flash

        c = size // 2
        if self.custom_image is not None:
            img = self.frozen_image if (show_frozen and self.frozen_image) else self.custom_image
            self.image.blit(img, (0, 0))
        else:
            if show_frozen:
                color = FRIGHT_BLUE
            elif warning_flash:
                color = WHITE
            else:
                color = self.color
            draw_ghost_shape(self.image, c, c, size, color, self.look, self.anim_time)

        if self.spawn_grace_timer > 0 and int(self.spawn_grace_timer * 10) % 2 == 0:
            self.image.set_alpha(90)


# --------------------------------------------------------------------------
# Game
# --------------------------------------------------------------------------

class Game:
    def __init__(self):
        pygame.init()
        try:
            pygame.mixer.init()
            self.audio_ok = True
        except pygame.error:
            self.audio_ok = False

        self.screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
        pygame.display.set_caption("Pac-Man: Avoid The Kasongolettes Ghosts EDITION")
        self.clock = pygame.time.Clock()

        self.caught_via_music = False  # True if salale.ogg only loads via mixer.music
        self.sounds: dict[str, Optional[pygame.mixer.Sound]] = self._load_sounds()

        self.high_score = self._load_high_score()
        self.state = GameState.MENU
        self.level = 1
        self.time = 0.0

        self.maze: list[list[int]] = []
        self.wall_surface: Optional[pygame.Surface] = None
        self.pacman: Optional[PacMan] = None
        self.total_dots = 0
        self.dots_remaining = 0
        self.score = 0
        self.lives = STARTING_LIVES
        self.death_timer = 0.0
        self.powerup_spawn_timer = 0.0
        self.freeze_timer = 0.0

        self.all_sprites = pygame.sprite.Group()
        self.ghosts = pygame.sprite.Group()
        self.missiles = pygame.sprite.Group()
        self.power_ups = pygame.sprite.Group()
        self.particles: list[Particle] = []
        self.popups: list[FloatingText] = []

        self.ghost_image_path = GHOST_IMAGE_PATH

        # Ads: loaded once; rotated each time the ad screen is shown.
        self.ads: list[Ad] = load_ads(ADS_FILE)
        self.ad_index = random.randrange(len(self.ads))
        self.current_ad: Optional[Ad] = None
        self.ad_timer = 0.0
        self.ad_next: Optional[str] = None  # "new_game" | "continue" | "next_level"

    # ---- persistence ----

    def _load_high_score(self) -> int:
        try:
            with open(HIGH_SCORE_FILE, "r", encoding="utf-8") as f:
                return int(json.load(f).get("high_score", 0))
        except (OSError, ValueError, json.JSONDecodeError, AttributeError):
            return 0

    def _save_high_score(self) -> None:
        try:
            with open(HIGH_SCORE_FILE, "w", encoding="utf-8") as f:
                json.dump({"high_score": self.high_score}, f)
        except OSError:
            pass

    def _update_high_score(self) -> None:
        if self.score > self.high_score:
            self.high_score = self.score
            self._save_high_score()

    def _load_sounds(self) -> dict[str, Optional[pygame.mixer.Sound]]:
        """Load every effect from assets/sounds (.ogg works on desktop and in
        the browser). Anything missing or unreadable is left silent."""
        names = list(SFX_FILES) + ["caught"]
        if not self.audio_ok:
            return {name: None for name in names}

        sounds: dict[str, Optional[pygame.mixer.Sound]] = {}
        for name, filename in SFX_FILES.items():
            try:
                sounds[name] = pygame.mixer.Sound(find_asset(SOUNDS_DIR, filename))
            except (pygame.error, FileNotFoundError, OSError):
                sounds[name] = None

        # Caught sound: salale.ogg. Try Sound first, then the music player,
        # then fall back to the default death sound.
        try:
            sounds["caught"] = pygame.mixer.Sound(CAUGHT_SOUND_PATH)
        except (pygame.error, FileNotFoundError, OSError):
            sounds["caught"] = None
            try:
                pygame.mixer.music.load(CAUGHT_SOUND_PATH)
                self.caught_via_music = True
            except (pygame.error, FileNotFoundError, OSError):
                sounds["caught"] = sounds.get("death")
        return sounds

    def _save_session(self) -> None:
        """Persist progress so the player can continue later."""
        if self.pacman is None:
            return
        between_levels = (
            self.state == GameState.LEVEL_COMPLETE
            or (self.state == GameState.AD_SCREEN and self.ad_next == "next_level")
        )
        if self.state in (GameState.PLAYING, GameState.PAUSED, GameState.DEV_MENU):
            level, ammo = self.level, self.pacman.ammo
        elif between_levels:
            level, ammo = self.level + 1, STARTING_AMMO  # next level resets ammo anyway
        else:
            return
        try:
            with open(SESSION_FILE, "w", encoding="utf-8") as f:
                json.dump({"score": self.score, "level": level, "lives": self.lives, "ammo": ammo}, f)
        except OSError:
            pass

    def _clear_session(self) -> None:
        try:
            os.remove(SESSION_FILE)
        except OSError:
            pass

    def _has_session(self) -> bool:
        return os.path.exists(SESSION_FILE)

    def _continue_session(self) -> None:
        try:
            with open(SESSION_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.level = min(FINAL_LEVEL, max(1, int(data.get("level", 1))))
            self.score = max(0, int(data.get("score", 0)))
            self.lives = max(1, int(data.get("lives", STARTING_LIVES)))
            ammo = int(data.get("ammo", STARTING_AMMO))
        except (OSError, json.JSONDecodeError, ValueError, AttributeError):
            self._clear_session()
            self.state = GameState.MENU
            return
        self._start_level(reset_progress=True)
        assert self.pacman is not None
        self.pacman.ammo = ammo
        self.state = GameState.PLAYING
        self._clear_session()

    def _play(self, name: str) -> None:
        sound = self.sounds.get(name)
        if sound is not None:
            sound.play()

    def _play_caught(self) -> None:
        """Restart the caught sound from the beginning (never overlaps itself)."""
        if not self.audio_ok:
            return
        max_ms = int(CAUGHT_SOUND_MAX_SECONDS * 1000)
        if self.caught_via_music:
            try:
                pygame.mixer.music.stop()
                pygame.mixer.music.play()
                if max_ms > 0:
                    pygame.mixer.music.fadeout(max_ms)
            except pygame.error:
                pass
            return
        sound = self.sounds.get("caught")
        if sound is not None:
            sound.stop()
            sound.play(maxtime=max_ms)  # maxtime=0 means play the whole file

    # ---- ads ----

    def _show_ad_then(self, next_action: str) -> None:
        """Show the ad screen, then run next_action when the player continues."""
        self.current_ad = self.ads[self.ad_index % len(self.ads)]
        self.ad_index += 1
        self.ad_timer = 0.0
        self.ad_next = next_action
        self.state = GameState.AD_SCREEN

    def _finish_ad(self) -> None:
        action, self.ad_next = self.ad_next, None
        self.current_ad = None
        if action == "next_level":
            self._advance_level()
        elif action == "continue":
            self._continue_session()
        else:
            self.new_game()

    def _request_new_game(self) -> None:
        if AD_SHOW_ON_NEW_GAME:
            self._show_ad_then("new_game")
        else:
            self.new_game()

    def _request_continue(self) -> None:
        if AD_SHOW_ON_NEW_GAME:
            self._show_ad_then("continue")
        else:
            self._continue_session()

    def _request_next_level(self) -> None:
        if AD_SHOW_BETWEEN_LEVELS:
            self._show_ad_then("next_level")
        else:
            self._advance_level()

    # ---- effects ----

    def _burst(self, pos: tuple[int, int], color: tuple[int, int, int], count: int = 12, speed: float = 140) -> None:
        for _ in range(count):
            angle = random.uniform(0, math.tau)
            s = random.uniform(0.3, 1.0) * speed
            self.particles.append(Particle(
                pos[0], pos[1], math.cos(angle) * s, math.sin(angle) * s,
                random.uniform(0.3, 0.6), color, random.uniform(2, 4),
            ))

    def _popup(self, text: str, pos: tuple[int, int], color: tuple[int, int, int] = WHITE) -> None:
        self.popups.append(FloatingText(text, pos[0], pos[1] - 10, color))

    # ---- setup / reset ----

    def new_game(self) -> None:
        self._clear_session()
        self.level = 1
        self.score = 0
        self.lives = STARTING_LIVES
        self._start_level(reset_progress=True)
        self.state = GameState.PLAYING

    def _advance_level(self) -> None:
        self.level += 1
        self._start_level(reset_progress=False)
        self.state = GameState.PLAYING

    def _win(self) -> None:
        self.state = GameState.VICTORY
        self._update_high_score()
        self._clear_session()

    def _ghost_count_for_level(self) -> int:
        return min(MAX_GHOSTS, BASE_GHOST_COUNT + (self.level - 1) // LEVELS_PER_EXTRA_GHOST)

    def _ghost_move_interval_for_level(self) -> float:
        return max(MIN_GHOST_MOVE_INTERVAL,
                   BASE_GHOST_MOVE_INTERVAL - GHOST_INTERVAL_REDUCTION_PER_LEVEL * (self.level - 1))

    def _powerup_count_for_level(self) -> int:
        return min(6, BASE_POWERUP_COUNT + self.level // 2)

    def _start_level(self, reset_progress: bool) -> None:
        dot_target = dots_for_level(self.level)

        self.maze = generate_maze(MAZE_WIDTH, MAZE_HEIGHT)
        clear_room(self.maze, *PAC_SPAWN, radius=1)
        ghost_house = (MAZE_WIDTH // 2, MAZE_HEIGHT // 2)
        clear_room(self.maze, *ghost_house, radius=1)

        protected: set[tuple[int, int]] = set()
        for cx, cy in (PAC_SPAWN, ghost_house):
            for py in range(cy - BLOCK_SAFE_RADIUS, cy + BLOCK_SAFE_RADIUS + 1):
                for px in range(cx - BLOCK_SAFE_RADIUS, cx + BLOCK_SAFE_RADIUS + 1):
                    protected.add((px, py))
        extra_blocks = min(MAX_EXTRA_BLOCKS, EXTRA_BLOCKS_PER_LEVEL * (self.level - 1))
        add_level_blocks(self.maze, extra_blocks, protected, PAC_SPAWN, dot_target)

        thin_dots(self.maze, dot_target)
        self.wall_surface = build_maze_surface(self.maze)

        self.total_dots = count_dots(self.maze)
        self.dots_remaining = self.total_dots

        if reset_progress or self.pacman is None:
            self.pacman = PacMan(*PAC_SPAWN)
        else:
            self.pacman.reset_position(*PAC_SPAWN)
            self.pacman.ammo = STARTING_AMMO

        self.all_sprites.empty()
        self.ghosts.empty()
        self.missiles.empty()
        self.power_ups.empty()
        self.particles.clear()
        self.popups.clear()

        move_interval = self._ghost_move_interval_for_level()
        house_positions = [
            (ghost_house[0], ghost_house[1]),
            (ghost_house[0] - 1, ghost_house[1]),
            (ghost_house[0] + 1, ghost_house[1]),
            (ghost_house[0], ghost_house[1] - 1),
            (ghost_house[0], ghost_house[1] + 1),
            (ghost_house[0] - 1, ghost_house[1] - 1),
            (ghost_house[0] + 1, ghost_house[1] + 1),
        ]
        for i in range(self._ghost_count_for_level()):
            gx, gy = house_positions[i % len(house_positions)]
            ghost = Ghost(gx, gy, GHOST_COLORS[i % len(GHOST_COLORS)], gx, gy, self.ghost_image_path)
            ghost.move_interval = move_interval
            self.ghosts.add(ghost)
            self.all_sprites.add(ghost)

        self._spawn_power_ups(self._powerup_count_for_level())
        self.all_sprites.add(self.pacman)  # added last so Pac-Man draws on top

        self.powerup_spawn_timer = POWERUP_RESPAWN_INTERVAL
        self.death_timer = 0.0
        self.freeze_timer = 0.0

    def _spawn_power_ups(self, count: int) -> None:
        attempts = 0
        while len(self.power_ups) < count and attempts < 200:
            attempts += 1
            x = random.randint(1, MAZE_WIDTH - 2)
            y = random.randint(1, MAZE_HEIGHT - 2)
            if self.maze[y][x] != 2:
                continue
            if any(p.x == x and p.y == y for p in self.power_ups):
                continue
            if self.pacman is not None and (self.pacman.x, self.pacman.y) == (x, y):
                continue
            power_up = PowerUp(x, y, random.choice(list(PowerUpType)))
            self.power_ups.add(power_up)
            self.all_sprites.add(power_up)

    # ---- input ----

    def handle_input(self) -> bool:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self._save_session()
                self._update_high_score()
                return False

            if event.type != pygame.KEYDOWN:
                continue

            if self.state == GameState.MENU:
                if event.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self._request_new_game()
                elif event.key == pygame.K_c and self._has_session():
                    self._request_continue()
                return True

            if self.state == GameState.AD_SCREEN:
                if event.key in (pygame.K_RETURN, pygame.K_SPACE) and self.ad_timer >= AD_MIN_DISPLAY:
                    self._finish_ad()
                return True

            if self.state in (GameState.GAME_OVER, GameState.VICTORY):
                if event.key == pygame.K_r:
                    self._request_new_game()
                return True

            if self.state == GameState.LEVEL_COMPLETE:
                if event.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self._request_next_level()
                return True

            # DEV: ESC opens a confirm prompt for skipping the level (no ad).
            if self.state == GameState.DEV_MENU:
                if event.key in (pygame.K_y, pygame.K_RETURN):
                    if self.level >= FINAL_LEVEL:
                        self._win()  # skipping the last level counts as finishing
                    else:
                        self._advance_level()
                elif event.key in (pygame.K_n, pygame.K_ESCAPE):
                    self.state = GameState.PLAYING
                return True

            if DEV_TOOLS_ENABLED and event.key == pygame.K_ESCAPE and self.state == GameState.PLAYING:  # DEV
                self.state = GameState.DEV_MENU
                return True

            if event.key == pygame.K_p:
                if self.state == GameState.PLAYING:
                    self.state = GameState.PAUSED
                elif self.state == GameState.PAUSED:
                    self.state = GameState.PLAYING
                return True

            if self.state != GameState.PLAYING or self.pacman is None:
                continue

            if event.key == pygame.K_UP:
                self.pacman.next_direction = "UP"
            elif event.key == pygame.K_DOWN:
                self.pacman.next_direction = "DOWN"
            elif event.key == pygame.K_LEFT:
                self.pacman.next_direction = "LEFT"
            elif event.key == pygame.K_RIGHT:
                self.pacman.next_direction = "RIGHT"
            elif event.key == pygame.K_SPACE and self.death_timer <= 0:
                missile = self.pacman.shoot()
                if missile:
                    self.missiles.add(missile)
                    self.all_sprites.add(missile)
                    self._play("shoot")

        return True

    # ---- update ----

    def _hittable_ghost_on(self, tiles: list[tuple[int, int]]) -> Optional[Ghost]:
        if not tiles:
            return None
        tile_set = set(tiles)
        for ghost in self.ghosts:
            if ghost.hittable and (ghost.x, ghost.y) in tile_set:
                return ghost
        return None

    def _hit_ghost(self, ghost: Ghost, missile: Missile) -> None:
        assert self.pacman is not None
        pos = ghost.rect.center
        ghost.die()
        missile.kill()
        points = GHOST_KILL_SCORE * self.pacman.score_multiplier
        self.score += points
        self._play("ghost_kill")
        self._burst(pos, ghost.color, 14, 160)
        self._popup(str(points), pos, CYAN)

    def update(self, dt: float) -> None:
        if self.state == GameState.AD_SCREEN:
            self.ad_timer += dt
            return

        if self.state in (GameState.PLAYING, GameState.LEVEL_COMPLETE,
                          GameState.GAME_OVER, GameState.VICTORY):
            self.particles = [p for p in self.particles if p.update(dt)]
            self.popups = [p for p in self.popups if p.update(dt)]

        if self.state != GameState.PLAYING:
            return
        assert self.pacman is not None

        if self.death_timer > 0:
            self.death_timer -= dt
            if self.death_timer <= 0:
                self._respawn_pacman()
            return

        self.freeze_timer = max(0.0, self.freeze_timer - dt)

        pac_prev = (self.pacman.x, self.pacman.y)
        self.pacman.update(dt, self.maze)

        # Dots.
        if self.maze[self.pacman.y][self.pacman.x] == 2:
            self.maze[self.pacman.y][self.pacman.x] = 0
            self.score += DOT_SCORE * self.pacman.score_multiplier
            self.dots_remaining -= 1
            self._play("dot")

        # Power-ups.
        for power_up in list(self.power_ups):
            if power_up.x == self.pacman.x and power_up.y == self.pacman.y:
                power_up.kill()
                self._play("powerup")
                color = POWERUP_COLORS[power_up.power_type]
                text_color = WHITE if power_up.power_type == PowerUpType.FREEZE else color
                self._burst(power_up.rect.center, color, 10, 120)
                self._popup(POWERUP_NAMES[power_up.power_type], power_up.rect.center, text_color)
                if power_up.power_type == PowerUpType.FREEZE:
                    self.freeze_timer = FREEZE_DURATION
                    for ghost in self.ghosts:
                        ghost.freeze(FREEZE_DURATION)
                else:
                    self.pacman.apply_power_up(power_up.power_type)
                self.score += POWERUP_SCORE * self.pacman.score_multiplier

        for power_up in self.power_ups:
            power_up.update(dt)

        self.powerup_spawn_timer -= dt
        if self.powerup_spawn_timer <= 0:
            self.powerup_spawn_timer = POWERUP_RESPAWN_INTERVAL
            if len(self.power_ups) < self._powerup_count_for_level():
                self._spawn_power_ups(len(self.power_ups) + 1)

        # Missiles: check every tile crossed this frame (no tunnelling).
        for missile in list(self.missiles):
            alive, path = missile.update(dt, self.maze)
            target = self._hittable_ghost_on(path)
            if target is not None:
                self._hit_ghost(target, missile)
            elif not alive:
                self._burst(missile.rect.center, AMBER, 5, 80)
                missile.kill()

        for ghost in self.ghosts:
            ghost.update(dt, self.maze, self.pacman)

        # Second pass: a ghost may have stepped onto a missile's tile.
        for missile in list(self.missiles):
            target = self._hittable_ghost_on([(missile.x, missile.y)])
            if target is not None:
                self._hit_ghost(target, missile)

        # Pac-Man/ghost collisions (same tile, or swapped tiles this frame).
        if not self.pacman.protected:
            pac_now = (self.pacman.x, self.pacman.y)
            for ghost in self.ghosts:
                if not ghost.hittable:
                    continue
                same_tile = (ghost.x, ghost.y) == pac_now
                swapped = (
                    ghost.moved_this_frame
                    and (ghost.x, ghost.y) == pac_prev
                    and (ghost.prev_x, ghost.prev_y) == pac_now
                )
                if same_tile or swapped:
                    self._lose_life()
                    break

        if self.state == GameState.PLAYING and self.dots_remaining <= 0:
            if self.level >= FINAL_LEVEL:
                self._win()
            else:
                self.state = GameState.LEVEL_COMPLETE
                self._update_high_score()

    def _lose_life(self) -> None:
        assert self.pacman is not None
        self.lives -= 1
        self._play_caught()
        self._burst(self.pacman.rect.center, YELLOW, 20, 180)
        self.all_sprites.remove(self.pacman)  # hide Pac-Man while "dead"
        if self.lives <= 0:
            self.state = GameState.GAME_OVER
            self._update_high_score()
            self._clear_session()
        else:
            self.death_timer = DEATH_DELAY

    def _respawn_pacman(self) -> None:
        assert self.pacman is not None
        self.pacman.reset_position(*PAC_SPAWN)
        self.all_sprites.add(self.pacman)

    # ---- draw ----

    def draw(self) -> None:
        self.screen.fill(BG)

        if self.state == GameState.MENU:
            self._draw_menu()
            pygame.display.flip()
            return

        if self.state == GameState.AD_SCREEN:
            self._draw_ad_screen()
            pygame.display.flip()
            return

        assert self.pacman is not None
        if self.wall_surface is not None:
            self.screen.blit(self.wall_surface, (0, HUD_HEIGHT))

        for y in range(MAZE_HEIGHT):
            row = self.maze[y]
            for x in range(MAZE_WIDTH):
                if row[x] == 2:
                    draw_dot(self.screen, *tile_center(x, y))

        # Missile trails: small fading squares.
        for missile in self.missiles:
            n = len(missile.trail)
            for i, (tx, ty) in enumerate(missile.trail):
                s = 1 + int(3 * (i + 1) / (n + 1))
                cx, cy = tile_center(tx, ty)
                pygame.draw.rect(self.screen, AMBER, (cx - s // 2, cy - s // 2, s, s))

        self.all_sprites.draw(self.screen)

        for p in self.particles:
            p.draw(self.screen)
        for t in self.popups:
            t.draw(self.screen)

        self._draw_hud()
        self._draw_effects()

        if self.state == GameState.PAUSED:
            self._draw_overlay("PAUSED", "PRESS P TO RESUME", color=YELLOW)
        elif self.state == GameState.LEVEL_COMPLETE:
            self._draw_overlay(f"LEVEL {self.level} CLEAR", "PRESS ENTER FOR NEXT LEVEL",
                               f"SCORE {self.score:,}", YELLOW)
        elif self.state == GameState.GAME_OVER:
            self._draw_overlay("GAME  OVER", "PRESS R TO RESTART",
                               f"SCORE {self.score:,}    BEST {self.high_score:,}", RED)
        elif self.state == GameState.VICTORY:
            self._draw_overlay("YOU WIN!", "PRESS R TO PLAY AGAIN",
                               f"ALL {FINAL_LEVEL} LEVELS CLEARED   SCORE {self.score:,}", YELLOW)
        elif self.state == GameState.DEV_MENU:  # DEV
            self._draw_overlay("DEV TOOLS", "Y: SKIP LEVEL    N / ESC: CANCEL", color=ORANGE)

        pygame.display.flip()

    def _draw_stat(self, x: int, label: str, value: str, color: tuple[int, int, int] = WHITE) -> None:
        self.screen.blit(get_font(13, True).render(label, True, RED), (x, 8))
        self.screen.blit(get_font(22, True).render(value, True, color), (x, 24))

    def _draw_hud(self) -> None:
        assert self.pacman is not None
        pygame.draw.rect(self.screen, BG, (0, 0, WINDOW_WIDTH, HUD_HEIGHT))
        pygame.draw.line(self.screen, WALL_BLUE, (0, HUD_HEIGHT - 2), (WINDOW_WIDTH, HUD_HEIGHT - 2), 2)

        self._draw_stat(16, "SCORE", f"{self.score:,}")
        self._draw_stat(150, "HIGH SCORE", f"{self.high_score:,}")
        self._draw_stat(300, "LEVEL", f"{self.level}/{FINAL_LEVEL}")

        self.screen.blit(get_font(13, True).render("LIVES", True, RED), (380, 8))
        shown = min(self.lives, 5)
        for i in range(shown):
            draw_pacman_shape(self.screen, (389 + i * 20, 37), 7, YELLOW, 180, 50)
        if self.lives > shown:
            extra = get_font(14, True).render(f"+{self.lives - shown}", True, YELLOW)
            self.screen.blit(extra, (380 + shown * 20, 29))

        ammo = "INF" if self.pacman.ammo < 0 else str(self.pacman.ammo)
        self._draw_stat(510, "AMMO", ammo, RED if self.pacman.ammo == 0 else WHITE)

        bar_x, bar_w = 590, WINDOW_WIDTH - 590 - 16
        label = f"DOTS {self.total_dots - self.dots_remaining}/{self.total_dots}"
        self.screen.blit(get_font(13, True).render(label, True, RED), (bar_x, 8))
        pygame.draw.rect(self.screen, TEXT_DIM, (bar_x, 31, bar_w, 10), 1)
        progress = 1 - self.dots_remaining / self.total_dots if self.total_dots else 1
        inner = int((bar_w - 4) * progress)
        if inner > 0:
            pygame.draw.rect(self.screen, YELLOW, (bar_x + 2, 33, inner, 6))

    def _draw_effects(self) -> None:
        """Active timers as a single plain text line along the bottom edge."""
        assert self.pacman is not None
        parts: list[tuple[str, tuple[int, int, int]]] = []
        if self.pacman.invincible:
            parts.append((f"INVINCIBLE {self.pacman.invincible_timer:0.1f}", WHITE))
        if self.pacman.speed_boost:
            parts.append((f"SPEED {self.pacman.speed_boost_timer:0.1f}", CYAN))
        if self.freeze_timer > 0:
            parts.append((f"FREEZE {self.freeze_timer:0.1f}", (120, 140, 255)))
        if not parts:
            return

        font = get_font(14, True)
        surfaces = [font.render(text, True, color) for text, color in parts]
        gap = 24
        total = sum(s.get_width() for s in surfaces) + gap * (len(surfaces) - 1)
        x = (WINDOW_WIDTH - total) // 2
        y = WINDOW_HEIGHT - TILE_SIZE // 2 - surfaces[0].get_height() // 2
        pygame.draw.rect(self.screen, BG, (x - 8, y - 2, total + 16, surfaces[0].get_height() + 4))
        for s in surfaces:
            self.screen.blit(s, (x, y))
            x += s.get_width() + gap

    def _draw_overlay(self, title: str, subtitle: str, detail: str = "",
                      color: tuple[int, int, int] = YELLOW) -> None:
        dim = pygame.Surface((WINDOW_WIDTH, WINDOW_HEIGHT), pygame.SRCALPHA)
        dim.fill((0, 0, 0, 180))
        self.screen.blit(dim, (0, 0))

        cx, cy = WINDOW_WIDTH // 2, WINDOW_HEIGHT // 2
        t = get_font(46, True).render(title, True, color)
        self.screen.blit(t, t.get_rect(center=(cx, cy - 40)))
        y = cy + 15
        if detail:
            d = get_font(20, True).render(detail, True, WHITE)
            self.screen.blit(d, d.get_rect(center=(cx, y)))
            y += 36
        s = get_font(16, True).render(subtitle, True, TEXT_DIM)
        self.screen.blit(s, s.get_rect(center=(cx, y)))

    def _draw_ad_screen(self) -> None:
        ad = self.current_ad
        if ad is None:
            return
        cx = WINDOW_WIDTH // 2

        tag = get_font(14, True).render("ADVERTISEMENT", True, TEXT_DIM)
        self.screen.blit(tag, tag.get_rect(center=(cx, 50)))

        # Double-line arcade border.
        box = pygame.Rect(80, 100, WINDOW_WIDTH - 160, 400)
        pygame.draw.rect(self.screen, WALL_BLUE, box, 3)
        pygame.draw.rect(self.screen, WALL_BLUE, box.inflate(-12, -12), 1)

        sponsor = get_font(16, True).render(ad.sponsor.upper(), True, RED)
        self.screen.blit(sponsor, sponsor.get_rect(center=(cx, box.top + 45)))

        text_width = box.width - 80
        y = box.top + 110
        headline_font = get_font(34, True)
        for line in wrap_text(ad.headline.upper(), headline_font, text_width)[:3]:
            surf = headline_font.render(line, True, ad.color)
            self.screen.blit(surf, surf.get_rect(center=(cx, y)))
            y += 44

        y += 16
        body_font = get_font(18)
        for line in wrap_text(ad.message, body_font, text_width):
            if y > box.bottom - 30:
                break
            surf = body_font.render(line, True, WHITE)
            self.screen.blit(surf, surf.get_rect(center=(cx, y)))
            y += 26

        # Countdown, then a blinking prompt.
        remaining = AD_MIN_DISPLAY - self.ad_timer
        prompt_y = box.bottom + 50
        if remaining > 0:
            wait = get_font(16, True).render(f"CONTINUE IN {math.ceil(remaining)}", True, TEXT_DIM)
            self.screen.blit(wait, wait.get_rect(center=(cx, prompt_y)))
            bar_w = 240
            bar = pygame.Rect(cx - bar_w // 2, prompt_y + 18, bar_w, 8)
            pygame.draw.rect(self.screen, TEXT_DIM, bar, 1)
            fill = int((bar_w - 4) * min(1.0, self.ad_timer / AD_MIN_DISPLAY))
            if fill > 0:
                pygame.draw.rect(self.screen, YELLOW, (bar.x + 2, bar.y + 2, fill, 4))
        elif int(self.time * 2) % 2 == 0:
            go = get_font(20, True).render("PRESS ENTER TO CONTINUE", True, WHITE)
            self.screen.blit(go, go.get_rect(center=(cx, prompt_y)))

        if self.ad_next == "next_level":
            nxt = f"NEXT: LEVEL {self.level + 1}/{FINAL_LEVEL}"
        else:
            nxt = "GET READY"
        n = get_font(14, True).render(nxt, True, YELLOW)
        self.screen.blit(n, n.get_rect(center=(cx, WINDOW_HEIGHT - 40)))

    def _draw_menu(self) -> None:
        cx = WINDOW_WIDTH // 2

        title = get_font(80, True).render("PAC-MAN", True, YELLOW)
        self.screen.blit(title, title.get_rect(center=(cx, 150)))
        sub = get_font(18, True).render("AVOID THE KASONGOLETTES GHOSTS", True, WHITE)
        self.screen.blit(sub, sub.get_rect(center=(cx, 215)))

        # Arcade-style hard blink rather than a smooth pulse.
        if int(self.time * 2) % 2 == 0:
            prompt = get_font(20, True).render("PRESS ENTER TO START", True, WHITE)
            self.screen.blit(prompt, prompt.get_rect(center=(cx, 300)))
        if self._has_session():
            cont = get_font(16, True).render("PRESS C TO CONTINUE SAVED GAME", True, CYAN)
            self.screen.blit(cont, cont.get_rect(center=(cx, 335)))

        controls = "ARROWS MOVE   SPACE SHOOT   P PAUSE"
        if DEV_TOOLS_ENABLED:  # DEV
            controls += "   ESC DEV"
        ctrl = get_font(14, True).render(controls, True, TEXT_DIM)
        self.screen.blit(ctrl, ctrl.get_rect(center=(cx, 385)))

        # Attract-mode chase: ghosts hunting Pac-Man along a row of dots.
        lane_y = 480
        span = WINDOW_WIDTH + 320
        pac_x = int((self.time * 150) % span) - 60
        for dx in range(15, WINDOW_WIDTH, 30):
            if dx > pac_x:
                draw_dot(self.screen, dx, lane_y)
        gap = 6 + 44 * abs(math.sin(self.time * 14))
        draw_pacman_shape(self.screen, (pac_x, lane_y), 13, YELLOW, 0, gap)
        photo = load_ghost_image(self.ghost_image_path, GHOST_SIZE)
        for i, color in enumerate(GHOST_COLORS[:4]):
            gx = pac_x - 60 - i * 38
            if photo is not None:
                self.screen.blit(photo, photo.get_rect(center=(gx, lane_y)))
            else:
                draw_ghost_shape(self.screen, gx, lane_y, GHOST_SIZE, color, (1, 0), self.time + i)

        hs_label = get_font(14, True).render("HIGH SCORE", True, RED)
        hs_value = get_font(20, True).render(f"{self.high_score:,}", True, WHITE)
        self.screen.blit(hs_label, hs_label.get_rect(center=(cx, 570)))
        self.screen.blit(hs_value, hs_value.get_rect(center=(cx, 595)))

    # ---- main loop ----

    async def run(self) -> None:
        """Async so the browser (pygbag) gets control back every frame.
        On desktop it behaves exactly like a normal loop."""
        running = True
        while running:
            dt = min(self.clock.tick(FPS) / 1000.0, MAX_FRAME_DT)
            self.time += dt
            running = self.handle_input()
            self.update(dt)
            self.draw()
            await asyncio.sleep(0)  # hand control back to the browser each frame
        pygame.quit()


if __name__ == "__main__":
    asyncio.run(Game().run())