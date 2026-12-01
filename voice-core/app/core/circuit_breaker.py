import time
import logging

logger = logging.getLogger("voice_core.circuit_breaker")


class CircuitBreaker:
    def __init__(self, name: str, failure_threshold: int = 3, reset_timeout_sec: float = 30.0):
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout_sec = reset_timeout_sec
        self.failure_count = 0
        self.state = "CLOSED"  # CLOSED, OPEN, HALF_OPEN
        self.last_failure_time = 0.0

    def can_attempt(self) -> bool:
        now = time.time()
        if self.state == "OPEN":
            if now - self.last_failure_time >= self.reset_timeout_sec:
                self.state = "HALF_OPEN"
                logger.info(f"CircuitBreaker [{self.name}] transitioned to HALF_OPEN (probing)")
                return True
            return False
        return True

    def record_success(self):
        if self.state in ("HALF_OPEN", "OPEN"):
            logger.info(f"CircuitBreaker [{self.name}] reset to CLOSED after successful probe")
        self.state = "CLOSED"
        self.failure_count = 0

    def record_failure(self):
        self.failure_count += 1
        self.last_failure_time = time.time()
        if self.state == "HALF_OPEN" or self.failure_count >= self.failure_threshold:
            self.state = "OPEN"
            logger.warning(
                f"CircuitBreaker [{self.name}] TRIPPED to OPEN ({self.failure_count} failures). "
                f"Cooling down for {self.reset_timeout_sec}s."
            )

