"""Bounce pad element (placeholder implementation)."""

from scripts.environment.elements.elements import Element


class BouncePad(Element):
    """Element that launches the player; drawing is not implemented yet."""

    def __init__(self, default_zooms, x, y, size):
        """Create a bounce pad at `(x, y)` of the given `size`."""
        super().__init__(x, y, x, y + size / 2, size / 4, True, False, default_zooms)

    def get_hitbox_surface(self, zoom):
        """Not implemented yet."""
        pass

    def draw(self, zoom):
        """Not implemented yet."""
        pass
