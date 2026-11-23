class ProviderUnavailable(Exception):
    """Raised when a speech provider is not configured, missing API keys, or unavailable."""
    pass


class AllProvidersUnavailable(Exception):
    """Raised when all candidate providers in the fallback chain have been exhausted."""
    pass

