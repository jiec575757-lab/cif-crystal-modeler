"""Selectable display text and clipboard actions shared by the Tk interface."""
import math
import tkinter as tk
from tkinter import font as tkfont, ttk


def _content(widget):
    if isinstance(widget, tk.Text):
        return widget.get('1.0', 'end-1c')
    if isinstance(widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Spinbox, ttk.Spinbox)):
        return widget.get()
    return str(widget.cget('text'))


def _selection(widget):
    try:
        if isinstance(widget, tk.Text):
            return widget.get('sel.first', 'sel.last')
        return widget.get()[widget.index('sel.first'):widget.index('sel.last')]
    except (tk.TclError, AttributeError):
        return None


def copy_text(widget, *, all_text=False):
    """Copy from this widget, without using another widget's X selection."""
    value = _content(widget) if all_text else _selection(widget)
    if value is not None:
        widget.clipboard_clear()
        widget.clipboard_append(value)
    return 'break'


def _select_all(event):
    widget = event.widget
    widget.focus_set()
    if isinstance(widget, tk.Text):
        widget.tag_add('sel', '1.0', 'end-1c')
        widget.mark_set('insert', '1.0')
    else:
        widget.selection_range(0, 'end')
        widget.icursor('end')
    return 'break'


def install_copy_support(root):
    """Install once per Tk interpreter; keep normal editing and paste bindings."""
    if getattr(root, '_cif_copy_installed', False):
        return
    root._cif_copy_installed = True
    menu = tk.Menu(root, tearoff=False)

    def popup(event, caption=False):
        widget = event.widget
        menu.delete(0, 'end')
        if isinstance(widget, ttk.Notebook):
            try:
                value = widget.tab(widget.index(f'@{event.x},{event.y}'), 'text')
            except tk.TclError:
                return 'break'
            def copy_tab():
                widget.clipboard_clear(); widget.clipboard_append(value)
            menu.add_command(label='复制标签文字', command=copy_tab)
        elif caption:
            menu.add_command(label='复制文字', command=lambda: copy_text(widget, all_text=True))
        else:
            menu.add_command(label='复制选择', state='normal' if _selection(widget) else 'disabled',
                             command=lambda: copy_text(widget))
            menu.add_command(label='复制全部', command=lambda: copy_text(widget, all_text=True))
            menu.add_command(label='全选', command=lambda: _select_all(event))
            if str(widget.cget('state')) == 'normal':
                menu.add_separator()
                menu.add_command(label='剪切', state='normal' if _selection(widget) else 'disabled',
                                 command=lambda: widget.event_generate('<<Cut>>'))
                menu.add_command(label='粘贴', command=lambda: widget.event_generate('<<Paste>>'))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return 'break'

    for name in ['Text', 'Entry', 'TEntry', 'TCombobox', 'Spinbox', 'TSpinbox']:
        root.bind_class(name, '<Control-a>', _select_all)
        root.bind_class(name, '<Control-A>', _select_all)
        root.bind_class(name, '<Control-c>', lambda event: copy_text(event.widget))
        root.bind_class(name, '<Control-C>', lambda event: copy_text(event.widget))
        root.bind_class(name, '<Control-Insert>', lambda event: copy_text(event.widget))
        root.bind_class(name, '<<Copy>>', lambda event: copy_text(event.widget))
        root.bind_class(name, '<Button-3>', popup)
    for name in ['Button', 'TButton', 'TCheckbutton', 'TRadiobutton', 'TLabel', 'TLabelframe', 'TNotebook']:
        root.bind_class(name, '<Button-3>', lambda event: popup(event, caption=True))


