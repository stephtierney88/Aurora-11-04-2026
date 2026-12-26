"""Workspace navigation worker; metadata preview/search and explicit bounded reads."""
import json
from pathlib import Path
import re
import sys

from aurora_execution_history_job import HistoryJob
from aurora_navigation_card import preview_workspace_navigation
from aurora_navigation_search import search_workspace_candidates
from aurora_summary_context import SummaryWorkspace
from aurora_selective_read import read_workspace_request


class WorkspaceNavigationJob(HistoryJob):
    WORKER_NAME='aurora_workspace_navigation.py'
    REQUEST_LIMIT=32*1024


def selected_workspace_sources(rows,selected,version):
    """Validate only selected exported rows; generated text must be saved explicitly first."""
    if not isinstance(version,str) or not re.fullmatch('[0-9a-f]{64}',version):
        raise ValueError('Workspace version unavailable. Refresh the Control Panel state first.')
    if not isinstance(rows,dict) or not isinstance(selected,(list,tuple)) or not 1<=len(selected)<=16:
        raise ValueError('Select 1–16 saved source records in Context first; empty never means all.')
    if any(not isinstance(identity,str) for identity in selected):raise ValueError('Selected source identities must be strings.')
    if len(set(selected))!=len(selected):raise ValueError('Duplicate selected source identity.')
    choices={}
    for identity in selected:
        row=rows.get(identity)
        if not isinstance(identity,str) or not re.fullmatch('[0-9a-f]{32}',identity) or not isinstance(row,dict) or row.get('kind')!='record' or row.get('id')!=identity:
            raise ValueError('Select saved source records only. Generated strings and live messages must be saved as explicit siblings first; nothing was silently omitted.')
        title=row.get('label','')
        if not isinstance(title,str) or len(title)>512:raise ValueError('Invalid exported source label; refresh the Control Panel state.')
        choices[identity]={'title':title}
    return choices


def preview_workspace_request(root,request):
    if not isinstance(request,dict) or request.get('operation')!='workspace_preview' or set(request)-{'operation','source_ids','expected_version','options','write_id'}:
        raise ValueError('Unsupported workspace navigation preview request.')
    if request.get('expected_version') is None:raise ValueError('Workspace preview requires the displayed source version.')
    return preview_workspace_navigation(SummaryWorkspace(root),request.get('source_ids'),
        expected_version=request['expected_version'],options=request.get('options'))


def search_workspace_request(root,request):
    if not isinstance(request,dict) or request.get('operation')!='workspace_search' or set(request)-{'operation','source_ids','expected_version','query','match','write_id'}:
        raise ValueError('Unsupported workspace navigation search request.')
    if request.get('expected_version') is None:raise ValueError('Workspace search requires the displayed source version.')
    return search_workspace_candidates(SummaryWorkspace(root),request.get('source_ids'),
        expected_version=request['expected_version'],query=request.get('query'),match=request.get('match','all'))


def worker(root):
    try:
        raw=sys.stdin.buffer.read(WorkspaceNavigationJob.REQUEST_LIMIT+1)
        if len(raw)>WorkspaceNavigationJob.REQUEST_LIMIT:raise ValueError('Workspace preview request exceeds byte bound.')
        request=json.loads(raw)
        operation=request.get('operation') if isinstance(request,dict) else None
        if operation=='workspace_read':result=read_workspace_request(root,request)
        elif operation=='workspace_search':result=search_workspace_request(root,request)
        else:result=preview_workspace_request(root,request)
    except (OSError,ValueError,TypeError,KeyError,RecursionError) as error:
        result=dict(status='error',error=str(error),actual_inclusion=False,scope='Operation rejected; no source or active context changed.')
    print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1]!='--worker':raise SystemExit('Use the Context navigation preview or the explicit preview CLI.')
    worker(Path(sys.argv[2]))
