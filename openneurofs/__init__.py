"""An fsspec filesystem for OpenNeuro snapshots."""
from ._fs import OpenNeuroFileSystem
from ._graphql import OpenNeuroError

try:
    from ._version import __version__
except ImportError:  # not built/installed via versioningit
    __version__ = "0+unknown"

__all__ = ["OpenNeuroFileSystem", "OpenNeuroError", "__version__"]
