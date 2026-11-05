"""Quiet, dependency-free desktop styling shared by the CIF workspace."""
import tkinter as tk
from tkinter import font as tkfont, ttk


COLORS = {
    'background': '#FAF9F7', 'sidebar': '#F0EFEB', 'surface': '#FFFFFF',
    'text': '#242622', 'muted': '#75776F', 'border': '#E2E1DB',
    'hover': '#E8E7E1', 'selected': '#E0E2DA', 'primary': '#292D28',
    'primary_hover': '#42483F', 'accent': '#426A53',
    'selection': '#DCE8DC', 'warning': '#94612D',
}


def apply_theme(root, family):
    """Use portable ttk primitives; no theme engine or external font download."""
    c = COLORS
    root.configure(background=c['background'])
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont',
                 'TkCaptionFont', 'TkSmallCaptionFont', 'TkIconFont', 'TkTooltipFont'):
        tkfont.nametofont(name, root=root).configure(family=family, size=10)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=(family, 10), background=c['background'],
                    foreground=c['text'], bordercolor=c['border'],
                    lightcolor=c['background'], darkcolor=c['border'],
                    focuscolor=c['accent'])
    style.configure('TFrame', background=c['background'])
    style.configure('Surface.TFrame', background=c['surface'])
    style.configure('Sidebar.TFrame', background=c['sidebar'])
    style.configure('TLabel', background=c['background'], foreground=c['text'])
    style.configure('TButton', background=c['surface'], foreground=c['text'],
                    borderwidth=1, relief='flat', padding=(13, 7),
                    lightcolor=c['surface'], darkcolor=c['surface'])
    style.map('TButton', background=[('disabled', c['background']), ('pressed', c['selected']),
                                   ('active', '#F0F1EC')],
              foreground=[('disabled', '#AAAFA5')],
              bordercolor=[('focus', c['accent']), ('!focus', c['border'])])
    style.configure('Primary.TButton', background=c['primary'], foreground='white',
                    padding=(20, 9), bordercolor=c['primary'],
                    lightcolor=c['primary'], darkcolor=c['primary'])
    style.map('Primary.TButton', background=[('disabled', '#C4C7BF'),
                                            ('active', c['primary_hover'])],
              foreground=[('disabled', '#F5F5F2'), ('!disabled', 'white')],
              bordercolor=[('focus', c['accent']), ('!focus', c['primary'])])
    style.configure('Quiet.TButton', background=c['background'], borderwidth=0,
                    padding=(10, 6), foreground=c['muted'])
    style.map('Quiet.TButton', background=[('active', c['hover'])])
    style.configure('TEntry', fieldbackground=c['surface'], padding=(10, 8),
                    borderwidth=1, insertcolor=c['text'])
    style.map('TEntry', bordercolor=[('focus', c['accent'])],
              fieldbackground=[('disabled', '#EEEFEA')])
    style.configure('TCombobox', fieldbackground=c['surface'], padding=(9, 7),
                    arrowsize=13, borderwidth=1)
    style.map('TCombobox', fieldbackground=[('readonly', c['surface']), ('disabled', '#EEEFEA')],
              foreground=[('readonly', c['text'])], selectbackground=[('readonly', c['surface'])],
              selectforeground=[('readonly', c['text'])], bordercolor=[('focus', c['accent'])])
    style.configure('TSpinbox', fieldbackground=c['surface'], padding=(7, 5), arrowsize=12)
    style.configure('TCheckbutton', padding=(0, 5), indicatormargin=(0, 0, 7, 0),
                    indicatorbackground=c['surface'])
    style.map('TCheckbutton', background=[('active', c['background'])],
              indicatorbackground=[('selected', c['accent'])])
    style.configure('TNotebook', tabmargins=(0, 0, 0, 0), borderwidth=0,
                    background=c['background'])
    style.configure('TNotebook.Tab', background=c['background'], padding=(16, 10),
                    borderwidth=0, foreground=c['muted'])
    style.map('TNotebook.Tab', background=[('selected', c['surface']), ('active', '#F1F1EC')],
              foreground=[('selected', c['text'])], padding=[('selected', (16, 10))])
    style.configure('TLabelframe', borderwidth=1, relief='solid', background=c['background'])
    style.configure('TLabelframe.Label', foreground=c['muted'], font=(family, 10))
    style.configure('TSeparator', background=c['border'])
    style.configure('Vertical.TScrollbar', background='#D7D9D0', troughcolor=c['background'],
                    borderwidth=0, arrowsize=11, width=10)
    style.configure('Horizontal.TScrollbar', background='#D7D9D0', troughcolor=c['background'],
                    borderwidth=0, arrowsize=11, width=10)
    style.configure('TProgressbar', background=c['accent'], troughcolor='#E7EAE2',
                    borderwidth=0, thickness=5)
    # Text also covers the custom selectable labels and app-owned dialogs.
    for option, value in {
        '*Text.background': c['surface'], '*Text.foreground': c['text'],
        '*Text.selectBackground': c['selection'], '*Text.selectForeground': c['text'],
        '*Text.insertBackground': c['text'], '*Text.highlightBackground': c['border'],
        '*Text.highlightColor': c['accent'], '*Text.highlightThickness': 1,
        '*Text.borderWidth': 0, '*Text.padX': 14, '*Text.padY': 12,
        '*Text.font': (family, 11), '*Text.relief': 'flat',
        '*TCombobox*Listbox.background': c['surface'],
        '*TCombobox*Listbox.foreground': c['text'],
        '*TCombobox*Listbox.selectBackground': c['selection'],
        '*TCombobox*Listbox.selectForeground': c['text'],
    }.items():
        root.option_add(option, value)
    return c


