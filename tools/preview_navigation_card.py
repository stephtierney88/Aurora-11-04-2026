"""CD0 explicit metadata preview; no source-body reads, writes or prompt inclusion."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_navigation_card import DEFAULTS, preview_workspace_navigation, preview_archive_navigation
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import catalog_identity


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--workspace',type=Path,help='Existing context workspace containing index.json')
    source.add_argument('--catalog',type=Path,help='One existing catalog-CONVERSATION.json')
    parser.add_argument('--source-id',action='append',default=[],help='Exact workspace source ID; repeat for 1–16 selections')
    parser.add_argument('--segment-id',action='append',default=[],help='Exact catalogue segment ID; repeat for 1–16 selections')
    parser.add_argument('--expected-version',help='Reject a changed catalogue/index version')
    for key,value in DEFAULTS.items():parser.add_argument('--'+key.replace('_','-'),type=int,default=value)
    args=parser.parse_args()
    try:
        options={key:getattr(args,key) for key in DEFAULTS}
        if args.workspace:
            if args.segment_id:raise ValueError('--segment-id requires --catalog.')
            result=preview_workspace_navigation(SummaryWorkspace(args.workspace),args.source_id,expected_version=args.expected_version,options=options)
        else:
            if args.source_id:raise ValueError('--source-id requires --workspace.')
            path=args.catalog.absolute();cid=catalog_identity(path.name)
            result=preview_archive_navigation(TranscriptArchive(path.parent.parent,path.parent),cid,args.segment_id,expected_version=args.expected_version,options=options)
        print(json.dumps(result,ensure_ascii=True,indent=2))
        return 0 if result['status']=='preview' else 2
    except (OSError,ValueError,TypeError,KeyError,RecursionError) as error:
        print(json.dumps(dict(status='error',error=str(error),actual_inclusion=False)),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
