class VmLocationConflict(RuntimeError):
    """The operation must run on the host which owns the migrated guest."""
