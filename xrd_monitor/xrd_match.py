"""Send a selected profile to the Match! 4 interactive application."""
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog, messagebox, simpledialog

import numpy as np

from xrd_suite.io import atomic_write
from xrd_suite.paths import settings_dir
from .xrd_calibration import read_wavelength_angstrom
from .xrd_detector_inspector import integration_metadata
from .xrd_peak_workflow import loadxy
from .match_window import submit_script
from .match_search import SearchDialog


BEAMLINE_MATCH = Path('/opt/Match4/Match.sh')


def axis_name(value):
    return {'tth': '2theta', '2th_deg': '2theta', '2theta_deg': '2theta',
            '2theta': '2theta', 'q': 'q', 'q_a^-1': 'q', 'q_a-1': 'q',
            'd': 'd', 'd_a': 'd'}.get(str(value).strip().lower())


def scan_axis(path):
    sidecar = Path(str(path) + '.json')
    if sidecar.is_file():
        metadata = json.loads(sidecar.read_text(encoding='utf-8'))
        if not isinstance(metadata, dict):
            raise ValueError(f'Expected an object in {sidecar.name}.')
        settings = metadata.get('settings')
        unit = metadata.get('unit') or (settings.get('unit') if isinstance(settings, dict) else None)
        if unit:
            return axis_name(unit)
    if path.suffix.lower() == '.chi':
        with path.open(encoding='utf-8-sig', errors='replace') as handle:
            handle.readline()
            header_axis = axis_name(handle.readline())
        if header_axis:
            return header_axis
    return axis_name(path.stem.rsplit('_', 1)[-1])


def scan_wavelength(path):
    try:
        _, prefix, _, _ = integration_metadata(path)
    except ValueError:
        return None
    folder = path.parent.parent / 'meta'
    if not folder.is_dir():
        return None
    matches = [p for p in folder.iterdir() if p.stem == prefix
               and p.suffix.lower() in ('.yml', '.yaml') and p.is_file()]
    if len(matches) != 1:
        return None
    try:
        import yaml
        return read_wavelength_angstrom(matches[0])
    except ImportError:
        return None
    except (ValueError, OSError, yaml.YAMLError):
        return None


def match_processes():
    """Check the current user's Match! processes, including the Match.sh binary."""
    try:
        import psutil
    except ImportError:
        return None
    owner = psutil.Process().username()
    return [p.pid for p in psutil.process_iter(['name', 'username'])
            if p.info['username'] == owner and
            (p.info['name'] or '').lower() in {'match', 'match!', 'match!.exe', 'match.exe'}]


def save_before_import(pid, script, destination):
    path = Path(destination).resolve()
    if any(c in path.as_posix() for c in ('"', '\r', '\n')):
        raise ValueError('This filename cannot be quoted in a Match! script.')
    def signature():
        try:
            stat = path.stat()
            return (stat.st_mtime_ns, stat.st_size) if stat.st_size else None
        except FileNotFoundError:
            return None
    previous = signature()
    save_script = script.with_name('save.mbf')
    save_script.write_text(f'MATCH!_4_BATCH\nsave_document("{path.as_posix()}")\n', encoding='utf-8')
    submit_script(pid, save_script)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        saved = signature()
        if saved is not None and saved != previous:
            return
        time.sleep(.1)
    raise ValueError('Could not confirm the previous document was saved. The next scan was not submitted.')


def launch_scan(executable, path, axis, wavelength, search=None):
    x, y = loadxy(path) if search is None else (search.x, search.y)
    if axis not in ('q', 'd', '2theta'):
        raise ValueError('Choose the scan axis before opening Match!.')
    if axis == '2theta' and wavelength is None:
        raise ValueError('A 2θ scan requires a wavelength.')
    if wavelength is not None and (not math.isfinite(wavelength) or wavelength <= 0):
        raise ValueError('Enter a finite positive wavelength in Å.')
    if axis in ('q', 'd') and np.any(x <= 0):
        raise ValueError('Q and d-spacing must be positive throughout the profile.')
    if axis == 'q':
        x = 2 * np.pi / x
        axis = 'd'
    if len(x) < 2:
        raise ValueError('At least two profile points are required.')

    # Match! reads these asynchronously and may outlive the monitor.
    folder = Path(tempfile.mkdtemp(prefix='xrd-match-'))
    name = re.sub(r'[^\w .-]', '_', path.stem) or 'scan'
    profile = folder / (name + '.dat')
    script = folder / 'open.mbf'
    criteria = folder / 'composition.mss'
    try:
        if any(c in profile.as_posix() for c in ('"', '\r', '\n')):
            raise ValueError('The temporary directory cannot be quoted in a Match! script.')
        np.savetxt(profile, np.column_stack((x, y)), fmt='%.17g')
        # Let Match! handle the previous document's save prompt before import.
        commands = ['MATCH!_4_BATCH', 'new_document', f'set_default_abscissa({axis})']
        if wavelength is not None:
            commands.append(f'set_default_wavelength({wavelength:.15g})')
        commands.append(f'import("{profile.as_posix()}")')
        if search is not None:
            criteria.write_bytes(search.rules)
            commands.extend([f'import_selection_criteria("{criteria.as_posix()}")', 'search-match'])
        script.write_text('\n'.join(commands) + '\n', encoding='utf-8')
        if executable is not None:
            subprocess.Popen([str(executable), str(script)])
        return script
    except (ValueError, OSError):
        script.unlink(missing_ok=True)
        profile.unlink(missing_ok=True)
        criteria.unlink(missing_ok=True)
        folder.rmdir()
        raise


def executable_ok(path):
    return path.is_file() and os.access(path, os.X_OK)


