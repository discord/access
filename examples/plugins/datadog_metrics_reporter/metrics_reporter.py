import logging
import os
from typing import Any

import pluggy

metrics_reporter_hookimpl = pluggy.HookimplMarker("access_metrics_reporter")

logger = logging.getLogger(__name__)

_datadog_client = None


def _init_datadog() -> Any:
    global _datadog_client

    if _datadog_client is not None:
        return _datadog_client

    try:
        import datadog

        statsd_host_ip = os.environ.get("STATSD_HOST_IP")
        env = os.environ.get("ENV", "development")

        statsd_host = statsd_host_ip if statsd_host_ip else os.environ.get("DD_AGENT_HOST", "127.0.0.1")
        statsd_port = int(os.environ.get("DD_DOGSTATSD_PORT", "8125"))

        # Determine environment tag
        env_tag = "prd" if env == "production" else "stg" if env == "staging" else "dev"

        datadog.initialize(
            statsd_host=statsd_host,
            statsd_port=statsd_port,
            statsd_namespace="access",
        )

        datadog.statsd.constant_tags = ["service:access", f"env:{env_tag}"]

        _datadog_client = datadog.statsd
        logger.info("Datadog initialized for metrics - host: %s:%s, env: %s", statsd_host, statsd_port, env_tag)

    except ImportError:
        logger.debug("Datadog package not available, metrics disabled")
        _datadog_client = None
    except Exception as e:  # noqa: BLE001 - metrics are optional; Access runs without them
        logger.warning("Failed to initialize Datadog: %s", e)
        _datadog_client = None

    return _datadog_client


class DatadogMetricsReporter:
    """Datadog implementation of the metrics reporter plugin.

    DogStatsD sends over UDP without waiting for a reply, so each hook sends its data
    point directly.
    """

    def __init__(self) -> None:
        self.client = _init_datadog()

    @staticmethod
    def _format_tags(tags: dict[str, str] | None) -> list[str]:
        """Convert a tag dict to DogStatsD's ``key:value`` list."""
        return [f"{k}:{v}" for k, v in (tags or {}).items()]

    @metrics_reporter_hookimpl
    async def record_counter(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
        if self.client:
            self.client.increment(metric_name, value=value, tags=self._format_tags(tags))

    @metrics_reporter_hookimpl
    async def record_histogram(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
        if self.client:
            self.client.histogram(metric_name, value=value, tags=self._format_tags(tags))


# Plugin registration
datadog_metrics_plugin = DatadogMetricsReporter()
