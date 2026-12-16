from unittest.mock import Mock

from xrd_gui.gui import App, filedialog
from xrd_gui.settings import Preferences


def test_dialog_folders_follow_workspace_and_survive_restart(tmp_path, monkeypatch):
    old = tmp_path / 'old'
    new = tmp_path / 'new'
    old.mkdir()
    new.mkdir()
    config = tmp_path / 'integration.json'
    app = Mock()
    app.prefs = Preferences(config)
    app.prefs.remember('workspace', old)
    app.prefs.remember('input', old / 'raw')
    app.workspace.get.return_value = str(old)
    app.initialdir.side_effect = lambda *args: App.initialdir(app, *args)
    app.set_workspace.side_effect = lambda: App.set_workspace(app)
    app.workspace.set.side_effect = lambda path: setattr(app.workspace.get, 'return_value', path)
    assert app.initialdir('add_files', 'input') == str(old / 'raw')

    monkeypatch.setattr(filedialog, 'askdirectory', lambda **kwargs: str(new))
    App.browse_workspace(app)
    picker = Mock(side_effect=[(str(new / 'raw' / 'image.tif'),), ()])
    monkeypatch.setattr(filedialog, 'askopenfilenames', picker)
    for expected in (new, new / 'raw'):
        App.choose(app, 'add_files', multiple=True, legacy='input')
        assert picker.call_args.kwargs['initialdir'] == str(expected)

    app.prefs = Preferences(config)
    App.set_workspace(app)
    assert app.initialdir('add_files', 'input') == str(new / 'raw')
    assert app.initialdir('add_folder', 'input') == str(new)
    app.workspace.set(str(old))
    App.set_workspace(app)
    assert app.initialdir('add_files', 'input') == str(old)
