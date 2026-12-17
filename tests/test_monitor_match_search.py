from pathlib import Path

import numpy as np
import pytest

from xrd_monitor.match_search import ELEMENTS, SearchPattern, composition, coordinates
from xrd_monitor.xrd_match import launch_scan


def test_element_rules_and_search_script(tmp_path, monkeypatch):
    rules = composition('na', 'Fe, O')
    states = dict(zip(ELEMENTS, rules[12:12 + len(ELEMENTS)]))
    assert {e for e, state in states.items() if state == 1} == {'Na'}
    assert {e for e, state in states.items() if state == 0} == {'Fe', 'O'}
    assert all(state == 3 for e, state in states.items() if e not in ('Na', 'Fe', 'O'))
    assert set(composition('', '')[12:12 + len(ELEMENTS)]) == {0}
    with pytest.raises(ValueError, match='one rule'):
        composition('Na', 'na')
    with pytest.raises(ValueError, match='Unsupported'):
        composition('', 'Xx')
    monkeypatch.setattr('tempfile.tempdir', str(tmp_path))
    x = np.array([1., 2., 3., 4.])
    y = np.array([5., 10., 30., 2.])
    angles = coordinates(x, 'q', '2theta', 1.)
    mask = (angles >= 15) & (angles <= 30)
    search = SearchPattern(x[mask], y[mask], rules, 1.)
    script = launch_scan(None, Path('sample_q.xy'), 'q', 1., search)
    profile = np.loadtxt(script.parent / 'sample_q.dat')
    np.testing.assert_allclose(profile, [[np.pi, 10], [2*np.pi/3, 30]])
    criteria = script.parent / 'composition.mss'
    assert criteria.read_bytes() == rules
    assert script.read_text().splitlines()[-2:] == [
        f'import_selection_criteria("{criteria.as_posix()}")', 'search-match']


def test_reciprocal_range_conversions():
    x = np.array([20., 40.])
    q = coordinates(x, '2theta', 'q', 1.54)
    np.testing.assert_allclose(coordinates(q, 'q', '2theta', 1.54), x)
    np.testing.assert_allclose(coordinates(2*np.pi/q, 'd', 'q', None), q)
    with pytest.raises(ValueError, match='wavelength'):
        coordinates(q, 'q', '2theta', None)
