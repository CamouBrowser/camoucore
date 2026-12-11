"""Pinning a browser to as many cores as its identity reports."""

import os
import sys

import pytest

from camoucore import cpu_affinity
from camoucore._warnings import LeakWarning


def test_adjacent_cores_from_a_random_start():
    """Always taking the first cores stacked every browser on one host onto
    cores 0..n-1; adjacent cores keep the SMT layout a real machine has."""
    cores = list(range(16))
    picks = set()
    for _ in range(200):
        picked = cpu_affinity._pick(cores, 4)
        assert len(picked) == 4 and set(picked) <= set(cores)
        assert any(all((s + i) % 16 in picked for i in range(4)) for s in picked)
        picks.add(tuple(picked))
    assert len(picks) > 4


def test_a_windows_mask_round_trips():
    cores = [0, 2, 5, 63]
    assert cpu_affinity._mask_to_cores(cpu_affinity._cores_to_mask(cores)) == cores


def test_a_count_the_host_cannot_narrow_to_is_not_pinned():
    assert cpu_affinity.pin(os.getpid(), 0) is None
    assert cpu_affinity.pin(os.getpid(), len(cpu_affinity.host_cores() or []) + 1) is None


@pytest.mark.skipif(sys.platform != "linux", reason="sched_setaffinity is Linux's")
def test_pins_and_restores_this_process_on_linux():
    before = cpu_affinity.host_cores() or []
    if len(before) < 2:
        pytest.skip("one core: nothing to narrow")
    previous = cpu_affinity.pin(os.getpid(), 1)
    try:
        assert previous == before
        assert len(cpu_affinity.host_cores()) == 1
    finally:
        cpu_affinity.restore(os.getpid(), previous)
    assert cpu_affinity.host_cores() == before


def test_nothing_to_narrow_is_silent(recwarn):
    assert cpu_affinity.pin_driver(os.getpid(), len(cpu_affinity.host_cores() or []) + 1) is None
    assert not recwarn.list


@pytest.mark.skipif(sys.platform != "linux", reason="sched_setaffinity is Linux's")
def test_a_pin_the_kernel_refuses_is_a_failure(monkeypatch):
    """daijro/camoufox#1085: containers and restricted cgroups answer EPERM,
    which read the same as nothing to narrow."""
    if len(cpu_affinity.host_cores() or []) < 2:
        pytest.skip("one core: nothing to narrow")

    def refuse(pid, cores):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "sched_setaffinity", refuse)
    with pytest.raises(cpu_affinity.PinFailed, match="Operation not permitted"):
        cpu_affinity.pin(os.getpid(), 1)
    with pytest.warns(LeakWarning, match=r"pinned to the 1 CPU cores.*Operation not permitted"):
        assert cpu_affinity.pin_driver(os.getpid(), 1) is None


@pytest.mark.parametrize(
    "mask, set_ok, reason",
    [(0, True, "could not be read"), (0b1111, False, "refused the affinity mask")],
    ids=["mask unread", "mask refused"],
)
def test_a_windows_mask_that_cannot_be_read_or_set_is_a_failure(monkeypatch, mask, set_ok, reason):
    monkeypatch.setattr(cpu_affinity.platform, "system", lambda: "Windows")
    monkeypatch.setattr(cpu_affinity, "_win_get_mask", lambda pid: mask)
    monkeypatch.setattr(cpu_affinity, "_win_set_mask", lambda pid, new: set_ok)
    with pytest.raises(cpu_affinity.PinFailed, match=reason):
        cpu_affinity.pin(1234, 2)
    with pytest.warns(LeakWarning, match=reason):
        assert cpu_affinity.pin_driver(1234, 2) is None


def test_a_driver_whose_process_is_not_found_is_a_failure():
    with pytest.warns(LeakWarning, match="driver could not be found"):
        assert cpu_affinity.pin_driver(None, 4) is None
