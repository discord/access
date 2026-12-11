"""Load-time checks on the hook implementations plugins register."""

from collections.abc import Callable
from types import ModuleType

import pluggy
import pytest

from api.plugins import app_group_lifecycle, conditional_access, metrics_reporter, notifications
from api.plugins._async_dispatch import verify_known_hooks
from api.plugins.metrics_reporter import MetricsReporterPluginSpec, hookimpl, metrics_reporter_plugin_name


def _metrics_manager_with(plugin: object) -> pluggy.PluginManager:
    pm = pluggy.PluginManager(metrics_reporter_plugin_name)
    pm.add_hookspecs(MetricsReporterPluginSpec)
    pm.register(plugin, name="stale_reporter")
    return pm


def test_verify_known_hooks_rejects_an_undefined_hook() -> None:
    class StalePlugin:
        @hookimpl
        async def record_counter(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
            pass

        @hookimpl
        async def record_gauge(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
            pass

        @hookimpl
        async def flush(self) -> None:
            pass

    with pytest.raises(RuntimeError, match=r"stale_reporter\.flush; stale_reporter\.record_gauge\."):
        verify_known_hooks(_metrics_manager_with(StalePlugin()))


def test_verify_known_hooks_allows_an_optional_hook() -> None:
    class VersionTolerantPlugin:
        @hookimpl
        async def record_counter(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
            pass

        @hookimpl(optionalhook=True)
        async def record_gauge(self, metric_name: str, value: float, tags: dict[str, str] | None) -> None:
            pass

    verify_known_hooks(_metrics_manager_with(VersionTolerantPlugin()))


@pytest.mark.parametrize(
    ("module", "get_hook", "cache_attr", "plugin_name"),
    [
        (
            app_group_lifecycle,
            app_group_lifecycle.get_app_group_lifecycle_hook,
            "_cached_app_group_lifecycle_hook",
            app_group_lifecycle.app_group_lifecycle_plugin_name,
        ),
        (
            conditional_access,
            conditional_access.get_conditional_access_hook,
            "_cached_conditional_access_hook",
            conditional_access.conditional_access_plugin_name,
        ),
        (
            metrics_reporter,
            metrics_reporter.get_metrics_reporter_hook,
            "_cached_metrics_reporter_hook",
            metrics_reporter.metrics_reporter_plugin_name,
        ),
        (
            notifications,
            notifications.get_notification_hook,
            "_cached_notification_hook",
            notifications.notification_plugin_name,
        ),
    ],
    ids=["app_group_lifecycle", "conditional_access", "metrics_reporter", "notifications"],
)
def test_loader_rejects_a_plugin_implementing_an_undefined_hook(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    get_hook: Callable[[], pluggy.HookRelay],
    cache_attr: str,
    plugin_name: str,
) -> None:
    class StalePlugin:
        @pluggy.HookimplMarker(plugin_name)
        async def removed_hook(self) -> None:
            pass

    def load_stale_plugin(pm: pluggy.PluginManager, group: str, name: str | None = None) -> int:
        pm.register(StalePlugin(), name="stale")
        return 1

    monkeypatch.setattr(module, cache_attr, None)
    monkeypatch.setattr(pluggy.PluginManager, "load_setuptools_entrypoints", load_stale_plugin)

    with pytest.raises(RuntimeError, match=r"stale\.removed_hook"):
        get_hook()
    assert getattr(module, cache_attr) is None
