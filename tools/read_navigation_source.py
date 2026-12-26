"""Read one exact saved text/event range; verify originals without attaching context."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aurora_selective_read import read_workspace_request
from aurora_transcript_explorer import browse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--workspace', type=Path)
    source.add_argument('--catalog', type=Path)
    parser.add_argument('--source-id')
    parser.add_argument('--segment-id')
    parser.add_argument('--expected-version', required=True)
    parser.add_argument('--start', required=True, type=int, help='Workspace: zero-based Unicode offset; archive: first event sequence.')
    parser.add_argument('--end', required=True, type=int, help='Workspace: exclusive Unicode offset; archive: inclusive event sequence.')
    parser.add_argument('--representation', choices=('plain','gzip'))
    parser.add_argument('--max-bytes', type=int, default=128*1024)
    args = parser.parse_args()
    try:
        common = dict(expected_version=args.expected_version, max_bytes=args.max_bytes)
        if args.workspace:
            if args.segment_id is not None or args.representation is not None:
                raise ValueError('--segment-id and --representation require --catalog.')
            result = read_workspace_request(args.workspace, dict(common, operation='workspace_read',
                source_id=args.source_id, start=args.start, end=args.end))
        else:
            if args.source_id is not None: raise ValueError('--source-id requires --workspace.')
            path = args.catalog.absolute()
            result = browse(path.parent, dict(common, operation='selective_read', catalog_file=path.name,
                segment_id=args.segment_id, start_seq=args.start, end_seq=args.end,
                representation=args.representation or 'plain'))
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        print(json.dumps(dict(status='error', error=str(error), actual_inclusion=False)), file=sys.stderr)
        return 2


if __name__ == '__main__': raise SystemExit(main())
