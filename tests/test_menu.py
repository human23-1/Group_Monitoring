import pytest

from monitor import menu


@pytest.fixture
def play(monkeypatch):
    """Run the menu with the given answers and return the commands it executed."""
    def _play(*answers):
        calls, left = [], iter(answers)
        monkeypatch.setattr("builtins.input", lambda _: next(left))
        monkeypatch.setattr(menu, "main", lambda args: calls.append(args) or 0)
        monkeypatch.setattr(menu, "setting", lambda _: "key")
        menu.run()
        return calls
    return _play


@pytest.mark.parametrize("typed, limit", [("3", 3), ("", 50)])
def test_search(play, typed, limit):
    assert play("2", "Polícia Penal GO", "GO", "2", typed, "PPGO, PP GO", "", "", "0") == [
        ["discover", "--uf=GO", "--etapa=Convocação", f"--limit={limit}", "--alias=PPGO", "--alias=PP GO", "--", "Polícia Penal GO"]]


def test_find_groups_needs_only_a_number(play):
    assert play("1", "20", "1", "x", "0") == [["auto", "20", "--popup"], ["report"]]


def test_incomplete_search_and_unknown_choice_do_nothing(play):
    assert play("9", "2", "X", "GO", "7", "0") == []


def test_final_needs_confirmation(play):
    assert play("6", "no", "6", "yes", "0") == [["report", "--final"]]


@pytest.mark.parametrize("typed", ["0", "-2", "abc"])
def test_bad_count_is_refused(play, typed):
    assert play("2", "PCDF", "DF", "2", typed, "0") == []


def test_telegram_and_proxy_have_their_own_numbers(play):
    assert play("10", "0") == [["telegram-login"]]
    assert menu.ACTIONS["9"] is menu.set_proxy
