"""Configuration routes now live in catalog; no legacy seed/write endpoint."""
from .catalog import router, Channel as ChannelIn, Branch as BranchIn
