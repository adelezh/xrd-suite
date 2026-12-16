from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from xrd_monitor import xrd_match as handoff


def test_selected_run_metadata(tmp_path):
    scan = tmp_path / 'integration' / 'sample_primary-2_mean_tth.chi'
    meta = tmp_path / 'meta'
    meta.mkdir()
    (meta / 'other.yaml').write_text('calibration_md: {Wavelength: 1.0e-10}')
    assert handoff.scan_wavelength(scan) is None
    (meta / 'sample.yaml').write_text('calibration_md: {Wavelength: 1.847e-11}')
    assert handoff.scan_wavelength(scan) == pytest.approx(.1847)
    (meta / 'sample.yml').write_text('invalid')
    assert handoff.scan_wavelength(scan) is None


@pytest.mark.parametrize('axis,wave', [('q', None), ('d', None), ('2theta', .1847)])
def test_launch_imports_full_profile(tmp_path, monkeypatch, axis, wave):
    path = tmp_path / 'my scan.xy'
    path.write_text('2 10\n4 30\n')
    monkeypatch.setattr(handoff.tempfile, 'tempdir', str(tmp_path))
    launch = Mock()
    monkeypatch.setattr(handoff.subprocess, 'Popen', launch)
    handoff.launch_scan('Match!', path, axis, wave)
    exe, script = launch.call_args.args[0]
    lines = Path(script).read_text().splitlines()
    assert exe == 'Match!'
    assert lines[:3] == ['MATCH!_4_BATCH', 'new_document', f'set_default_abscissa({"d" if axis == "q" else axis})']
    assert lines[3:-1] == ([] if wave is None else ['set_default_wavelength(0.1847)'])
    profile = Path(script).parent / 'my scan.dat'
    assert lines[-1] == f'import("{profile.as_posix()}")'
    x, y = np.loadtxt(profile).T
    np.testing.assert_allclose(x, [np.pi, np.pi / 2] if axis == 'q' else [2, 4])
    np.testing.assert_equal(y, [10, 30])


def test_first_launch_and_repeat(tmp_path, monkeypatch):
    scan = tmp_path / 'sample_tth.xy'
    scan.write_text('2 10\n4 30\n')
    monkeypatch.setenv('XRD_SUITE_CONFIG_DIR', str(tmp_path / 'settings'))
    monkeypatch.setattr(handoff, 'BEAMLINE_MATCH', tmp_path / 'missing')
    import sys
    exe = Path(sys.executable)
    app = Mock(spec=handoff.MatchMixin)
    app._match_transfer_pending = False
    app._run_match_transfer.side_effect = lambda transfer, sent: (transfer(), sent())
    app._selected_file_paths = lambda: [str(scan)]
    app._match_wavelengths = {}
    app.calc_wavelength_var = Mock()
    app.calc_wavelength_var.get.return_value = '1.54'
    app.shared_status_var = Mock()
    app._choose_match.return_value = exe
    app._save_match.side_effect = lambda path: handoff.MatchMixin._save_match(app, path)
    prompt = Mock(return_value='0.1847')
    monkeypatch.setattr(handoff.simpledialog, 'askstring', prompt)
    launch = Mock()
    monkeypatch.setattr(handoff, 'launch_scan', launch)
    monkeypatch.setattr(handoff, 'match_processes', Mock(side_effect=[[], [1234]]))
    monkeypatch.setattr(handoff.sys, 'platform', 'win32')
    launch.return_value = tmp_path / 'open.mbf'
    submit = Mock()
    monkeypatch.setattr(handoff, 'submit_script', submit)
    monkeypatch.setattr(handoff.messagebox, 'askyesnocancel', Mock(return_value=False))
    for _ in range(2):
        handoff.MatchMixin.open_in_match(app)
    app._choose_match.assert_called_once()
    prompt.assert_called_once()
    assert prompt.call_args.kwargs['initialvalue'] == '1.54'
    assert launch.call_count == 2
    assert launch.call_args_list[0].args == (exe, scan, '2theta', .1847)
    launch.assert_called_with(None, scan, '2theta', .1847)
    submit.assert_called_once_with(1234, launch.return_value)


@pytest.mark.parametrize('answer,filename', [(None, ''), (True, ''), (True, 'saved.mtd')])
def test_save_or_cancel_before_import(tmp_path, monkeypatch, answer, filename):
    scan = tmp_path / 'sample_q.xy'
    scan.write_text('2 10\n4 20\n')
    app = Mock()
    app._match_transfer_pending = False
    app._run_match_transfer.side_effect = lambda transfer, sent: (transfer(), sent())
    app._selected_file_paths.return_value = [str(scan)]
    monkeypatch.setenv('XRD_SUITE_CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(handoff, 'match_processes', lambda: [1234])
    monkeypatch.setattr(handoff.sys, 'platform', 'win32')
    monkeypatch.setattr(handoff.messagebox, 'askyesnocancel', lambda *a, **kw: answer)
    monkeypatch.setattr(handoff.filedialog, 'asksaveasfilename', lambda **kw: filename)
    calls = Mock()
    monkeypatch.setattr(handoff, 'launch_scan', calls.prepare)
    monkeypatch.setattr(handoff, 'save_before_import', calls.save)
    monkeypatch.setattr(handoff, 'submit_script', calls.submit)
    handoff.MatchMixin.open_in_match(app)
    assert [event[0] for event in calls.mock_calls] == (['prepare', 'save', 'submit'] if filename else [])


def test_existing_window_prepares_script_without_launching(tmp_path, monkeypatch):
    scan = tmp_path / 'scan_q.xy'
    scan.write_text('2 10\n4 30\n')
    monkeypatch.setattr(handoff.tempfile, 'tempdir', str(tmp_path))
    launch = Mock()
    monkeypatch.setattr(handoff.subprocess, 'Popen', launch)
    script = handoff.launch_scan(None, scan, 'q', None)
    assert script.read_text().splitlines()[1] == 'new_document'
    launch.assert_not_called()


def test_unconfirmed_save_keeps_current_document(tmp_path, monkeypatch):
    destination = tmp_path / 'previous.mtd'
    destination.write_bytes(b'existing document')
    times = iter([0, 13])
    monkeypatch.setattr(handoff.time, 'monotonic', lambda: next(times))
    submit = Mock()
    monkeypatch.setattr(handoff, 'submit_script', submit)
    with pytest.raises(ValueError, match='Could not confirm'):
        handoff.save_before_import(42, tmp_path / 'open.mbf', destination)
    submit.assert_called_once_with(42, tmp_path / 'save.mbf')
    assert destination.read_bytes() == b'existing document'


def test_transfer_allows_gui_events_before_completion():
    import threading
    import tkinter as tk

    loop = tk.Tcl()
    gui_thread = threading.get_ident()
    dispatched = threading.Event()
    worker_threads = []
    completed = []
    app = Mock()
    app.after = loop.after
    done = tk.BooleanVar(master=loop)

    def transfer():
        worker_threads.append(threading.get_ident())
        assert dispatched.wait(3)

    def sent():
        completed.append(threading.get_ident())
        done.set(True)

    handoff.MatchMixin._run_match_transfer(app, transfer, sent)
    assert app._match_transfer_pending
    loop.after_idle(dispatched.set)
    timeout = loop.after(5000, lambda: done.set(True))
    loop.eval(f'vwait {done}')
    loop.after_cancel(timeout)
    assert completed == [gui_thread]
    assert worker_threads != [gui_thread]
    assert not app._match_transfer_pending
