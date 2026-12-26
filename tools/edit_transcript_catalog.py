"""Preview catalogue label edits; apply requires an exact revision, preview and edit ID."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_transcript_archive import read_bytes
from aurora_transcript_explorer import browse


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog',type=Path)
    parser.add_argument('--changes',type=Path,help='UTF-8 JSON object of display fields, at most 64 KiB')
    parser.add_argument('--expected-version');parser.add_argument('--segment-id')
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument('--apply',action='store_true');actions.add_argument('--inspect-edit')
    parser.add_argument('--edit-id',help='New 32-character lowercase hex operation ID; preserve for duplicate/status checks')
    parser.add_argument('--preview-hash')
    args=parser.parse_args()
    try:
        request=dict(catalog_file=args.catalog.name)
        if args.inspect_edit:
            if any((args.changes,args.expected_version,args.segment_id,args.edit_id,args.preview_hash)):raise ValueError('Inspection accepts only catalogue and --inspect-edit.')
            request.update(operation='metadata_status',edit_id=args.inspect_edit)
        else:
            if args.changes is None or not args.expected_version:raise ValueError('Supply --changes and the exact --expected-version from catalogue inspection.')
            if not args.apply and (args.edit_id or args.preview_hash):raise ValueError('Edit ID and preview hash require --apply.')
            request.update(operation='metadata_apply' if args.apply else 'metadata_preview',expected_version=args.expected_version,
                segment_id=args.segment_id,changes=json.loads(read_bytes(args.changes,65536)))
            if args.apply:request.update(edit_id=args.edit_id,preview_hash=args.preview_hash)
        result=browse(args.catalog.absolute().parent,request)
        print(json.dumps(result,ensure_ascii=True,indent=2));return 2 if result.get('status')=='uncertain' else 0
    except (OSError,ValueError,TimeoutError,RecursionError) as error:
        result=dict(status='uncertain' if args.apply else 'error',error=str(error),edit_id=args.edit_id,
            scope='Inspect the edit ID and current catalogue before retrying an apply. No automatic replay.')
        print(json.dumps(result,ensure_ascii=True),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
