"""
The machinery of a launcher's whole-identity coherence rules, and the rules
every engine's identities share.

A launcher's coherence module lists its rules (`Rule`: a check, and a repair
where a correct value is determined) and binds them to a `Coherence`, whose
`validate()` reports what an identity still breaks and `apply()` repairs what
it can. The rules about a screen's shape and bounds hold whatever browser
claims the screen, so they are here; the rest are the engine's.
"""

from typing import AbstractSet, Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple


class Violation(NamedTuple):
    rule: str
    detail: str
    #: The caller's own keys that the repair would have changed, and which were
    #: kept as passed instead. Empty when nothing of the caller's is involved.
    kept: Tuple[str, ...] = ()


class Rule(NamedTuple):
    name: str
    #: Returns a description of the breakage, or None when the identity holds.
    check: Callable[[Dict[str, Any], str], Optional[str]]
    #: Repairs the identity in place. None where no correct value is determined.
    repair: Optional[Callable[[Dict[str, Any], str], None]]
    #: Keys the repair only adjusts to stay consistent with what it repairs. A
    #: caller who set any of them keeps all of them as they were, the repair
    #: itself still runs, and they never block it.
    adjusts: Tuple[str, ...] = ()


def renderer(config: Dict[str, Any]) -> str:
    return str(config.get('webGl:renderer') or '')


# The CSS geometry a ratio scales: device pixels / devicePixelRatio.
CSS_GEOMETRY_KEYS = (
    'screen.width', 'screen.height', 'screen.availWidth', 'screen.availHeight',
    'screen.availLeft', 'screen.availTop',
    'window.outerWidth', 'window.outerHeight', 'window.innerWidth', 'window.innerHeight',
    'window.screenX', 'window.screenY',
)


def check_screen_shape(config: Dict[str, Any], target_os: str) -> Optional[str]:
    width, height = config.get('screen.width'), config.get('screen.height')
    if not width or not height:
        return None
    if height > width:
        return f'portrait screen {width}x{height}; desktop panels are landscape'
    if width < 1024:
        return f'screen {width}x{height} is smaller than any current desktop panel'
    return None


def check_avail_bounds(config: Dict[str, Any], target_os: str) -> Optional[str]:
    width, height = config.get('screen.width'), config.get('screen.height')
    avail_w, avail_h = config.get('screen.availWidth'), config.get('screen.availHeight')
    if width and avail_w and avail_w > width:
        return f'screen.availWidth {avail_w} exceeds screen.width {width}'
    if height and avail_h and avail_h > height:
        return f'screen.availHeight {avail_h} exceeds screen.height {height}'
    # The browser places the claimed screen at 0,0, so its available area must
    # lie inside it. A secondary monitor's recording starts it at the
    # monitor's desktop offset (availLeft 1920, or -1920 left of the primary),
    # and Firefox then keeps popups inside an area the screen does not have.
    for edge, size, total in (('Left', 'Width', width), ('Top', 'Height', height)):
        start, extent = config.get(f'screen.avail{edge}'), config.get(f'screen.avail{size}')
        if start and start < 0:
            return f'screen.avail{edge} {start} starts before the screen'
        if total and start and extent and start + extent > total:
            return (f'screen.avail{edge} {start} + avail{size} {extent} '
                    f'runs past screen.{size.lower()} {total}')
    return None


def repair_avail_bounds(config: Dict[str, Any], target_os: str) -> None:
    width, height = config.get('screen.width'), config.get('screen.height')
    if width and config.get('screen.availWidth', 0) > width:
        config['screen.availWidth'] = width
    if height and config.get('screen.availHeight', 0) > height:
        config['screen.availHeight'] = height
    # The area keeps its size and moves onto the screen: to its far edge, so
    # its inset is the one a primary monitor with that panel reports, or to 0.
    for edge, size, total in (('Left', 'Width', width), ('Top', 'Height', height)):
        start, extent = config.get(f'screen.avail{edge}'), config.get(f'screen.avail{size}')
        if start and start < 0:
            config[f'screen.avail{edge}'] = start = 0
        if total and start and extent and start + extent > total:
            config[f'screen.avail{edge}'] = total - extent


def screen_is_implausible(config: Dict[str, Any]) -> bool:
    """Whether the screen is one no desktop reports (portrait, or tiny)."""
    return check_screen_shape(config, '') is not None


def repair_screen_orientation(config: Dict[str, Any]) -> bool:
    """Turn a portrait screen landscape, keeping the panel's own dimensions.

    A recorded 1440x2560 screen is a phone panel, or a desktop one captured
    while rotated. Either way a desktop identity that claims it is
    answering a `matchMedia('(orientation: portrait)')` the way no desktop
    does, so the axes are swapped rather than the numbers invented. Run before
    the window clamps, which then bound the window to the new screen.
    """
    width, height = config.get('screen.width'), config.get('screen.height')
    if not width or not height or height <= width:
        return False
    config['screen.width'], config['screen.height'] = height, width
    avail_w, avail_h = config.get('screen.availWidth'), config.get('screen.availHeight')
    if avail_w and avail_h:
        config['screen.availWidth'], config['screen.availHeight'] = avail_h, avail_w
    return True


def changed(before: Dict[str, Any], after: Dict[str, Any], keys: AbstractSet[str]) -> Tuple[str, ...]:
    """The `keys` whose presence or value differs between `before` and `after`."""
    return tuple(sorted(k for k in keys if (k in before) != (k in after) or before.get(k) != after.get(k)))


class Coherence:
    """A launcher's rules, run in their order."""

    def __init__(self, rules: Sequence[Rule]) -> None:
        self.rules = rules

    def validate(self, config: Dict[str, Any], target_os: str) -> List[Violation]:
        """Every invariant this identity breaks. Empty means coherent."""
        violations = []
        for rule in self.rules:
            detail = rule.check(config, target_os)
            if detail:
                violations.append(Violation(rule.name, detail))
        return violations

    def apply(self, config: Dict[str, Any], target_os: str, keep: AbstractSet[str] = frozenset()) -> List[Violation]:
        """Repair what is determined, and report what is left.

        A rule with no repair -- a Windows GPU on a macOS identity, a portrait
        screen -- cannot be corrected without inventing a machine, so it is
        returned for the caller to decide about. The caller that draws the identity
        can simply draw again.

        `keep` names the keys the caller set. A repair that would change one of
        them is not made: the caller's value stands, and the violation comes back
        with those keys in `kept` so the launcher can warn about it (#956). A
        repair that only touches other keys (growing outerHeight to fit a caller's
        innerHeight) still runs.
        """
        kept: Dict[str, Tuple[str, ...]] = {}
        for rule in self.rules:
            if not rule.repair or not rule.check(config, target_os):
                continue
            repaired = dict(config)
            rule.repair(repaired, target_os)
            if rule.adjusts and keep.intersection(rule.adjusts):
                for key in rule.adjusts:
                    if key in config:
                        repaired[key] = config[key]
                    else:
                        repaired.pop(key, None)
            blocked = changed(config, repaired, keep)
            if blocked:
                kept[rule.name] = blocked
            else:
                config.clear()
                config.update(repaired)
        return [v._replace(kept=kept.get(v.rule, ())) for v in self.validate(config, target_os)]
