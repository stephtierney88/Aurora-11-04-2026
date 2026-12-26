"""Panel launch recipes and real startup/packing, without opening a panel or model."""
import ast
import json
import os
from pathlib import Path
import offline_responses_smoke as harness
from offline_runtime_smoke import CONTRACT_IMPORT_GUARD, CONTRACT_FIXTURE


def run_smoke():
    tree=ast.parse((harness.ROOT/'aurora2_control_panel.py').read_text(encoding='utf-8-sig'))
    recipe=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='paused_runtime_options')
    scope={'os':os}
    exec(compile(ast.Module(body=[recipe],type_ignores=[]),'panel-launch-recipe','exec'),scope)
    recipes={mode:scope['paused_runtime_options'](mode,{}) for mode in ('load','test','skip')}
    scenario=r'''
import copy,json
from aurora_task_continuation import prepare_init_delivery
checks=[]
def check(name,condition):
    assert condition,name
    checks.append(name)
runtime.display_message=lambda *a,**k:None
runtime.character_name='fixture-no-handoff'
for mode,(flags,environment) in RECIPES.items():
    runtime.RUNTIME_SETTING_LOCKS['live']=False  # The shared harness locks live after its own initial parse.
    runtime.apply_cli_args(runtime.build_cli_parser().parse_args(flags))
    runtime.get_chat_history_store()[:]=[]
    runtime.init_prompt=''
    runtime.INIT_DELIVERY_MODE=environment.get('AURORA_INIT_DELIVERY','legacy')
    runtime.MAX_INIT_PROMPT_CHARS=int(environment.get('AURORA_MAX_INIT_PROMPT_CHARS','12000'))
    runtime.initialize_application()
    check(mode+' remains offline',not runtime.SEND_TO_MODEL and not runtime.ENABLE_MODEL_RESPONSES)
    check(mode+' has no input permissions',runtime.EXECUTION_MODE=='safe' and runtime.ACTIVE_ACTION_MODE=='none')
    if mode=='skip':
        check('No Init is actually empty',runtime.init_prompt=='' and not runtime.get_chat_history_store())
        continue
    expected=Path('aurora2_init.txt').read_text().strip() if mode=='load' else runtime.test_init_prompt
    check(mode+' exact loaded text',runtime.init_prompt==expected)
    check(mode+' correct source',('aurora2_init.txt' in runtime.runtime_state['init_prompt_source']) if mode=='load'
          else runtime.runtime_state['init_prompt_source'].startswith('built-in short prompt'))
    entries=[e for e in runtime.get_chat_history_store() if e.get('Exemption')=='Init']
    check(mode+' retained Init once',len(entries)==1)
    runtime.initialize_application()
    check(mode+' repeated initialization retains duplicate protection',len([e for e in runtime.get_chat_history_store() if e.get('Exemption')=='Init'])==1)
    base=runtime.build_base_system_prompt()
    history,prompt,evidence=prepare_init_delivery(entries,runtime.init_prompt,base,mode=runtime.INIT_DELIVERY_MODE,current_prompt='hello')
    check(mode+' complete Init in system prompt','Persistent init context:\n'+expected in base)
    audit={}; audited_base=runtime.build_base_system_prompt(init_audit=audit)
    check(mode+' observer preserves Init section',audited_base.count('Persistent init context:\n'+expected)==base.count('Persistent init context:\n'+expected)==1)
    check(mode+' loaded source matches actual system Init',audit['source_status']=='matches_observed_load' and audit['inserted_chars']==len(expected))
    check(mode+' loaded source kind',audit['load']['kind']==('startup_file' if mode=='load' else 'builtin'))
    check(mode+' evidence has no prompt body',expected not in json.dumps(audit))
    runtime.MAX_INIT_PROMPT_CHARS=3
    shortened={}; runtime.build_base_system_prompt(init_audit=shortened)
    check(mode+' exact truncation marker counted',shortened['truncated'] and shortened['inserted_chars']==len(runtime.truncate_text(expected,3)))
    runtime.MAX_INIT_PROMPT_CHARS=int(environment.get('AURORA_MAX_INIT_PROMPT_CHARS','12000'))
    original=runtime.init_prompt; runtime.init_prompt='unobserved replacement'
    unknown={}; runtime.build_base_system_prompt(init_audit=unknown)
    check(mode+' replacement loses stale attribution',unknown['load'] is None and unknown['source_status'].startswith('unknown'))
    runtime.init_prompt=original

    check(mode+' selected delivery behavior',evidence['eligible'] is (mode=='load') and len(history)==(0 if mode=='load' else 1))
from aurora_init_lineage import loaded_record
runtime.init_prompt='previously loaded fixture'
runtime.runtime_state['init_load_evidence']=loaded_record(runtime.init_prompt,'builtin')
runtime.INIT_MODE='skip';runtime.initialize_application()
audit={};runtime.build_base_system_prompt(init_audit=audit)
check('skip reports retained loaded Init rather than false empty',audit['source_status']=='matches_observed_load' and audit['startup_attempt']['result']=='skipped_existing_loaded_text_unchanged')
runtime.INIT_MODE='load';runtime.LIVE_INIT_FILENAME='fixture-no-such-init.txt';runtime.initialize_application()
audit={};runtime.build_base_system_prompt(init_audit=audit)
check('missing startup file does not claim a new load',audit['source_status']=='matches_observed_load' and audit['startup_attempt']['result']=='not_loaded')
import aurora_init_lineage
original_observer=aurora_init_lineage.assembly_evidence
def broken_observer(*a,**k):raise ValueError('fixture private failure detail')
aurora_init_lineage.assembly_evidence=broken_observer
try:
    audit={};base=runtime.build_base_system_prompt(init_audit=audit)
    check('Init observer failure preserves prompt and hides raw exception',runtime.init_prompt in base and audit=={'error':'ValueError'})
finally:aurora_init_lineage.assembly_evidence=original_observer
frozen=aurora_init_lineage.snapshot_init(runtime);old_text=frozen['text']
runtime.init_prompt='concurrent changed Init';runtime.MAX_INIT_PROMPT_CHARS=1
frozen_audit={};base=runtime.build_base_system_prompt(init_audit=frozen_audit,init_snapshot=frozen)
check('request snapshot survives later Init and cap changes','Persistent init context:\n'+old_text in base and frozen_audit['loaded_chars']==len(old_text) and not frozen_audit['truncated'])
entry=dict(message_id='frozen-init',role='user',Exemption='Init',content=dict(type='text',text=old_text))
remaining,_,dedup=prepare_init_delivery([entry],frozen['text'],base,mode='system_once')
check('dedup and assembly use the same frozen Init',not remaining and dedup['eligible'])
check('native/provider guards unused',not Path('forbidden-native-input.txt').exists())
Path('proof.json').write_text(json.dumps(dict(status='passed',checks=checks,check_count=len(checks),
    real_api_calls=0,native_input_calls=0,ui_launched=False)),encoding='utf-8')
'''
    harness.COPY_FILES=tuple(dict.fromkeys((*harness.COPY_FILES,'aurora2_init.txt')))
    harness.FIXTURE=CONTRACT_IMPORT_GUARD+CONTRACT_FIXTURE.rsplit('runtime.main()',1)[0]+'\nRECIPES='+repr(recipes)+'\n'+scenario
    return harness.run_smoke()


if __name__=='__main__':print(json.dumps(run_smoke(),indent=2))
