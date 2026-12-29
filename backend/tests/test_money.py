import pytest

from hagglebot.money import amounts


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$230", [23_000]),
        ("up to 230 dollars", [23_000]),
        ("I'd go to two thirty", [23_000]),
        ("two hundred and thirty bucks", [23_000]),
        ("offer two ten", [21_000]),
        ("one fifteen, no, one nineteen", [11_500, 11_900]),
        ("say two oh five", [20_500]),
        ("two and a quarter", [22_500]),
        ("give it two and a half hours", []),
        ("two hundred, two ten", [20_000, 21_000]),
        ("one thousand, two hundred", [120_000]),
        ("oh, two of them", []),
        ("two hundo", [20_000]),
        ("two hundred thirty", [23_000]),
        ("fifteen hundred", [150_000]),
        ("a thousand dollars", [100_000]),
        ("one thousand two hundred", [120_000]),
        ("1.2k", [120_000]),
        ("$1,250.50 max", [125_050]),
        ("asking 250 but I'd take 200", [25_000, 20_000]),
        ("asking two fifty but I'd take two hundred", [25_000, 20_000]),
        ("forty five", [4_500]),
        ("two fifteen", [21_500]),
        ("two twenty five", [22_500]),
        ("twelve fifty", [125_000]),
        ("one thousand two fifty", [125_000]),
        ("two thousand five hundred fifty", [255_000]),
        ("a couple hundred", [20_000]),
        ("a couple of hundred bucks", [20_000]),
        ("five dollars more", [500]),
        ("I can come at 6 pm", []),
        ("it's 2 years old", []),
        ("two years old", []),
        ("one couch, no stains", []),
        ("in 3 days", []),
    ],
)
def test_amounts(text, expected):
    assert amounts(text) == expected
