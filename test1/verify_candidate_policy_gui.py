#!/usr/bin/env python3
"""Smoke-test the candidate explanation in the real Tk results window."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

import argparse
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import time

from PIL import ImageGrab
from cif_gui import CifApp


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    args = parser.parse_args(argv)
    path = args.report.resolve(); result = json.loads(path.read_text())
    root = tk.Tk(); ttk.Style(root).theme_use('clam'); app = CifApp(root)
    try:
        app.request = result['request']; app.show_result(result); root.update()
        widgets = [widget for widget in app.body.winfo_children() if isinstance(widget, tk.Text)]
        assert len(widgets) == 1
        content = widgets[0].get('1.0', 'end-1c')
        for expected in ['候补说明:', '选择规则:', '采用的假设:', '待核验原句:', '未知字段:', '其他候选与当前模型的差异:']:
            assert expected in content, expected
        for sentence in result['pending_sentences']:
            assert sentence['text'] in content
        for candidate in result['candidate_differences']:
            assert '候选 ' + str(candidate['rank']) in content
        time.sleep(.25); root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        screenshot = path.parent / 'candidate_policy_result_window.png'
        ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height())).save(screenshot)
        verification = {'passed': True, 'report': str(path), 'screenshot': str(screenshot),
                        'pending_sentences_displayed': len(result['pending_sentences']),
                        'candidate_differences_displayed': len(result['candidate_differences'])}
        (path.parent / 'gui_verification.json').write_text(json.dumps(verification, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(verification, ensure_ascii=False, indent=2))
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
