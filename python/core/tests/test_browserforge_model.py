from types import SimpleNamespace

from camoucore.browserforge_model import to_fpgen_shape


def test_browserforge_nodes_are_adapted_to_the_launcher_shape():
    fingerprint = SimpleNamespace(
        nodes={
            'userAgent': 'Mozilla/5.0',
            'platform': 'Win32',
            'hardwareConcurrency': 8,
            'screen': {
                'width': 1920,
                'height': 1080,
                'availWidth': 1920,
                'availHeight': 1040,
                'outerWidth': 1936,
                'outerHeight': 1056,
                'devicePixelRatio': 1,
            },
            'window.screenY': -8,
            'videoCard': {'vendor': 'Google Inc. (NVIDIA)', 'renderer': 'ANGLE (NVIDIA)'},
            'webgl': {'renderer': 'ANGLE (NVIDIA)'},
            'webgl2': {'renderer': 'ANGLE (NVIDIA)'},
            'gpuInfo': {'preferredCanvasFormat': 'bgra8unorm'},
            'fonts': ['Arial'],
            'navigator.languages': ['en-US', 'en'],
            'navigator.language': 'en-US',
            'devices': {'audioinput': 1},
            'cpu.arch': 'x86',
        }
    )

    output = to_fpgen_shape(fingerprint)

    assert output['navigator']['userAgent'] == 'Mozilla/5.0'
    assert output['navigator']['languages'] == ['en-US', 'en']
    assert output['screen']['width'] == 1920
    assert output['window']['outerWidth'] == 1936
    assert output['window']['screenY'] == -8
    assert output['gpu']['renderer'] == 'ANGLE (NVIDIA)'
    assert output['webgl2']['renderer'] == 'ANGLE (NVIDIA)'
    assert output['allFonts'] == ['Arial']
    assert output['devices'] == {'audioinput': 1}
    assert output['cpu.arch'] == 'x86'
    assert output['navigator']['platform'] == 'Win32'
    assert output['navigator']['hardwareConcurrency'] == 8


def test_recorded_media_devices_are_counted_by_kind():
    device = lambda kind: {'kind': kind, 'label': '', 'groupId': '', 'deviceId': ''}  # noqa: E731
    fingerprint = SimpleNamespace(
        nodes={
            'userAgent': 'Mozilla/5.0',
            'multimediaDevices': {
                'micros': [device('audioinput'), device('audioinput')],
                'webcams': [device('videoinput')],
                'speakers': [],
            },
        }
    )

    assert to_fpgen_shape(fingerprint)['devices'] == {'audioinput': 2, 'videoinput': 1}


def test_draws_and_traces_are_desktops():
    # The launchers are desktop browsers; BrowserForge also records Firefox on Android.
    from camoucore.browserforge_model import Generator

    generator = Generator(seed=7)
    for browser in ('Firefox', 'Chrome'):
        agents = [generator.generate(browser=browser)['navigator']['userAgent'] for _ in range(300)]
        assert not [ua for ua in agents if 'Mobile' in ua or 'Android' in ua or 'iPad' in ua]
        traced = [r.value for r in generator.trace(target='navigator.userAgent', browser=browser)]
        assert traced and not [ua for ua in traced if 'Mobile' in ua or 'Android' in ua]
