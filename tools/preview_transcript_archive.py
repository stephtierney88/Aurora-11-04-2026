"""Read-only TR1a manifest planner. Never reads referenced archive bodies."""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_transcript_catalog import compression_preview, search_segments
from aurora_transcript_navigation import MAX_DRAFT_BYTES, preview_navigation


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path,help='Explicit metadata manifest, up to 8 MiB')
    parser.add_argument('--mode',choices=('off','sealed_age','on_seal'),default='off')
    parser.add_argument('--age-days',type=int,default=7)
    parser.add_argument('--now',default=dt.datetime.now(dt.timezone.utc).isoformat())
    parser.add_argument('--query',help='Search metadata instead of previewing compression')
    parser.add_argument('--match',choices=('all','any','phrase'),default='all')
    parser.add_argument('--start');parser.add_argument('--end')
    parser.add_argument('--offset',type=int,default=0);parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--navigation-draft',type=Path,help='Explicit chapter/collection JSON draft; preview only, no publication')
    parser.add_argument('--kind',choices=('chapters','collections'),default='chapters')
    parser.add_argument('--item-id',help='Exact stable chapter or collection ID')
    parser.add_argument('--segment-id',help='Optional backlink target; no body is read')
    parser.add_argument('--start-seq',type=int);parser.add_argument('--end-seq',type=int)
    args=parser.parse_args()
    try:
        with args.manifest.open('rb') as handle:raw=handle.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:raise ValueError('Manifest exceeds the 8 MiB read limit')
        catalog=json.loads(raw.decode('utf-8-sig'))
        if args.navigation_draft is not None:
            if args.mode!='off' or args.start is not None or args.end is not None:
                raise ValueError('Navigation previews cannot combine compression or segment-date filters.')
            with args.navigation_draft.open('rb') as handle:draft_raw=handle.read(MAX_DRAFT_BYTES+1)
            if len(draft_raw)>MAX_DRAFT_BYTES:raise ValueError('Navigation draft exceeds the 96 KiB read limit.')
            result=preview_navigation(catalog,json.loads(draft_raw.decode('utf-8-sig')),kind=args.kind,
                query=args.query or '',match=args.match,item_id=args.item_id,segment_id=args.segment_id,
                start_seq=args.start_seq,end_seq=args.end_seq,offset=args.offset,limit=args.limit)
            result['catalog_version']=hashlib.sha256(raw).hexdigest()
        elif args.kind!='chapters' or args.item_id is not None or args.segment_id is not None or args.start_seq is not None or args.end_seq is not None:
            raise ValueError('Navigation options require --navigation-draft.')
        elif args.query is not None:
            result=search_segments(catalog,args.query,match=args.match,start=args.start,end=args.end,offset=args.offset,limit=args.limit)
        else:
            if args.start is not None or args.end is not None:raise ValueError('Date filters require --query (use an empty query for filter-only search)')
            if not 0<=args.offset<=4096 or not 1<=args.limit<=100:raise ValueError('Use offset 0..4096 and limit 1..100')
            result=compression_preview(catalog,dict(mode=args.mode,age_days=args.age_days),now=args.now)
            total=len(result['segments']);result['segments']=result['segments'][args.offset:args.offset+args.limit]
            result['total_segments']=total
            result['next_offset']=args.offset+len(result['segments']) if args.offset+len(result['segments'])<total else None
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return 0
    except (OSError,UnicodeError,ValueError) as error:
        print(json.dumps({'status':'error','error':str(error)}),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
