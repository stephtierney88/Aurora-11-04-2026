"""Measure verified gzip copies; --publish explicitly adds one, preserving originals."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_transcript_archive import TranscriptArchive


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('store_root',type=Path)
    parser.add_argument('conversation_id')
    parser.add_argument('segment_id')
    parser.add_argument('--archive-root',type=Path)
    parser.add_argument('--publish',action='store_true')
    parser.add_argument('--level',type=int,default=6)
    parser.add_argument('--minimum-savings-percent',type=int,default=10)
    args=parser.parse_args()
    try:
        result=TranscriptArchive(args.store_root,args.archive_root).compress_segment(args.conversation_id,args.segment_id,
            publish=args.publish,level=args.level,minimum_savings_percent=args.minimum_savings_percent)
        print(json.dumps(result,indent=2,ensure_ascii=True));return 0
    except (OSError,ValueError,TimeoutError) as error:
        print(json.dumps(dict(status='error',error=str(error),scope='Originals retained; inspect catalogue before explicit retry.')),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
