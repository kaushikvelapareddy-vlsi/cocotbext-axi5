"""
Debug-tracing flag for the cocotbext-axi5 models.

Detailed per-transaction tracing is emitted via ``logging.debug`` and is gated
two ways:

* the ``COCOTBEXT_AXI5_DEBUG`` environment variable (set it to ``1``/``true``/
  ``on``/``yes`` to enable), or
* the ``debug=`` constructor argument of :class:`Axi5Master` / :class:`Axi5Ram`
  (``debug=True`` forces it on, ``debug=False`` forces it off, ``debug=None``
  follows the environment variable).

When enabled, the model raises its own logger to ``DEBUG`` so the traces appear
regardless of the global cocotb log level.
"""

import os

#: Environment variable that turns the debug traces on when no explicit
#: ``debug=`` argument is given.
DEBUG_ENV = "COCOTBEXT_AXI5_DEBUG"

_TRUE = ("1", "true", "yes", "on")


def debug_enabled():
    """Return ``True`` if the ``COCOTBEXT_AXI5_DEBUG`` env var requests tracing."""
    return os.getenv(DEBUG_ENV, "").strip().lower() in _TRUE
