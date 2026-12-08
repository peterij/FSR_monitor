import pytest

from fsr_monitor.main import parse_args


def test_fake_flag() -> None:
    assert parse_args(["--fake"]).fake is True


def test_without_fake_stops_until_the_real_device_exists() -> None:
    with pytest.raises(SystemExit):
        parse_args([])


def test_hidden_exit_after_option() -> None:
    assert parse_args(["--fake", "--exit-after", "3"]).exit_after == 3.0
