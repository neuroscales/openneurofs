"""An fsspec filesystem for OpenNeuro snapshots."""
from ._fs import OpenNeuroFileSystem
from ._graphql import OpenNeuroError

__all__ = ["OpenNeuroFileSystem", "OpenNeuroError"]
