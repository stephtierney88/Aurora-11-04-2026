"""Optional navigation drafts; explicit versioned publication through the shared worker."""
import json
import tkinter as tk
from tkinter import messagebox, ttk
import uuid

from aurora_panel_layout import FlowBar, bind_label_wrap, fit_popout_window, ui_scale
from aurora_transcript_detail import ArchiveViewport, TranscriptDetail
from aurora_transcript_explorer import TranscriptJob, catalog_identity
from aurora_transcript_navigation import normalize_navigation


def parse_draft(text, conversation_id):
    """Bound parsing before dispatch, then use the same strict schema as publication."""
    if len(text.encode('utf-8')) > 128 * 1024:
        raise ValueError('Editor text exceeds 128 KiB. Normalized metadata must fit 96 KiB.')
    value = normalize_navigation(json.loads(text))
    if value['conversation_id'] != conversation_id:
        raise ValueError('Draft belongs to another conversation.')
    return value


def readable_publication(value):
    if not value:
        return 'Read current versions, edit a draft, then Preview. Only Publish writes navigation metadata.'
    lines = ['Result: ' + str(value.get('status', 'unknown'))]
    if value.get('error'): lines.append(value['error'])
    request = value.get('request', {})
    for label, field, data in (
        ('Edit ID', 'edit_id', value), ('Source catalogue version', 'catalog_version', request or value),
        ('Current navigation version', 'navigation_version', value), ('Predecessor version', 'parent_version', request),
        ('Predecessor revision', 'parent_revision_id', request), ('Preview hash', 'request_hash', value),
        ('Candidate / published revision', 'after_revision_id', value), ('Before version', 'before_version', value),
        ('After version', 'after_version', value), ('Current bytes match', 'current_matches', value),
        ('Publication receipt', 'publication_status', value)):
        if field in data: lines.append(label + ': ' + str(data[field] if data[field] is not None else 'none'))
    if 'changed' in value: lines.append('Changes current navigation: ' + ('yes' if value['changed'] else 'no (no-op)'))
    if value.get('counts'): lines.append('Counts: ' + json.dumps(value['counts']))
    if 'duplicate' in value: lines.append('Duplicate request: ' + str(value['duplicate']))
    if value.get('status') == 'uncertain':
        lines.append('UNCERTAIN: inspect this exact edit ID. Matching bytes do not replace a missing receipt. No automatic retry.')
    lines.extend(['', value.get('scope', ''), 'Navigation metadata only. Transcript originals and active context are not replaced or attached.',
                  'Raw JSON shows the full normalized draft and exact evidence.'])
    return '\n'.join(lines)


