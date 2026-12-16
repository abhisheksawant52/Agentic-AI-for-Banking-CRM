"""Data layer: synthetic bank generator and the read-only, RM-scoped repository."""
from .generator import generate
from .repository import Repository

__all__ = ["generate", "Repository"]
