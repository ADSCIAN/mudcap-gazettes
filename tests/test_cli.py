import pytest

from mudcap_gazettes import cli


def test_help_lists_both_countries(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "fr" in out and "be" in out


def test_unknown_step_is_rejected() -> None:
    with pytest.raises(SystemExit):
        cli.main(["fr", "nonsense"])