class CopyableLabel(tk.Text):
    """A borderless read-only label with selectable text and automatic height.

    Accept the Label options used by this app, including dynamic textvariables.
    Text width uses character columns; wraplength is a pixel limit.
    """
    def __init__(self, master, *, text='', textvariable=None, wraplength=850,
                 justify='left', width=None, **options):
        self._text = ''
        self._variable = None
        self._trace = None
        self._fit_id = None
        self._wraplength = wraplength
        self._column_width = width
        self._justify = justify
        options.setdefault('font', 'TkDefaultFont')
        try:
            background = master.cget('background')
        except tk.TclError:
            style = master.cget('style') if 'style' in master.keys() else ''
            background = ttk.Style(master).lookup(style or master.winfo_class(), 'background')
        options.setdefault('background', background or ttk.Style(master).lookup('TFrame', 'background') or '#f0f0f0')
        options.setdefault('foreground', ttk.Style(master).lookup('TLabel', 'foreground') or '#000000')
        super().__init__(master, height=1, width=width or 1, wrap='word', borderwidth=0,
                         highlightthickness=0, padx=0, pady=0, exportselection=False,
                         takefocus=True, cursor='xterm', **options)
        self.bind('<Configure>', self._schedule_fit)
        self.bind('<Map>', self._schedule_fit)
        self.bind('<Button-1>', lambda event: self.focus_set(), add='+')
        self._set_text(text)
        self._set_variable(textvariable)

    def _schedule_fit(self, event=None):
        if self._fit_id is None:
            self._fit_id = self.after_idle(self._fit)

    def _fit(self):
        self._fit_id = None
        # Hidden notebook pages have no laid-out width yet. Counting wrapped
        # lines at one pixel can request thousands of pixels of height.
        if not self.winfo_ismapped() or self.winfo_width() <= 1:
            return
        # Include Text's final newline to count the final displayed line.
        count = self.count('1.0', 'end', 'displaylines')
        height = max(1, count[0] if count else 1)
        if int(super().cget('height')) != height:
            super().configure(height=height)

    def _set_text(self, text):
        self._text = str(text)
        super().configure(state='normal')
        self.delete('1.0', 'end'); self.insert('1.0', self._text)
        self.tag_configure('layout', justify=self._justify)
        self.tag_add('layout', '1.0', 'end')
        font = tkfont.Font(root=self, font=super().cget('font'))
        pixels = max((font.measure(line) for line in self._text.splitlines()), default=0)
        limit = min(pixels, self._wraplength) if self._wraplength else pixels
        columns = self._column_width or max(1, math.ceil(limit / max(1, font.measure('0'))) + 1)
        super().configure(width=columns, state='disabled')
        self._schedule_fit()

    def _set_variable(self, variable):
        if self._variable is not None and self._trace is not None:
            self._variable.trace_remove('write', self._trace)
        self._variable = variable
        self._trace = None
        if variable is not None:
            self._set_text(variable.get())
            self._trace = variable.trace_add('write', lambda *_: self._set_text(variable.get()))

    def configure(self, cnf=None, **options):
        if cnf is None and not options:
            return super().configure()
        if isinstance(cnf, str):
            return super().configure(cnf)
        merged = dict(cnf or {}, **options)
        for key, attr in [('wraplength', '_wraplength'), ('justify', '_justify'), ('width', '_column_width')]:
            if key in merged:
                setattr(self, attr, merged.pop(key))
        variable = merged.pop('textvariable', self._variable)
        text = merged.pop('text', self._text)
        result = super().configure(**merged) if merged else None
        self._set_text(text)
        if variable is not self._variable:
            self._set_variable(variable)
        return result

    config = configure

    def cget(self, key):
        if key == 'text':
            return self._text
        if key == 'textvariable':
            return self._variable
        if key == 'wraplength':
            return self._wraplength
        if key == 'justify':
            return self._justify
        return super().cget(key)

    def destroy(self):
        if self._fit_id is not None:
            self.after_cancel(self._fit_id)
        self._set_variable(None)
        super().destroy()


def _show_message(title, message, *, parent):
    """App-owned messages let users select and copy warnings and file paths."""
    install_copy_support(parent.winfo_toplevel())
    window = tk.Toplevel(parent)
    window.title(title); window.transient(parent.winfo_toplevel())
    window.minsize(540, 220)
    frame = ttk.Frame(window, padding=20); frame.pack(fill='both', expand=True)
    family = tkfont.nametofont('TkDefaultFont', root=parent).actual('family')
    CopyableLabel(frame, text=title, font=(family, 14, 'bold')).pack(anchor='w', pady=(0, 10))
    body = ttk.Frame(frame); body.pack(fill='both', expand=True)
    text = tk.Text(body, width=68, height=min(14, max(5, str(message).count('\n') + 2)),
                   wrap='word', exportselection=False)
    bar = ttk.Scrollbar(body, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    bar.pack(side='right', fill='y'); text.pack(fill='both', expand=True)
    text.insert('1.0', str(message)); text.configure(state='disabled')
    row = ttk.Frame(frame); row.pack(fill='x', pady=(14, 0))
    ttk.Button(row, text='复制全部', command=lambda: copy_text(text, all_text=True)).pack(side='left')
    button = ttk.Button(row, text='确定', command=window.destroy); button.pack(side='right')
    window.bind('<Escape>', lambda event: window.destroy())
    window.bind('<Return>', lambda event: window.destroy())
    window.protocol('WM_DELETE_WINDOW', window.destroy)
    previous_grab = window.grab_current()
    window.grab_set(); text.focus_set()
    parent.wait_window(window)
    if previous_grab is not None and previous_grab.winfo_exists():
        previous_grab.grab_set()
    return 'ok'


def showerror(title, message, *, parent):
    return _show_message(title, message, parent=parent)


def showwarning(title, message, *, parent):
    return _show_message(title, message, parent=parent)


def showinfo(title, message, *, parent):
    return _show_message(title, message, parent=parent)
