import logging

import pluggy

from api.plugins._async_dispatch import verify_async_impls, verify_known_hooks

metrics_reporter_plugin_name = "access_metrics_reporter"
hookspec = pluggy.HookspecMarker(metrics_reporter_plugin_name)
hookimpl = pluggy.HookimplMarker(metrics_reporter_plugin_name)

_cached_metrics_reporter_hook: pluggy.HookRelay | None = None

# Awaited metric hooks: implementations must be `async def`.
_ASYNC_HOOKS = ("record_counter", "record_histogram")

logger = logging.getLogger(__name__)


class MetricsReporterPluginSpec:
    """Metrics reporter hook specifications.

    Access emits counters and histograms only. Each hook fires once per data point,
    after the work it measures has finished, so an implementation that does network
    I/O should batch or buffer on its own side rather than block the caller.
    """

    @hookspec
    async def record_counter(
        self,
        metric_name: str,
        value: float,
        tags: dict[str, str] | None,
    ) -> None:
        """
        Add ``value`` to a counter.

        Args:
            metric_name: The metric name
            value: The value to add
            tags: Tags for the metric, or None for no tags
        """

    @hookspec
    async def record_histogram(
        self,
        metric_name: str,
        value: float,
        tags: dict[str, str] | None,
    ) -> None:
        """
        Record a value in a histogram or distribution.

        Args:
            metric_name: The metric name
            value: The value to record
            tags: Tags for the metric, or None for no tags
        """


def get_metrics_reporter_hook() -> pluggy.HookRelay:
    global _cached_metrics_reporter_hook

    if _cached_metrics_reporter_hook is not None:
        return _cached_metrics_reporter_hook

    pm = pluggy.PluginManager(metrics_reporter_plugin_name)
    pm.add_hookspecs(MetricsReporterPluginSpec)

    count = pm.load_setuptools_entrypoints(metrics_reporter_plugin_name)
    logger.debug("Count of loaded metrics reporter plugins: %s", count)
    verify_known_hooks(pm)
    verify_async_impls(pm, _ASYNC_HOOKS)
    _cached_metrics_reporter_hook = pm.hook

    return _cached_metrics_reporter_hook
