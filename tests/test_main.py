import pytest

from fsr_monitor.main import parse_args


def test_fake_flag() -> None:
    assert parse_args(["--fake"]).fake is True
    assert parse_args([]).fake is False


def test_unknown_option_is_refused() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--fast"])


def test_hidden_exit_after_option() -> None:
    assert parse_args(["--fake", "--exit-after", "3"]).exit_after == 3.0
