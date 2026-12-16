"""Submit a batch file to the file chooser owned by a running Match! process."""
import os
from pathlib import Path
import subprocess
import sys
import time


CHOOSER = 'Please select the batch script file you would like to run:'

# Qt exposes the File menu through Windows UI Automation. Invoke may block
# until the modal file chooser closes, so run it separately from the chooser driver.
WINDOWS_MENU = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
$p = Get-Process -Id ([int]$env:XRD_MATCH_PID)
$root = [Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle)
function Named($name) {
    [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty, $name)
}
$file = $root.FindFirst(4, (Named 'File'))
if (!$file -or !$file.Current.IsEnabled) { throw 'Finish the open Match! dialog first.' }
$file.GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Expand()
$owner = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
for ($i=0; $i -lt 15; $i++) {
 foreach ($window in [Windows.Automation.AutomationElement]::RootElement.FindAll(2, $owner)) {
    $item = $window.FindFirst(4, (Named 'Run batch script...'))
    if ($item -and $item.Current.IsEnabled) {
        $item.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
        exit 0
    }
 }
 Start-Sleep -Milliseconds 100
}
throw 'The Match! Run batch script command is unavailable.'
"""


def _windows_submit(pid, script):
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL('user32', use_last_error=True)
    user.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.FindWindowExW.restype = wintypes.HWND
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetDlgItem.restype = wintypes.HWND
    user.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
        wintypes.LPARAM, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

    def chooser():
        hwnd = None
        while hwnd := user.FindWindowExW(None, hwnd, '#32770', CHOOSER):
            owner = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid:
                return hwnd
        return None

    if chooser():
        raise ValueError('Finish the open Match! batch dialog and try again.')
    with subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', WINDOWS_MENU],
            env={**os.environ, 'XRD_MATCH_PID': str(pid)}, creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as menu:
        try:
            deadline = time.monotonic() + 10
            while not (dialog := chooser()):
                if menu.poll() not in (None, 0):
                    detail = menu.stderr.read().decode(errors='replace').strip().splitlines()
                    raise ValueError(detail[0] if detail else 'The Windows Match! menu helper failed.')
                if time.monotonic() >= deadline:
                    raise ValueError('Timed out waiting for the Match! batch file chooser.')
                time.sleep(.08)
            # The shell's file chooser nests the filename combo inside a DirectUI host.
            edits = []
            buttons = []
            user.GetDlgCtrlID.argtypes = [wintypes.HWND]
            user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            user.EnumChildWindows.argtypes = [wintypes.HWND, callback, wintypes.LPARAM]
            @callback
            def find_filename(child, _):
                classname = ctypes.create_unicode_buffer(64)
                user.GetClassNameW(child, classname, len(classname))
                if classname.value == 'Edit' and user.GetDlgCtrlID(child) == 1148:
                    edits.append(child)
                if classname.value == 'Button' and user.GetDlgCtrlID(child) == 1:
                    buttons.append(child)
                return True
            while not (edits and buttons):
                edits.clear()
                buttons.clear()
                user.EnumChildWindows(dialog, find_filename, 0)
                if time.monotonic() >= deadline:
                    raise ValueError('Could not identify the Match! file name field.')
                time.sleep(.05)
            edit = edits[0]
            # The shell restores the last folder and filename after creating the controls.
            time.sleep(.35)
            filename = ctypes.create_unicode_buffer(str(script))
            result = ctypes.c_size_t()
            # Select the existing name, then replace it as an edit so the shell
            # updates its filename model before its Open button is invoked.
            if not user.SendMessageTimeoutW(edit, 0x00B1, 0, -1, 2, 2000, ctypes.byref(result)):
                raise ValueError('The Match! filename field did not respond.')
            if not user.SendMessageTimeoutW(edit, 0x00C2, 1, ctypes.addressof(filename),
                    2, 2000, ctypes.byref(result)):
                raise ValueError('Match! did not accept the script path.')
            if not user.PostMessageW(buttons[0], 0x00F5, 0, 0):  # BM_CLICK on Open
                raise ValueError('Match! could not submit the batch chooser.')
            while chooser() == dialog:
                if time.monotonic() >= deadline:
                    raise ValueError('Match! has not closed its batch chooser.')
                time.sleep(.08)
            try:
                menu.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        finally:
            if menu.poll() is None:
                menu.kill()  # Only the short-lived menu helper, never Match!.


def submit_script(pid, script):
    if sys.platform == 'win32':
        _windows_submit(pid, script)
    elif sys.platform.startswith('linux'):
        # The distribution's AT-SPI bindings belong to its system Python.
        helper = Path(__file__).with_name('match_atspi.py')
        try:
            result = subprocess.run(['/usr/bin/python3', str(helper), str(pid), str(script)],
                                    capture_output=True, text=True, timeout=18)
        except subprocess.TimeoutExpired as exc:
            raise ValueError('Match! did not respond to desktop accessibility.') from exc
        if result.returncode:
            raise ValueError(result.stderr.strip() or 'Could not submit the script to Match!.')
    else:
        raise ValueError('Automatic Match! window control is available on Windows and Linux.')
