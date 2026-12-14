"""
camoucore.launcher.utils: the engine-independent pieces of a launch. The
virtual display's tie to the browser is in test_gpudisplay.py.

Twin of typescript/core/tests/launcher-utils.test.ts.
"""

import asyncio

import pytest

from camoucore.exceptions import InvalidPropertyType
from camoucore.launcher.async_api import pin_lock
from camoucore.launcher.utils import is_domain_set, merge_into, validate_timezone, wrap_context_factories


def test_merge_into_adds_only_missing_keys():
    target = {'a': 1}
    merge_into(target, {'a': 2, 'b': 3})
    assert target == {'a': 1, 'b': 3}


def test_a_trailing_dot_or_colon_is_a_prefix():
    config = {'navigator.platform': 'Win32', 'geolocation:latitude': 1.0, 'timezone': 'UTC'}
    assert is_domain_set(config, 'navigator.')
    assert is_domain_set(config, 'geolocation:')
    assert is_domain_set(config, 'timezone')
    assert not is_domain_set(config, 'navigator')
    assert not is_domain_set(config, 'screen.', 'window.')


@pytest.mark.parametrize('zone', [
    'UTC', 'Europe/Paris', 'Asia/Calcutta', 'America/Argentina/Buenos_Aires', 'US/Pacific', 'EST',
    'GMT+5', 'gmt-11', 'GMT+05:30', 'GMT-0330',
])
def test_a_zone_the_browser_knows_passes(zone):
    validate_timezone(zone)


@pytest.mark.parametrize('zone', [
    '', 'Mars/Base', 'utc', 'europe/paris', ' Europe/Paris', 'UTC\n', 'UTC+3', '+05:00', 'GMT+24', 'GMT+5:60',
    'Factory', 'Etc/Unknown',
])
def test_a_zone_the_browser_does_not_know_is_named(zone):
    with pytest.raises(InvalidPropertyType) as error:
        validate_timezone(zone)
    assert repr(zone) in str(error.value)


class Page:
    def __init__(self, context):
        self.context = context


class Browser:
    def __init__(self):
        self.calls = []

    def new_context(self, **kwargs):
        self.calls.append(kwargs)
        return 'context'

    def new_page(self, **kwargs):
        self.calls.append(kwargs)
        return Page('page context')


class AsyncBrowser:
    async def new_context(self, **kwargs):
        return kwargs


def test_the_factories_are_adjusted_and_report_the_context_they_made():
    browser, made = Browser(), []
    wrap_context_factories(browser, lambda kwargs: kwargs.setdefault('locale', 'en-US'), made.append)
    assert browser.new_context() == 'context'
    assert browser.new_page(locale='de-DE').context == 'page context'
    assert browser.calls == [{'locale': 'en-US'}, {'locale': 'de-DE'}]
    assert made == ['context', 'page context']


def test_an_async_factory_reports_the_context_once_awaited():
    browser, made = AsyncBrowser(), []
    wrap_context_factories(browser, created=made.append)
    assert asyncio.run(browser.new_context(locale='fr-FR')) == {'locale': 'fr-FR'}
    assert made == [{'locale': 'fr-FR'}]


def test_one_pin_lock_per_driver():
    assert pin_lock(1) is pin_lock(1)
    assert pin_lock(1) is not pin_lock(2)
