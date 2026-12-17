"""Composition restraints and scan range for a Match! search."""
from dataclasses import dataclass
from pathlib import Path
import json
import re
import tkinter as tk
from tkinter import simpledialog, ttk

import numpy as np

from xrd_suite.io import atomic_write
from xrd_suite.paths import settings_dir


RANGE_MODES = ('Full measured range', '2θ (°)', 'Q (Å⁻¹)')


# Match! 4 stores H through Lr in atomic-number order after its 12-byte header.
ELEMENTS = (
    'H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn '
    'Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La '
    'Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po '
    'At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr'
).split()


def composition(required, optional):
    def symbols(value):
        result = {s.capitalize() for s in re.split(r'[\s,]+', value.strip()) if s}
        unknown = result.difference(ELEMENTS)
        if unknown:
            raise ValueError('Unsupported element symbols: ' + ', '.join(sorted(unknown)))
        return result

    required, optional = symbols(required), symbols(optional)
    overlap = required & optional
    if overlap:
        raise ValueError('Choose one rule per element: ' + ', '.join(sorted(overlap)))
    rules = bytearray(Path(__file__).with_name('match_all_none.mss').read_bytes())
    if not (required or optional):
        optional = set(ELEMENTS)
    for index, element in enumerate(ELEMENTS, start=12):
        if element in required:
            rules[index] = 1
        elif element in optional:
            rules[index] = 0
    return bytes(rules)


def coordinates(x, axis, unit, wave):
    if axis == unit:
        return x
    if '2theta' in (axis, unit) and (wave is None or not np.isfinite(wave) or wave <= 0):
        raise ValueError('Enter a positive wavelength in Å for this conversion.')
    if axis == '2theta':
        return 4 * np.pi * np.sin(np.deg2rad(x / 2)) / wave
    if axis == 'd' and np.any(x <= 0):
        raise ValueError('d-spacing must be positive.')
    q = 2 * np.pi / x if axis == 'd' else x
    if unit == 'q':
        return q
    argument = q * wave / (4 * np.pi)
    with np.errstate(invalid='ignore'):
        return np.rad2deg(2 * np.arcsin(argument))


@dataclass
class SearchPattern:
    x: np.ndarray
    y: np.ndarray
    rules: bytes
    wavelength: float | None


