"""Linux desktop helper, executed with the system Python and python3-pyatspi."""
import sys
import time


def submit(pid, filename):
    import pyatspi

    desktop = pyatspi.Registry.getDesktop(0)
    app = next((a for a in desktop if a and a.get_process_id() == pid), None)
    if app is None:
        raise ValueError('Match! is unavailable through desktop accessibility. Enable Qt accessibility on the workstation.')

    def find(root, predicate):
        return pyatspi.utils.findDescendant(root, predicate)

    def activate(node):
        if node is None:
            raise ValueError('Could not identify the required Match! control.')
        action = node.queryAction()
        if not action.nActions or not action.doAction(0):
            raise ValueError('Match! did not accept the requested menu action.')

    def chooser():
        return find(app, lambda n: n.getRoleName() in ('dialog', 'file chooser') and
                    'batch script' in n.name.lower())

    def wait_for(get):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            node = get()
            if node is not None:
                return node
            time.sleep(.08)
        raise ValueError('Could not identify the Match! batch file chooser or menu.')

    if chooser():
        raise ValueError('Finish the open Match! batch dialog and retry.')
    activate(find(app, lambda n: n.getRoleName() in ('menu', 'menu item') and n.name == 'File'))
    activate(wait_for(lambda: find(app, lambda n: n.getRoleName() == 'menu item' and
                                    n.name.lower().startswith('run batch script'))))
    dialog = wait_for(chooser)
    def is_filename(n):
        if n.getRoleName() not in ('text', 'entry') or not n.getState().contains(pyatspi.STATE_EDITABLE):
            return False
        labels = [n.name or '']
        for relation in n.getRelationSet():
            if relation.getRelationType() == pyatspi.RELATION_LABELLED_BY:
                labels.extend(relation.getTarget(i).name or '' for i in range(relation.getNTargets()))
        return any(label.lower().strip(': ') in ('file name', 'name', 'location') for label in labels)

    entry = find(dialog, is_filename)
    if entry is None:
        raise ValueError('Could not identify the file name field in the Match! chooser.')
    entry.queryEditableText().setTextContents(filename)
    if entry.queryText().getText(0, -1) != filename:
        raise ValueError('Match! did not accept the script path.')
    activate(find(dialog, lambda n: n.getRoleName() == 'push button' and n.name.lower() == 'open'))


if __name__ == '__main__':
    try:
        submit(int(sys.argv[1]), sys.argv[2])
    except ImportError:
        sys.exit('Automatic Match! window control requires python3-pyatspi in the workstation system Python.')
    except Exception as exc:
        sys.exit(str(exc))
