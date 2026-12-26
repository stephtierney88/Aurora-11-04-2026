"""Switchable readable/archive evidence display; selection never performs a read."""
import tkinter as tk
from tkinter import ttk

from aurora_transcript_projection import pretty, readable_result
from aurora_panel_layout import FocusViewport


class ArchiveViewport(FocusViewport):
    """Keep archive controls and evidence reachable when headers exceed the window."""
    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        # Keep the existing canvas tab stop, but make its focus observable.
        self.canvas.configure(highlightthickness=1,
            highlightbackground=self.canvas.cget('background'), highlightcolor='#80c7ff')


class TranscriptDetail(ttk.Frame):
    def __init__(self, parent, *, readable_formatter=None):
        super().__init__(parent)
        self.readable_formatter = readable_formatter or readable_result
        self.value = {}; self.mode = tk.StringVar(value='Readable')
        self.columnconfigure(0, weight=1); self.rowconfigure(1, weight=1)
        bar = ttk.Frame(self); bar.grid(row=0, column=0, columnspan=2, sticky='ew', pady=(0, 4))
        ttk.Label(bar, text='View:').pack(side='left', padx=(0, 6))
        self.picker = ttk.Combobox(bar, textvariable=self.mode, values=('Readable', 'Raw JSON'), state='readonly', width=12)
        self.picker.pack(side='left'); self.picker.bind('<<ComboboxSelected>>', lambda _e: self.render())
        # Read-only text must still be reachable for keyboard scrolling/selection.
        self.text = tk.Text(self, wrap='word', state='disabled', takefocus=True,
            bg='#131c2b', fg='#e9eef5', height=12, width=25,
            highlightthickness=1, highlightbackground='#40536b', highlightcolor='#80c7ff')
        self.text.grid(row=1, column=0, sticky='nsew')
        scroll = ttk.Scrollbar(self, command=self.text.yview); scroll.grid(row=1, column=1, sticky='ns')
        self.text.configure(yscrollcommand=scroll.set)
        self.text.bind('<Tab>', lambda _e: self._advance_focus(False))
        self.text.bind('<Shift-Tab>', lambda _e: self._advance_focus(True))

    def _advance_focus(self, backwards):
        target = self.text.tk_focusPrev() if backwards else self.text.tk_focusNext()
        if target is not None:target.focus_set()
        return 'break'

    def show(self, value, *, preserve_view=False):
        """Optionally retain reading position; never preserve changed selected text."""
        selected=[]
        if preserve_view:
            xview=self.text.xview();top=self.text.index('@0,0');top_box=self.text.bbox(top)
            ranges=self.text.tag_ranges('sel')
            selected=[(str(a),str(b),self.text.get(a,b)) for a,b in zip(ranges[::2],ranges[1::2])]
        self.value = value
        self.render()
        if preserve_view:
            # Wrapped Text layout is lazy: a saved fractional yview can drift
            # each time the buffer is replaced. Restore a character/pixel anchor.
            self.text.xview_moveto(xview[0]);self.text.yview(top)
            new_box=self.text.bbox(top)
            if top_box and new_box:self.text.yview_scroll(new_box[1]-top_box[1],'pixels')
            for start,end,text in selected:
                if self.text.get(start,end)==text:self.text.tag_add('sel',start,end)

    def render(self):
        content = pretty(self.value) if self.mode.get() == 'Raw JSON' else self.readable_formatter(self.value)
        self.text.configure(state='normal'); self.text.delete('1.0', 'end')
        self.text.insert('1.0', content); self.text.configure(state='disabled')
