#!/usr/bin/env python3
"""Exercise the real Tk information popup and its clipboard actions."""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gui_runtime import prepare_tk_runtime
prepare_tk_runtime()

import tkinter as tk
from tkinter import ttk
from cif_gui import CifApp
from gui_copy import copy_text
from input_reading import STRUCTURE_INFORMATION_PROMPT


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def main():
    root = tk.Tk()
    root.withdraw()
    app = CifApp(root)
    try:
        app.show_text()
        app.show_information_prompt()
        root.update()
        window, text = app.information_window, app.information_text
        expected = STRUCTURE_INFORMATION_PROMPT
        assert text.get('1.0', 'end-1c') == expected
        assert str(text.cget('state')) == 'disabled'
        assert len([w for w in descendants(window) if isinstance(w, tk.Text)]) == 1
        assert all(f'{i}. ' in expected for i in range(1, 12))
        text.tag_add('sel', '1.0', 'end-1c')
        copy_text(text)
        assert root.clipboard_get() == expected
        buttons = [w for w in descendants(window) if isinstance(w, ttk.Button)]
        next(b for b in buttons if b.cget('text') == '复制全部').invoke()
        assert root.clipboard_get() == expected
        app.show_information_prompt()
        assert app.information_window is window
        evidence = {'passed': True, 'items': 11, 'single_selectable_text_widget': True,
                    'selection_copy_across_paragraphs': True, 'copy_all_button': True,
                    'popup_reused': True, 'read_only': True,
                    'entry_page': '输入文本 / 粘贴结构描述 → 查看可复制的结构信息清单（11项）'}
        if len(sys.argv) > 1:
            target = Path(sys.argv[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(evidence, ensure_ascii=False))
    finally:
        app.close()


if __name__ == '__main__':
    main()
