import logging
from contextvars import ContextVar

turn_id: ContextVar[str] = ContextVar("turn_id", default="-")


class _TurnIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.turn_id = turn_id.get()
        return True


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.addFilter(_TurnIdFilter())
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(turn_id)s] %(name)s: %(message)s")
    )
    logging.basicConfig(level=level, handlers=[handler], force=True)