class MatchMixin:
    _match_transfer_pending = False

    def _run_match_transfer(self, transfer, on_success):
        # Windows UI Automation can query the monitor while locating Match!'s
        # popup menu. Keep the Tk thread dispatching messages until it finishes.
        self._match_transfer_pending = True
        self.match_button.state(['disabled'])
        self.match_search_button.state(['disabled'])
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(transfer)
        executor.shutdown(wait=False)

        def poll():
            if not future.done():
                self.after(60, poll)
                return
            self._match_transfer_pending = False
            self._update_layout_selection()
            try:
                future.result()
            except Exception as exc:
                messagebox.showerror('Open in Match!', str(exc), parent=self)
            else:
                on_success()

        self.after(60, poll)

    def _choose_match(self):
        chosen = filedialog.askopenfilename(parent=self, title='Locate Match! executable')
        if chosen and not executable_ok(Path(chosen)):
            raise ValueError('Select an executable Match! launcher.')
        return Path(chosen) if chosen else None

    def _save_match(self, executable):
        atomic_write(settings_dir() / 'match-executable.txt',
                     lambda p: p.write_text(str(executable), encoding='utf-8'), overwrite=True)

    def change_match_executable(self):
        try:
            chosen = self._choose_match()
            if chosen:
                self._save_match(chosen)
        except (OSError, ValueError) as exc:
            messagebox.showerror('Match! executable', str(exc), parent=self)

    def open_in_match(self, *, search=False):
        if self._match_transfer_pending:
            return
        selected = self._selected_file_paths()
        if len(selected) != 1:
            return
        path = Path(selected[0]).resolve()
        try:
            axis = scan_axis(path)
            if not axis:
                answer = simpledialog.askstring('Scan axis', f'{path.name}\nEnter 2theta (degrees), q (Å⁻¹), or d (Å).', parent=self)
                if answer is None:
                    return
                axis = axis_name(answer)
                if not axis:
                    raise ValueError('Unrecognized scan axis.')
            wavelength = scan_wavelength(path)
            source = 'scan metadata'
            if wavelength is None and axis == '2theta':
                source = 'user confirmed'
                wavelength = self._match_wavelengths.get(path)
                if wavelength is None:
                    answer = simpledialog.askstring('Match! wavelength',
                        f'{path.name}\nConfirm wavelength in Å (prefilled from CIF Reference).',
                        initialvalue=self.calc_wavelength_var.get(), parent=self)
                    if answer is None:
                        return
                    wavelength = float(answer)
                    if not math.isfinite(wavelength) or wavelength <= 0:
                        raise ValueError('Enter a finite positive wavelength in Å.')

            pattern = None
            if search:
                x, y = loadxy(path)
                pattern = SearchDialog(self, path, x, y, axis, wavelength, self.calc_wavelength_var.get()).result
                if pattern is None:
                    return
                if wavelength is None and pattern.wavelength is not None:
                    source = 'user confirmed'
                wavelength = pattern.wavelength

            def prepare(executable):
                if pattern is not None:
                    return launch_scan(executable, path, axis, wavelength, search=pattern)
                return launch_scan(executable, path, axis, wavelength)

            config = settings_dir() / 'match-executable.txt'
            saved = Path(config.read_text(encoding='utf-8')) if config.is_file() else None
            exe = saved or BEAMLINE_MATCH
            processes = match_processes()
            if processes is None:
                running = messagebox.askyesnocancel('Open in Match!', 'Is a Match! window already open?', parent=self)
                if running is None:
                    return
            else:
                running = bool(processes)
            if running and (processes is None or sys.platform not in ('win32', 'linux')):
                script = prepare(None)
                self.clipboard_clear()
                self.clipboard_append(str(script))
                messagebox.showinfo('Use the open Match! window',
                    'Automatic window control is unavailable in this environment. '
                    'Choose File → Run batch script… in Match! and paste the copied path.', parent=self)
                if axis == '2theta' and source == 'user confirmed':
                    self._match_wavelengths[path] = wavelength
                return
            def sent():
                if axis == '2theta' and source == 'user confirmed':
                    self._match_wavelengths[path] = wavelength
                action = 'Search submitted for' if search else 'Sent'
                self.shared_status_var.set(f'{action} {path.name} · Match! · '
                    + ('2θ' if axis == '2theta' else 'd-spacing')
                    + (f' · λ = {wavelength:g} Å ({source})' if wavelength else ''))

            if running:
                pid = processes[0]
                if len(processes) > 1:
                    pid = simpledialog.askinteger('Select Match! window',
                        'Enter the process ID of the Match! window to use: ' + ', '.join(map(str, processes)), parent=self)
                    if pid is None:
                        return
                    if pid not in processes:
                        raise ValueError('Select one of the listed Match! processes.')
                save = messagebox.askyesnocancel('Open in Match!',
                    f'Save the current Match! document before opening {path.name}?', parent=self)
                if save is None:
                    return
                destination = None
                if save:
                    destination = filedialog.asksaveasfilename(parent=self, title='Save current Match! document',
                        defaultextension='.mtd', filetypes=[('Match! document', '*.mtd')])
                    if not destination:
                        return
                def transfer():
                    script = prepare(None)
                    if destination:
                        save_before_import(pid, script, destination)
                    submit_script(pid, script)

                self._run_match_transfer(transfer, sent)
                return
            if not executable_ok(exe):
                exe = self._choose_match()
            if exe is None:
                return
            prepare(exe)
            sent()
            if exe != saved:
                self._save_match(exe)
        except (OSError, ValueError) as exc:
            messagebox.showerror('Open in Match!', str(exc), parent=self)
