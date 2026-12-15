"""Send the app's own log lines to stderr (M9 plan, Task 3).

uvicorn configures only its own loggers. Without a handler, Python prints only WARNING and
above, so the `support` loggers' INFO lines (cap hits, the proxy diagnostic) never
reached Render's logs. No app log line holds an address, a token or a message's text.
"""

import logging
import sys
from typing import TextIO

HANDLER_NAME = "support-stderr"


def send_app_logs_to_stderr(stream: TextIO | None = None) -> None:
    """Idempotent: a second call adds nothing."""
    logger = logging.getLogger("support")
    if any(h.get_name() == HANDLER_NAME for h in logger.handlers):
        return
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.set_name(HANDLER_NAME)
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
