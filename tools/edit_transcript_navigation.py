"""Explicit navigation metadata preview/publication; no source mutation or attachment."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aurora_transcript_archive import read_bytes
from aurora_transcript_explorer import browse
from aurora_transcript_navigation import MAX_DRAFT_BYTES


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog',type=Path)
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument('--current',action='store_true')
    actions.add_argument('--revision')
    actions.add_argument('--inspect-edit')
    actions.add_argument('--publish',action='store_true')
    parser.add_argument('--draft',type=Path)
    parser.add_argument('--expected-version',help='Exact source catalogue version')
    parser.add_argument('--expected-navigation',help='Exact current navigation version, or literal none for first publication')
    parser.add_argument('--edit-id');parser.add_argument('--preview-hash')
    args=parser.parse_args()
    try:
        request=dict(catalog_file=args.catalog.name)
        if args.current or args.revision or args.inspect_edit:
            if any(v is not None for v in (args.draft,args.expected_version,args.expected_navigation,args.edit_id,args.preview_hash)):
                raise ValueError('Inspection accepts only the catalogue and one inspection action.')
            if args.current:request.update(operation='navigation_current')
            elif args.revision:request.update(operation='navigation_revision',revision_id=args.revision)
            else:request.update(operation='navigation_status',edit_id=args.inspect_edit)
        else:
            if args.draft is None or args.expected_version is None or args.expected_navigation is None:
                raise ValueError('Supply --draft, --expected-version and --expected-navigation (none for first publication).')
            if not args.publish and (args.edit_id is not None or args.preview_hash is not None):
                raise ValueError('Edit ID and preview hash require --publish.')
            request.update(operation='navigation_publish' if args.publish else 'navigation_publish_preview',
                expected_version=args.expected_version,expected_navigation_version=None if args.expected_navigation=='none' else args.expected_navigation,
                draft=json.loads(read_bytes(args.draft,MAX_DRAFT_BYTES)))
            if args.publish:request.update(edit_id=args.edit_id,preview_hash=args.preview_hash)
        result=browse(args.catalog.absolute().parent,request)
        print(json.dumps(result,indent=2,ensure_ascii=True))
        return 2 if result.get('status')=='uncertain' else 0
    except (OSError,ValueError,TimeoutError,RecursionError) as error:
        print(json.dumps(dict(status='uncertain' if args.publish else 'error',error=str(error),edit_id=args.edit_id,
            replay_allowed=False,scope='Inspect the exact publication ID before any explicit retry; originals are untouched.')),file=sys.stderr)
        return 2


if __name__=='__main__':raise SystemExit(main())
