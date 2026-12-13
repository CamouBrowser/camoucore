"""compact_json.dumps(): the bytes saved identities are hashed from."""

import pytest

from camoucore.compact_json import dumps


@pytest.mark.parametrize('value, text', [
    # What orjson 3.13 wrote for each; json.dumps differs on all but the last two.
    (1e-05, '0.00001'), (-9.99e-05, '-0.0000999'), (1.5e-06, '1.5e-6'), (1e-07, '1e-7'),
    (float('nan'), 'null'), (float('-inf'), 'null'),
    (1.23e-10, '1.23e-10'), (1e16, '1e+16'),
])
def test_numbers_are_written_as_orjson_wrote_them(value, text):
    assert dumps(value) == text and dumps({'a': [value, 1]}) == f'{{"a":[{text},1]}}'


def test_text_that_looks_like_a_number_is_left_alone():
    assert dumps({'1e-05': 'a "1.5e-06" \\ NaN é'}) == '{"1e-05":"a \\"1.5e-06\\" \\\\ NaN é"}'


def test_keys_sort_as_the_text_they_are_written_as():
    assert dumps({10: 'a', 9: 'b', 'x': {True: 1}}, sort_keys=True) == '{"10":"a","9":"b","x":{"true":1}}'


def test_what_json_cannot_hold_is_refused():
    for value in (object(), '\ud800'):
        with pytest.raises((TypeError, ValueError)):
            dumps(value)
