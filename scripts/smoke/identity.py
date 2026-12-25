#!/usr/bin/env python3
"""Draw identities no default resembles and read every value back from a page.

    <venv>/bin/python scripts/smoke/identity.py camoucat

A value the launcher drops falls back to a default, which looks right on most
identities: every NewContext() page once reported devicePixelRatio 1. So each
identity here carries unusual values, and goes through both routes, a launch and
NewContext(). Everything fpgen draws for navigator, screen and window has to be
read back equal or be listed below with the reason it is not, so a new field or
a dropped one fails here.

The browser is the one <LAUNCHER>_EXECUTABLE_PATH names. Exits non-zero on a
value the page does not report.
"""

import copy
import importlib
import json
import sys

# (screen, what the OS's bars take of its height, scale, cores, colour depth):
# unusual, but whole device pixels and a scale the OS offers.
ODD = {
    'windows': ((1792, 1088), 48, 1.25, 14, 24),
    'macos': ((2099, 1303), 76, 2, 11, 30),
    'linux': ((1693, 1057), 0, 1, 6, 24),
}

# Drawn values a page is not meant to report as drawn.
NOT_AS_DRAWN = {
    'navigator.userAgent': 'its version is the running browser\'s; smoke.py checks it',
    'navigator.appVersion': 'an Ubuntu identity names Ubuntu; context-app-version.py in Camoucat checks it',
    'navigator.language': 'the launch locale\'s',
    'navigator.languages': 'the launch locale\'s',
    'navigator.doNotTrack': 'a pref the launcher owns',
    'navigator.extraProperties': 'fpgen\'s own grouping, not a property',
    'navigator.maxTouchPoints': 'Firefox collapses it to 0, 1 or 5; touchscreen-digitizer.py in Camoucat checks it',
    'screen.availWidth': 'Firefox derives it from the screen and the OS',
    'screen.availHeight': 'Firefox derives it from the screen and the OS',
    'screen.availLeft': 'Firefox derives it from the screen and the OS',
    'screen.availTop': 'Firefox derives it from the screen and the OS',
    'window.innerWidth': 'follows the real window (#666)',
    'window.innerHeight': 'follows the real window (#666)',
}
# A context's window is sized by its viewport.
NOT_PER_CONTEXT = {
    'window.outerWidth': 'the viewport\'s',
    'window.outerHeight': 'the viewport\'s and the chrome',
    'window.screenX': 'the browser window\'s',
    'window.screenY': 'the browser window\'s',
}

# A launch caps the cores at the host's, so what it claims depends on the host.
NOT_PER_LAUNCH = {'navigator.hardwareConcurrency': 'capped at the host\'s cores (fix_hardware_concurrency)'}

READ = """(names) => {
  const from = { navigator, screen, window };
  const page = Object.fromEntries(names.map((name) => {
    const [object, property] = name.split('.');
    return [name, from[object][property] ?? null];
  }));
  return { page, resolution: matchMedia(`(resolution: ${devicePixelRatio}dppx)`).matches,
           deviceWidth: matchMedia(`(device-width: ${screen.width}px)`).matches,
           fits: outerWidth <= screen.availWidth && outerHeight <= screen.availHeight };
}"""


def draw(fingerprints, os):
    (width, height), bars, scale, cores, depth = ODD[os]
    drawn = copy.deepcopy(fingerprints.generate_fingerprint(os=os))
    drawn['screen'].update(width=width, height=height, availWidth=width, availHeight=height - bars,
                           availLeft=0, availTop=0, colorDepth=depth, pixelDepth=depth)
    drawn['window'].update(devicePixelRatio=scale, outerWidth=width - 204, outerHeight=height - 151,
                           innerWidth=width - 204, innerHeight=height - 237, screenX=41, screenY=53)
    drawn['navigator']['hardwareConcurrency'] = cores
    return drawn


def compare(route, drawn, page, exempt):
    values = {f'{part}.{name}': value for part in ('navigator', 'screen', 'window')
              for name, value in drawn[part].items() if value is not None}
    names = [name for name in values if name not in exempt]
    seen = page.evaluate(READ, names)
    problems = [f'{route}: {name} is drawn as {values[name]!r}, and the page reads {seen["page"][name]!r}'
                for name in names if seen['page'][name] != values[name]]
    problems += [f'{route}: {what}' for key, what in (
        ('resolution', '(resolution) does not match devicePixelRatio'),
        ('deviceWidth', '(device-width) does not match screen.width'),
        ('fits', 'the window is larger than the screen')) if not seen[key]]
    print(json.dumps({'route': route, 'compared': len(names), 'problems': len(problems)}))
    return problems


def main() -> int:
    launcher = sys.argv[1]
    api = importlib.import_module(f'camoucore.{launcher}.sync_api')
    fingerprints = importlib.import_module(f'camoucore.{launcher}.fingerprints')
    browser_class = getattr(api, launcher.capitalize())
    generate = fingerprints.generate_fingerprint
    problems = []
    for os in ODD:
        drawn = draw(fingerprints, os)
        with browser_class(headless=True, os=os, fingerprint=copy.deepcopy(drawn), canvas_noise=True,
                           i_know_what_im_doing=True) as browser:
            problems += compare(f'{os} launch', drawn, browser.new_page(),
                                {**NOT_AS_DRAWN, **NOT_PER_LAUNCH})
            fingerprints.generate_fingerprint = lambda **_: copy.deepcopy(drawn)
            try:
                context = api.NewContext(browser, os=os)
            finally:
                fingerprints.generate_fingerprint = generate
            problems += compare(f'{os} NewContext', drawn, context.new_page(), {**NOT_AS_DRAWN, **NOT_PER_CONTEXT})
    for problem in problems:
        print(f'::error::{launcher}: {problem}', file=sys.stderr)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
