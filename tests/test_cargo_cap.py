from swarm.agents import flight
import pytest


def test_one_kit_plus_parts_fits():
    assert flight.check_payload(9.8 + 2.0) == 11.8


def test_two_powersat_kits_are_refused_before_any_spend():
    with pytest.raises(ValueError):
        flight.check_payload(19.6 + 2.0)
