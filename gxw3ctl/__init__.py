"""gxw3ctl - control GX Works3 through its Open Interface COM API."""
from .api import GxWorks3, Project
from .errors import Gx3Error
from .host import GxError, Host, HostError, HostUnreachable

__all__ = ["GxWorks3", "Project", "Host", "HostError", "HostUnreachable", "GxError",
           "Gx3Error"]
__version__ = "0.3.1"
