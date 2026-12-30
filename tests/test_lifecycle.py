"""和前几轮比。T 异常，F 正常，- 判断不了。previous 从近到远写。"""

import pytest

from metric_inspect.lifecycle import compare_rounds, count_flips

LETTERS = {"T": True, "F": False, "-": None}


def states(text):
    return [LETTERS[letter] for letter in text]


@pytest.mark.parametrize(
    ("current", "previous", "state", "abnormal_rounds"),
    [
        ("F", "", "normal", 0),
        ("T", "", "unknown", 1),  # 第一次见到，说不清是不是新的
        ("T", "F", "new", 1),
        ("T", "TTF", "persistent", 3),
        ("F", "TF", "recovered", 0),
        ("F", "FF", "normal", 0),
        ("F", "FTF", "normal", 0),  # 坏过一轮又好了，不算反复
        ("T", "FTF", "flapping", 1),
        ("F", "TFT", "flapping", 0),
        ("-", "T", "unknown", 0),
        ("T", "-TF", "persistent", 2),  # 中间断采一轮，还是同一件事
        ("T", "-F", "new", 1),
        ("F", "--F", "normal", 0),
        ("F", "-T", "recovered", 0),
        ("T", "---", "unknown", 1),  # 有记录，但从来没判断出来过
    ],
)
def test_states(current, previous, state, abnormal_rounds):
    verdict = compare_rounds(LETTERS[current], states(previous))
    assert (verdict.state, verdict.abnormal_rounds) == (state, abnormal_rounds)


def test_old_flips_are_forgotten():
    """很久以前反复过，最近一直好，不该还叫时好时坏。"""
    assert compare_rounds(False, states("FFFFFTFTF")).state == "normal"


def test_at_least_when_the_beginning_is_unknown():
    assert compare_rounds(True, states("TT")).at_least is True
    assert compare_rounds(True, states("TTF")).at_least is False


def test_undecidable_round_remembers_the_last_known_state():
    assert compare_rounds(None, states("-T")).last_known is True
    assert compare_rounds(None, states("F")).last_known is False
    assert compare_rounds(None, []).last_known is None


def test_skipped_rounds_are_mentioned():
    assert "中间 2 轮判断不了" in compare_rounds(True, states("--T")).reason


def test_count_flips():
    assert count_flips(states("TFFT")) == 2
    assert count_flips([]) == 0