def panel(parent, *, padding=20):
    frame = tk.Frame(parent, bg=COLORS['surface'], highlightthickness=1,
                     highlightbackground=COLORS['border'], bd=0, padx=padding, pady=padding)
    return frame


def scroll_frame(parent):
    """A local scroll region, including Linux wheel events, without bind_all."""
    canvas = tk.Canvas(parent, bg=COLORS['background'], highlightthickness=0,
                       borderwidth=0, height=160)
    bar = ttk.Scrollbar(parent, orient='vertical', command=canvas.yview)
    def sync_bar(first, last):
        bar.set(first, last)
        needed = float(first) > 0 or float(last) < .999
        if needed and not bar.winfo_manager():
            bar.pack(side='right', fill='y', before=canvas)
        elif not needed and bar.winfo_manager():
            bar.pack_forget()
    canvas.configure(yscrollcommand=sync_bar)
    canvas.pack(side='left', fill='both', expand=True)
    inner = ttk.Frame(canvas)
    window = canvas.create_window((0, 0), window=inner, anchor='nw')
    inner.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
    canvas.bind('<Configure>', lambda e: canvas.itemconfigure(window, width=e.width))
    # A unique bindtag scopes wheel handling to this region and is removed with
    # the canvas, so moving between pages never leaves a dead global binding.
    tag = 'CifScroll' + str(canvas)
    def wheel(event):
        if canvas.winfo_height() >= inner.winfo_reqheight():
            return
        units = (-1 if event.num == 4 else 1) if event.num in (4, 5) else (-1 if event.delta > 0 else 1)
        canvas.yview_scroll(units * 3, 'units')
        return 'break'
    for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
        canvas.bind_class(tag, sequence, wheel)
    def tag_children():
        if not canvas.winfo_exists():
            return
        todo = [inner, canvas]
        while todo:
            widget = todo.pop()
            # Entries and comboboxes keep their native wheel behavior.
            label = isinstance(widget, tk.Text) and str(widget.cget('highlightthickness')) == '0'
            if label or not isinstance(widget, (tk.Text, ttk.Combobox, ttk.Spinbox)):
                tags = widget.bindtags()
                if tag not in tags:
                    widget.bindtags((tags[0], tag, *tags[1:]))
            todo.extend(widget.winfo_children())
    canvas.after_idle(tag_children)
    def cleanup(event):
        if event.widget is canvas:
            for sequence in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                canvas.unbind_class(tag, sequence)
    canvas.bind('<Destroy>', cleanup)
    return inner
