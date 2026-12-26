"""Explicit local sealed transcript copies. Preview by default; no restore or deletion."""
import argparse
import json
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_transcript_archive import TranscriptArchive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('store_root',type=Path,help='Directory containing transcript.sqlite3')
    parser.add_argument('conversation_id',help='Exact recording-boundary ID, shown in runtime transcript status')
    parser.add_argument('--archive-root',type=Path,help='Default: STORE_ROOT/exports; private local output')
    parser.add_argument('--start',type=int,default=1);parser.add_argument('--end',type=int)
    action=parser.add_mutually_exclusive_group()
    action.add_argument('--publish',action='store_true',help='Explicitly publish verified JSONL and catalogue link')
    action.add_argument('--read-segment',help='Verify and read a bounded page from an existing segment ID')
    action.add_argument('--catalog',action='store_true',help='Read catalogue metadata only; does not verify payloads')
    parser.add_argument('--after',type=int,default=0);parser.add_argument('--limit',type=int,default=50)
    parser.add_argument('--representation',choices=('plain','gzip'),default='plain',help='Explicit read source; plain remains default')
    parser.add_argument('--title');parser.add_argument('--description');parser.add_argument('--keyword',action='append')
    parser.add_argument('--segment-title');parser.add_argument('--segment-description')
    args=parser.parse_args()
    try:
        archive=TranscriptArchive(args.store_root,args.archive_root)
        metadata={k:v for k,v in vars(args).items() if k in ('title','description','segment_title','segment_description') and v is not None}
        if args.keyword is not None:metadata['keywords']=args.keyword
        if (args.catalog or args.read_segment) and (metadata or args.start!=1 or args.end is not None):raise ValueError('Range/metadata options require export preview or --publish.')
        if not args.read_segment and (args.after or args.limit!=50):raise ValueError('Pagination options require --read-segment.')
        if not args.read_segment and args.representation!='plain':raise ValueError('Representation requires --read-segment.')
        if args.read_segment:result=archive.read_segment(args.conversation_id,args.read_segment,after=args.after,limit=args.limit,representation=args.representation)
        elif args.catalog:result=archive.catalog(args.conversation_id)
        elif args.publish:result=archive.seal(args.conversation_id,args.start,args.end,metadata=metadata)
        else:
            if metadata:raise ValueError('Display metadata is supplied with --publish; preview only freezes source evidence.')
            result=archive.preview(args.conversation_id,args.start,args.end)
        print(json.dumps(result,indent=2,ensure_ascii=True));return 0
    except (OSError,ValueError,TimeoutError,sqlite3.Error) as error:
        print(json.dumps(dict(status='error',error=str(error),scope='Inspect any existing catalogue before retrying; no automatic replay.')),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
