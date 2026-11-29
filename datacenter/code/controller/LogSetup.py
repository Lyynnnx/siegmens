"""Shared logger configuration and level-guarded logging for controller components.

Components accept a ``LogTarget``: an existing logger (used as-is, so the
application controls level and format), a text stream, or ``None`` for stderr.
For a stream or ``None``, ``configure_logger`` builds a private logger that is
not registered with the logging manager and never propagates to the root
logger. A ``None`` target binds ``sys.stderr`` when that logger is created.

Both functions are thread-safe: ``log_if_enabled`` keeps no state, and logging
handlers lock around each emitted record.
"""

import logging
from typing import Any, TextIO, TypeAlias

LoggerLike: TypeAlias = logging.Logger | logging.LoggerAdapter
LogTarget: TypeAlias = LoggerLike | TextIO | None


def configure_logger(
    target: LogTarget,
    name: str,
    level: int = logging.INFO,
    fmt: str = "%(message)s",
) -> LoggerLike:
    """Return a logger for ``target``.

    Args:
        target: An existing ``Logger``/``LoggerAdapter`` (used as-is), a text
            stream, or ``None`` (stderr).
        name: Name of the private logger created for a stream or ``None``.
        level: Level of the private logger.
        fmt: Format of the private logger's handler.

    Returns:
        The supplied logger, or a private non-propagating logger writing to
        ``target``.
    """
    if isinstance(target, (logging.Logger, logging.LoggerAdapter)):
        return target
    # Not registered with the logging manager, so it never propagates to root.
    logger = logging.Logger(name, level=level)
    handler = logging.StreamHandler(target)
    handler.setFormatter(logging.Formatter(fmt))
    logger.addHandler(handler)
    return logger


def log_if_enabled(
    logger: LoggerLike | None,
    level: int,
    msg: str,
    *args: object,
    **kwargs: Any,
) -> None:
    """Log only if ``logger`` exists and accepts ``level``.

    ``logger`` may be ``None``, which makes this a no-op. Pass ``msg`` and
    ``args`` unformatted: logging %-formats them only when a handler emits the
    record.
    """
    if logger is not None and logger.isEnabledFor(level):
        logger.log(level, msg, *args, **kwargs)
# CODE-SIGNATURE v1 alg=RSA-PSS(MGF1-SHA512,salt=max)/SHA-512 key=d121a11cffdf03a40cbaf3d8aff5164e sha512=637e332292d99cc51a1da69c96b109ef30a30735dafdd6dc36782e105395994eb78a2e2b5b6b4fe60075d73886a91ab3e8aa189de2a98a00f2697ec42329fcf3 sig=JC2Ddh4SJvCkVog45oMP6wIwBHMIYfd3b3DmHleE79Vgh2rQmY3tyUgh81OHYLnDB5UwVF+mZXTPOk/CIOj/XHHQ4/acWlksIE/Swgs5XjLyL9fU3/0f8viclB+B5QDCp0E7lowvDvJCL6NCvxF362d2XGLUiIzLHkszGosqDxHSYUKaShVmh/4+rhLktFN3lP1Y7b5KllKqqo6AusGdY6BTqOzaBFvdRnu58LefJEaOXTVSRn5k23uJa4LEZkdp/mMPETK3LCFHsS5rH+7Kqqqn7LMn02U68QhUwwu7pSExsWEIaWpJ2rZaKSUqGtRnKZ7ysHnILAP8OnccWR3aPfoivX5IGOSZUV6svARwXRE4s4g2XPYUZVhgfquCqcw3KPKMn6VvyVizdLzv6l8JFUp3/OEk0XvKChsc7Jy7VIIqEYgMRoWURxO3bZnsMK1NWkKXuT3BILem2ZYLnnVbf9QN2Ad5EaU5iJDiuztIdxfUhkljqO/i1mXbuBW7Fkh0/IxWS4JTDsTWboyl7SFi37SoerLZVgum0H+Af1EHiezfwM5hKJagAjr4vY++/J68BcKlY0ADcVlzkU0AMSzEFf/Xd5BtRjWW/5SFDjNLQOcZg1t6C03A32wIFyn3o1SpPeSYD9DJoci0WspjAC34AD30quhkNMaYUmxmv6GbPoyfcoJczSuAis+7psdOIIQIo7H5o/48nAkXmV8lIWgnh8P5pVd9vdmRgPsslqtrHge4RGi5qchfW0lCDIQX1qhvpIONEtq0HIbbr2yS66i0ziAaZwj3ru/cg4VMXlaGPMhIAly57z/9QP/XYKPER5SWBDJcS9SFdtMf1vdXGSy5smjvQfgb7UTBwFKMMmGmxSwtwNsAxrXYWglxxZyi7js8CwWrh7g/2eST2Xx8fBzfu90LyltXytxwaLC16toF630OZLE3754Gqt6oEH0uIZyQDXtj8ycRoRp38+v/hjlxkQZO7+I2pkaRQLJ96hW1VEh81fg+i7WbZqECwsgDHf/FOP/ziVr0VrZqrf7I2/02xLGDUFsfmOYEpcoGz6yMGdoLz15XM15rVQCu4fS8k5W7bcQCbjMtxgSLw0ZRYQrCkciMpGxGgwsWT8REkXEWH8UbWBQZ4BSOxsoUieDuLfDXrcsS9OJZFqX4GlW8FEL+O4cCaWyCWOthfYkdPeOnfpXWdeJlbmlGKeVLGoSxYnpjQFFuayHRZvMTtNQBEyahcLHkr5hCfeTZRd7lMTOwIS4itZTlDAZPYTILXPfMtGnqfuM1gOMTwBL7W6fB91WIdJYqXb9Zash4ppZasdpt9ybK1l3lAC+BdawSL0+bR145XJ7FyMUFqfMgb6Prtn6Hew==
