"""Read-only bounded storage inventory for one explicit archive catalogue."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aurora_transcript_explorer import browse
from aurora_transcript_storage import FAMILIES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog', type=Path)
    parser.add_argument('--family', choices=FAMILIES, default='all')
    parser.add_argument('--attention-only', action='store_true')
    parser.add_argument('--offset', type=int, default=0); parser.add_argument('--limit', type=int, default=25)
    parser.add_argument('--expected-version'); parser.add_argument('--inventory-version')
    parser.add_argument('--inspect', metavar='EXACT_FILENAME', help='Explicitly verify one inventory selection using its existing authority')
    args = parser.parse_args()
    try:
        request = dict(operation='storage_inventory', catalog_file=args.catalog.name, family=args.family,
                       attention_only=args.attention_only, offset=args.offset, limit=args.limit)
        if args.expected_version is not None: request['expected_version'] = args.expected_version
        if args.inventory_version is not None: request['expected_inventory_version'] = args.inventory_version
        if args.inspect is not None:
            if args.family!='all' or args.attention_only or args.offset or args.limit!=25:
                raise ValueError('Selected inspection cannot be combined with inventory filters/pagination.')
            request=dict(operation='storage_inspect',catalog_file=args.catalog.name,entry_name=args.inspect,
                         expected_version=args.expected_version,expected_inventory_version=args.inventory_version)
        result = browse(args.catalog.absolute().parent, request)
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return 2 if result.get('publication_status')=='uncertain' or result.get('status') in ('unavailable','foreign_selection','unsupported_inspection') else 0
    except (OSError, ValueError, TimeoutError, RecursionError) as error:
        print(json.dumps(dict(status='error', error=str(error), recovery_allowed=False)), file=sys.stderr); return 2


if __name__ == '__main__': raise SystemExit(main())