class NavigationEditor(tk.Toplevel):
    def __init__(self, navigator):
        super().__init__(navigator); self.withdraw(); self.navigator = navigator; self.path = navigator.path
        self.cid = catalog_identity(self.path.name); self.closed = False; self.job = None; self.callback = None
        self.base = None; self.preview_result = None; self.preview_text = None; self.last_result = None
        self.terminal = False; self.operation = None
        self.title('Aurora — Navigation draft'); self.configure(bg='#0b1220'); self.minsize(360, 400)
        fit_popout_window(self, round(900*ui_scale(navigator)), round(820*ui_scale(navigator)), navigator.browser.panel.app)
        self.viewport = ArchiveViewport(self); self.viewport.pack(fill='both', expand=True); body = self.viewport.inner
        body.columnconfigure(0, weight=1)
        label = ttk.Label(body, text=str(self.path)+'\nEdit chapters and collections separately from transcript events. Opening this window reads no files.')
        self.source_label = label
        label.grid(row=0, column=0, sticky='ew'); bind_label_wrap(label)
        top = FlowBar(body); top.grid(row=1, column=0, sticky='ew', pady=5)
        self.read_button = top.add(ttk.Button(top, text='Read current versions', command=self.read_current))
        self.use_button = top.add(ttk.Button(top, text='Use current draft', command=self.use_current))
        self.copy_button = top.add(ttk.Button(top, text='Copy draft', command=self.copy_draft))
        top.add(ttk.Button(top, text='Close', command=self.destroy))
        self.versions = tk.StringVar(value='Versions not loaded. Reading versions preserves your editor text.')
        label = ttk.Label(body, textvariable=self.versions); label.grid(row=2, column=0, sticky='ew'); bind_label_wrap(label)
        hint = ttk.Label(body, text='Advanced JSON draft · up to 64 chapters, 32 collections and 16 ranges per chapter; 96 KiB normalized. '
            'Each chapter needs chapter_id, title and ranges [{segment_id, start_seq, end_seq}]. Collections use collection_id, title and chapter_ids. '
            'Descriptions, keywords and explicit-timezone created_at/updated_at are optional. Event ranges are inclusive.')
        hint.grid(row=3, column=0, sticky='ew'); bind_label_wrap(hint)
        area = ttk.Frame(body); area.grid(row=4, column=0, sticky='nsew'); area.columnconfigure(0, weight=1); area.rowconfigure(0, weight=1)
        self.editor = tk.Text(area, height=12, width=25, wrap='word', undo=True, bg='#131c2b', fg='#e9eef5', insertbackground='#e9eef5')
        self.editor.grid(row=0, column=0, sticky='nsew'); scroll = ttk.Scrollbar(area, command=self.editor.yview)
        scroll.grid(row=0, column=1, sticky='ns'); self.editor.configure(yscrollcommand=scroll.set)
        self.editor.bind('<<Modified>>', self.changed)
        self.editor.bind('<Tab>', lambda _e:self.advance_focus(False)); self.editor.bind('<Shift-Tab>', lambda _e:self.advance_focus(True))
        actions = FlowBar(body); actions.grid(row=5, column=0, sticky='ew', pady=5)
        self.preview_button = actions.add(ttk.Button(actions, text='Preview publication', command=self.preview))
        self.publish_button = actions.add(ttk.Button(actions, text='Publish previewed draft', command=self.publish))
        self.cancel_button = actions.add(ttk.Button(actions, text='Cancel operation', command=self.cancel))
        receipts = FlowBar(body); receipts.grid(row=6, column=0, sticky='ew', pady=4)
        receipts.add(ttk.Label(receipts, text='Edit ID:')); self.edit_id = tk.StringVar()
        self.id_entry = ttk.Entry(receipts, textvariable=self.edit_id, width=32); receipts.add(self.id_entry)
        self.inspect_button = receipts.add(ttk.Button(receipts, text='Inspect exact edit', command=self.inspect))
        self.detail = TranscriptDetail(body, readable_formatter=readable_publication); self.detail.grid(row=7, column=0, sticky='nsew'); self.detail.show({})
        self.status = tk.StringVar(value='Unsaved draft. Read versions first. Closing discards this editor text; Copy draft retains it on your clipboard.')
        label = ttk.Label(body, textvariable=self.status); label.grid(row=8, column=0, sticky='ew', pady=5); bind_label_wrap(label)
        self.set_text(dict(version=1, conversation_id=self.cid, chapters=[], collections=[]))
        self.edit_id.trace_add('write', lambda *_:self.controls())
        self.protocol('WM_DELETE_WINDOW', self.destroy); self.bind('<Escape>', lambda _e:self.destroy())
        self.controls(); self.deiconify()

    def contents(self): return self.editor.get('1.0', 'end-1c')

    def advance_focus(self, backwards):
        target = self.editor.tk_focusPrev() if backwards else self.editor.tk_focusNext()
        if target is not None: target.focus_set()
        return 'break'

    def set_text(self, draft):
        self.editor.delete('1.0', 'end'); self.editor.insert('1.0', json.dumps(draft, ensure_ascii=False, indent=2))
        self.editor.edit_modified(False); self.invalidate()

    def invalidate(self):
        self.preview_result = None; self.preview_text = None; self.controls()

    def changed(self, _event=None):
        if self.editor.edit_modified():
            self.editor.edit_modified(False); self.invalidate()
            self.status.set('Draft changed. Preview is invalidated; no publication occurred.' if not self.terminal else
                            'Draft retained. This window already attempted publication; inspect its edit ID before starting a new edit.')

    def controls(self):
        busy = self.job is not None
        for button, enabled in ((self.read_button, not self.terminal), (self.use_button, self.base is not None and not self.terminal),
            (self.preview_button, self.base is not None and not self.terminal),
            (self.publish_button, self.preview_result is not None and not self.terminal), (self.copy_button, True),
            (self.inspect_button, bool(self.edit_id.get().strip()))):
            button.configure(state='normal' if enabled and not busy else 'disabled')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        self.editor.configure(state='disabled' if busy else 'normal'); self.id_entry.configure(state='disabled' if busy else 'normal')

    def read_current(self):
        if self.job is not None or self.terminal: return
        self.base = None; self.invalidate(); self.versions.set('Reading current versions; editor text is preserved…')
        self.start(dict(operation='navigation_current'))

    def use_current(self):
        if self.job is not None or self.terminal or self.base is None: return
        draft = self.base.get('draft') or dict(version=1, conversation_id=self.cid, chapters=[], collections=[])
        if self.contents() != json.dumps(draft, ensure_ascii=False, indent=2) and not messagebox.askokcancel(
                'Replace editor text?', 'Use the loaded current draft in this editor? Unsaved text will be replaced. No file will be changed.', parent=self): return
        self.set_text(draft); self.status.set('Loaded current draft copied into editor. No publication; edit then Preview.')

    def copy_draft(self):
        if self.job is None:
            self.clipboard_clear(); self.clipboard_append(self.contents()); self.status.set('Copied draft text; no files or context changed.')

    def preview(self):
        if self.job is not None or self.terminal or self.base is None: return
        self.invalidate()
        try: draft = parse_draft(self.contents(), self.cid)
        except (ValueError, RecursionError) as error:
            self.status.set('Draft rejected: '+str(error)); return
        self.preview_text = self.contents()
        self.start(dict(operation='navigation_publish_preview', expected_version=self.base['catalog_version'],
                        expected_navigation_version=self.base['navigation_version'], draft=draft))

    def publish(self):
        if self.job is not None or self.terminal or self.preview_result is None: return
        if self.contents() != self.preview_text:
            self.invalidate(); self.status.set('Draft changed. Preview again.'); return
        result = self.preview_result; request = result['request']; self.edit_id.set(uuid.uuid4().hex); self.terminal = True
        self.invalidate()
        self.start(dict(operation='navigation_publish', expected_version=request['catalog_version'],
            expected_navigation_version=request['parent_version'], draft=request['draft'], preview_hash=result['request_hash'], edit_id=self.edit_id.get()))

    def inspect(self):
        if self.job is None and self.edit_id.get().strip():
            self.invalidate(); self.start(dict(operation='navigation_status', edit_id=self.edit_id.get().strip()))

    def start(self, request):
        self.operation = request['operation']; self.last_result = None
        self.status.set('Local navigation operation running…'); self.detail.show({})
        try: self.job = TranscriptJob(self.path.parent, dict(request, catalog_file=self.path.name), timeout=35)
        except (OSError, ValueError, RuntimeError) as error:
            self.finish(dict(status='uncertain' if self.operation=='navigation_publish' else 'error', error=str(error),
                             edit_id=request.get('edit_id'), replay_allowed=False)); return
        self.controls(); self.callback = self.after(40, self.poll)

    def poll(self):
        self.callback = None
        if self.closed or self.job is None: return
        result = self.job.poll()
        if result is None: self.callback = self.after(40, self.poll); return
        self.job = None; self.finish(result)

    def finish(self, result):
        self.last_result = result; self.detail.show(result); status = result.get('status')
        if self.operation == 'navigation_current':
            if status in ('available', 'empty') and result.get('catalog_version'):
                self.base = result
                self.versions.set('Source catalogue: '+result['catalog_version']+'\nNavigation pointer: '+str(result['navigation_version'] or 'none (first publication)')+
                    '\nReceipt: '+str(result.get('publication_status', 'no current navigation'))+
                    (' · source catalogue DIFFERS from saved revision' if result.get('source_catalogue_matches') is False else ''))
                self.status.set('Versions loaded; editor text unchanged. Use current draft to copy existing chapters before editing.')
            else:
                self.base = None; self.versions.set('No usable base versions. Read current versions again explicitly.'); self.status.set(result.get('error') or str(status))
        elif self.operation == 'navigation_publish_preview' and status == 'preview' and self.contents() == self.preview_text:
            self.preview_result = result
            self.status.set('Review the normalized draft in Raw JSON and the versions/counts below. Publish is explicit and metadata-only.')
        else:
            self.invalidate()
            self.status.set(result.get('error') or ('Edit '+str(result.get('edit_id', ''))+': '+str(status)+'. No automatic retry.'))
            if self.operation == 'navigation_publish':
                if status not in ('applied', 'unchanged'):
                    self.status.set('Publication not confirmed. Inspect exact edit ID '+self.edit_id.get()+'. Draft retained; no automatic retry.')
                else:
                    self.status.set('Publication '+str(status)+'. Inspect this receipt as needed; reopen the editor for a new edit. Draft retained.')
                self.navigator.status.set('Navigation publication attempted. Existing browser revision is frozen; Load current explicitly. Edit ID: '+self.edit_id.get())
        self.controls()

    def cancel(self):
        if self.callback is not None: self.after_cancel(self.callback); self.callback = None
        if self.job is not None:
            result = self.job.cancel(); self.job = None; self.invalidate(); self.finish(result)
        self.controls()

    def destroy(self):
        if not self.closed: self.cancel(); self.closed = True
        super().destroy()
