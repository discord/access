"""Tests for the Datadog metrics reporter plugin."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pluggy
import pytest

from api.plugins._async_dispatch import run_hooks_to_completion, verify_async_impls, verify_known_hooks
from api.plugins.metrics_reporter import (
    _ASYNC_HOOKS,
    MetricsReporterPluginSpec,
    metrics_reporter_plugin_name,
)

_PLUGIN_PATH = Path(__file__).with_name("metrics_reporter.py")


def _load_plugin(monkeypatch: pytest.MonkeyPatch) -> tuple[ModuleType, MagicMock]:
    """Import a fresh copy of the plugin with the `datadog` package stubbed.

    The plugin builds its DogStatsD client at import time, so each test imports it
    anew. Returns the module and the stub client its hooks send to.
    """
    datadog = MagicMock()
    monkeypatch.setitem(sys.modules, "datadog", datadog)
    spec = importlib.util.spec_from_file_location("datadog_metrics_reporter_under_test", _PLUGIN_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, datadog.statsd


def _manager_with(plugin: object) -> pluggy.PluginManager:
    pm = pluggy.PluginManager(metrics_reporter_plugin_name)
    pm.add_hookspecs(MetricsReporterPluginSpec)
    pm.register(plugin)
    return pm


def test_plugin_matches_the_hookspec(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every hookimpl names a hook Access defines, takes only its parameters, and is async."""
    module, _ = _load_plugin(monkeypatch)

    pm = _manager_with(module.datadog_metrics_plugin)

    verify_known_hooks(pm)
    verify_async_impls(pm, _ASYNC_HOOKS)


async def test_hooks_send_to_dogstatsd(monkeypatch: pytest.MonkeyPatch) -> None:
    module, statsd = _load_plugin(monkeypatch)
    hook = _manager_with(module.datadog_metrics_plugin).hook

    await run_hooks_to_completion(
        hook.record_counter(metric_name="requests", value=1, tags={"method": "GET"}), context="test"
    )
    await run_hooks_to_completion(
        hook.record_histogram(metric_name="request.duration", value=12.5, tags=None), context="test"
    )

    statsd.increment.assert_called_once_with("requests", value=1, tags=["method:GET"])
    statsd.histogram.assert_called_once_with("request.duration", value=12.5, tags=[])
