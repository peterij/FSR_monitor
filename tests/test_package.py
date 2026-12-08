"""Smoke test: the package is installed and importable."""

import importlib.metadata

import fsr_monitor


def test_package_imports() -> None:
    assert fsr_monitor.__name__ == "fsr_monitor"


def test_version_is_readable() -> None:
    assert importlib.metadata.version("fsr-monitor") == "0.1.0"