class SearchDialog(simpledialog.Dialog):
    def __init__(self, parent, path, x, y, axis, wavelength, fallback):
        self.path, self.x, self.y = path, x, y
        self.axis, self.wave = axis, wavelength
        self.fallback = fallback
        super().__init__(parent, title='Search in Match!')

    def body(self, panel):
        self.preferences = settings_dir() / 'match-search.json'
        try:
            saved = json.loads(self.preferences.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        saved = {key: value for key, value in saved.items() if isinstance(value, str)}
        mode = saved.get('mode')
        self.required = tk.StringVar(panel, saved.get('required', ''))
        self.optional = tk.StringVar(panel, saved.get('optional', ''))
        self.mode = tk.StringVar(panel, mode if mode in RANGE_MODES else RANGE_MODES[0])
        self.wave_text = tk.StringVar(panel, self.fallback)
        self.lower, self.upper = tk.StringVar(panel), tk.StringVar(panel)
        self.notice = tk.StringVar(panel)
        ttk.Label(panel, text=self.path.name, wraplength=440).grid(row=0, column=0, columnspan=2, sticky='w')
        def field(row, label, var):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky='w', padx=(0, 8))
            entry = ttk.Entry(panel, textvariable=var, width=28)
            entry.grid(row=row, column=1, sticky='ew', pady=3)
            return entry
        first = field(1, 'Must have', self.required)
        field(2, 'Optional', self.optional)
        ttk.Label(panel, text='Separate symbols with spaces or commas. Unlisted elements are excluded.\n'
                  'Leave both fields empty for unrestricted composition.').grid(row=3, columnspan=2, sticky='w')
        ttk.Label(panel, text='Search range').grid(row=4, column=0, sticky='w')
        ttk.Combobox(panel, textvariable=self.mode, values=RANGE_MODES, state='readonly').grid(row=4, column=1, sticky='ew')
        self.min_entry = field(5, 'From', self.lower)
        self.max_entry = field(6, 'To', self.upper)
        self.wave_entry = field(7, 'Wavelength (Å)', self.wave_text)
        if self.wave is not None:
            self.wave_text.set(str(self.wave))
        ttk.Label(panel, textvariable=self.notice, wraplength=440).grid(row=8, columnspan=2, sticky='w')
        self.mode.trace_add('write', self.refresh)
        self.wave_text.trace_add('write', lambda *_: self.refresh(reset_bounds=False))
        self.refresh()
        if self.unit() and saved.get('lower') and saved.get('upper'):
            self.lower.set(saved['lower'])
            self.upper.set(saved['upper'])
        return first

    def unit(self):
        return {'2θ (°)': '2theta', 'Q (Å⁻¹)': 'q'}.get(self.mode.get())

    def effective_wave(self):
        if self.unit() == '2theta' and self.axis != '2theta' and self.wave is None:
            try:
                return float(self.wave_text.get())
            except ValueError:
                raise ValueError('Enter the scan wavelength in Å to use a 2θ range.') from None
        return self.wave

    def refresh(self, *_, reset_bounds=True):
        unit = self.unit()
        self.wave_entry.configure(state='normal' if unit == '2theta' and self.wave is None else 'disabled')
        for widget in (self.min_entry, self.max_entry):
            widget.configure(state='normal' if unit else 'disabled')
        if reset_bounds:
            self.lower.set('')
            self.upper.set('')
        try:
            values = coordinates(self.x, self.axis, unit, self.effective_wave()) if unit else self.x
            finite = values[np.isfinite(values)]
            if not len(finite):
                raise ValueError('No measured points are representable in this unit.')
            limits = float(finite.min()), float(finite.max())
            if unit and (reset_bounds or not (self.lower.get() or self.upper.get())):
                self.lower.set(str(limits[0]))
                self.upper.set(str(limits[1]))
            label = {'2theta': '° 2θ', 'q': 'Å⁻¹', 'd': 'Å'}[unit or self.axis]
            self.notice.set(f'Measured range  {limits[0]:.6g} – {limits[1]:.6g} {label}')
        except ValueError as exc:
            self.notice.set(str(exc))

    def validate(self):
        try:
            rules = composition(self.required.get(), self.optional.get())
            x, y = self.x, self.y
            wave = self.effective_wave()
            unit = self.unit()
            if unit:
                values = coordinates(x, self.axis, unit, wave)
                lo, hi = float(self.lower.get()), float(self.upper.get())
                if not np.isfinite([lo, hi]).all() or not 0 <= lo < hi or (unit == '2theta' and hi > 180):
                    raise ValueError('Enter an increasing, nonnegative range in the selected unit.')
                keep = (values >= lo) & (values <= hi)
                x, y = x[keep], y[keep]
            if len(x) < 2:
                raise ValueError('The search range must contain at least two measured points.')
            saved = dict(required=self.required.get(), optional=self.optional.get(), mode=self.mode.get(),
                         lower=self.lower.get(), upper=self.upper.get())
            atomic_write(self.preferences, lambda p: p.write_text(json.dumps(saved), encoding='utf-8'), overwrite=True)
            self.result = SearchPattern(x, y, rules, wave)
            return True
        except (OSError, ValueError) as exc:
            self.notice.set(str(exc))
            return False

    def buttonbox(self):
        buttons = ttk.Frame(self)
        buttons.pack(pady=8)
        ttk.Button(buttons, text='Run Search', command=self.ok).pack(side='left', padx=4)
        ttk.Button(buttons, text='Cancel', command=self.cancel).pack(side='left', padx=4)
        self.bind('<Return>', self.ok)
        self.bind('<Escape>', self.cancel)
