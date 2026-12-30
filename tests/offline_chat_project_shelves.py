"""Guarded project shelves through the actual operator inbox, CLI and independent runtimes."""
import argparse
from pathlib import Path

from offline_temporary_reviewers import fixture


def run(report_path):
    with fixture(report_path) as f:
        f.start('publisher')
        a,b,c,d=[f.call('create',**f.ids,title='Project '+key,request_id=key)['chat']['chat_id']
                 for key in ('curator','destination','second-source','outside')]
        def save(chat,body):
            now=f.call('context',**f.ids,chat_id=chat)
            return f.call('save_context',**f.ids,chat_id=chat,version=now['version'],
                config=dict(instructions='LOCAL '+chat,references=body),
                request_id='saved-'+str(now['revision']))['context']
        left=save(a,[dict(label='Brief',text='Use blue'),dict(label='Private item',text='excluded')])
        right=save(c,[dict(label='Deadline',text='Friday')])
        initial=save(b,[dict(label='Deadline',text='Thursday')])
        def entry(chat,view,i,priority,exclude):
            return dict(source_chat_id=chat,source_reference=view['reference'],reference_index=i,
                        priority=priority,exclude=exclude)
        plan=dict(shelf_id=None,expected_version=None,withdraw=False,name='Rehearsal',
            members=[b,c],items=[entry(a,left,0,4,[]),entry(a,left,1,6,[b]),entry(c,right,0,8,[])])
        publish=dict(chat_id=a,request_id='publish-one',shelf_plan=plan)
        preview=f.cli('preview_project_shelf',**f.ids,**publish)
        publish['review_sha256']=preview['review_sha256']
        f.check('Publication preview leaves all Chats separate',
                preview['save_available'] and f.call('project_shelves',**f.ids,chat_id=b,
                    offset=0,limit=20,version=None)['total']==0)
        # Deliberately abandon both successful write replies and inspect them
        # from a new controller after withdrawal.
        f.begin('save_project_shelf',**f.ids,**publish)
        ptr=dict(shelf_id=preview['shelf_id'],version=preview['version'])
        recipient=dict(f.ids,chat_id=b)
        page=f.cli('project_shelf',**recipient,**ptr)
        f.check('Recipient sees priority order and no excluded content or source instruction',
            page['excluded_count']==1 and 'Private item' not in str(page) and 'LOCAL' not in str(page)
            and [r['index'] for r in page['items']]==[2,0] and page['plan'] is None)
        f.call('project_shelf',**f.ids,chat_id=d,**ptr,success=False)
        f.call('read_project_reference',**recipient,**ptr,side='source',context_reference=left['reference'],
               reference_index=1,offset=0,limit=30,success=False)
        read=f.call('read_project_reference',**recipient,**ptr,side='source',
                    context_reference=right['reference'],reference_index=2,offset=0,limit=3)
        f.check('Explicit bounded read of selected original only',
                read['text']=='Fri' and read['next_offset']==3 and not f.packets())
        selected=dict(shelf_id=ptr['shelf_id'],shelf_version=ptr['version'],target_version=initial['version'],
                      include=[2,0],replace=[])
        copy=dict(chat_id=b,request_id='adopt',project_copy_plan=selected)
        blocked=f.call('preview_project_copy',**f.ids,**copy)
        f.check('Replacing a local reference needs explicit consent',blocked['issues']==['label_conflict'])
        selected['replace']=[2]
        approval=f.cli('preview_project_copy',**f.ids,**copy)
        copy['review_sha256']=approval['review_sha256']
        f.begin('apply_project_copy',**f.ids,**copy)
        adopted=f.call('context',**recipient)
        f.check('Reviewed copy preserves local instructions and order',
            adopted['revision']==2 and adopted['config']['instructions']==initial['config']['instructions']
            and [r['text'] for r in adopted['config']['references']]==['Friday','Use blue'])
        save(c,[dict(label='Rescheduled',text='Monday')])
        stale=f.call('project_shelf',**recipient,**ptr)
        f.check('Changed sources do not silently replace the reviewed text',
                stale['items'][0]['status']=='source_changed' and 'Rescheduled' not in str(stale))
        withdraw=dict(chat_id=a,request_id='withdraw',shelf_plan=dict(plan,shelf_id=ptr['shelf_id'],
                      expected_version=ptr['version'],items=[],members=[],withdraw=True))
        withdraw['review_sha256']=f.call('preview_project_shelf',**f.ids,**withdraw)['review_sha256']
        result=f.call('save_project_shelf',**f.ids,**withdraw)
        f.check('Curator withdraws even with a stale source',
                result['receipt']['status']=='shelf_withdrawn' and not f.packets())
        f.shutdown()
        f.start('recipient')
        overview=f.call('recovery_overview',**f.ids,chat_id=b,version=None,limit=25,offset=0)
        f.check('New owner sees the copy without opening the input queue',
            overview['counts']==dict(copy_saved=1,saved_context=1) and not overview['queue']['input_owner_open'])
        old=f.cli('inspect_project_shelf_save',**f.ids,**publish)
        receipt=f.cli('inspect_project_copy',**f.ids,**copy)
        f.check('Fresh controller locates both abandoned receipts',
                old['receipt']['version']==ptr['version'] and receipt['reference']==adopted['reference'])
        repeated=f.call('save_project_shelf',**f.ids,**publish)
        copied=f.call('apply_project_copy',**f.ids,**copy)
        f.check('No restored membership or second destination revision after duplicates',
            repeated['duplicate'] and copied['receipt']['duplicate']
            and not f.call('project_shelves',**f.ids,chat_id=b,offset=0,limit=20,version=None)['entries']
            and f.call('context',**f.ids,chat_id=b)==adopted)
        f.check('Shelf commands caused no inference',not f.packets())
        f.shutdown()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',required=True,type=Path)
    run(parser.parse_args().report)
