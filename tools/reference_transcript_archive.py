"""Preview/publish an exact immutable archive excerpt; never attach it to prompts."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aurora_transcript_explorer import browse


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog',type=Path)
    parser.add_argument('--segment-id');parser.add_argument('--expected-version')
    parser.add_argument('--start',type=int);parser.add_argument('--end',type=int)
    parser.add_argument('--representation',choices=('plain','gzip'),default='plain')
    parser.add_argument('--title');parser.add_argument('--description');parser.add_argument('--keyword',action='append')
    actions=parser.add_mutually_exclusive_group();actions.add_argument('--publish',action='store_true');actions.add_argument('--inspect-reference')
    parser.add_argument('--preview-hash')
    args=parser.parse_args()
    try:
        request=dict(catalog_file=args.catalog.name)
        if args.inspect_reference:
            if any((args.segment_id,args.expected_version,args.start is not None,args.end is not None,args.title is not None,args.description is not None,args.keyword,args.preview_hash,args.representation!='plain')):
                raise ValueError('Inspection accepts only the catalogue path and --inspect-reference.')
            request.update(operation='reference_inspect',reference_id=args.inspect_reference)
        else:
            if not args.publish and args.preview_hash:raise ValueError('--preview-hash requires --publish.')
            metadata={k:v for k,v in dict(title=args.title,description=args.description,keywords=args.keyword).items() if v is not None}
            request.update(operation='reference_publish' if args.publish else 'reference_preview',segment_id=args.segment_id,
                expected_version=args.expected_version,start_seq=args.start,end_seq=args.end,representation=args.representation,metadata=metadata)
            if args.publish:request['preview_hash']=args.preview_hash
        result=browse(args.catalog.absolute().parent,request);print(json.dumps(result,ensure_ascii=True,indent=2))
        return 2 if result.get('status')=='uncertain' else 0
    except (ValueError,OSError,TimeoutError,RecursionError) as error:
        print(json.dumps(dict(status='uncertain' if args.publish else 'error',error=str(error),reference_id=args.preview_hash,
            scope='No automatic retry, context attachment or execution. Inspect the reference ID after an uncertain publication.')),file=sys.stderr);return 2


if __name__=='__main__':raise SystemExit(main())
