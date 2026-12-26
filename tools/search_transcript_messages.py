"""Search one explicit archive range or encode a gated Aurora command; never attach context."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_historical_search_commands import MAX_OPTIONS_BYTES, load_request, encode_search_command, search_catalog
from aurora_historical_search_views import (MAX_LINK_BYTES, load_link, evidence_link, search_view,
    readable_search, inspect_evidence, readable_evidence)
from aurora_transcript_archive import TranscriptArchive
from aurora_transcript_explorer import catalog_identity


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    target=parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--catalog',type=Path,help='Explicit sealed catalog-BOUNDARY.json; offline operator read.')
    target.add_argument('--command-only',action='store_true',help='Print a command; does not read a catalogue, dispatch or enable reads.')
    options=parser.add_mutually_exclusive_group(required=True)
    options.add_argument('--options-json',help='Exact source/version/range and query options JSON.')
    options.add_argument('--options-file',type=Path,help='UTF-8 JSON, maximum8192 bytes.')
    options.add_argument('--evidence-json',help='Portable exact evidence-link JSON from a readable result view.')
    options.add_argument('--evidence-file',type=Path,help='Explicit UTF-8 evidence link, maximum16384 bytes.')
    parser.add_argument('--format',choices=('json','text','view'),default='json',help='Keep raw JSON, show readable text, or return readable cards with evidence links.')
    parser.add_argument('--inspect-hit',type=int,help='Explicitly read one original recorded row; 1-based index within this result page.')
    args=parser.parse_args(argv)
    try:
        linked=args.evidence_json is not None or args.evidence_file is not None
        if args.command_only and (linked or args.inspect_hit is not None or args.format!='json'):
            raise ValueError('Command-only accepts search options only; no inspection or view conversion.')
        if linked and args.inspect_hit is not None:raise ValueError('Choose an evidence link or a search hit, not both.')
        if linked:
            if args.evidence_file:
                with args.evidence_file.open('rb') as stream:raw=stream.read(MAX_LINK_BYTES+1)
            else:raw=args.evidence_json
            link=load_link(raw)
        elif args.options_file:
            with args.options_file.open('rb') as stream:raw=stream.read(MAX_OPTIONS_BYTES+1)
        else:raw=args.options_json
        if not linked:
            request=load_request(raw)
            if args.command_only:print(encode_search_command(request));return 0
            result=search_catalog(args.catalog,request)
            if args.inspect_hit is not None:
                if args.inspect_hit<1:raise ValueError('Inspect-hit starts at 1 within this page.')
                link=evidence_link(result,args.inspect_hit-1)
        inspecting=linked or args.inspect_hit is not None
        if inspecting:
            if args.format=='view':raise ValueError('Original inspection supports json or text; view is for search cards.')
            path=args.catalog.absolute()
            result=inspect_evidence(TranscriptArchive(path.parent.parent,path.parent),catalog_identity(path.name),link)
        if args.format=='text':print(readable_evidence(result) if inspecting else readable_search(result))
        else:print(json.dumps(search_view(result) if args.format=='view' else result,ensure_ascii=True,indent=2))
        return 0
    except (OSError,ValueError,TypeError,RecursionError) as error:
        print(json.dumps(dict(status='error',error=str(error),actual_inclusion=False)),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
