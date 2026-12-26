"""Find metadata candidates within 1–16 explicit roots; never preview/include/read bodies."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aurora_navigation_search import search_workspace_candidates, search_archive_candidates
from aurora_summary_context import SummaryWorkspace
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import catalog_identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--workspace', type=Path)
    source.add_argument('--catalog', type=Path)
    parser.add_argument('--source-id', action='append', default=[])
    parser.add_argument('--segment-id', action='append', default=[])
    parser.add_argument('--expected-version', required=True)
    parser.add_argument('--query', required=True)
    parser.add_argument('--match', choices=('all','any','phrase'), default='all')
    args = parser.parse_args()
    try:
        options = dict(expected_version=args.expected_version, query=args.query, match=args.match)
        if args.workspace:
            if args.segment_id: raise ValueError('--segment-id requires --catalog.')
            result = search_workspace_candidates(SummaryWorkspace(args.workspace), args.source_id, **options)
        else:
            if args.source_id: raise ValueError('--source-id requires --workspace.')
            path = args.catalog.absolute()
            result = search_archive_candidates(TranscriptArchive(path.parent.parent, path.parent),
                catalog_identity(path.name), args.segment_id, **options)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        print(json.dumps(dict(status='error', error=str(error), actual_inclusion=False)), file=sys.stderr)
        return 2


if __name__ == '__main__': raise SystemExit(main())
