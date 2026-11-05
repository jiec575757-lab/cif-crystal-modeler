"""Select the project's font-capable Tk on this Linux workstation.

The main Conda Tk was built without Xft and cannot render scalable CJK fonts.
An Ubuntu libtk package is extracted under .runtime; no system package or
Conda environment is replaced. Only GUI entry processes use this library.
"""
import os
from pathlib import Path
import sys


def prepare_tk_runtime():
    if not sys.platform.startswith('linux') or os.environ.get('CIF_GUI_NATIVE_TK'):
        return
    base=Path(__file__).resolve().parent/'.runtime/tk_native/extracted'
    tk_library=base/'usr/lib/x86_64-linux-gnu/libtk8.6.so'
    tcl_library=Path('/usr/lib/x86_64-linux-gnu/libtcl8.6.so')
    tk_scripts=base/'usr/share/tcltk/tk8.6'
    tcl_scripts=Path('/usr/share/tcltk/tcl8.6')
    if not all(p.exists() for p in [tk_library,tcl_library,tk_scripts/'tk.tcl',tcl_scripts/'init.tcl']):
        return
    env=os.environ.copy();env['CIF_GUI_NATIVE_TK']='1'
    env['LD_PRELOAD']=':'.join([str(tk_library),str(tcl_library),env.get('LD_PRELOAD','')]).rstrip(':')
    env['TK_LIBRARY']=str(tk_scripts);env['TCL_LIBRARY']=str(tcl_scripts)
    os.execvpe(sys.executable,[sys.executable,*sys.argv],env)
