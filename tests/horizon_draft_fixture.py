"""Synthetic-only memory/receipt source shared by geometry and native GUI QA."""
import copy
from aurora_goal_store import MEMORY_RESULT_SCHEMA
from aurora_horizon_identity import HORIZON_FIELDS, HorizonIdentityLedger, parse_identity_arguments
from aurora_horizon_preview import build_horizon_refresh_preview
from aurora_horizon_provenance import make_write_evidence, updated_provenance
from aurora_horizon_draft import build_horizon_preservation_draft
from aurora_horizon_draft_commands import COMMAND, parse_draft_arguments, preservation_draft_view


class DraftFixture:
    def __init__(self):
        self.events=[];self.stores={f:[] for f in HORIZON_FIELDS.values()}
        field=HORIZON_FIELDS['immediate']
        self.stores[field]=['Older derived route: inspect the south doorway.',
                            'Keep the manual objective: check inventory before leaving.']
        self.ledger=HorizonIdentityLedger(self.stores);self.source='sha256:'+'a'*64
        for row,kind in zip(self.ledger.rows[field],['hierarchy','explicit']):
            event=make_write_evidence(kind,'hierarchy_sync' if kind=='hierarchy' else 'replace',
                **(dict(source_id='hierarchical_tasks',source_version=self.source) if kind=='hierarchy' else {}))
            row['provenance']=updated_provenance(None,event,content_changed=True,created=True)
        self.ledger.schema='aurora_horizon_identity_v2'
        self.projection=dict(candidates={f:[] for f in self.stores},caps={f:2 for f in self.stores},omitted_by_cap={f:0 for f in self.stores})
        self.projection['candidates'][field]=['New route candidate: inspect the north doorway after observing the screen.']
        self.projection['omitted_by_cap'][field]=1

    def snapshot(self):return copy.deepcopy((self.stores,self.ledger.export(),self.projection,self.source))

    def execute(self,command):
        name,args=command.split('(',1);args=args[:-1].split(',')
        self.events.append(dict(command=name))
        before=self.snapshot()
        try:
            if name=='PREVIEW_HORIZON_REFRESH':
                options=parse_identity_arguments(name,args)
                page=build_horizon_refresh_preview(self.stores,self.ledger,self.projection,self.source,
                    effective_sync='legacy',recording='record',**options)
            elif name==COMMAND:
                options=parse_draft_arguments(args)
                draft=build_horizon_preservation_draft(self.stores,self.ledger,self.projection,self.source,
                    options['selection'],effective_sync='legacy',recording='record')
                page=preservation_draft_view(draft,offset=options['offset'],limit=options['limit'])
            else:raise AssertionError('Unsupported synthetic command')
            result=dict(command=name,schema_version=MEMORY_RESULT_SCHEMA,success=True,changed=False,effect_status='unchanged',readback=page)
        except ValueError as error:
            result=dict(command=name,schema_version=MEMORY_RESULT_SCHEMA,success=False,changed=False,effect_status='unchanged',reason=str(error))
        assert self.snapshot()==before,'synthetic read mutated memory'
        return dict(terminal=True,memory_command_results=[result])


class FixtureClient:
    def __init__(self,fixture):self.fixture=fixture;self.pending=None;self.result=None;self.fail=False
    def start(self,command):
        self.pending=True;self.result=self.fixture.execute(command)
        if self.fail:self.result=dict(terminal=False,reason='Synthetic timeout: no automatic retry.')
    def poll(self):
        result=self.result;self.result=None;self.pending=None;return result
