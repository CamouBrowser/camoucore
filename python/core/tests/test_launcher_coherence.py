"""
camoucore.launcher.coherence: the rule machinery a launcher binds its rules
to, and the screen rules every engine shares. A launcher's own rules are its
test_coherence.py.

Twin of typescript/core/tests/launcher-coherence.test.ts.
"""

from camoucore.launcher.coherence import (
    Coherence,
    Rule,
    Violation,
    changed,
    check_avail_bounds,
    check_screen_shape,
    repair_avail_bounds,
    repair_screen_orientation,
    screen_is_implausible,
)


def _check_depth(config, target_os):
    depth = config.get('screen.colorDepth')
    return f'colorDepth {depth}' if depth not in (None, 24) else None


def _repair_depth(config, target_os):
    config['screen.colorDepth'] = 24
    config['screen.pixelDepth'] = 24


RULES = [
    Rule('depth', _check_depth, _repair_depth, ('screen.pixelDepth',)),
    Rule('screen-shape', check_screen_shape, None),
    Rule('avail-bounds', check_avail_bounds, repair_avail_bounds),
]
COHERENCE = Coherence(RULES)


def test_validate_names_each_broken_rule_in_order():
    config = {'screen.colorDepth': 32, 'screen.width': 800, 'screen.height': 600}
    assert COHERENCE.validate(config, 'win') == [
        Violation('depth', 'colorDepth 32'),
        Violation('screen-shape', 'screen 800x600 is smaller than any current desktop panel'),
    ]


def test_apply_repairs_what_is_determined_and_reports_the_rest():
    config = {'screen.colorDepth': 32, 'screen.width': 1080, 'screen.height': 1920,
              'screen.availWidth': 1200, 'screen.availHeight': 1880}
    left = COHERENCE.apply(config, 'win')
    assert config['screen.colorDepth'] == 24 and config['screen.pixelDepth'] == 24
    assert config['screen.availWidth'] == 1080
    assert [(v.rule, v.kept) for v in left] == [('screen-shape', ())]


def test_a_callers_value_blocks_the_repair_and_is_reported():
    config = {'screen.colorDepth': 32}
    left = COHERENCE.apply(config, 'win', keep={'screen.colorDepth'})
    assert config == {'screen.colorDepth': 32}
    assert [(v.rule, v.kept) for v in left] == [('depth', ('screen.colorDepth',))]


def test_a_callers_adjusted_key_stays_and_the_repair_still_runs():
    config = {'screen.colorDepth': 32, 'screen.pixelDepth': 30}
    assert COHERENCE.apply(config, 'win', keep={'screen.pixelDepth'}) == []
    assert config == {'screen.colorDepth': 24, 'screen.pixelDepth': 30}


def test_changed_names_keys_added_removed_or_changed():
    assert changed({'a': 1, 'b': 2}, {'a': 1, 'c': 3}, {'a', 'b', 'c'}) == ('b', 'c')


def test_a_portrait_screen_is_turned_with_its_available_area():
    config = {'screen.width': 1080, 'screen.height': 1920, 'screen.availWidth': 1080, 'screen.availHeight': 1880}
    assert screen_is_implausible(config)
    assert repair_screen_orientation(config)
    assert config == {'screen.width': 1920, 'screen.height': 1080, 'screen.availWidth': 1880, 'screen.availHeight': 1080}
    assert not screen_is_implausible(config)
    assert not repair_screen_orientation(config)


def test_an_available_area_past_the_screen_is_moved_onto_it():
    # A secondary monitor's recording: its available area starts at 1920 on
    # the desktop, past the 2560-wide screen the identity places at 0,0.
    config = {'screen.width': 2560, 'screen.height': 1440, 'screen.availLeft': 1920,
              'screen.availTop': 1500, 'screen.availWidth': 2512, 'screen.availHeight': 1400}
    assert check_avail_bounds(config, 'win') == (
        'screen.availLeft 1920 + availWidth 2512 runs past screen.width 2560')
    repair_avail_bounds(config, 'win')
    assert (config['screen.availLeft'], config['screen.availTop']) == (48, 40)
    assert check_avail_bounds(config, 'win') is None


def test_an_available_area_before_the_screen_is_moved_onto_it():
    # A monitor left of the primary one: its desktop offset is negative.
    config = {'screen.width': 1920, 'screen.height': 1080, 'screen.availLeft': -1920,
              'screen.availTop': -40, 'screen.availWidth': 1920, 'screen.availHeight': 1040}
    assert check_avail_bounds(config, 'win') == 'screen.availLeft -1920 starts before the screen'
    repair_avail_bounds(config, 'win')
    assert (config['screen.availLeft'], config['screen.availTop']) == (0, 0)
    assert check_avail_bounds(config, 'win') is None


def test_an_available_area_inset_inside_the_screen_is_kept():
    config = {'screen.width': 1920, 'screen.height': 1080, 'screen.availLeft': 72,
              'screen.availTop': 0, 'screen.availWidth': 1848, 'screen.availHeight': 1080}
    assert check_avail_bounds(config, 'linux') is None
