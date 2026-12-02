"""Read-only diagnostics for embedded task environments."""


def require_diagnostics(config, *, captures=False):
    """Prevent diagnostic tooling from entering the live production path."""
    if config.app_environment == "production" and not config.diagnostics_enabled:
        raise RuntimeError("Diagnostics are disabled in production; set DIAGNOSTICS_ENABLED=true for an explicit run")
    if captures and not config.diagnostic_captures_enabled:
        raise RuntimeError("Diagnostic captures are disabled; set DIAGNOSTIC_CAPTURES_ENABLED=true")
