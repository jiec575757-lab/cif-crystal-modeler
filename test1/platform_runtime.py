"""Desktop integration shared by the source and bundled Windows releases."""
import os
from pathlib import Path
import subprocess
import sys


def documents_folder():
    """Use Windows' actual Documents folder, including redirected folders."""
    if sys.platform == 'win32':
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0:
            return Path(buffer.value)
    return Path.home() / 'Documents'


def data_folder(root):
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'CifBuilder'
    return Path(root)


def library_data_folder():
    """Installed libraries must not create databases inside site-packages."""
    override=os.environ.get('CIF_MODELER_DATA_DIR')
    if override:return Path(override).expanduser().resolve()
    if sys.platform=='win32':return data_folder(Path.home())
    if sys.platform=='darwin':return Path.home()/'Library/Application Support/CifBuilder'
    return Path(os.environ.get('XDG_DATA_HOME',Path.home()/'.local/share'))/'cif_modeler'


def output_folder(root):
    if sys.platform == 'win32':
        return documents_folder() / 'CIFBuilder' / 'outputs'
    return Path(root) / 'outputs/interactive'


def open_folder(path):
    path = Path(path).expanduser().resolve()
    if sys.platform == 'win32':
        os.startfile(str(path))
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
